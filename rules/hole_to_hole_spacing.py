"""Hole-to-Hole Spacing Rule: Pass if s >= k * max(D1, D2).

Measures center-to-center distance between every pair of parallel holes
whose axial ranges overlap (or share the same drilled plane).
"""

from __future__ import annotations

import fnmatch
import math
from typing import Any

from .base import RuleConfig, RuleResult


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a: tuple[float, float, float]) -> float:
    return math.sqrt(_dot(a, a))


class HoleToHoleSpacingRule:
    rule_type = "hole_to_hole_spacing"

    def evaluate(self, part_ctx: Any, config: RuleConfig) -> list[RuleResult]:
        if not config.enabled:
            return []

        k = float(config.parameters.get("k", 3.0))
        pattern = config.feature_filter or "*"
        holes = [
            h for h in part_ctx.get_holes()
            if pattern == "*" or fnmatch.fnmatch(h.name, pattern)
        ]
        results: list[RuleResult] = []
        if len(holes) < 2:
            return results

        for i in range(len(holes)):
            h1 = holes[i]
            for j in range(i + 1, len(holes)):
                h2 = holes[j]
                pair_name = f"{h1.name} <-> {h2.name}"
                if h1.diameter_mm is None or h2.diameter_mm is None:
                    results.append(
                        RuleResult(
                            rule_name=config.name,
                            rule_type=self.rule_type,
                            feature_name=pair_name,
                            status="NOT CHECKED",
                            severity=config.severity,
                            message=config.message,
                            reason="Missing drilled diameter on one or both holes",
                            highlight_handle_id=h1.face_handle_id,
                            highlight_type_id=h1.face_type_id,
                        )
                    )
                    continue

                if abs(_dot(h1.axis, h2.axis)) < 0.99:
                    # Skew / non-parallel hole pair
                    results.append(
                        RuleResult(
                            rule_name=config.name,
                            rule_type=self.rule_type,
                            feature_name=pair_name,
                            status="NOT CHECKED",
                            severity=config.severity,
                            message=config.message,
                            reason="Holes are not parallel (axis angle mismatch)",
                            highlight_handle_id=h1.face_handle_id,
                            highlight_type_id=h1.face_type_id,
                        )
                    )
                    continue

                d_norm = _norm(h1.axis)
                u = (h1.axis[0] / d_norm, h1.axis[1] / d_norm, h1.axis[2] / d_norm)
                spacing = _norm(_cross(_sub(h2.center_mm, h1.center_mm), u))
                req = k * max(h1.diameter_mm, h2.diameter_mm)
                passed = spacing + 1e-6 >= req
                mid = (
                    0.5 * (h1.center_mm[0] + h2.center_mm[0]),
                    0.5 * (h1.center_mm[1] + h2.center_mm[1]),
                    0.5 * (h1.center_mm[2] + h2.center_mm[2]),
                )
                results.append(
                    RuleResult(
                        rule_name=config.name,
                        rule_type=self.rule_type,
                        feature_name=pair_name,
                        status="PASS" if passed else "FAIL",
                        severity=config.severity,
                        measured_mm=round(spacing, 4),
                        required_mm=round(req, 4),
                        message=config.message or f"Spacing >= {k:g} × max(D1, D2)",
                        reason="" if passed else f"Short by {req - spacing:.3f} mm (s={spacing:.3f} mm, req={req:.3f} mm)",
                        highlight_handle_id=h1.face_handle_id,
                        highlight_type_id=h1.face_type_id,
                        face_tag=h1.cyl_face_tags[0] if h1.cyl_face_tags else None,
                        center_mm=mid,
                        span_mm=max(spacing * 1.8, max(h1.diameter_mm, h2.diameter_mm) * 3.0, 30.0),
                    )
                )

        return results
