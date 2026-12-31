"""Sheet Punching Edge Distance Rule: Pass if e >= k_thickness * T.

Uses `parameters.thickness_mm` when > 0; otherwise attempts to infer sheet
thickness from the minimum distance between opposing parallel planar faces.
If thickness cannot be determined reliably, reports `NOT CHECKED` with reason.
"""

from __future__ import annotations

import fnmatch
from typing import Any

from .base import RuleConfig, RuleResult


class HoleToSheetEdgeRule:
    rule_type = "hole_to_sheet_edge"

    def evaluate(self, part_ctx: Any, config: RuleConfig) -> list[RuleResult]:
        if not config.enabled:
            return []

        k_t = float(config.parameters.get("k_thickness", 1.5))
        t_cfg = float(config.parameters.get("thickness_mm", 0.0))
        pattern = config.feature_filter or "*"
        results: list[RuleResult] = []

        thickness = t_cfg if t_cfg > 0 else part_ctx.infer_min_opposing_plane_distance()
        if thickness is None or thickness <= 0:
            return [
                RuleResult(
                    rule_name=config.name,
                    rule_type=self.rule_type,
                    feature_name="*",
                    status="NOT CHECKED",
                    severity=config.severity,
                    message=config.message,
                    reason="Sheet thickness not set (thickness_mm=0) and could not be inferred (no SMD license)",
                )
            ]

        req = k_t * thickness
        for hole in part_ctx.get_holes():
            if pattern != "*" and not fnmatch.fnmatch(hole.name, pattern):
                continue
            if not hole.measurable or hole.edge_distance_mm is None:
                results.append(
                    RuleResult(
                        rule_name=config.name,
                        rule_type=self.rule_type,
                        feature_name=hole.name,
                        status="NOT CHECKED",
                        severity=config.severity,
                        required_mm=round(req, 4),
                        reason=hole.not_checked_reason or "Edge distance not measurable",
                        highlight_handle_id=hole.face_handle_id,
                        highlight_type_id=hole.face_type_id,
                    )
                )
                continue

            e = hole.edge_distance_mm
            passed = e + 1e-6 >= req
            results.append(
                RuleResult(
                    rule_name=config.name,
                    rule_type=self.rule_type,
                    feature_name=hole.name,
                    status="PASS" if passed else "FAIL",
                    severity=config.severity,
                    measured_mm=round(e, 4),
                    required_mm=round(req, 4),
                    message=config.message or f"Edge distance >= {k_t:g} × T (T={thickness:.3f} mm)",
                    reason="" if passed else f"Short by {req - e:.3f} mm (e={e:.3f} mm, T={thickness:.3f} mm)",
                    highlight_handle_id=hole.face_handle_id,
                    highlight_type_id=hole.face_type_id,
                    highlight_edge_handle_id=hole.nearest_edge_handle_id,
                    highlight_edge_type_id=hole.nearest_edge_type_id,
                )
            )

        return results
