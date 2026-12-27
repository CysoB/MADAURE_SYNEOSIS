"""`make demo`: three scenarios on the real data, each step checked. Exit code 1 if one fails.

1. A question on the Sahel, from the search to the exported report.
2. One event told by media of China, Taiwan and Hong Kong, and by the others.
3. A country forecast with its interval, beside the one of VIEWS.

`--fresh` starts a new investigation (language model quota); by default the last finished one on
the Sahel is reopened."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from typing import Any

import httpx

import synoesis  # noqa: F401  (sets the encoding of the console)

API = os.environ.get("API_BASE_URL", "http://127.0.0.1:28000").rstrip("/")
FRONT = os.environ.get("APP_PUBLIC_URL", "http://127.0.0.1:3200").rstrip("/")
SAHEL = {"ML": "mali", "BF": "burkina", "NE": "niger"}
QUESTION = "Compare la situation sécuritaire au Mali et au Niger depuis un mois"
STRAIT = {"CN", "TW", "HK"}


class Failed(Exception):
    pass


def check(what: str, ok: object, detail: str = "") -> None:
    print(f"   {'ok ' if ok else 'NON'} {what}{f' : {detail}' if detail else ''}")
    if not ok:
        raise Failed(what)


def get(client: httpx.Client, path: str, **params: Any) -> Any:
    response = client.get(path, params=params)
    if response.status_code != 200:
        raise Failed(f"{path} répond {response.status_code}")
    return response.json()


def _investigation(client: httpx.Client, fresh: bool) -> dict[str, Any]:
    if not fresh:
        for item in get(client, "/investigations", limit=50)["items"]:
            asked = item["question"].lower()
            if item["status"] == "done" and any(name in asked for name in SAHEL.values()):
                return dict(get(client, f"/investigations/{item['id']}"))
    created = client.post("/investigations", json={"question": QUESTION, "include_probation": True})
    check("enquête acceptée", created.status_code < 300, f"HTTP {created.status_code}")
    path, limit = f"/investigations/{created.json()['id']}", time.monotonic() + 600
    while time.monotonic() < limit:
        found = get(client, path)
        if found["status"] not in ("pending", "queued", "running"):
            return dict(found)
        time.sleep(5)
    raise Failed("enquête non terminée en dix minutes (quota épuisé ?)")


def sahel(client: httpx.Client, fresh: bool) -> None:
    passages = get(client, "/search/passages", q="attaques armées au Mali", limit=5)
    check("la recherche trouve des passages", passages, f"{len(passages)}")
    check("chaque passage a une source et une adresse",
          all(p["source_id"] and p["url"] for p in passages))  # fmt: skip
    check("ils parlent du Sahel", any(set(p["countries"]) & set(SAHEL) for p in passages))
    found = _investigation(client, fresh)
    check("enquête terminée", found["status"] == "done", found["question"])
    result = found["result"] or {}
    check("fidélité mesurée", found["faithfulness"] is not None, f"{found['faithfulness']}")
    check("hypothèses confrontées aux preuves", found.get("ach"))
    check("preuves citées", result.get("evidence"), f"{len(result.get('evidence') or [])}")
    for format_, magic in (("docx", b"PK"), ("pdf", b"%PDF")):
        response = client.get(f"/exports/investigation/{found['id']}", params={"format": format_})
        check(f"export {format_}", response.content.startswith(magic),
              f"{len(response.content) // 1024} Ko")  # fmt: skip
    print(f"   à l'écran : {FRONT}/investigations?id={found['id']}")


def strait(client: httpx.Client, fresh: bool) -> None:
    ranked = []
    events = [e for e in get(client, "/coverage")["events"] if e["sources"] >= 2]
    # Articles in Chinese first: each comparison takes a few seconds the first time.
    events.sort(key=lambda e: (-len({"zh", "zh-hant"} & set(e["languages"])), -e["sources"]))
    for event in events[:12]:
        detail = get(client, f"/coverage/{event['id']}")
        countries = {s["country"] for s in detail["sources"]}
        ranked.append((len(countries & STRAIT), len(countries), event["id"], detail))
        if len(countries & STRAIT) >= 2:
            break
    check("des événements couverts par plusieurs sources", ranked)
    sides, _, id_, detail = max(ranked, key=lambda r: r[:3])
    check("au moins un média de Chine, Taïwan ou Hong Kong", sides, detail["title"][:90])
    by_country: dict[str, list[str]] = {}
    for source in detail["sources"]:
        by_country.setdefault(source["country"] or "?", []).append(source["name"])
    for country, names in sorted(by_country.items(), key=lambda x: x[0] not in STRAIT):
        print(f"       {country} : {', '.join(names)}")
    if sides < 2:
        print("       (aucun événement n'est encore couvert par deux de ces trois côtés :")
        print("       la comparaison directe se lit par sujet, dans « Regards croisés »)")
    check("faits alignés entre sources", detail["facts"], f"{len(detail['facts'])}")
    check("la mesure dit ce qu'elle n'est pas", "orientation" in detail["note"])
    views = next(
        (v for v in get(client, "/media/map")["comparisons"] if "Taïwan" in str(v)), None
    )  # fmt: skip
    check("regards croisés Chine, Hong Kong, Taïwan", views)
    print(f"   à l'écran : {FRONT}/coverage?event={id_} et {FRONT}/coverage")


def forecast(client: httpx.Client, fresh: bool) -> None:
    monthly = get(client, "/forecasts/monthly")
    country = next((c for c in monthly["countries"] if c["country_code"] == "BF"), None)
    check("prévision du Burkina Faso émise", country and country["synoesis"])
    assert country is not None
    ours = country["synoesis"][0]
    low, high = ours["interval"]
    check("probabilité dite avec un terme fixé", ours["term"],
          f"{ours['probability']:.0%}, {ours['term']}")  # fmt: skip
    check("intervalle à 90 %", low <= ours["expected"] <= high,
          f"{low:.0f} à {high:.0f} morts, attendu {ours['expected']:.0f}"
          f"{'' if ours['calibrated'] else ', non calibré'}")  # fmt: skip
    theirs = next((v for v in country["views"] if v["month"] == ours["month"]), None)
    check("VIEWS pour le même mois", theirs, f"{theirs['probability']:.1%}" if theirs else "")
    both = monthly["overall"]
    check("mieux que le taux de base sur le passé",
          both["ensemble"]["brier"] < both["climatology"]["brier"],
          f"Brier {both['ensemble']['brier']:.3f} contre "
          f"{both['climatology']['brier']:.3f}")  # fmt: skip
    print(f"   à l'écran : {FRONT}/prospective et {FRONT}/countries?country=BF")


SCENARIOS: list[tuple[str, Callable[[httpx.Client, bool], None]]] = [
    ("Sahel : de la recherche au rapport", sahel),
    ("Un événement vu de Chine, de Taïwan et de Hong Kong", strait),
    ("Burkina Faso : prévision, intervalle et VIEWS", forecast),
]


def main() -> int:
    failed = 0
    with httpx.Client(base_url=API, timeout=120) as client:
        for number, (title, run) in enumerate(SCENARIOS, 1):
            started = time.monotonic()
            print(f"{number}. {title}")
            try:
                run(client, "--fresh" in sys.argv)
                print(f"   réussi en {time.monotonic() - started:.0f} s")
            except (Failed, httpx.HTTPError, KeyError) as exc:
                failed += 1
                print(f"   ÉCHEC : {type(exc).__name__} {exc}")
    print(f"{len(SCENARIOS) - failed} scénario(s) sur {len(SCENARIOS)} réussi(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
