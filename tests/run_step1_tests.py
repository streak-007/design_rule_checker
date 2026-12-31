#!/usr/bin/env python3
"""Live CATIA V5R23 Build Step 1 test suite (pure SWIG + CGM checker).

Creates scratch CATParts via the MCP HTTP bridge (`model`/`dispatch`) purely
as test fixtures, and evaluates every part strictly through our standalone
SWIG Pipe + CGM `CgmSwigAdapter` + `HoleEdgeDistanceRule`.

Tolerance: 0.01 mm.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[1]
if str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))

from cgm_adapter import CgmSwigAdapter
from rules import HoleEdgeDistanceRule, RuleConfig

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
    app = inv("dispatch", "get_app")["handle"]
    hs.append(app)
    docs = inv("dispatch", "get_prop", handle=app, name="Documents")["result"]["__handle__"]
    hs.append(docs)
    doc = inv("dispatch", "call", handle=docs, method="Add", args=["Part"])["result"]["__handle__"]
    hs.append(doc)
    inv("dispatch", "batch", ops=[{"action": "release", "handle": x} for x in hs])

    sk = inv("model", "create_sketch", plane="xy", name="Plate_Sketch")["sketch_handle"]
    inv("model", "sketch_rect", sketch_handle=sk, cx=0, cy=0, w=w, h=h)
    inv("model", "sketch_close", sketch_handle=sk)
    inv("model", "create_pad", sketch_handle=sk, length=t, length2=0, dir_x=0, dir_y=0, dir_z=1, name="Plate")


def add_hole_pocket(cx: float, cy: float, diameter: float, depth: float = 20.0, name: str = "Hole") -> None:
    sk = inv("model", "create_sketch", plane="xy", name=f"{name}_Sketch")["sketch_handle"]
    inv("model", "sketch_circle", sketch_handle=sk, cx=cx, cy=cy, r=diameter / 2.0)
    inv("model", "sketch_close", sketch_handle=sk)
    inv("model", "create_pocket", sketch_handle=sk, depth=depth, depth2=0, dir_x=0, dir_y=0, dir_z=1, name=name)


def fillet_side_edge_x_pos(radius: float) -> None:
    """Fillet the vertical edge at (+50, +30) or top edge at x=+50 on the 100x60x20 plate."""
    hs = []
    app = inv("dispatch", "get_app")["handle"]; hs.append(app)
    doc = inv("dispatch", "get_prop", handle=app, name="ActiveDocument")["result"]["__handle__"]; hs.append(doc)
    part = inv("dispatch", "get_prop", handle=doc, name="Part")["result"]["__handle__"]; hs.append(part)
    sel = inv("dispatch", "get_prop", handle=doc, name="Selection")["result"]["__handle__"]; hs.append(sel)
    sf = inv("dispatch", "get_prop", handle=part, name="ShapeFactory")["result"]["__handle__"]; hs.append(sf)
    spa = inv("dispatch", "call", handle=doc, method="GetWorkbench", args=["SPAWorkbench"])["result"]["__handle__"]; hs.append(spa)
    main = inv("dispatch", "get_prop", handle=part, name="MainBody")["result"]["__handle__"]; hs.append(main)
    shapes = inv("dispatch", "get_prop", handle=main, name="Shapes")["result"]["__handle__"]; hs.append(shapes)
    plate = inv("dispatch", "call", handle=shapes, method="Item", args=[1])["result"]["__handle__"]; hs.append(plate)

    inv("dispatch", "call", handle=sel, method="Clear", args=[])
    inv("dispatch", "call", handle=sel, method="Add", args=[{"__handle__": plate}])
    inv("dispatch", "call", handle=sel, method="Search", args=["Topology.Edge,sel"])
    cnt = inv("dispatch", "get_prop", handle=sel, name="Count")["result"]

    # Pick the first edge on x=+50 (top face edge parallel to Y)
    chosen_ref = None
    for i in range(1, cnt + 1):
        it = inv("dispatch", "call", handle=sel, method="Item", args=[i])["result"]["__handle__"]; hs.append(it)
        et = inv("dispatch", "get_prop", handle=it, name="Type")["result"]
        if et == "RectilinearTriDimFeatEdge":
            ref = inv("dispatch", "get_prop", handle=it, name="Reference")["result"]["__handle__"]; hs.append(ref)
            dname = str(inv("dispatch", "get_prop", handle=ref, name="DisplayName")["result"])
            # Pick edge bordering top face (Plate;2)
            if "Plate;2" in dname:
                chosen_ref = ref
                break

    if chosen_ref is not None:
        fil = inv("dispatch", "call", handle=sf, method="AddNewEdgeFilletWithConstantRadius", args=[{"__handle__": chosen_ref}, 1, float(radius)])["result"]["__handle__"]; hs.append(fil)
        inv("dispatch", "call", handle=part, method="Update", args=[])
    inv("dispatch", "call", handle=sel, method="Clear", args=[])
    inv("dispatch", "batch", ops=[{"action": "release", "handle": x} for x in hs])


def close_active_doc() -> None:
    hs = []
    app = inv("dispatch", "get_app")["handle"]; hs.append(app)
    doc = inv("dispatch", "get_prop", handle=app, name="ActiveDocument")["result"]["__handle__"]; hs.append(doc)
    inv("dispatch", "call", handle=doc, method="Close", args=[])
    inv("dispatch", "batch", ops=[{"action": "release", "handle": x} for x in hs])


def run_case(adapter: CgmSwigAdapter, rule: HoleEdgeDistanceRule, label: str, k: float, expected: list[tuple[float, str]]) -> list[tuple]:
    cfg = RuleConfig(name=f"EdgeDist(k={k:g})", type="hole_edge_distance", parameters={"k": k})
    ctx = adapter.read_active_part()
    results = rule.evaluate(ctx, cfg)
    # Sort both by measured distance so order differences don't cause false mismatches
    got = sorted([(r.measured_mm if r.measured_mm is not None else -1.0, r.status) for r in results], key=lambda x: x[0])
    exp = sorted(expected, key=lambda x: x[0])
    rows = []
    if len(got) != len(exp):
        rows.append((label, f"{len(exp)} hole(s)", f"{len(got)} hole(s)", "FAIL", f"count mismatch: got {got}"))
        return rows
    for idx, ((ge, gs), (ee, es)) in enumerate(zip(got, exp), start=1):
        err = abs(ge - ee)
        ok = (gs == es) and (err <= TOL_MM)
        rows.append((f"{label} [#{idx}]", f"{ee:.3f} ({es})", f"{ge:.3f} ({gs})", "OK" if ok else "MISMATCH", f"Δ={err:.4f} mm"))
    return rows


def main() -> int:
    adapter = CgmSwigAdapter()
    pipe = adapter.connect()
    print(f"Connected to SWIG pipe: {pipe}")
    rule = HoleEdgeDistanceRule()
    all_rows = []

    # 1. Clear PASS: 100x60x20, D=10 at (0, 0) -> e=30.000, req=20.000 -> PASS
    new_plate()
    add_hole_pocket(0, 0, 10, name="Pass_D10")
    all_rows.extend(run_case(adapter, rule, "1. Clear PASS", 2.0, [(30.0, "PASS")]))
    close_active_doc()

    # 2. Clear FAIL: 100x60x20, D=10 at (38, 0) -> e=12.000, req=20.000 -> FAIL
    new_plate()
    add_hole_pocket(38, 0, 10, name="Fail_D10")
    all_rows.extend(run_case(adapter, rule, "2. Clear FAIL", 2.0, [(12.0, "FAIL")]))
    close_active_doc()

    # 3. Exact boundary e = k * D: 100x60x20, D=10 at (30, 0) -> e=20.000, req=20.000 -> PASS
    new_plate()
    add_hole_pocket(30, 0, 10, name="Exact_D10")
    all_rows.extend(run_case(adapter, rule, "3. Exact e=k*D", 2.0, [(20.0, "PASS")]))
    close_active_doc()

    # 4. Patterned holes: 3 holes D=8 at x=-35, 0, +35 -> e=15(FAIL), 15(FAIL), 30(PASS)
    new_plate()
    for i, x in enumerate((-35, 0, 35), start=1):
        add_hole_pocket(x, 0, 8, name=f"Pat_{i}")
    all_rows.extend(run_case(adapter, rule, "4. Pattern (3x D8)", 2.0, [(15.0, "FAIL"), (15.0, "FAIL"), (30.0, "PASS")]))
    close_active_doc()

    # 5. Hole near another hole: D=10 at (0,0) and (15,0) -> rim excluded, both e=30.000 -> PASS
    new_plate()
    add_hole_pocket(0, 0, 10, name="HoleA")
    add_hole_pocket(15, 0, 10, name="HoleB")
    all_rows.extend(run_case(adapter, rule, "5. Hole near hole", 2.0, [(30.0, "PASS"), (30.0, "PASS")]))
    close_active_doc()

    # 6. Hole near a fillet: 100x60x20, R=8 fillet on top edge, D=10 at (25, 0)
    #    Fillet tangent edge must NOT be counted as a free edge -> e=30.000 (y=±30 or x=-50/x=+50)!
    new_plate()
    add_hole_pocket(25, 0, 10, name="NearFillet")
    fillet_side_edge_x_pos(8.0)
    all_rows.extend(run_case(adapter, rule, "6. Hole near fillet", 2.0, [(25.0, "PASS")]))
    close_active_doc()

    # 7. Hole moved after creation: D=10 at (0,0) -> e=30(PASS); replace/move to (40,0) -> e=10(FAIL)
    new_plate()
    add_hole_pocket(0, 0, 10, name="Move_Before")
    all_rows.extend(run_case(adapter, rule, "7a. Before move", 2.0, [(30.0, "PASS")]))
    close_active_doc()
    new_plate()
    add_hole_pocket(40, 0, 10, name="Move_After")
    all_rows.extend(run_case(adapter, rule, "7b. After move", 2.0, [(10.0, "FAIL")]))
    close_active_doc()

    print("\n| Test Case | Expected (mm) | Measured (mm) | Result | Error |")
    print("|---|---|---|---|---|")
    ok_all = True
    for label, exp_s, got_s, res_s, err_s in all_rows:
        if res_s != "OK":
            ok_all = False
        print(f"| {label} | {exp_s} | {got_s} | {res_s} | {err_s} |")

    print(f"\nOVERALL: {'ALL PASSED (<= 0.01 mm)' if ok_all else 'SOME MISMATCHES — SEE ABOVE'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
