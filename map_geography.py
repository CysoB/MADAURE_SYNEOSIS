"""
Map country/region labels from the agent to approximate lat/lon for Folium markers.
Uses normalized string matching (aliases, common variants).
"""

from __future__ import annotations

import re
from typing import Any

# Approximate centroids (lat, lon) — capitals or country centers for map pins
_CENTROIDS: dict[str, tuple[float, float]] = {
    "afghanistan": (33.9391, 67.7100),
    "algeria": (28.0339, 1.6596),
    "argentina": (-38.4161, -63.6167),
    "australia": (-25.2744, 133.7751),
    "austria": (47.5162, 14.5501),
    "bahrain": (26.0667, 50.5577),
    "bangladesh": (23.6850, 90.3563),
    "belgium": (50.5039, 4.4699),
    "brazil": (-14.2350, -51.9253),
    "canada": (56.1304, -106.3468),
    "china": (35.8617, 104.1954),
    "colombia": (4.5709, -74.2973),
    "cuba": (21.5218, -77.7812),
    "denmark": (56.2639, 9.5018),
    "egypt": (26.8206, 30.8025),
    "ethiopia": (9.1450, 40.4897),
    "finland": (61.9241, 25.7482),
    "france": (46.2276, 2.2137),
    "germany": (51.1657, 10.4515),
    "greece": (39.0742, 21.8243),
    "india": (20.5937, 78.9629),
    "indonesia": (-0.7893, 113.9213),
    "iran": (32.4279, 53.6880),
    "iraq": (33.2232, 43.6793),
    "ireland": (53.4129, -8.2439),
    "israel": (31.0461, 34.8516),
    "italy": (41.8719, 12.5674),
    "japan": (36.2048, 138.2529),
    "jordan": (30.5852, 36.2384),
    "kenya": (-0.0236, 37.9062),
    "kuwait": (29.3117, 47.4818),
    "lebanon": (33.8547, 35.8623),
    "libya": (26.3351, 17.2283),
    "malaysia": (4.2105, 101.9758),
    "mexico": (23.6345, -102.5528),
    "morocco": (31.7917, -7.0926),
    "netherlands": (52.1326, 5.2913),
    "nigeria": (9.0820, 8.6753),
    "norway": (60.4720, 8.4689),
    "oman": (21.4735, 55.9754),
    "pakistan": (30.3753, 69.3451),
    "peru": (-9.1900, -75.0152),
    "philippines": (12.8797, 121.7740),
    "poland": (51.9194, 19.1451),
    "portugal": (39.3999, -8.2245),
    "qatar": (25.3548, 51.1839),
    "romania": (45.9432, 24.9668),
    "russia": (61.5240, 105.3188),
    "saudi arabia": (23.8859, 45.0792),
    "singapore": (1.3521, 103.8198),
    "south africa": (-30.5595, 22.9375),
    "south korea": (35.9078, 127.7669),
    "spain": (40.4637, -3.7492),
    "sudan": (12.8628, 30.2176),
    "sweden": (60.1282, 18.6435),
    "switzerland": (46.8182, 8.2275),
    "syria": (34.8021, 38.9968),
    "taiwan": (23.6978, 120.9605),
    "thailand": (15.8700, 100.9925),
    "tunisia": (33.8869, 9.5375),
    "turkey": (38.9637, 35.2433),
    "ukraine": (48.3794, 31.1656),
    "united arab emirates": (23.4241, 53.8478),
    "uae": (23.4241, 53.8478),
    "united kingdom": (55.3781, -3.4360),
    "uk": (55.3781, -3.4360),
    "united states": (37.0902, -95.7129),
    "usa": (37.0902, -95.7129),
    "venezuela": (6.4238, -66.5897),
    "vietnam": (14.0583, 108.2772),
    "north korea": (40.3399, 127.5101),
    "yemen": (15.5527, 48.5164),
    "palestine": (31.9522, 35.2332),
    "gaza": (31.3547, 34.3088),
    "west bank": (31.9522, 35.2332),
    # regional fallbacks (broad areas)
    "middle east": (29.0, 42.0),
    "middle east (regional)": (29.0, 42.0),
    "gulf states": (25.5, 51.0),
    "gulf states (gcc)": (25.5, 51.0),
    "european union": (50.8503, 4.3517),
    "europe": (54.5260, 15.2551),
    "africa": (1.6508, 17.6791),
    "asia": (34.0479, 100.6197),
    "latin america": (-15.7975, -47.8919),
    "international": (20.0, 0.0),
}

_ALIASES: dict[str, str] = {
    "u.s.": "united states",
    "u.s.a.": "united states",
    "us": "united states",
    "america": "united states",
    "britain": "united kingdom",
    "great britain": "united kingdom",
    "england": "united kingdom",
    "emirates": "united arab emirates",
    "korea": "south korea",
    "north korea": "north korea",
    "dprk": "north korea",
    "gcc": "gulf states",
}


def _normalize_token(s: str) -> str:
    s = s.strip().lower()
    s = re.sub(r"\([^)]*\)", "", s).strip()
    s = re.sub(r"\s+", " ", s)
    return s


def _lookup_key(key: str) -> tuple[float, float] | None:
    k = _normalize_token(key)
    if k in _ALIASES:
        k = _ALIASES[k]
    if k in _CENTROIDS:
        return _CENTROIDS[k]
    # substring match: longest key contained in k or k in key
    best: tuple[str, tuple[float, float]] | None = None
    for name, coords in _CENTROIDS.items():
        if name in k or k in name:
            if best is None or len(name) > len(best[0]):
                best = (name, coords)
    return best[1] if best else None


def tokens_from_country_field(country_field: str) -> list[str]:
    """Split agent 'country' string into location tokens (comma-separated parts)."""
    if not country_field or not country_field.strip():
        return []
    parts = re.split(r"[,;]", country_field)
    out: list[str] = []
    for p in parts:
        t = _normalize_token(p)
        if t and t not in ("unknown", "international"):
            out.append(t)
    return out


def coords_for_country_field(country_field: str) -> list[tuple[str, tuple[float, float]]]:
    """Return list of (label_used, (lat, lon)) for markers."""
    result: list[tuple[str, tuple[float, float]]] = []
    for token in tokens_from_country_field(country_field):
        c = _lookup_key(token)
        if c:
            result.append((token, c))
    if not result and country_field.strip():
        c = _lookup_key(country_field)
        if c:
            result.append((_normalize_token(country_field), c))
    return result


def item_matches_country_filter(item: Any, selected: str) -> bool:
    """True if news item should show when `selected` country is chosen (or 'All')."""
    if selected == "All":
        return True
    sel = _normalize_token(selected)
    field = _normalize_token(getattr(item, "country", "") or "")
    if sel and sel in field:
        return True
    for t in tokens_from_country_field(getattr(item, "country", "") or ""):
        if sel == t or sel in t or t in sel:
            return True
    return False


def sorted_unique_countries_from_items(items: list[Any]) -> list[str]:
    """Collect display labels for filter dropdown."""
    seen: set[str] = set()
    ordered: list[str] = []
    for it in items:
        for token in tokens_from_country_field(getattr(it, "country", "") or ""):
            label = token.strip().title() if token else ""
            if label and label not in seen:
                seen.add(label)
                ordered.append(label)
    return sorted(ordered, key=str.lower)
