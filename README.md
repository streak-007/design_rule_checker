# CATIA Design Rule Checker (SWIG Pipe + CGM Topology)

Standalone, always-on-top, strictly **read-only** design-rule checker for CATIA V5R23 using **only** the `catia_caa` SWIG Named Pipe and CGM B-Rep topology (zero COM, zero AI agent at runtime, never modifies/updates/saves/recolors your model).

## Features (Steps 1–4 Complete)
- **Live Automatic Re-Checking:** Lightweight 1.5 s read-only fingerprint polling (`doc_name`, face count, edge count, persistent tags); re-checks only when the part changes, with graceful handling of busy/disconnected/empty/closed documents.
- **Rules as JSON Data (`rules.json`):** `name`, `type`, `parameters`, `feature_filter`, `severity`, `message`, `enabled`.
- **Built-in Rule Editor UI:** Add, Edit, Enable/Disable, Delete, and Reload JSON without coding.
- **Click-to-Highlight:** Selecting a violation row invokes read-only `CATHSO` highlight hook and displays full feature details.
- **7 Pluggable Rule Modules (`rules/`):**
  1. `hole_edge_distance` — `e >= k * D` (excludes hole rims & fillet tangent edges; uses drilled `D` on counterbore/countersink)
  2. `hole_to_hole_spacing` — `s >= k * max(D1, D2)`
  3. `standard_drill_sizes` — drilled `D` matches configured standard sizes within tolerance
  4. `min_fillet_radius` — fillet cylinder `R >= min_radius_mm` (non-cylindrical rolling-ball blends reported honestly as `NOT CHECKED`)
  5. `hole_to_sheet_edge` — sheet punching `e >= k_thickness * T`
  6. `min_wall_thickness` — opposing parallel planar wall gap `>= min_wall_mm`
  7. `hole_to_bend_distance` — hole-to-bend cylinder clearance `>= k_thickness * T` (`NOT CHECKED` when no bend cylinders exist)

## Prerequisites
- CATIA V5R23 launched with `CatiaCaaTest_B23` (loads `CaaBridgeHost.dll` with `CAA_FN_QUERY_INTERFACE` `fn_id=9` and `CaaPipeAddin.dll`).
- Python 3.11 with `catia_caa` installed.

## Run (Single-Line Commands)
Launch panel: `python D:\GitHub\CAD\design_rule_checker\app.py`
Run Step 1 edge-distance test suite: `python D:\GitHub\CAD\design_rule_checker\tests\run_step1_tests.py`
Run full Steps 1–4 test suite: `python D:\GitHub\CAD\design_rule_checker\tests\run_all_steps_tests.py`

## Adding a New Rule Type
1. Create `rules/<your_rule>.py` implementing `DesignRule` from [rules/base.py](rules/base.py) (`rule_type` string + `evaluate(part_ctx, config) -> list[RuleResult]`).
2. Always return `"NOT CHECKED"` with a clear `reason` when geometry cannot be measured reliably — never return `"PASS"`.
3. Register your class in `RULE_REGISTRY` in [rules/\_\_init\_\_.py](rules/__init__.py). It appears automatically in the UI **Rules Editor** dropdown.
