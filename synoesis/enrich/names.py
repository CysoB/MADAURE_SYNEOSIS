"""One entity under several scripts: Wikidata labels when there is a QID, transliteration for
the rest. "تبون" then points at the same entity as "Tebboune", without a second one.

A transliteration only links full names (two words or more), of the same type, when a single
entity matches: anything less certain creates a separate entity, which a person can merge.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from synoesis.core.models import Entity, EntityAlias
from synoesis.enrich.sparql import SparqlClient, cached_query
from synoesis.enrich.text import norm_name
from synoesis.processing.arabic import has_arabic, normalize_arabic

LANGUAGES = ("ar", "fr", "en", "zh", "zh-hant", "ja", "ko", "ru", "uk", "vi")
_ARABIC = {
    **dict.fromkeys("تطة", "t"),
    **dict.fromkeys("كق", "k"),
    **dict.fromkeys("سصث", "s"),
    **dict.fromkeys("دض", "d"),
    **dict.fromkeys("زذظ", "z"),
    **dict.fromkeys("حه", "h"),
    "ب": "b", "ج": "j", "خ": "K", "ر": "r", "ش": "S", "غ": "G", "ف": "f", "ل": "l", "م": "m",
    "ن": "n", "پ": "b", "ڤ": "f", "چ": "S", "گ": "k",
}  # fmt: skip
# Longest first; French and English spellings of the same Arabic sounds.
_LATIN = [
    ("tch", "S"), ("sch", "S"), ("dj", "j"), ("kh", "K"), ("gh", "G"), ("ch", "S"), ("sh", "S"),
    ("th", "s"), ("dh", "z"), ("ph", "f"), ("ou", ""), ("ck", "k"), ("gu", "k"), ("q", "k"),
    ("c", "k"), ("k", "k"), ("t", "t"), ("s", "s"), ("z", "z"), ("d", "d"), ("h", "h"),
    ("b", "b"), ("p", "b"), ("j", "j"), ("r", "r"), ("g", "k"), ("f", "f"), ("v", "f"),
    ("l", "l"), ("m", "m"), ("n", "n"),
]  # fmt: skip
_PARTICLES = {
    "al",
    "el",
    "abdel",
    "abdul",
    "abdou",
    "ben",
    "bin",
    "ibn",
    "bent",
    "ould",
    "abd",
    "de",
    "la",
    "le",
}
_ARABIC_PARTICLES = {"بن", "ابن", "ال", "ولد", "بنت", "عبد"}


def _squeeze(code: str) -> str:
    code = re.sub(r"(.)\1+", r"\1", code)
    return code[:-1] if len(code) > 2 and code.endswith("h") else code  # "Hafidha" / "حفيظة"


def skeleton(word: str) -> str:
    """Consonants of a word, comparable between Arabic and Latin letters."""
    if has_arabic(word):
        word = normalize_arabic(word).removeprefix("ال")
        return _squeeze("".join(_ARABIC.get(c, "") for c in word))
    word, out = re.sub(r"^abd(e|u|ou)l?(?=..)", "", norm_name(word)), []
    while word:
        for latin, code in _LATIN:
            if word.startswith(latin):
                out.append(code)
                word = word[len(latin) :]
                break
        else:
            word = word[1:]
    return _squeeze("".join(out))


def name_key(name: str) -> str | None:
    """Skeleton of a full name; None when it is too short to be told from another."""
    words = [w for w in re.split(r"[\s\-'’]+", name.strip()) if w]
    kept = [w for w in words if w.lower() not in _PARTICLES and w not in _ARABIC_PARTICLES]
    codes = [c for w in kept if (c := skeleton(w))]
    return " ".join(codes) if len(codes) >= 2 and sum(map(len, codes)) >= 4 else None


def add_alias(
    session: Session, entity_id: uuid.UUID, alias: str, origin: str, language: str | None = None
) -> None:
    if key := norm_name(alias):
        session.execute(
            insert(EntityAlias)
            .values(
                entity_id=entity_id,
                alias_norm=key,
                alias=alias[:300],
                language=language,
                origin=origin,
            )
            .on_conflict_do_nothing()
        )


def find_by_alias(session: Session, name: str, label: str) -> Entity | None:
    """Entity already known under this name in another language, when there is only one."""
    found = session.scalars(
        select(Entity)
        .join(EntityAlias, EntityAlias.entity_id == Entity.id)
        .where(EntityAlias.alias_norm == norm_name(name), Entity.entity_type == label)
        .limit(2)
    ).all()
    return found[0] if len(found) == 1 else None


def find_by_transliteration(session: Session, name: str, label: str) -> Entity | None:
    """Same full name in the other script. The match is remembered as an alias."""
    if label not in {"person", "organization", "armed_group"} or (key := name_key(name)) is None:
        return None
    arabic = has_arabic(name)
    matches = [
        entity
        for entity in session.scalars(select(Entity).where(Entity.entity_type == label))
        if has_arabic(entity.name) != arabic and name_key(entity.name) == key
    ]
    if len(matches) != 1:
        return None
    add_alias(session, matches[0].id, name, "translit", "ar" if arabic else None)
    return matches[0]


def sync_wikidata_aliases(
    session: Session, client: SparqlClient, limit: int = 200, batch: int = 50
) -> int:
    """Labels and aliases (ar, fr, en) of linked entities. One cached query for fifty."""
    known = select(EntityAlias.entity_id).where(EntityAlias.origin == "wikidata")
    entities = session.scalars(
        select(Entity)
        .where(Entity.wikidata_qid.is_not(None), Entity.id.not_in(known))
        .order_by(Entity.mention_count.desc(), Entity.wikidata_qid)
        .limit(limit)
    ).all()
    by_qid = {
        str(e.wikidata_qid): e for e in entities if re.fullmatch(r"Q\d+", e.wikidata_qid or "")
    }
    qids, added = list(by_qid), 0
    for start in range(0, len(qids), batch):
        rows = cached_query(session, client, alias_query(qids[start : start + batch]))
        for row in rows:
            entity = by_qid.get(row["item"].rsplit("/", 1)[-1])
            if entity is not None:
                add_alias(session, entity.id, row["name"], "wikidata", row.get("lang"))
                added += 1
    return added


def alias_query(qids: Iterable[str]) -> str:
    items = " ".join(f"wd:{q}" for q in qids)
    languages = ", ".join(f'"{lang}"' for lang in LANGUAGES)
    return (
        f"SELECT ?item ?name (LANG(?name) AS ?lang) WHERE {{ VALUES ?item {{ {items} }} "
        f"?item rdfs:label|skos:altLabel ?name. FILTER(LANG(?name) IN ({languages})) }}"
    )


# --- variety of Arabic -------------------------------------------------------------------------

# Function words that written standard Arabic does not use.
_VARIETIES = {
    "maghrebi": "واش علاش كيفاش بزاف ديال دابا راه راني ماشي هاد كاين "
    "برشا توا شنوا حنا نتاع تاع مكاش",
    "egyptian": "ازاي عايز عاوز دلوقتي كده مش ايه ليه النهارده بتاع دي احنا",
    "levantine": "شو هلق هلا كتير منيح ليش هيك بدي مو شلون لسا عم",
    "gulf": "وش ابغي يبغي الحين وايد زين شلونك ايش",
}
_VARIETIES_SETS = {k: set(normalize_arabic(v).split()) for k, v in _VARIETIES.items()}


def arabic_variety(text: str) -> str | None:
    """ "standard", or a spoken variety when at least two of its own words appear."""
    if not has_arabic(text):
        return None
    words = set(re.findall(r"\w+", normalize_arabic(text)))
    scores = {name: len(words & markers) for name, markers in _VARIETIES_SETS.items()}
    best = max(scores, key=lambda name: scores[name])
    return best if scores[best] >= 2 else "standard"
