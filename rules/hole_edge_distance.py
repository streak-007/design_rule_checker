"""Hole Edge Distance Rule: Pass if e >= k * D.

Uses exact CGM B-Rep topology from `cgm_adapter.PartTopologyContext`:
  - e: shortest distance from hole centre to nearest FREE edge measured
       in the drilled face (geodesic on curved faces, in-plane on planar faces).
  - D: drilled hole diameter (counterbore / countersink uses the smaller
       drilled cylinder diameter, never the counterbore/head diameter).
  - k: editable multiplier (default 2.0).

Excludes:
  - Rims of this hole and all other holes
  - Fillet tangent lines (edges adjacent to blend/fillet faces)

If a hole or drilled face cannot be measured reliably, emits status
`NOT CHECKED` with a clear reason. Never reports an unmeasured item as PASS.
"""

from __future__ import annotations

import fnmatch
from typing import Any

from .base import RuleConfig, RuleResult


class HoleEdgeDistanceRule:
    rule_type = "hole_edge_distance"

    def evaluate(self, part_ctx: Any, config: RuleConfig) -> list[RuleResult]:
        if not config.enabled:
            return []

        k = float(config.parameters.get("k", 2.0))
        pattern = config.feature_filter or "*"
        results: list[RuleResult] = []

        holes = part_ctx.get_holes()
        if not holes:
            return results

        for hole in holes:
            if pattern != "*" and not fnmatch.fnmatch(hole.name, pattern):
                continue

            required = k * hole.diameter_mm if hole.diameter_mm is not None else None

            if not hole.measurable or hole.diameter_mm is None or hole.edge_distance_mm is None:
                results.append(
                    RuleResult(
                        rule_name=config.name,
                        rule_type=self.rule_type,
                        feature_name=hole.name,
                        status="NOT CHECKED",
                        severity=config.severity,
                        measured_mm=hole.edge_distance_mm,
                        required_mm=required,
                        message=config.message or f"Edge distance e >= {k:g} * D",
                        reason=hole.not_checked_reason or "Geometry could not be measured reliably",
                        highlight_handle_id=hole.face_handle_id,
                        highlight_type_id=hole.face_type_id,
                        face_tag=hole.cyl_face_tags[0] if hole.cyl_face_tags else None,
                        center_mm=hole.center_mm,
                        span_mm=max((hole.diameter_mm or 10.0) * 3.0, 25.0),
                    )
                )
                continue

            e = hole.edge_distance_mm
            req = k * hole.diameter_mm
            passed = e + 1e-6 >= req
            status = "PASS" if passed else "FAIL"
            detail = (
                f"e={e:.3f} mm, D={hole.diameter_mm:.3f} mm, k={k:g}, req={req:.3f} mm"
                + (f" [{hole.measure_mode}]" if hole.measure_mode else "")
            )
            results.append(
                RuleResult(
                    rule_name=config.name,
                    rule_type=self.rule_type,
                    feature_name=hole.name,
                    status=status,
                    severity=config.severity,
                    measured_mm=round(e, 4),
                    required_mm=round(req, 4),
                    message=config.message or f"Edge distance e >= {k:g} * D ({detail})",
                    reason="" if passed else f"Short by {req - e:.3f} mm ({detail})",
                    highlight_handle_id=hole.face_handle_id,
                    highlight_type_id=hole.face_type_id,
                    highlight_edge_handle_id=hole.nearest_edge_handle_id,
                    highlight_edge_type_id=hole.nearest_edge_type_id,
                    face_tag=hole.cyl_face_tags[0] if hole.cyl_face_tags else None,
                    edge_tag=hole.nearest_edge_tag,
                    center_mm=hole.center_mm,
                    span_mm=max(e * 2.2, hole.diameter_mm * 3.0, 25.0),
                )
            )

        return results
