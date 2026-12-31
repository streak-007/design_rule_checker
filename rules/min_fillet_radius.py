"""Minimum Fillet Radius Rule: Pass if every fillet cylinder radius R >= min_radius_mm."""

from __future__ import annotations

import fnmatch
from typing import Any

from .base import RuleConfig, RuleResult


class MinFilletRadiusRule:
    rule_type = "min_fillet_radius"

    def evaluate(self, part_ctx: Any, config: RuleConfig) -> list[RuleResult]:
        if not config.enabled:
            return []

        min_r = float(config.parameters.get("min_radius_mm", 2.0))
        pattern = config.feature_filter or "*"
        results: list[RuleResult] = []

        fillets = [f for f in part_ctx.faces.values() if f.surf_kind == "cylinder" and f.is_fillet]
        for idx, f in enumerate(fillets, start=1):
            fname = f"Fillet_{idx} (tag={f.tag})"
            if pattern != "*" and not fnmatch.fnmatch(fname, pattern):
                continue
            r = f.cyl_radius
            passed = r + 1e-6 >= min_r
            results.append(
                RuleResult(
                    rule_name=config.name,
                    rule_type=self.rule_type,
                    feature_name=fname,
                    status="PASS" if passed else "FAIL",
                    severity=config.severity,
                    measured_mm=round(r, 4),
                    required_mm=round(min_r, 4),
                    message=config.message or f"Fillet radius >= {min_r:.3f} mm",
                    reason="" if passed else f"Short by {min_r - r:.3f} mm (R={r:.3f} mm < {min_r:.3f} mm)",
                    highlight_handle_id=f.handle_id,
                    highlight_type_id=f.type_id,
                )
            )

        # Report non-cylindrical blend/NURBS fillet faces honestly as NOT CHECKED
        other_blends = [f for f in part_ctx.faces.values() if f.surf_kind == "other"]
        for idx, f in enumerate(other_blends, start=1):
            fname = f"BlendFace_{idx} (tag={f.tag})"
            if pattern != "*" and not fnmatch.fnmatch(fname, pattern):
                continue
            results.append(
                RuleResult(
                    rule_name=config.name,
                    rule_type=self.rule_type,
                    feature_name=fname,
                    status="NOT CHECKED",
                    severity=config.severity,
                    required_mm=round(min_r, 4),
                    message=config.message or f"Fillet radius >= {min_r:.3f} mm",
                    reason="Non-cylindrical rolling-ball/blend surface (radius not exposed via CATCylinder)",
                    highlight_handle_id=f.handle_id,
                    highlight_type_id=f.type_id,
                )
            )

        return results
