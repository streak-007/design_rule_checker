"""JSON rule store for CATIA Design Rule Checker."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from rules.base import RuleConfig

DEFAULT_RULES_PATH = Path(__file__).resolve().parent / "rules.json"


def default_rules() -> list[RuleConfig]:
    return [
        RuleConfig(
            name="Hole Edge Distance (2×D)",
            type="hole_edge_distance",
            parameters={"k": 2.0},
            feature_filter="*",
            severity="ERROR",
            message="Edge distance e must be >= k × D",
            enabled=True,
        ),
        RuleConfig(
            name="Hole-to-Hole Spacing (3×D)",
            type="hole_to_hole_spacing",
            parameters={"k": 3.0},
            feature_filter="*",
            severity="ERROR",
            message="Center-to-center spacing must be >= k × max(D1, D2)",
            enabled=True,
        ),
        RuleConfig(
            name="Standard Metric Drill Sizes",
            type="standard_drill_sizes",
            parameters={
                "sizes_mm": [3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 14.0, 16.0, 20.0],
                "tolerance_mm": 0.05,
            },
            feature_filter="*",
            severity="WARNING",
            message="Drilled diameter should match a standard drill size",
            enabled=True,
        ),
        RuleConfig(
            name="Minimum Fillet Radius (2 mm)",
            type="min_fillet_radius",
            parameters={"min_radius_mm": 2.0},
            feature_filter="*",
            severity="WARNING",
            message="Fillet radius must be >= min_radius_mm",
            enabled=True,
        ),
        RuleConfig(
            name="Sheet Punching Edge Distance (1.5×T)",
            type="hole_to_sheet_edge",
            parameters={"k_thickness": 1.5, "thickness_mm": 0.0},
            feature_filter="*",
            severity="ERROR",
            message="Hole edge distance must be >= k_thickness × sheet thickness",
            enabled=False,
        ),
        RuleConfig(
            name="Minimum Wall Thickness (2 mm)",
            type="min_wall_thickness",
            parameters={"min_wall_mm": 2.0},
            feature_filter="*",
            severity="ERROR",
            message="Opposing wall thickness must be >= min_wall_mm",
            enabled=True,
        ),
        RuleConfig(
            name="Hole-to-Bend Distance (2×T)",
            type="hole_to_bend_distance",
            parameters={"k_thickness": 2.0, "thickness_mm": 0.0},
            feature_filter="*",
            severity="WARNING",
            message="Hole distance to bend cylinder must be >= k_thickness × sheet thickness",
            enabled=False,
        ),
    ]


def load_rules(path: Path | str = DEFAULT_RULES_PATH) -> list[RuleConfig]:
    p = Path(path)
    if not p.is_file():
        rules = default_rules()
        save_rules(rules, p)
        return rules
    raw = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("rules", [])
    elif isinstance(raw, list):
        items = raw
    else:
        items = []
    return [RuleConfig.from_dict(item) for item in items if isinstance(item, dict)]


def save_rules(rules: Iterable[RuleConfig], path: Path | str = DEFAULT_RULES_PATH) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "rules": [r.to_dict() for r in rules]}
    p.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return p
