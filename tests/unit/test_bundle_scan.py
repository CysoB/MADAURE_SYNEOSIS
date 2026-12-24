"""The production-bundle scan finds secrets by pattern and by .env value, never printing them."""

from __future__ import annotations

from pathlib import Path

from synoesis.bundle_scan import scan, secret_values


def test_scan_flags_patterns_and_env_values_by_name_only(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "GROQ_API_KEY=gsk_" + "a" * 40 + "\nOPENSKY_CLIENT_SECRET=s3cr3t-value-123456\n"
        "LLM_MODEL_LIGHT=openai/gpt-oss-20b\nNTFY_TOPIC=short\n",
        encoding="utf-8",
    )
    build = tmp_path / ".next" / "static" / "chunks"
    build.mkdir(parents=True)
    (build / "clean.js").write_text("const api='http://127.0.0.1:28000'", encoding="utf-8")
    (build / "leak.js").write_text(
        "x='s3cr3t-value-123456';y='gsk_" + "b" * 30 + "'", encoding="utf-8"
    )
    secrets = secret_values(env)
    assert set(secrets) == {"GROQ_API_KEY", "OPENSKY_CLIENT_SECRET"}  # short/non-secret skipped
    findings = scan(tmp_path / ".next", secrets)
    assert {f.what for f in findings} == {"groq_key", "OPENSKY_CLIENT_SECRET"}
    assert all("leak.js" in f.path for f in findings)
    assert not any("s3cr3t" in f.what or "gsk_" in f.what for f in findings)
