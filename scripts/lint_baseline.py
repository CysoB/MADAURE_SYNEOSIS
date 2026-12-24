"""Lint gate: ruff and mypy remarks may only go down.

`lint-baseline.json` counts the remarks accepted per file and rule. A new remark fails; a fixed
one is reported so that the reference is tightened with `--update`.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "lint-baseline.json"
_MYPY = re.compile(r"^(?P<file>[^:]+):\d+(?::\d+)?: error: .*\[(?P<code>[\w-]+)\]$")


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8"
    )


def remarks() -> tuple[Counter[str], dict[str, list[str]]]:
    found: Counter[str] = Counter()
    where: dict[str, list[str]] = {}

    def add(path: str, code: str, line: str) -> None:
        key = f"{Path(path).as_posix()}|{code}"
        found[key] += 1
        where.setdefault(key, []).append(line)

    ruff = _run("ruff", "check", ".", "--output-format", "json")
    if ruff.returncode not in (0, 1):
        sys.exit(ruff.stderr)
    for item in json.loads(ruff.stdout):
        path = Path(item["filename"]).relative_to(ROOT).as_posix()
        add(path, item["code"] or "syntax", f"{path}:{item['location']['row']} {item['message']}")
    mypy = _run("mypy")
    if mypy.returncode not in (0, 1):
        sys.exit(mypy.stdout + mypy.stderr)
    for line in mypy.stdout.splitlines():
        if match := _MYPY.match(line.strip()):
            add(match["file"].replace("\\", "/"), f"mypy:{match['code']}", line.strip())
    return found, where


def main() -> int:
    formatted = _run("ruff", "format", "--check", "synoesis", "tests", "scripts")
    if formatted.returncode:
        print(formatted.stdout, "run: ruff format synoesis tests scripts", sep="\n")
    found, where = remarks()
    if "--update" in sys.argv:
        BASELINE.write_text(
            json.dumps(dict(sorted(found.items())), indent=1) + "\n", encoding="utf-8", newline="\n"
        )
        print(f"baseline: {sum(found.values())} remark(s) in {len(found)} group(s)")
        return formatted.returncode
    accepted = Counter(json.loads(BASELINE.read_text(encoding="utf-8")))
    new = {key: count for key, count in found.items() if count > accepted[key]}
    for key, count in sorted(new.items()):
        print(f"NEW {key}: {count} (accepted: {accepted[key]})", *where[key], sep="\n  ")
    fixed = sum((accepted - found).values())
    print(
        f"{sum(found.values())} known remark(s), {len(new)} group(s) with new ones, {fixed} fixed"
    )
    if fixed and not new:
        print("tighten the reference: python scripts/lint_baseline.py --update")
    return 1 if new or formatted.returncode else 0


if __name__ == "__main__":
    raise SystemExit(main())
