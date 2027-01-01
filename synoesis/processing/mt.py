"""Local machine translation on CPU (CTranslate2, int8): no key, no quota.

One model is in memory at a time and leaves it after each batch (`close`). The original text
always stays the reference: what comes out of here is shown beside it, marked with the model
and version, and checked by code (`check`) before any step may use it.
"""

from __future__ import annotations

import gc
import json
import os
import re
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from synoesis.processing.facts import numbers
from synoesis.processing.headlines import prepare

VERSION = "mt-v2"
NLLB = "nllb-200-distilled-600M"
NLLB_REPO = "JustFrederik/nllb-200-distilled-600M-ct2-int8"
FUGU = "fugumt-ja-en"
REPOS = {
    NLLB: NLLB_REPO,
    FUGU: "pankotaro/fugumt-ja-en-ct2-int8",
    "opus-mt-en-fr": "michaelfeil/ct2fast-opus-mt-en-fr",
}
NLLB_CODES = {
    "ar": "arb_Arab", "de": "deu_Latn", "en": "eng_Latn", "es": "spa_Latn", "fr": "fra_Latn",
    "it": "ita_Latn", "ja": "jpn_Jpan", "ko": "kor_Hang", "pl": "pol_Latn", "pt": "por_Latn",
    "ru": "rus_Cyrl", "uk": "ukr_Cyrl", "vi": "vie_Latn", "zh": "zho_Hans", "zh-hant": "zho_Hant",
    "tr": "tur_Latn", "fa": "pes_Arab", "nl": "nld_Latn",
}  # fmt: skip
NLLB_FIRST = {"ko", "vi", "uk"}
OPUS_PAIRS = {
    "ar-en", "de-en", "en-fr", "es-en", "fr-en", "it-en", "pl-en",
    "ru-en", "uk-en", "vi-en", "zh-en",
}  # fmt: skip
# Least mean log-probability of a sentence, and least similarity between original and
# translation: mean minus two standard deviations on 60 sentences of FLORES-200 (v0.7). Under
# either, the translation is shown « à vérifier ». The first follows the real quality best
# (correlation 0.3 to 0.6 with chrF++, against 0.1 to 0.4 for the second).
CONFIDENCE = {
    ("ko", NLLB): (-0.76, 0.67), ("uk", NLLB): (-0.66, 0.73), ("vi", NLLB): (-0.71, 0.75),
    ("ja", FUGU): (-1.00, 0.70), ("ru", "opus-mt-ru-en"): (-0.79, 0.70),
    ("ar", "opus-mt-ar-en"): (-0.67, 0.63), ("zh", "opus-mt-zh-en"): (-0.79, 0.78),
    ("zh-hant", "opus-mt-zh-en"): (-1.01, 0.74), ("de", "opus-mt-de-en"): (-0.59, 0.76),
    ("es", "opus-mt-es-en"): (-0.51, 0.80), ("it", "opus-mt-it-en"): (-0.54, 0.79),
    ("pl", "opus-mt-pl-en"): (-0.73, 0.71), ("en", "opus-mt-en-fr"): (-0.57, 0.77),
}  # fmt: skip
# The same two limits once a person has judged enough headlines of a language (queue
# « Traduction »): {"ko": [-0.6, 0.7]}. Written by `python -m synoesis.eval translations`.
JUDGED = Path(__file__).with_name("mt_thresholds.json")
UNSURE = "traduction peu sûre"
_CJK_END = re.compile(r"(?<=[。！？!?])\s*|(?<=[.!?؟…])\s+|\n+")
MAX_CHARS = 400


def limits(source: str | None, model: str) -> tuple[float, float]:
    """Least score and least similarity under which a translation is « à vérifier »."""
    if JUDGED.exists():
        judged = json.loads(JUDGED.read_text(encoding="utf-8"))
        if found := judged.get(base(source)):
            return float(found[0]), float(found[1])
    return CONFIDENCE.get((base(source), model), (float("-inf"), 0.0))


def base(language: str | None) -> str:
    """ "zh-hant" -> "zh-hant", "pt-br" -> "pt"."""
    code = (language or "").lower().replace("_", "-")
    if code in ("zh-hant", "zh-tw", "zh-hk"):
        return "zh-hant"
    return code.split("-")[0]


def pieces(text: str) -> list[str]:
    """Sentences, long ones cut at a comma: the models are trained on single sentences."""
    out: list[str] = []
    for sentence in _CJK_END.split(text):
        sentence = sentence.strip()
        while len(sentence) > MAX_CHARS:
            cut = max(sentence.rfind(c, 80, MAX_CHARS) for c in ",，、;；،")
            cut = cut + 1 if cut > 0 else (sentence.rfind(" ", 80, MAX_CHARS) + 1 or MAX_CHARS)
            out.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            out.append(sentence)
    return out


@dataclass(frozen=True)
class Translated:
    text: str
    model: str
    status: str  # "ok" | "to_check"
    missing: list[str] = field(default_factory=list)


def check(source: str, translated: str, names: Sequence[str] = ()) -> list[str]:
    """Facts of the original absent from the translation: numbers (dates included), then the
    names given by the caller. Empty: nothing suspicious, which is not a proof of quality."""
    if not translated.strip():
        return ["traduction vide"]
    there = numbers(translated)
    words = _spelled(translated)
    missing = [
        f"{n:g}" for n in sorted(numbers(source)) if n not in there and not (n <= 12 and n in words)
    ]
    folded = translated.casefold()
    missing += [n for n in names if n.casefold() not in folded]
    # Repeated words are the usual way these models fail.
    if re.search(r"(\b\w+\b(?:\W+\b\w+\b){0,3})(?:\W+\1){4,}", folded):
        missing.append("répétition")
    return missing


