"""Common rule definitions and plugin interface for CATIA Design Rule Checker."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


Status = Literal["PASS", "FAIL", "NOT CHECKED"]
Severity = Literal["ERROR", "WARNING", "INFO"]


@dataclass
class RuleConfig:
    """JSON-serializable rule configuration."""

    name: str
    type: str
    parameters: dict[str, Any] = field(default_factory=dict)
    feature_filter: str = "*"
    severity: Severity = "ERROR"
    message: str = ""
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "parameters": dict(self.parameters),
            "feature_filter": self.feature_filter,
            "severity": self.severity,
            "message": self.message,
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RuleConfig":
        return cls(
            name=str(data.get("name", "")),
            type=str(data.get("type", "")),
            parameters=dict(data.get("parameters", {})),
            feature_filter=str(data.get("feature_filter", "*")),
            severity=data.get("severity", "ERROR"),
            message=str(data.get("message", "")),
            enabled=bool(data.get("enabled", True)),
        )


@dataclass
class RuleResult:
    """Single check outcome for one feature/instance."""

    rule_name: str
    rule_type: str
    feature_name: str
    status: Status
    severity: Severity
    measured_mm: float | None = None
    required_mm: float | None = None
    message: str = ""
    reason: str = ""
    # Optional highlight & reframe references (CATFace / CATEdge persistent tags + 3D point)
    highlight_handle_id: int | None = None
    highlight_type_id: int | None = None
    highlight_edge_handle_id: int | None = None
    highlight_edge_type_id: int | None = None
    face_tag: int | None = None
    edge_tag: int | None = None
    center_mm: tuple[float, float, float] | None = None
    span_mm: float | None = None


class DesignRule(Protocol):
    """Common interface implemented by every rule module."""

    rule_type: str

    def evaluate(self, part_ctx: Any, config: RuleConfig) -> list[RuleResult]:
        """Run deterministic read-only geometry checks against `part_ctx`."""
        ...
