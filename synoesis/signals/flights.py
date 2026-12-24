"""Live flight labels from the OpenSky state vector.

The state vector has no arrival airport. The direction is the current track, not a filed route.
"""

from __future__ import annotations

import re
from typing import Any

from synoesis.signals.importance import aircraft_importance
from synoesis.signals.opensky import Aircraft

MAX_PER_ZONE = 30

# [west, south, east, north]. Boxes stay clear of the antimeridian.
WORLD_ZONES: list[tuple[str, list[float]]] = [
    ("Europe", [-12.0, 35.0, 30.0, 62.0]),
    ("Amérique du Nord", [-130.0, 24.0, -60.0, 55.0]),
    ("Amérique du Sud", [-82.0, -56.0, -34.0, 12.0]),
    ("Moyen-Orient", [30.0, 12.0, 63.0, 42.0]),
    ("Asie de l'Est", [100.0, 18.0, 150.0, 50.0]),
    ("Asie du Sud", [68.0, 5.0, 95.0, 32.0]),
    ("Afrique", [-18.0, -35.0, 52.0, 25.0]),
    ("Océanie", [110.0, -45.0, 178.0, -10.0]),
]

AIRLINES: dict[str, str] = {
    "AFR": "Air France",
    "RAM": "Royal Air Maroc",
    "DAH": "Air Algérie",
    "TAR": "Tunisair",
    "UAE": "Emirates",
    "QTR": "Qatar Airways",
    "ETD": "Etihad",
    "THY": "Turkish Airlines",
    "BAW": "British Airways",
    "DLH": "Lufthansa",
    "KLM": "KLM",
    "IBE": "Iberia",
    "AEA": "Air Europa",
    "VLG": "Vueling",
    "RYR": "Ryanair",
    "EZY": "easyJet",
    "TRA": "Transavia",
    "SIA": "Singapore Airlines",
    "CPA": "Cathay Pacific",
    "ANA": "ANA",
    "JAL": "Japan Airlines",
    "AAL": "American Airlines",
    "DAL": "Delta",
    "UAL": "United",
    "ACA": "Air Canada",
    "ETH": "Ethiopian",
    "KQA": "Kenya Airways",
    "SAA": "South African",
    "QFA": "Qantas",
    "CES": "China Eastern",
    "CCA": "Air China",
    "MSR": "EgyptAir",
    "SVA": "Saudia",
    "AIC": "Air India",
    "IGO": "IndiGo",
    "THA": "Thai Airways",
    "KAL": "Korean Air",
    "LAN": "LATAM",
    "AVA": "Avianca",
    "AMX": "Aeroméxico",
    "TAP": "TAP",
    "SWR": "Swiss",
}

STATE_PREFIXES = {"RCH", "RRR", "CNV", "ASY", "DUKE", "NAVY", "IAM", "PLF", "GAF", "RFF"}

_COMMERCIAL = re.compile(r"^[A-Z]{3}\d{1,4}[A-Z]?$")
_REGISTRATION = re.compile(r"^(?:[A-Z]{1,2}-[A-Z0-9]{2,5}|N\d[A-Z0-9]{0,5})$")
_DIRECTIONS = (
    "le nord",
    "le nord-est",
    "l'est",
    "le sud-est",
    "le sud",
    "le sud-ouest",
    "l'ouest",
    "le nord-ouest",
)


def direction_label(heading: float | None) -> str | None:
    if heading is None:
        return None
    index = int((heading % 360) / 45 + 0.5) % 8
    return _DIRECTIONS[index]


def describe_flight(
    callsign: str,
    heading: float | None = None,
    origin_country: str = "",
    altitude: float | None = None,
    squawk: str | None = None,
) -> dict[str, str]:
    code = callsign.strip().upper()
    prefix = code[:3]
    emergency = str(squawk or "").strip() in {"7500", "7600", "7700"}
    if emergency:
        flight_type = "emergency"
        kind = "Urgence"
    elif prefix in STATE_PREFIXES:
        flight_type = "state"
        kind = "Vol d'État"
    elif _COMMERCIAL.match(code):
        flight_type = "commercial"
        airline = AIRLINES.get(prefix)
        kind = f"Vol commercial {airline}" if airline else "Vol commercial"
    elif _REGISTRATION.match(code):
        flight_type = "general"
        kind = "Aviation légère"
    elif not code:
        flight_type = "unknown"
        kind = "Vol non identifié"
    else:
        flight_type = "general"
        kind = "Vol privé ou d'affaires"
    parts = [f"{kind} {code}".strip()]
    direction = direction_label(heading)
    if direction and heading is not None:
        parts.append(f"cap {int(round(heading)) % 360}°, vers {direction}")
    else:
        parts.append("direction inconnue")
    if origin_country:
        parts.append(f"immatriculé en {origin_country}")
    if altitude is not None:
        parts.append(f"{int(altitude)} m")
    return {"flight_type": flight_type, "summary": " · ".join(parts)}


def notable_aircraft(planes: list[Aircraft], limit: int = MAX_PER_ZONE) -> list[Aircraft]:
    """Keep the most relevant aircraft in a zone: emergency, unidentified, then airliners."""

    def rank(plane: Aircraft) -> tuple[int, int, float]:
        attrs: dict[str, Any] = {
            "callsign": plane.callsign,
            "squawk": plane.squawk,
            "spi": plane.spi,
        }
        level, _ = aircraft_importance(attrs)
        level_rank = {"critical": 0, "attention": 1, "routine": 2}[level]
        profile = describe_flight(plane.callsign, squawk=plane.squawk)
        commercial = 0 if profile["flight_type"] == "commercial" else 1
        return (level_rank, commercial, -(plane.altitude or 0.0))

    return sorted(planes, key=rank)[:limit]