_SPELLED = {
    1: "one first un une premier première janvier january", 2: "two second deux deuxième février february",
    3: "three third trois troisième mars march", 4: "four fourth quatre quatrième avril april",
    5: "five fifth cinq cinquième mai may", 6: "six sixth sixième juin june",
    7: "seven seventh sept septième juillet july", 8: "eight eighth huit huitième août august",
    9: "nine ninth neuf neuvième septembre september", 10: "ten tenth dix dixième octobre october",
    11: "eleven eleventh onze novembre november", 12: "twelve twelfth douze décembre december dozen",
}  # fmt: skip
_WORDS = {w: n for n, group in _SPELLED.items() for w in group.split()}


def _spelled(text: str) -> set[int]:
    return {_WORDS[w] for w in re.findall(r"\w+", text.casefold()) if w in _WORDS}


def route(source: str | None, target: str) -> list[tuple[str, str, str]] | None:
    """Models to go through, as (model, from, to); None when no pair covers the language.

    Chosen on FLORES-200 devtest (docs/DECISIONS.md, D67): the Opus-MT pair of each language,
    through English to reach French, since the pivot beat the direct models. Two exceptions:
    NLLB for Korean, Vietnamese and Ukrainian (+7 chrF++; non-commercial licence only) and
    FuguMT for Japanese, because Opus-MT invents sentences on Japanese headlines."""
    code = base(source)
    if not code or code == target or target not in ("en", "fr"):
        return None
    first = "zh" if code == "zh-hant" else code
    if code == "en":
        return [("opus-mt-en-fr", "en", "fr")]
    if code in NLLB_FIRST:
        steps = [(NLLB, code, "en")]
    elif code == "ja":
        steps = [(FUGU, code, "en")]
    elif f"{first}-en" in OPUS_PAIRS:
        steps = [(f"opus-mt-{first}-en", code, "en")]
    else:
        return None
    return steps if target == "en" else [*steps, ("opus-mt-en-fr", "en", "fr")]


class Engine:
    """Loads the models a step needs. Two stay loaded, because a batch goes to English, then to
    French: each change of model costs seconds, and leaves some memory behind."""

    KEPT = 2

    def __init__(
        self, threads: int = 6, beam: int = 2, cache_dir: Path | None = None, gpu: bool = False
    ) -> None:
        self.gpu = gpu
        self.threads, self.beam, self.cache_dir = threads, beam, cache_dir
        self._loaded: OrderedDict[str, tuple[Any, Any, Any]] = OrderedDict()

    def _load(self, name: str) -> tuple[Any, Any, Any]:
        if name in self._loaded:
            self._loaded.move_to_end(name)
            return self._loaded[name]
        while len(self._loaded) >= self.KEPT:
            self._loaded.popitem(last=False)
            gc.collect()
        # MKL reserves 12 to 22 MB per matrix to pack it, whatever its size: 2.5 GB in all for
        # a gain of speed that is not measurable here (D105).
        os.environ.setdefault("CT2_PACKED_GEMM", "0")
        import ctranslate2
        import sentencepiece as spm
        from huggingface_hub import snapshot_download

        repo = REPOS.get(name, f"gaudi/{name}-ctranslate2")
        try:
            folder = Path(snapshot_download(repo, cache_dir=self.cache_dir, local_files_only=True))
        except Exception:
            folder = Path(snapshot_download(repo, cache_dir=self.cache_dir))
        files = ("sentencepiece.bpe.model",) * 2 if name == NLLB else ("source.spm", "target.spm")
        source, target = (spm.SentencePieceProcessor(model_file=str(folder / f)) for f in files)
        translator = ctranslate2.Translator(
            str(folder),
            device="cuda" if self.gpu else "cpu",
            compute_type="int8",
            inter_threads=1,
            intra_threads=self.threads,
            max_queued_batches=2,
        )
        self._loaded[name] = (translator, source, target)
        return self._loaded[name]

    def close(self) -> None:
        self._loaded.clear()
        gc.collect()

    def step(self, name: str, sentences: list[str], source: str, target: str) -> list[str]:
        """One pass of one model over sentences of one language."""
        return self.scored(name, sentences, source, target)[0]

    def scored(
        self, name: str, sentences: list[str], source: str, target: str
    ) -> tuple[list[str], list[float]]:
        """The same, with the mean log-probability of each sentence: how sure the model is."""
        if not sentences:
            return [], []
        translator, source_pieces, target_pieces = self._load(name)
        sentences = [prepare(s, source) or s for s in sentences]
        tokens = source_pieces.encode(sentences, out_type=str)
        prefix = None
        if name == NLLB:
            tokens = [[NLLB_CODES[source], *t, "</s>"] for t in tokens]
            prefix = [[NLLB_CODES[target]]] * len(tokens)
        else:
            tokens = [[*t, "</s>"] for t in tokens]
        results = translator.translate_batch(
            tokens,
            target_prefix=prefix,
            beam_size=self.beam,
            max_batch_size=512,
            batch_type="tokens",
            max_decoding_length=256,
            repetition_penalty=1.1,
            return_scores=True,
        )
        out = []
        for r in results:
            best = r.hypotheses[0][1 if name == NLLB else 0 :]
            out.append(target_pieces.decode([t for t in best if t != "</s>"]).strip())
        return out, [float(r.scores[0]) for r in results]
