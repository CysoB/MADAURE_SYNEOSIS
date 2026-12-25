"""Name of the sea at a point (Natural Earth marine areas, public domain, simplified)."""

from __future__ import annotations

import gzip
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_FILE = Path(__file__).with_name("seas.json.gz")


@lru_cache(maxsize=1)
def _zones() -> tuple[Any, list[str]]:
    from shapely import STRtree
    from shapely.geometry import Polygon

    shapes, names = [], []
    # Smallest first: the Banda Sea is also part of the Pacific.
    for zone in json.loads(gzip.decompress(_FILE.read_bytes())):
        for rings in zone["polygons"]:
            shapes.append(Polygon(rings[0], rings[1:]))
            names.append(zone["name"])
    return STRtree(shapes), names


def sea_at(lat: float, lon: float) -> str | None:
    from shapely.geometry import Point

    tree, names = _zones()
    hits = tree.query(Point(lon, lat), predicate="intersects")
    return names[min(hits)] if len(hits) else None
