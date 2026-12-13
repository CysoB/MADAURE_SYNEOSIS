"""AISStream messages: subscribe immediately, keep a bounded buffer, decimate per ship."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class Vessel:
    mmsi: str
    name: str
    lon: float
    lat: float
    cog: float | None
    sog: float | None
    ship_type: str
    ts: datetime


@dataclass
class AisBuffer:
    max_size: int
    decimate_s: float
    items: list[Vessel] = field(default_factory=list)
    last_seen: dict[str, datetime] = field(default_factory=dict)

    def subscription(self, api_key: str, boxes: list[list[list[float]]]) -> str:
        return json.dumps({"APIKey": api_key, "BoundingBoxes": boxes})

    def accept(self, raw: str | dict[str, Any], now: datetime | None = None) -> Vessel | None:
        payload = json.loads(raw) if isinstance(raw, str) else raw
        meta = payload.get("MetaData") or {}
        message = (payload.get("Message") or {}).get("PositionReport") or {}
        lat = meta.get("latitude", message.get("Latitude"))
        lon = meta.get("longitude", message.get("Longitude"))
        mmsi = str(meta.get("MMSI") or message.get("UserID") or "")
        if lat is None or lon is None or not mmsi:
            return None
        ts = now or datetime.now(UTC)
        previous = self.last_seen.get(mmsi)
        if previous and (ts - previous).total_seconds() < self.decimate_s:
            return None
        vessel = Vessel(
            mmsi=mmsi,
            name=str(meta.get("ShipName") or "").strip(),
            lon=float(lon),
            lat=float(lat),
            cog=float(message["Cog"]) if message.get("Cog") is not None else None,
            sog=float(message["Sog"]) if message.get("Sog") is not None else None,
            ship_type=str(meta.get("ShipType") or "unknown"),
            ts=ts,
        )
        self.last_seen[mmsi] = ts
        self.items.append(vessel)
        if len(self.items) > self.max_size:
            self.items = self.items[-self.max_size :]
        return vessel
