"""Three default watchlists. Names are unique so seeding is idempotent."""

from __future__ import annotations

from typing import Any

DEFAULT_WATCHLISTS: list[dict[str, Any]] = [
    {
        "name": "Algérie et Maghreb",
        "description": "Algérie, Maroc, Tunisie, Libye et Mauritanie.",
        "countries": ["DZ", "MA", "TN", "LY", "MR"],
        "bbox": [-17.2, 18.9, 12.0, 37.6],
        "zones": [],
        "categories": [],
        "keywords": [],
        "signal_types": ["aircraft", "ais", "ioda"],
        "thresholds": {"surprise": 0.99},
        "rules": [{"kind": "event"}, {"kind": "surprise"}, {"kind": "contradiction"}],
    },
    {
        "name": "Détroits stratégiques",
        "description": "Bab el-Mandeb, Suez, Ormuz et Gibraltar.",
        "countries": [],
        "bbox": None,
        "zones": [
            {"name": "Bab el-Mandeb", "bbox": [42.4, 12.0, 43.6, 13.6]},
            {"name": "Suez", "bbox": [32.2, 29.8, 32.7, 31.4]},
            {"name": "Ormuz", "bbox": [55.8, 25.8, 57.2, 27.2]},
            {"name": "Gibraltar", "bbox": [-5.9, 35.8, -5.2, 36.2]},
        ],
        "categories": [],
        "keywords": ["détroit", "strait", "suez", "hormuz", "ormuz", "gibraltar", "bab el-mandeb"],
        "signal_types": ["aircraft", "ais", "portwatch"],
        "thresholds": {"chokepoint_drop": 0.35},
        "rules": [{"kind": "event"}, {"kind": "signal"}],
    },
    {
        "name": "Sahel",
        "description": "Mali, Burkina Faso, Niger, Tchad et Mauritanie.",
        "countries": ["ML", "BF", "NE", "TD", "MR"],
        "bbox": [-12.3, 10.0, 24.0, 25.0],
        "zones": [],
        "categories": ["political_violence", "protest"],
        "keywords": [],
        "signal_types": ["aircraft", "ioda"],
        "thresholds": {"surprise": 0.99},
        "rules": [{"kind": "event"}, {"kind": "surprise"}, {"kind": "signal"}],
    },
]
