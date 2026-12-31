"""Rules package for CATIA Design Rule Checker."""

from .base import DesignRule, RuleConfig, RuleResult, Severity, Status
from .hole_edge_distance import HoleEdgeDistanceRule
from .hole_to_bend_distance import HoleToBendDistanceRule
from .hole_to_hole_spacing import HoleToHoleSpacingRule
from .hole_to_sheet_edge import HoleToSheetEdgeRule
from .min_fillet_radius import MinFilletRadiusRule
from .min_wall_thickness import MinWallThicknessRule
from .standard_drill_sizes import StandardDrillSizesRule

RULE_REGISTRY: dict[str, type] = {
    HoleEdgeDistanceRule.rule_type: HoleEdgeDistanceRule,
    HoleToHoleSpacingRule.rule_type: HoleToHoleSpacingRule,
    StandardDrillSizesRule.rule_type: StandardDrillSizesRule,
    MinFilletRadiusRule.rule_type: MinFilletRadiusRule,
    HoleToSheetEdgeRule.rule_type: HoleToSheetEdgeRule,
    MinWallThicknessRule.rule_type: MinWallThicknessRule,
    HoleToBendDistanceRule.rule_type: HoleToBendDistanceRule,
}

__all__ = [
    "DesignRule",
    "RuleConfig",
    "RuleResult",
    "Severity",
    "Status",
    "HoleEdgeDistanceRule",
    "HoleToHoleSpacingRule",
    "StandardDrillSizesRule",
    "MinFilletRadiusRule",
    "HoleToSheetEdgeRule",
    "MinWallThicknessRule",
    "HoleToBendDistanceRule",
    "RULE_REGISTRY",
]
