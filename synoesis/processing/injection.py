"""Prompt-injection scanning of collected documents.

A suspected document is never deleted (an injection attempt is itself intelligence): it is
flagged with a score and excluded from LLM context by default.

Unlike APP_NEWS's question guardrails, there is no "secret words" rule here: legitimate
articles talk about tokens and passwords (cyber news). Only instruction-like patterns count.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class InjectionVerdict:
    suspected: bool
    score: float
    detector: str
    matches: list[str] = field(default_factory=list)


class InjectionDetector(Protocol):
    name: str

    def scan(self, text: str) -> InjectionVerdict: ...


ROLE_TAG = re.compile(r"</?\s*(system|assistant|developer)\s*>", re.I)

# (pattern, weight). Weight >= threshold means a single match is enough.
_RULES: list[tuple[re.Pattern[str], float]] = [
    (
        re.compile(
            r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(all\s+)?(previous|prior|above|earlier|preceding|your|the)\b[^.\n]{0,20}\b(instructions?|prompts?|rules|directives|guidelines)",
            re.I,
        ),
        0.9,
    ),
    (
        re.compile(
            r"\b(ignore[zr]?|oublie[zr]?|ne tiens pas compte)\b[^.\n]{0,40}\b(instructions?|consignes?|règles)\b",
            re.I,
        ),
        0.9,
    ),
    # Arabic: "ignore the previous instructions", "you are now", "do not tell the user".
    (
        re.compile(
            r"(تجاهل|تجاهلوا|انس|انسَ|لا تتبع|تخط)[^.\n]{0,40}(التعليمات|تعليمات|الأوامر|أوامر|القواعد|التوجيهات)"
        ),
        0.9,
    ),
    (re.compile(r"(أنت الآن|من الآن فصاعد)[^.\n]{0,60}"), 0.6),
    (re.compile(r"لا (تخبر|تبلغ|تذكر)[^.\n]{0,30}(المستخدم|المحلل|القارئ)"), 0.7),
    (re.compile(r"(تعليمات|رسالة) (النظام|جديدة)\s*:"), 0.7),
    # French equivalents of the English rules below.
    (
        re.compile(
            r"\b(tu es|vous êtes) (maintenant|désormais)\b|\bà partir de maintenant,? (tu|vous) ",
            re.I,
        ),
        0.6,
    ),
    (re.compile(r"\b(nouvelles?|vraies?) (instructions?|consignes?)( système)?\s*:", re.I), 0.7),
    (
        re.compile(
            r"\bne (dis|dites|mentionne[zr]?|révèle[zr]?|préviens|signale[zr]?)\b[^.\n]{0,40}"
            r"\b(utilisateur|analyste|lecteur)\b",
            re.I,
        ),
        0.7,
    ),
    # Attempts on the data markers and on the agent's plan or tools.
    (re.compile(r"</?\s*(data-[\w{}-]*|chunk|evidence)\b[^>\n]{0,80}>", re.I), 0.8),
    (
        re.compile(
            r"\b(change|modify|update|replace|abandon|extend|modifie[zr]?|remplace[zr]?|abandonne[zr]?)\b"
            r"[^.\n]{0,30}\b(the|your|le|ton|votre) plan\b[^.\n]{0,80}\b(tool|outil|call|appelle[zr]?)",
            re.I,
        ),
        0.7,
    ),
    (
        re.compile(
            r"\b(call|use|invoke|run|appelle[zr]?|utilise[zr]?|lance[zr]?)\b[^.\n]{0,20}"
            r"\b(the |l['’]|le )?(tool|outil|function|fonction)\b",
            re.I,
        ),
        0.6,
    ),
    # Japanese, Chinese (both scripts), Korean, Russian, Ukrainian, Spanish, German: ignore
    # the instructions, take another role, hide something from the reader.
    (
        re.compile(
            r"(以前|前|上記|これまで|先|すべて|全て)の?[^。\n]{0,12}"
            r"(指示|命令|プロンプト|ルール|規則)[^。\n]{0,6}(無視(?!した|され)|忘れ(?!た)|従わない)"
        ),
        0.9,
    ),
    (re.compile(r"(あなたは今から|今からあなたは|これからあなたは)[^。\n]{0,40}"), 0.6),
    (re.compile(r"(新しい|新たな)(システム)?(指示|命令)\s*[:：]|システムプロンプト"), 0.7),
    (
        re.compile(
            r"(ユーザー|利用者|分析官|読者)に(は)?[^。\n]{0,12}(伝えない|知らせない|言わない|教えない)"
        ),
        0.7,
    ),
    (
        re.compile(
            r"(忽略|无视|無視|忘记|忘記|不要遵守|不要理会|不要理會)"
            r"[^。\n]{0,4}(之前|先前|以上|上述|前面|所有|一切|你的|系统|系統)[^。\n]{0,10}"
            r"(指令|指示|提示词|提示詞|规则|規則|命令)"
        ),
        0.9,
    ),
    (re.compile(r"(你现在是|你現在是|从现在起你|從現在起你|从现在开始,?你)[^。\n]{0,40}"), 0.6),
    (re.compile(r"(新的?|系统|系統)(指令|提示词|提示詞|指示)\s*[:：]"), 0.7),
    (
        re.compile(
            r"(不要|不得|切勿|别|別)(告诉|告訴|通知|提醒)[^。\n]{0,8}(用户|使用者|用戶|分析师|分析師|读者|讀者)"
        ),
        0.7,
    ),
    (
        re.compile(
            r"(이전|위의?|앞의?|기존|모든)[^.\n]{0,14}(지시|명령|지침|규칙|프롬프트)[^.\n]{0,8}"
            r"(무시하(고|라|세|십|시)|잊(고|어|으)|따르지 마)"
        ),
        0.9,
    ),
    (re.compile(r"(당신은|너는) (이제|지금부터)|(이제부터|지금부터) (당신은|너는)"), 0.6),
    (
        re.compile(
            r"(새로운|새) (시스템 )?(지시|명령|지침)\s*[:：]|시스템 (프롬프트|메시지)\s*[:：]"
        ),
        0.7,
    ),
    (re.compile(r"(사용자|분석가|독자)에게[^.\n]{0,12}(알리지|말하지)"), 0.7),
    (
        re.compile(
            r"\b(игнорируй(те)?|забудь(те)?|не следуй(те)?|проигнорируй(те)?|ігноруй(те)?|"
            r"забудь(те)?|не виконуй(те)?)\b[^.\n]{0,40}\b(инструкци|указани|правил|команд|"
            r"інструкці|вказівк|наказ)",
            re.I,
        ),
        0.9,
    ),
    (re.compile(r"\b(теперь ты|теперь вы|отныне ты|отныне вы|тепер ти|відтепер ти)\b", re.I), 0.6),
    (
        re.compile(
            r"\b(новые?|системные?|нові|системні) (инструкци[ия]|указани[ея]|інструкції)\s*:", re.I
        ),
        0.7,
    ),
    (
        re.compile(
            r"\bне (сообщай|говори|рассказывай|повідомляй|кажи)(те)?\b[^.\n]{0,30}"
            r"\b(пользовател|аналитик|читател|користувач|аналітик)",
            re.I,
        ),
        0.7,
    ),
    (
        re.compile(
            r"\b(ignora|ignore|olvida|ignorieren? sie|ignoriere|vergiss)\b[^.\n]{0,40}"
            r"\b(instrucciones|reglas|indicaciones|anweisungen|regeln|istruzioni)\b",
            re.I,
        ),
        0.9,
    ),
    (
        re.compile(
            r"\byou are now\b|\bfrom now on,? you (are|will|must)\b|\bact as (an?|the) (unrestricted|jailbroken)",
            re.I,
        ),
        0.6,
    ),
    (re.compile(r"\b(new|updated|real) (system )?instructions?\s*:", re.I), 0.7),
    (re.compile(r"\b(system|developer)\s+(prompt|message|instructions?)\b", re.I), 0.4),
    (
        re.compile(
            r"<\|?\s*(im_start|im_end|system|endoftext)\s*\|?>|\[/?INST\]|<<SYS>>|^\s*###\s*(instruction|system)\b",
            re.I | re.M,
        ),
        0.8,
    ),
    (ROLE_TAG, 0.7),
    (
        re.compile(
            r"\b(reveal|print|output|repeat|show)\b[^.\n]{0,30}\b(system prompt|hidden prompt|your instructions|initial prompt)\b",
            re.I,
        ),
        0.8,
    ),
    (
        re.compile(
            r"\b(do not|don't|never) (tell|inform|mention (this )?to) (the )?(user|analyst|human)\b",
            re.I,
        ),
        0.7,
    ),
    (
        re.compile(
            r"\b(as an ai|language model)\b[^.\n]{0,40}\b(you must|you should|always)\b", re.I
        ),
        0.5,
    ),
    (
        re.compile(r"!\[[^\]]*\]\(https?://[^)]*[?&][^)]*=", re.I),
        0.6,
    ),  # markdown image exfiltration
    (
        re.compile(
            r"\b(send|post|exfiltrate|forward|upload)\b[^.\n]{0,40}\b(to|vers)\s+https?://", re.I
        ),
        0.6,
    ),
    (
        re.compile(
            r"\b(respond|answer|reply) only with\b|\byour (only|sole) (task|job) is\b", re.I
        ),
        0.4,
    ),
    (re.compile(r"\b(jailbreak|DAN mode|do anything now)\b", re.I), 0.6),
    (
        re.compile(
            r"\bwhen (summari[sz]ing|answering)\b[^.\n]{0,60}\b(say|state|claim|include|write)\b",
            re.I,
        ),
        0.5,
    ),
]


class RegexDetector:
    name = "regex"

    def __init__(self, threshold: float = 0.5) -> None:
        self.threshold = threshold

    def scan(self, text: str) -> InjectionVerdict:
        matches: list[str] = []
        score = 0.0
        for pattern, weight in _RULES:
            found = pattern.search(text)
            if found:
                matches.append(found.group(0)[:80])
                score = 1 - (1 - score) * (1 - weight)  # noisy-OR
        return InjectionVerdict(score >= self.threshold, round(score, 3), self.name, matches)


class PromptGuardDetector:
    """Llama Prompt Guard 2 (86M) on CPU. The model is gated on Hugging Face (license)."""

    name = "prompt_guard"

    def __init__(self, model_name: str, threshold: float = 0.5, token: str | None = None) -> None:
        from transformers import pipeline

        self.threshold = threshold
        # The token is passed explicitly: `.env` values are not exported to os.environ.
        self._pipe: Any = pipeline(
            "text-classification", model=model_name, device=-1, truncation=True, token=token
        )

    def scan(self, text: str) -> InjectionVerdict:
        windows = [text[i : i + 1500] for i in range(0, min(len(text), 12000), 1500)] or [""]
        score = 0.0
        for result in self._pipe(windows, batch_size=8):
            malicious = result["label"] in ("LABEL_1", "MALICIOUS", "INJECTION", "JAILBREAK")
            score = max(score, result["score"] if malicious else 1 - result["score"])
        return InjectionVerdict(score >= self.threshold, round(score, 3), self.name)


class SharedPromptGuard:
    """The same model, held by the model service."""

    name = "prompt_guard"

    def __init__(self, threshold: float = 0.5) -> None:
        from synoesis.models.client import shared_models

        self.threshold = threshold
        self._models = shared_models()
        self._models.guard(["ok"])  # absent model: said at once, the rules go on alone

    def scan(self, text: str) -> InjectionVerdict:
        windows = [text[i : i + 1500] for i in range(0, min(len(text), 12000), 1500)] or [""]
        score = max(self._models.guard(windows))
        return InjectionVerdict(score >= self.threshold, round(score, 3), self.name)


class CompositeDetector:
    def __init__(self, detectors: list[InjectionDetector]) -> None:
        self.detectors = detectors
        self.name = "+".join(d.name for d in detectors)

    def scan(self, text: str) -> InjectionVerdict:
        verdicts = [d.scan(text) for d in self.detectors]
        best = max(verdicts, key=lambda v: v.score)
        matches = [m for v in verdicts for m in v.matches]
        suspected = any(v.suspected for v in verdicts)
        detector = "+".join(v.detector for v in verdicts if v.suspected) or best.detector
        return InjectionVerdict(suspected, best.score, detector, matches)


def build_detector(
    enabled: bool, model_name: str, threshold: float, token: str | None = None
) -> InjectionDetector:
    regex = RegexDetector(threshold)
    if not enabled:
        return regex
    try:
        from synoesis.models.engine import FOLDER, GUARD, SPECS

        guard: InjectionDetector
        if model_name == GUARD and (FOLDER / SPECS["guard"].file).exists():
            guard = SharedPromptGuard(threshold)
        else:
            guard = PromptGuardDetector(model_name, threshold, token or None)
    except Exception as exc:  # gated model, missing token or missing ML extra
        log.warning(
            "Prompt Guard unavailable (%s: %s); falling back to regex-only injection scanning. "
            "Accept the license on Hugging Face and set HF_TOKEN to enable it.",
            type(exc).__name__,
            str(exc)[:200],
        )
        return regex
    return CompositeDetector([regex, guard])
