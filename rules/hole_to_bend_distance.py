"""Hole-to-Bend Distance Rule: Pass if distance from hole center to nearest bend cylinder >= k_thickness * T.

Note: Without an SMD license, bend cylinders are detected from partial/fillet
cylinders (`is_fillet == True`). If none are found, reports `NOT CHECKED`.
"""

from __future__ import annotations

import fnmatch
import math
from typing import Any

from .base import RuleConfig, RuleResult


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a) -> float:
    return math.sqrt(_dot(a, a))


class HoleToBendDistanceRule:
    rule_type = "hole_to_bend_distance"

    def evaluate(self, part_ctx: Any, config: RuleConfig) -> list[RuleResult]:
        if not config.enabled:
            return []

        k_t = float(config.parameters.get("k_thickness", 2.0))
        t_cfg = float(config.parameters.get("thickness_mm", 0.0))
        pattern = config.feature_filter or "*"

        bends = [f for f in part_ctx.faces.values() if f.surf_kind == "cylinder" and f.is_fillet]
        if not bends:
            return [
                RuleResult(
                    rule_name=config.name,
                    rule_type=self.rule_type,
                    feature_name="*",
                    status="NOT CHECKED",
                    severity=config.severity,
                    message=config.message,
                    reason="No bend/fillet cylinders detected in part (SMD license not available)",
                )
            ]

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
                    reason="Sheet thickness could not be determined (set thickness_mm in rule parameters)",
                )
            ]

        req = k_t * thickness
        results: list[RuleResult] = []
        for hole in part_ctx.get_holes():
            if pattern != "*" and not fnmatch.fnmatch(hole.name, pattern):
                continue
            best_d = None
            for b in bends:
                d_norm = _norm(b.cyl_axis)
                if d_norm < 1e-12:
                    continue
                u = (b.cyl_axis[0] / d_norm, b.cyl_axis[1] / d_norm, b.cyl_axis[2] / d_norm)
                axis_dist = _norm(_cross(_sub(hole.center_mm, b.cyl_origin), u))
                clearance = max(0.0, axis_dist - b.cyl_radius)
                if best_d is None or clearance < best_d:
                    best_d = clearance
            if best_d is None:
                results.append(
                    RuleResult(
                        rule_name=config.name,
                        rule_type=self.rule_type,
                        feature_name=hole.name,
                        status="NOT CHECKED",
                        severity=config.severity,
                        reason="Could not compute distance to bend cylinder",
                    )
                )
                continue
            passed = best_d + 1e-6 >= req
            results.append(
                RuleResult(
                    rule_name=config.name,
                    rule_type=self.rule_type,
                    feature_name=hole.name,
                    status="PASS" if passed else "FAIL",
                    severity=config.severity,
                    measured_mm=round(best_d, 4),
                    required_mm=round(req, 4),
                    message=config.message or f"Hole-to-bend >= {k_t:g} × T (T={thickness:.3f} mm)",
                    reason="" if passed else f"Short by {req - best_d:.3f} mm",
                    highlight_handle_id=hole.face_handle_id,
                    highlight_type_id=hole.face_type_id,
                )
            )
        return results
