"""Minimum Wall Thickness Rule: Pass if opposing parallel planar face gap >= min_wall_mm."""

from __future__ import annotations

from typing import Any

from .base import RuleConfig, RuleResult


class MinWallThicknessRule:
    rule_type = "min_wall_thickness"

    def evaluate(self, part_ctx: Any, config: RuleConfig) -> list[RuleResult]:
        if not config.enabled:
            return []

        min_wall = float(config.parameters.get("min_wall_mm", 2.0))
        pairs = part_ctx.get_opposing_plane_pairs()
        if not pairs:
            return [
                RuleResult(
                    rule_name=config.name,
                    rule_type=self.rule_type,
                    feature_name="PartBody",
                    status="NOT CHECKED",
                    severity=config.severity,
                    required_mm=round(min_wall, 4),
                    message=config.message,
                    reason="No opposing parallel planar face pairs found",
                )
            ]

        dist, f1, f2 = min(pairs, key=lambda item: item[0])
        passed = dist + 1e-6 >= min_wall
        return [
            RuleResult(
                rule_name=config.name,
                rule_type=self.rule_type,
                feature_name=f"Wall (Plane tag={f1.tag} <-> {f2.tag})",
                status="PASS" if passed else "FAIL",
                severity=config.severity,
                measured_mm=round(dist, 4),
                required_mm=round(min_wall, 4),
                message=config.message or f"Wall thickness >= {min_wall:.3f} mm",
                reason="" if passed else f"Thin wall: {dist:.3f} mm < {min_wall:.3f} mm",
                highlight_handle_id=f1.handle_id,
                highlight_type_id=f1.type_id,
            )
        ]
