from __future__ import annotations

from pathlib import Path

import pytest

from synoesis.core.config import PACKAGE_DIR
from synoesis.ingest.core.registry import RegistryError, load_file, load_registry, parse_entry

VALID = {
    "id": "nhk-main",
    "name": "NHK",
    "kind": "rss",
    "language": "ja",
    "country": "JP",
    "url": "https://www3.nhk.or.jp/rss/news/cat0.xml",
    "reliability": "B",
    "schedule": "*/15 * * * *",
}


def test_valid_entry_defaults_to_probation_and_metadata_only() -> None:
    cfg = parse_entry(dict(VALID))
    assert cfg.status == "probation"
    assert cfg.fulltext == "metadata_only"
    assert cfg.commercial_use is False


@pytest.mark.parametrize("missing", ["kind", "language", "id"])
def test_missing_required_field_is_rejected(missing: str) -> None:
    entry = dict(VALID)
    entry.pop(missing)
    with pytest.raises(RegistryError):
        parse_entry(entry)


def test_unknown_kind_is_rejected() -> None:
    with pytest.raises(RegistryError, match="unknown kind"):
        parse_entry({**VALID, "kind": "telepathy"})


def test_channel_parameters_and_typos_are_checked() -> None:
    with pytest.raises(RegistryError, match="missing: url"):
        parse_entry({k: v for k, v in VALID.items() if k != "url"})
    with pytest.raises(RegistryError):
        parse_entry({**VALID, "ulr": "https://typo.example"})  # unknown key
    with pytest.raises(RegistryError):
        parse_entry({**VALID, "reliability": "Z"})


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    for name in ("a.yaml", "b.yaml"):
        (tmp_path / name).write_text(
            "- {id: same, kind: rss, language: fr, url: 'https://x.example/rss'}\n",
            encoding="utf-8",
        )
    with pytest.raises(RegistryError, match="duplicate"):
        load_registry(tmp_path)


def test_shipped_catalogue_loads_in_probation() -> None:
    sources = load_registry(PACKAGE_DIR / "ingest" / "sources")
    assert len(sources) >= 40
    assert all(s.status == "probation" for s in sources)
    kinds = {s.kind for s in sources}
    assert {
        "rss",
        "google_news",
        "imap_newsletter",
        "gdelt",
        "gdacs",
        "emsc",
        "eonet",
        "reliefweb",
    } <= kinds
    assert load_file(PACKAGE_DIR / "ingest" / "sources" / "press_ja.yaml")[0].language == "ja"
