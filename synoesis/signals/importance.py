"""Importance of a live aircraft or ship, from the fields the connector actually stored.

Levels stay conservative: an empty callsign is only "attention", never a claim that the
aircraft is military. Emergency squawks are the only critical level.
"""

from __future__ import annotations

from typing import Any

EMERGENCY_SQUAWK = {
    "7500": "squawk 7500, détournement",
    "7600": "squawk 7600, panne radio",
    "7700": "squawk 7700, urgence",
}


def aircraft_importance(attributes: dict[str, Any]) -> tuple[str, str]:
    squawk = str(attributes.get("squawk") or "").strip()
    if squawk in EMERGENCY_SQUAWK:
        return "critical", EMERGENCY_SQUAWK[squawk]
    if attributes.get("spi") is True:
        return "attention", "identifiant spécial (SPI)"
    # Absent key means an older passage that did not record the callsign.
    if "callsign" in attributes and not str(attributes.get("callsign") or "").strip():
        return "attention", "sans indicatif"
    return "routine", "trafic identifié"


def ship_importance(attributes: dict[str, Any]) -> tuple[str, str]:
    raw = attributes.get("ship_type")
    try:
        code = int(float(raw)) if raw not in (None, "") else None
    except (TypeError, ValueError):
        code = None
    if code == 35:
        return "attention", "type militaire"
    if code == 55:
        return "attention", "forces de l'ordre"
    if code is not None and 80 <= code <= 89:
        return "attention", "pétrolier"
    return "routine", "trafic maritime"


def importance_for(source: str, attributes: dict[str, Any]) -> tuple[str, str]:
    if source == "opensky":
        return aircraft_importance(attributes)
    if source == "aisstream":
        return ship_importance(attributes)
    return "routine", ""
