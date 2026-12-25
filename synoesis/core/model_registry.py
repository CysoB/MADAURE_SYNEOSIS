"""Local models: what each one does, under which licence, and the memory it adds.

Licences read on the page of each original model on Hugging Face (25 December 2026). Memory is
the increase measured on this machine; None when it was not measured alone."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LocalModel:
    name: str
    use: str
    licence: str
    memory_mb: int | None
    note: str = ""


def _opus(pair: str, memory: int | None, licence: str = "Apache-2.0") -> LocalModel:
    source, target = pair.split("-")
    return LocalModel(
        f"Helsinki-NLP/opus-mt-{pair}", f"traduction {source} → {target}", licence, memory
    )


MODELS: tuple[LocalModel, ...] = (
    LocalModel("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
               "embeddings (recherche, regroupement, angles)", "Apache-2.0", None),
    LocalModel("cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "reclassement léger", "Apache-2.0", 41),
    LocalModel("urchade/gliner_multi-v2.1", "entités nommées", "Apache-2.0", None),
    LocalModel("MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
               "vérification et contradictions", "MIT", None),
    LocalModel("facebook/nllb-200-distilled-600M", "traduction du coréen et du vietnamien",
               "CC-BY-NC-4.0", 674, "usage non commercial seulement"),
    LocalModel("staka/fugumt-ja-en", "traduction ja → en", "CC-BY-SA-4.0", None),
    _opus("ar-en", 258), _opus("de-en", None), _opus("en-fr", None), _opus("es-en", None),
    _opus("fr-en", None), _opus("it-en", None), _opus("pl-en", None),
    _opus("ru-en", 240, "CC-BY-4.0"), _opus("uk-en", None), _opus("zh-en", 131, "CC-BY-4.0"),
    LocalModel("jieba", "découpage du chinois", "MIT", 55),
    LocalModel("fugashi + unidic-lite", "découpage du japonais", "MIT / BSD", 2),
    LocalModel("kiwipiepy", "découpage du coréen", "LGPL-3.0", 324, "chargé au premier texte coréen"),
)  # fmt: skip
