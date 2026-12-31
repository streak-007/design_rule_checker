"""Standard Drill Sizes Rule: Pass if drilled D matches a configured size within tolerance."""

from __future__ import annotations

import fnmatch
from typing import Any

from .base import RuleConfig, RuleResult


class StandardDrillSizesRule:
    rule_type = "standard_drill_sizes"

    def evaluate(self, part_ctx: Any, config: RuleConfig) -> list[RuleResult]:
        if not config.enabled:
            return []

        raw_sizes = config.parameters.get(
            "sizes_mm", [3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 14.0, 16.0, 20.0]
        )
        sizes = sorted(float(s) for s in raw_sizes)
        tol = float(config.parameters.get("tolerance_mm", 0.05))
        pattern = config.feature_filter or "*"
        results: list[RuleResult] = []

        if not sizes:
            return [
                RuleResult(
                    rule_name=config.name,
                    rule_type=self.rule_type,
                    feature_name="*",
                    status="NOT CHECKED",
                    severity=config.severity,
                    reason="No standard drill sizes configured in rule parameters",
                )
            ]

        for hole in part_ctx.get_holes():
            if pattern != "*" and not fnmatch.fnmatch(hole.name, pattern):
                continue
            if hole.diameter_mm is None:
                results.append(
                    RuleResult(
                        rule_name=config.name,
                        rule_type=self.rule_type,
                        feature_name=hole.name,
                        status="NOT CHECKED",
                        severity=config.severity,
                        reason="Drilled diameter unavailable",
                        highlight_handle_id=hole.face_handle_id,
                        highlight_type_id=hole.face_type_id,
                    )
                )
                continue

            nearest = min(sizes, key=lambda s: abs(s - hole.diameter_mm))
            diff = abs(nearest - hole.diameter_mm)
            passed = diff <= tol + 1e-9
            results.append(
                RuleResult(
                    rule_name=config.name,
                    rule_type=self.rule_type,
                    feature_name=hole.name,
                    status="PASS" if passed else "FAIL",
                    severity=config.severity,
                    measured_mm=round(hole.diameter_mm, 4),
                    required_mm=round(nearest, 4),
                    message=config.message or f"Standard drill size (tol ±{tol:.3f} mm)",
                    reason="" if passed else f"Nearest standard size is {nearest:.3f} mm (off by {diff:.3f} mm)",
                    highlight_handle_id=hole.face_handle_id,
                    highlight_type_id=hole.face_type_id,
                    face_tag=hole.cyl_face_tags[0] if hole.cyl_face_tags else None,
                    center_mm=hole.center_mm,
                    span_mm=max(hole.diameter_mm * 3.0, 25.0),
                )
            )

        return results
