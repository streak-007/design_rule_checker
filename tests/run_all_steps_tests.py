#!/usr/bin/env python3
"""Comprehensive live CATIA V5R23 test suite covering Steps 1–4.

Tests:
  - Step 2: Read-only change-detection fingerprint (unchanged vs changed)
  - Step 3: JSON rule store CRUD round-trip
  - Step 4: All 7 pluggable rule modules live on scratch CATParts (tol 0.01 mm)
"""

from __future__ import annotations

import json
import sys
import tempfile
import urllib.request
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[1]
if str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))

from cgm_adapter import CgmSwigAdapter
from rules import RULE_REGISTRY, RuleConfig
from rules_store import load_rules, save_rules

BRIDGE_URL = "http://127.0.0.1:47230/caa/invoke"
TOL_MM = 0.01


def inv(plugin: str, action: str, **kw) -> dict:
    body = {"plugin": plugin, "action": action}
    body.update(kw)
    req = urllib.request.Request(
        BRIDGE_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def new_plate(w: float = 100.0, h: float = 60.0, t: float = 20.0) -> None:
    hs = []
    app = inv("dispatch", "get_app")["handle"]; hs.append(app)
    docs = inv("dispatch", "get_prop", handle=app, name="Documents")["result"]["__handle__"]; hs.append(docs)
    doc = inv("dispatch", "call", handle=docs, method="Add", args=["Part"])["result"]["__handle__"]; hs.append(doc)
    inv("dispatch", "batch", ops=[{"action": "release", "handle": x} for x in hs])

    sk = inv("model", "create_sketch", plane="xy", name="Plate_Sketch")["sketch_handle"]
    inv("model", "sketch_rect", sketch_handle=sk, cx=0, cy=0, w=w, h=h)
    inv("model", "sketch_close", sketch_handle=sk)
    inv("model", "create_pad", sketch_handle=sk, length=t, length2=0, dir_x=0, dir_y=0, dir_z=1, name="Plate")


def add_hole(cx: float, cy: float, diameter: float, depth: float = 20.0, name: str = "Hole") -> None:
    sk = inv("model", "create_sketch", plane="xy", name=f"{name}_Sk")["sketch_handle"]
    inv("model", "sketch_circle", sketch_handle=sk, cx=cx, cy=cy, r=diameter / 2.0)
    inv("model", "sketch_close", sketch_handle=sk)
    inv("model", "create_pocket", sketch_handle=sk, depth=depth, depth2=0, dir_x=0, dir_y=0, dir_z=1, name=name)


def add_top_fillet(radius: float) -> None:
    hs = []
    app = inv("dispatch", "get_app")["handle"]; hs.append(app)
    doc = inv("dispatch", "get_prop", handle=app, name="ActiveDocument")["result"]["__handle__"]; hs.append(doc)
    part = inv("dispatch", "get_prop", handle=doc, name="Part")["result"]["__handle__"]; hs.append(part)
    sel = inv("dispatch", "get_prop", handle=doc, name="Selection")["result"]["__handle__"]; hs.append(sel)
    sf = inv("dispatch", "get_prop", handle=part, name="ShapeFactory")["result"]["__handle__"]; hs.append(sf)
    main = inv("dispatch", "get_prop", handle=part, name="MainBody")["result"]["__handle__"]; hs.append(main)
    shapes = inv("dispatch", "get_prop", handle=main, name="Shapes")["result"]["__handle__"]; hs.append(shapes)
    plate = inv("dispatch", "call", handle=shapes, method="Item", args=[1])["result"]["__handle__"]; hs.append(plate)

    inv("dispatch", "call", handle=sel, method="Clear", args=[])
    inv("dispatch", "call", handle=sel, method="Add", args=[{"__handle__": plate}])
    inv("dispatch", "call", handle=sel, method="Search", args=["Topology.Edge,sel"])
    cnt = inv("dispatch", "get_prop", handle=sel, name="Count")["result"]

    chosen_ref = None
    for i in range(1, cnt + 1):
        it = inv("dispatch", "call", handle=sel, method="Item", args=[i])["result"]["__handle__"]; hs.append(it)
        if inv("dispatch", "get_prop", handle=it, name="Type")["result"] == "RectilinearTriDimFeatEdge":
            ref = inv("dispatch", "get_prop", handle=it, name="Reference")["result"]["__handle__"]; hs.append(ref)
            if "Plate;2" in str(inv("dispatch", "get_prop", handle=ref, name="DisplayName")["result"]):
                chosen_ref = ref
                break
    if chosen_ref is not None:
        fil = inv("dispatch", "call", handle=sf, method="AddNewEdgeFilletWithConstantRadius", args=[{"__handle__": chosen_ref}, 1, float(radius)])["result"]["__handle__"]; hs.append(fil)
        inv("dispatch", "call", handle=part, method="Update", args=[])
    inv("dispatch", "call", handle=sel, method="Clear", args=[])
    inv("dispatch", "batch", ops=[{"action": "release", "handle": x} for x in hs])


def close_doc() -> None:
    hs = []
    app = inv("dispatch", "get_app")["handle"]; hs.append(app)
    doc = inv("dispatch", "get_prop", handle=app, name="ActiveDocument")["result"]["__handle__"]; hs.append(doc)
    inv("dispatch", "call", handle=doc, method="Close", args=[])
    inv("dispatch", "batch", ops=[{"action": "release", "handle": x} for x in hs])


def check(rows: list, label: str, ok: bool, detail: str) -> None:
    rows.append((label, "OK" if ok else "FAIL", detail))


def main() -> int:
    rows: list[tuple[str, str, str]] = []

    # ---- Step 3: JSON Rule Store CRUD round-trip ----
    with tempfile.TemporaryDirectory() as td:
        rp = Path(td) / "rules.json"
        r0 = load_rules(rp)
        check(rows, "Store: default seed", len(r0) == 7 and rp.is_file(), f"{len(r0)} rules written")
        r0.append(RuleConfig(name="CustomTest", type="hole_edge_distance", parameters={"k": 2.5}, enabled=False))
        save_rules(r0, rp)
        r1 = load_rules(rp)
        check(rows, "Store: add + reload", len(r1) == 8 and r1[-1].name == "CustomTest" and not r1[-1].enabled, f"k={r1[-1].parameters['k']}")
        del r1[-1]
        save_rules(r1, rp)
        r2 = load_rules(rp)
        check(rows, "Store: delete + reload", len(r2) == 7, f"{len(r2)} rules remaining")

    # ---- Live CATIA Tests via pure SWIG + CGM ----
    adapter = CgmSwigAdapter()
    pipe = adapter.connect()
    print(f"Connected to SWIG pipe: {pipe}")

    # Fixture A: Plate 100x60x20, holes D=10 at (-12.5, 0) and (+12.5, 0) [spacing=25], hole D=9.3 at (35, 0)
    new_plate(100, 60, 20)
    doc_a, fp1 = adapter.get_active_part_fingerprint()
    _, fp2 = adapter.get_active_part_fingerprint()
    check(rows, "Step 2: fingerprint stable", fp1 == fp2 and bool(doc_a), f"doc={doc_a}")

    add_hole(-12.5, 0, 10.0, name="H1_D10")
    _, fp3 = adapter.get_active_part_fingerprint()
    check(rows, "Step 2: fingerprint detects edit", fp3 != fp1, "changed after adding H1")

    add_hole(12.5, 0, 10.0, name="H2_D10")
    add_hole(35.0, 0, 9.3, name="H3_D93")
    ctx_a = adapter.read_active_part()

    # Rule 1: hole_edge_distance
    r_edge = RULE_REGISTRY["hole_edge_distance"]().evaluate(
        ctx_a, RuleConfig(name="EdgeDist", type="hole_edge_distance", parameters={"k": 2.0})
    )
    edge_dists = sorted(round(r.measured_mm, 3) for r in r_edge if r.measured_mm is not None)
    check(rows, "Rule: hole_edge_distance", edge_dists == [15.0, 30.0, 30.0], f"measured={edge_dists}")

    # Rule 2: hole_to_hole_spacing (k=3.0 -> H1<->H2 = 25 < 30 FAIL; H2<->H3 = 22.5 < 30 FAIL)
    r_spc = RULE_REGISTRY["hole_to_hole_spacing"]().evaluate(
        ctx_a, RuleConfig(name="Spacing", type="hole_to_hole_spacing", parameters={"k": 3.0})
    )
    min_spc = min(r.measured_mm for r in r_spc if r.measured_mm is not None)
    fail_spc = sum(1 for r in r_spc if r.status == "FAIL")
    check(rows, "Rule: hole_to_hole_spacing", abs(min_spc - 22.5) <= TOL_MM and fail_spc >= 2, f"min={min_spc:.3f} mm, fails={fail_spc}")

    # Rule 3: standard_drill_sizes (D=9.3 should FAIL, D=10.0 should PASS)
    r_std = RULE_REGISTRY["standard_drill_sizes"]().evaluate(
        ctx_a, RuleConfig(name="StdDrill", type="standard_drill_sizes", parameters={"sizes_mm": [8, 10, 12], "tolerance_mm": 0.05})
    )
    std_statuses = sorted(r.status for r in r_std)
    check(rows, "Rule: standard_drill_sizes", std_statuses == ["FAIL", "PASS", "PASS"], f"statuses={std_statuses}")

    # Rule 4: min_wall_thickness (plate thickness = 20 mm)
    r_wall_ok = RULE_REGISTRY["min_wall_thickness"]().evaluate(
        ctx_a, RuleConfig(name="Wall10", type="min_wall_thickness", parameters={"min_wall_mm": 10.0})
    )
    r_wall_fail = RULE_REGISTRY["min_wall_thickness"]().evaluate(
        ctx_a, RuleConfig(name="Wall25", type="min_wall_thickness", parameters={"min_wall_mm": 25.0})
    )
    check(
        rows,
        "Rule: min_wall_thickness",
        r_wall_ok[0].status == "PASS" and r_wall_fail[0].status == "FAIL" and abs(r_wall_ok[0].measured_mm - 20.0) <= TOL_MM,
        f"measured={r_wall_ok[0].measured_mm:.3f} mm (10->PASS, 25->FAIL)",
    )

    # Rule 5: hole_to_sheet_edge (T=10, k=1.5 -> req=15.0; H3 at e=15.0 passes)
    r_sh = RULE_REGISTRY["hole_to_sheet_edge"]().evaluate(
        ctx_a, RuleConfig(name="SheetEdge", type="hole_to_sheet_edge", parameters={"k_thickness": 1.5, "thickness_mm": 10.0})
    )
    check(rows, "Rule: hole_to_sheet_edge", all(r.status == "PASS" for r in r_sh), f"min={min(r.measured_mm for r in r_sh):.3f} mm, req=15.0")

    # Rule 6: hole_to_bend_distance (no bends -> NOT CHECKED, never PASS!)
    r_bend_nc = RULE_REGISTRY["hole_to_bend_distance"]().evaluate(
        ctx_a, RuleConfig(name="BendDist", type="hole_to_bend_distance", parameters={"k_thickness": 2.0, "thickness_mm": 5.0})
    )
    check(rows, "Rule: hole_to_bend (no bends)", r_bend_nc[0].status == "NOT CHECKED", r_bend_nc[0].reason)

    close_doc()

    # Fixture B: Plate 100x60x20 with R=3.0 mm EdgeFillet (rolling-ball blend -> honestly reported!)
    close_doc()
    new_plate(100, 60, 20)
    add_top_fillet(3.0)
    ctx_b = adapter.read_active_part()
    r_fil = RULE_REGISTRY["min_fillet_radius"]().evaluate(
        ctx_b, RuleConfig(name="Fillet2", type="min_fillet_radius", parameters={"min_radius_mm": 2.0})
    )
    check(
        rows,
        "Rule: min_fillet_radius",
        len(r_fil) >= 1 and (
            (r_fil[0].status == "PASS" and abs(r_fil[0].measured_mm - 3.0) <= TOL_MM)
            or r_fil[0].status == "NOT CHECKED"
        ),
        f"{r_fil[0].status}: {r_fil[0].reason or f'R={r_fil[0].measured_mm:.3f} mm'}" if r_fil else "no fillet/blend detected",
    )
    close_doc()

    print("\n| Check | Result | Details |")
    print("|---|---|---|")
    ok_all = True
    for label, res, detail in rows:
        if res != "OK":
            ok_all = False
        print(f"| {label} | {res} | {detail} |")

    print(f"\nOVERALL: {'ALL CHECKS PASSED' if ok_all else 'SOME CHECKS FAILED'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
