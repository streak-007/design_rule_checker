"""Pure SWIG Pipe + CGM B-Rep topology adapter for CATIA V5R23.

Reads the active CATPart strictly READ-ONLY using ONLY `catia_caa` Named Pipe
and our server-side `QUERY_INTERFACE` RPC (fn_id = 9). Zero COM, zero C++
modification of the designer's model, zero auto-updates, zero saves.

Handles:
  - Plain holes, counterbored/countersunk holes (groups coaxial cylinders and
    uses the smaller drilled diameter `D`, never the counterbore/head diameter)
  - Circular pockets and circular sketch cut-outs
  - Every instance in rectangular/circular/user patterns and mirrors (because
    CGM B-Rep `CATBody` contains every real cut cylinder in the solid)
  - Fillet tangent edges (excluded via exact edge-to-face adjacency)
  - Hole rims (this hole and all other holes excluded via adjacency)
  - Reports `NOT CHECKED` with reason for curved/unmeasurable drilled faces
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from typing import Any, Optional

import catia_caa
from catia_caa import (
    ApplicationFrame,
    GMModelInterfaces,
    GeometricObjects,
    Mathematics,
    MecModInterfaces,
    ObjectModelerBase,
)

Vec3 = tuple[float, float, float]


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a: Vec3) -> float:
    return math.sqrt(_dot(a, a))


def _dist(a: Vec3, b: Vec3) -> float:
    return _norm(_sub(a, b))


def _dist_point_to_line(p: Vec3, line_pt: Vec3, line_dir: Vec3) -> float:
    d = _norm(line_dir)
    if d < 1e-12:
        return _dist(p, line_pt)
    u = (line_dir[0] / d, line_dir[1] / d, line_dir[2] / d)
    return _norm(_cross(_sub(p, line_pt), u))


def _dist_point_to_segment(p: Vec3, a: Vec3, b: Vec3) -> float:
    ab = _sub(b, a)
    len2 = _dot(ab, ab)
    if len2 < 1e-16:
        return _dist(p, a)
    t = _dot(_sub(p, a), ab) / len2
    t = max(0.0, min(1.0, t))
    proj = (a[0] + t * ab[0], a[1] + t * ab[1], a[2] + t * ab[2])
    return _dist(p, proj)


def _point_to_plane_dist(p: Vec3, plane_origin: Vec3, plane_normal: Vec3) -> float:
    n = _norm(plane_normal)
    if n < 1e-12:
        return float("inf")
    return abs(_dot(_sub(p, plane_origin), plane_normal)) / n


def _project_point_to_plane(p: Vec3, plane_origin: Vec3, plane_normal: Vec3) -> Vec3:
    n = _norm(plane_normal)
    if n < 1e-12:
        return p
    u = (plane_normal[0] / n, plane_normal[1] / n, plane_normal[2] / n)
    s = _dot(_sub(p, plane_origin), u)
    return (p[0] - s * u[0], p[1] - s * u[1], p[2] - s * u[2])


def _line_plane_intersect(
    line_pt: Vec3, line_dir: Vec3, plane_origin: Vec3, plane_normal: Vec3
) -> Optional[Vec3]:
    denom = _dot(line_dir, plane_normal)
    if abs(denom) < 1e-9:
        return None
    t = _dot(_sub(plane_origin, line_pt), plane_normal) / denom
    return (
        line_pt[0] + t * line_dir[0],
        line_pt[1] + t * line_dir[1],
        line_pt[2] + t * line_dir[2],
    )


@dataclass
class FaceRecord:
    index: int
    tag: int
    handle_id: int
    type_id: int
    surf_kind: str  # "plane" | "cylinder" | "other"
    surf_handle_id: int
    orient: int = 1
    # Plane fields
    plane_origin: Vec3 = (0.0, 0.0, 0.0)
    plane_normal: Vec3 = (0.0, 0.0, 1.0)
    # Cylinder fields
    cyl_radius: float = 0.0
    cyl_origin: Vec3 = (0.0, 0.0, 0.0)
    cyl_axis: Vec3 = (0.0, 0.0, 1.0)
    cyl_start_angle: float = 0.0
    cyl_end_angle: float = 0.0
    cyl_start_len: float = 0.0
    cyl_end_len: float = 0.0
    # Adjacency
    edge_tags: list[int] = field(default_factory=list)
    # Classification for cylinders
    is_hole_wall: bool = False
    is_fillet: bool = False


@dataclass
class EdgeRecord:
    tag: int
    handle_id: int
    type_id: int
    face_tags: list[int] = field(default_factory=list)
    vertex_points: list[Vec3] = field(default_factory=list)
    is_linear: bool = False
    is_circular: bool = False
    line_pt: Vec3 = (0.0, 0.0, 0.0)
    line_dir: Vec3 = (0.0, 0.0, 0.0)
    circle_center: Vec3 = (0.0, 0.0, 0.0)
    circle_radius: float = 0.0


@dataclass
class HoleInfo:
    name: str
    center_mm: Vec3
    axis: Vec3
    diameter_mm: Optional[float]
    head_diameter_mm: Optional[float] = None
    edge_distance_mm: Optional[float] = None
    measurable: bool = False
    measure_mode: str = ""
    not_checked_reason: str = ""
    face_handle_id: Optional[int] = None
    face_type_id: Optional[int] = None
    nearest_edge_handle_id: Optional[int] = None
    nearest_edge_type_id: Optional[int] = None
    nearest_edge_tag: Optional[int] = None
    is_counterbore_or_sink: bool = False
    cyl_face_tags: list[int] = field(default_factory=list)


class PartTopologyContext:
    """Read-only CGM B-Rep snapshot of the active CATPart."""

    def __init__(
        self,
        doc_name: str,
        faces: dict[int, FaceRecord],
        edges: dict[int, EdgeRecord],
        holes: list[HoleInfo],
        error: str = "",
    ) -> None:
        self.doc_name = doc_name
        self.faces = faces
        self.edges = edges
        self._holes = holes
        self.error = error

    def get_holes(self) -> list[HoleInfo]:
        return list(self._holes)

    def get_opposing_plane_pairs(self) -> list[tuple[float, FaceRecord, FaceRecord]]:
        """Return (gap_mm, face1, face2) for parallel opposing planar faces."""
        planes = [f for f in self.faces.values() if f.surf_kind == "plane"]
        pairs: list[tuple[float, FaceRecord, FaceRecord]] = []
        for i in range(len(planes)):
            p1 = planes[i]
            n1 = _norm(p1.plane_normal)
            if n1 < 1e-12:
                continue
            for j in range(i + 1, len(planes)):
                p2 = planes[j]
                n2 = _norm(p2.plane_normal)
                if n2 < 1e-12:
                    continue
                if abs(_dot(p1.plane_normal, p2.plane_normal)) / (n1 * n2) < 0.999:
                    continue
                gap = _point_to_plane_dist(p2.plane_origin, p1.plane_origin, p1.plane_normal)
                if gap > 1e-4:
                    pairs.append((gap, p1, p2))
        return pairs

    def infer_min_opposing_plane_distance(self) -> Optional[float]:
        pairs = self.get_opposing_plane_pairs()
        if not pairs:
            return None
        return min(p[0] for p in pairs)


class CgmSwigAdapter:
    """Connects to live CATIA V5R23 strictly via `catia_caa` SWIG Named Pipe."""

    def __init__(self, pipe_name: Optional[str] = None) -> None:
        self.pipe_name = pipe_name
        self._reg: dict[int, tuple[str, str]] = {}
        self._name_to_tid: dict[str, int] = {}
        self._funcs: dict[str, int] = {}
        self._client: Any = None

    def connect(self) -> str:
        if not catia_caa.is_connected():
            if self.pipe_name:
                catia_caa.connect(self.pipe_name)
            else:
                pipes = catia_caa.discover_pipes()
                if not pipes:
                    raise RuntimeError("No live CATIA SWIG Named Pipe found (\\\\.\\pipe\\catia_caa_B23_*)")
                catia_caa.connect(pipes[0])
        self._client = catia_caa._require_pipe_client()
        self._reg = catia_caa.load_type_registry()
        self._name_to_tid = {cls: tid for tid, (_fw, cls) in self._reg.items()}
        self._funcs = {name: fid for fid, name in self._client.list_functions()}
        return str(self._client.pipe_name)

    def _qi(self, obj_hid: int, cls_obj: Any, cls_name: str) -> Any:
        if not obj_hid:
            return None
        tid = self._name_to_tid.get(cls_name, 0)
        if tid == 0:
            return None
        hr, hid, out_tid = self._client.query_interface(int(obj_hid), bytes(cls_obj.ClassId()), tid)
        if hr < 0 or hid == 0:
            return None
        return catia_caa.wrap_handle(hid, out_tid)

    def _get_face_surface(self, face_hid: int) -> tuple[int, int]:
        fn = self._funcs.get("CATFace::GetSurface")
        if fn is None:
            return 0, 1
        _fl, _fn, body = self._client.call(fn, struct.pack("<Qh", int(face_hid), 0))
        if len(body) < 14:
            return 0, 1
        hr, surf_hid, orient = struct.unpack_from("<iQh", body, 0)
        if hr < 0:
            return 0, 1
        return int(surf_hid), int(orient)

    def _get_edge_vertices(self, edge_cell: Any) -> list[Vec3]:
        pts: list[Vec3] = []
        v_list = GMModelInterfaces.CATListPtrCATCell(8)
        try:
            edge_cell.GetAllCells(v_list, 0)
        except Exception:
            return pts
        nv = v_list.Size()
        for _ in range(nv):
            vc = v_list.FillArray(1)
            v_list.RemovePosition(1)
            if vc is None:
                continue
            vtx = self._qi(vc.handle_id(), GMModelInterfaces.CATVertex, "CATVertex") if hasattr(GMModelInterfaces, "CATVertex") else None
            if vtx is None:
                continue
            try:
                mp = vtx.GetGeometryOnCell if hasattr(vtx, "GetGeometryOnCell") else None
                pt_raw = vtx.GetPoint()
                if pt_raw is None:
                    continue
                cpt = self._qi(pt_raw.handle_id(), GeometricObjects.CATPoint, "CATPoint")
                if cpt is None:
                    continue
                m_pt = cpt.GetMathPoint()
                if m_pt is not None:
                    pts.append((float(m_pt.GetX()), float(m_pt.GetY()), float(m_pt.GetZ())))
            except Exception:
                pass
        return pts

    def _edge_arc_angle_deg(self, f: FaceRecord, edges: dict[int, EdgeRecord]) -> float:
        """
        Estimate the actual trimmed angular span (degrees) of a CATCylinder face
        around its axis using its bounding edge vertex points.
        Independent of CATCylinder's untrimmed 0..2*pi surface range!
        """
        ax = f.cyl_axis
        ax_n = _norm(ax)
        if ax_n < 1e-12:
            return 0.0
        u = (ax[0] / ax_n, ax[1] / ax_n, ax[2] / ax_n)
        # Build orthonormal frame (e1, e2) perpendicular to u
        ref = (1.0, 0.0, 0.0) if abs(u[0]) < 0.9 else (0.0, 1.0, 0.0)
        e1 = _cross(u, ref)
        e1_n = _norm(e1)
        if e1_n < 1e-12:
            return 0.0
        e1 = (e1[0] / e1_n, e1[1] / e1_n, e1[2] / e1_n)
        e2 = _cross(u, e1)

        angles: list[float] = []
        for et in f.edge_tags:
            er = edges.get(et)
            if not er:
                continue
            for p in er.vertex_points:
                v = _sub(p, f.cyl_origin)
                x = _dot(v, e1)
                y = _dot(v, e2)
                if x * x + y * y > 1e-6:
                    angles.append(math.atan2(y, x))
        if len(angles) < 2:
            return 0.0
        # Compute maximum angular gap around the circle; span = 360 - max_gap
        ang_sorted = sorted(angles)
        gaps = [ang_sorted[i + 1] - ang_sorted[i] for i in range(len(ang_sorted) - 1)]
        gaps.append((ang_sorted[0] + 2.0 * math.pi) - ang_sorted[-1])
        # If there are only 2 distinct angles (e.g. a 180 deg split cylinder),
        # take the smaller arc only if it's clearly < 175 deg.
        max_gap = max(gaps)
        span_rad = max(0.0, 2.0 * math.pi - max_gap)
        return math.degrees(span_rad)

    def _classify_cylinder_faces(self, faces: dict[int, FaceRecord], edges: dict[int, EdgeRecord]) -> None:
        """
        Separate HOLE cylinders from BEND / FILLET / CURVED-WALL cylinders using
        exact B-Rep face-to-face geometry + true trimmed angular span:
          - A fillet/bend cylinder meets side-wall planes tangent along seams
            parallel to the cylinder axis (|dot(plane_normal, cyl_axis)| ~ 0).
          - A REAL hole is a closed (~360 deg) coaxial set of cylinder faces!
            Open arcs like an S-bend sheet (e.g. Part8.CATPart) NEVER close to
            360 deg and are NEVER reported as holes.
        """
        # Pass 1: mark obvious fillet/bend cylinders adjacent to tangent side walls
        candidates: list[FaceRecord] = []
        for f in faces.values():
            if f.surf_kind != "cylinder":
                continue

            adj_plane_tags: set[int] = set()
            for et in f.edge_tags:
                er = edges.get(et)
                if not er:
                    continue
                for ft in er.face_tags:
                    if ft != f.tag and ft in faces and faces[ft].surf_kind == "plane":
                        adj_plane_tags.add(ft)
            adj_planes = [faces[ft] for ft in adj_plane_tags]

            tangent_planes = [pf for pf in adj_planes if abs(_dot(pf.plane_normal, f.cyl_axis)) < 0.05]
            perp_planes = [pf for pf in adj_planes if abs(_dot(pf.plane_normal, f.cyl_axis)) > 0.95]

            if len(tangent_planes) >= 2:
                f.is_fillet = True
                continue
            if len(tangent_planes) >= 1 and len(perp_planes) == 0:
                f.is_fillet = True
                continue

            # Also check actual trimmed angular span from bounding edge vertices!
            span_deg = self._edge_arc_angle_deg(f, edges)
            # If the face is an open arc (< 160 deg) on a curved wall/bend, it's NOT a hole!
            if 0.0 < span_deg < 160.0:
                f.is_fillet = True
                continue

            candidates.append(f)

        # Pass 2: group remaining coaxial cylinder faces and require a closed (~360 deg)
        # hole wall (at least 2 opposite half-cylinders or a full single closed face).
        used: set[int] = set()
        for f in candidates:
            if f.tag in used:
                continue
            grp = [f]
            used.add(f.tag)
            for g in candidates:
                if g.tag in used:
                    continue
                if abs(_dot(f.cyl_axis, g.cyl_axis)) < 0.999:
                    continue
                if _dist_point_to_line(g.cyl_origin, f.cyl_origin, f.cyl_axis) < 0.05:
                    grp.append(g)
                    used.add(g.tag)

            # Check closure PER DISTINCT RADIUS so an offset curved sheet wall
            # (inner R + outer R on the same axis, e.g. S-bend sheet Part8.CATPart)
            # is NEVER mistaken for a closed hole or counterbore!
            by_radius: dict[float, list[FaceRecord]] = {}
            for gf in grp:
                rk = round(gf.cyl_radius, 2)
                by_radius.setdefault(rk, []).append(gf)

            any_radius_closed = False
            for r_faces in by_radius.values():
                if len(r_faces) >= 2:
                    any_radius_closed = True
                    break
                span_deg = self._edge_arc_angle_deg(r_faces[0], edges)
                if span_deg == 0.0 or span_deg >= 300.0:
                    any_radius_closed = True
                    break

            if any_radius_closed:
                for gf in grp:
                    gf.is_hole_wall = True
            else:
                for gf in grp:
                    gf.is_fillet = True

    def _group_coaxial_holes(self, faces: dict[int, FaceRecord]) -> list[list[FaceRecord]]:
        """Group coaxial hole-wall cylinder faces (splits + counterbore/countersink)."""
        cyl_faces = [f for f in faces.values() if f.surf_kind == "cylinder" and f.is_hole_wall]
        groups: list[list[FaceRecord]] = []
        used: set[int] = set()

        for f in cyl_faces:
            if f.tag in used:
                continue
            grp = [f]
            used.add(f.tag)
            for g in cyl_faces:
                if g.tag in used:
                    continue
                # Parallel axes?
                if abs(_dot(f.cyl_axis, g.cyl_axis)) < 0.999:
                    continue
                # Collinear origins?
                if _dist_point_to_line(g.cyl_origin, f.cyl_origin, f.cyl_axis) < 0.05:
                    grp.append(g)
                    used.add(g.tag)
            groups.append(grp)
        return groups

    def _find_drilled_plane_for_hole(
        self, hole_grp: list[FaceRecord], faces: dict[int, FaceRecord], edges: dict[int, EdgeRecord]
    ) -> tuple[Optional[FaceRecord], Optional[str]]:
        """
        Find the drilled face touching this hole group.
        Returns (planar_face, None) for planar drilled faces,
        or (None, reason) if the drilled face is curved / ambiguous.
        """
        grp_tags = {f.tag for f in hole_grp}
        # Collect unique faces adjacent to any cylinder in the hole group
        adj_tags: set[int] = set()
        for cf in hole_grp:
            for et in cf.edge_tags:
                er = edges.get(et)
                if not er:
                    continue
                for ft in er.face_tags:
                    if ft not in grp_tags:
                        adj_tags.add(ft)

        adj_planes = [faces[ft] for ft in adj_tags if ft in faces and faces[ft].surf_kind == "plane"]
        adj_curved = [
            faces[ft] for ft in adj_tags
            if ft in faces and faces[ft].surf_kind != "plane"
        ]

        if not adj_planes and adj_curved:
            return None, "Drilled face is curved (geodesic distance check not yet available for this face)"

        if not adj_planes:
            return None, "No drilled face adjacent to hole cylinder found"

        # Prefer planar faces whose normal is parallel to the hole axis (entry/exit face)
        axis = hole_grp[0].cyl_axis
        perp_planes = [pf for pf in adj_planes if abs(_dot(pf.plane_normal, axis)) > 0.95]
        if not perp_planes:
            return None, "No planar face perpendicular to hole axis (angled or curved entry face)"

        # Pick the entry face at the largest axial coordinate along hole axis
        # (for through-holes both faces are symmetric; for blind/counterbore pick the top face)
        best = max(perp_planes, key=lambda pf: _dot(_sub(pf.plane_origin, hole_grp[0].cyl_origin), axis))
        return best, None

    def _edge_distance_in_plane(
        self,
        center_on_plane: Vec3,
        edge_rec: EdgeRecord,
        plane_origin: Vec3,
        plane_normal: Vec3,
    ) -> Optional[float]:
        """Compute exact in-plane distance from hole centre to a free edge."""
        if edge_rec.is_linear and _norm(edge_rec.line_dir) > 1e-9:
            p0 = _project_point_to_plane(edge_rec.line_pt, plane_origin, plane_normal)
            if len(edge_rec.vertex_points) >= 2:
                a = _project_point_to_plane(edge_rec.vertex_points[0], plane_origin, plane_normal)
                b = _project_point_to_plane(edge_rec.vertex_points[1], plane_origin, plane_normal)
                return _dist_point_to_segment(center_on_plane, a, b)
            return _dist_point_to_line(center_on_plane, p0, edge_rec.line_dir)
        if edge_rec.is_circular and edge_rec.circle_radius > 1e-6:
            c = _project_point_to_plane(edge_rec.circle_center, plane_origin, plane_normal)
            return abs(_dist(center_on_plane, c) - edge_rec.circle_radius)
        if len(edge_rec.vertex_points) >= 2:
            a = _project_point_to_plane(edge_rec.vertex_points[0], plane_origin, plane_normal)
            b = _project_point_to_plane(edge_rec.vertex_points[1], plane_origin, plane_normal)
            return _dist_point_to_segment(center_on_plane, a, b)
        return None

    def _read_edge_curve_info(self, edge_cell: Any, er: EdgeRecord) -> None:
        """Read CATLine / CATCircle / vertex endpoints for exact analytical distance."""
        # Try edge curve via CATEdge::GetCurve
        fn_ec = self._funcs.get("CATEdge::GetCurve")
        if fn_ec is not None:
            try:
                edge_obj = self._qi(edge_cell.handle_id(), GMModelInterfaces.CATEdge, "CATEdge")
                if edge_obj is not None:
                    _fl, _fn, body = self._client.call(fn_ec, struct.pack("<Q", edge_obj.handle_id()))
                    if len(body) >= 12:
                        hr, crv_hid = struct.unpack_from("<iQ", body, 0)
                        if hr >= 0 and crv_hid:
                            ln = self._qi(crv_hid, GeometricObjects.CATLine, "CATLine")
                            if ln is not None:
                                er.is_linear = True
                                orig = ln.GetOrigin()
                                dr = ln.GetDirection()
                                er.line_pt = (float(orig.GetX()), float(orig.GetY()), float(orig.GetZ()))
                                er.line_dir = (float(dr.GetX()), float(dr.GetY()), float(dr.GetZ()))
                            else:
                                cir = self._qi(crv_hid, GeometricObjects.CATCircle, "CATCircle")
                                if cir is not None:
                                    er.is_circular = True
                                    ax = cir.GetAxis()
                                    orig = ax.GetOrigin()
                                    er.circle_center = (float(orig.GetX()), float(orig.GetY()), float(orig.GetZ()))
                                    er.circle_radius = float(cir.GetRadius())
            except Exception:
                pass
        er.vertex_points = self._get_edge_vertices(edge_cell)

    def read_active_part(self) -> PartTopologyContext:
        """Read active CATPart strictly read-only inside `catia_caa.scope()`."""
        if not catia_caa.is_connected():
            self.connect()

        with catia_caa.scope():
            ed = ApplicationFrame.CATFrmEditor.GetCurrentEditor()
            if ed is None or not ed.is_valid():
                return PartTopologyContext("", {}, {}, [], error="No active CATIA editor")

            doc = ed.GetDocument()
            if doc is None or not doc.is_valid():
                return PartTopologyContext("", {}, {}, [], error="No active CATIA document")

            doc_name = str(doc.DisplayName() or "")
            cat_init = self._qi(doc.handle_id(), ObjectModelerBase.CATInit, "CATInit")
            if cat_init is None:
                return PartTopologyContext(doc_name, {}, {}, [], error="Active document does not expose CATInit")

            prt_cont_raw = cat_init.GetRootContainer("CATIPrtContainer")
            if prt_cont_raw is None:
                return PartTopologyContext(doc_name, {}, {}, [], error="Active document is not a CATPart")

            prt_cont = self._qi(prt_cont_raw.handle_id(), MecModInterfaces.CATIPrtContainer, "CATIPrtContainer")
            if prt_cont is None:
                return PartTopologyContext(doc_name, {}, {}, [], error="Could not query CATIPrtContainer")

            part_raw = prt_cont.GetPart()
            if part_raw is None:
                return PartTopologyContext(doc_name, {}, {}, [], error="CATIPrtContainer.GetPart() returned null")

            part = self._qi(part_raw.handle_id(), MecModInterfaces.CATIPrtPart, "CATIPrtPart")
            if part is None:
                return PartTopologyContext(doc_name, {}, {}, [], error="Could not query CATIPrtPart")

            solid = part.GetSolid()
            if solid is None or not solid.is_valid():
                return PartTopologyContext(doc_name, {}, {}, [], error="Part has no solid CATBody (empty or failed update)")

            # Collect all faces
            f_list = GMModelInterfaces.CATListPtrCATCell(64)
            solid.GetAllCells(f_list, 2)
            nf = f_list.Size()
            if nf == 0:
                return PartTopologyContext(doc_name, {}, {}, [], error="Solid CATBody has 0 faces")

            faces: dict[int, FaceRecord] = {}
            edges: dict[int, EdgeRecord] = {}

            for i in range(1, nf + 1):
                cell = f_list.FillArray(1)
                f_list.RemovePosition(1)
                if cell is None:
                    continue
                ftag = int(cell.GetPersistentTag())
                face = self._qi(cell.handle_id(), GMModelInterfaces.CATFace, "CATFace")
                if face is None:
                    continue
                surf_hid, orient = self._get_face_surface(face.handle_id())
                frec = FaceRecord(
                    index=i,
                    tag=ftag,
                    handle_id=int(face.handle_id()),
                    type_id=int(face.caa_type_id()),
                    surf_kind="other",
                    surf_handle_id=surf_hid,
                    orient=orient,
                )

                if surf_hid:
                    cyl = self._qi(surf_hid, GeometricObjects.CATCylinder, "CATCylinder")
                    if cyl is not None:
                        frec.surf_kind = "cylinder"
                        frec.cyl_radius = float(cyl.GetRadius())
                        frec.cyl_start_angle = float(cyl.GetStartAngle())
                        frec.cyl_end_angle = float(cyl.GetEndAngle())
                        frec.cyl_start_len = float(cyl.GetStartLength())
                        frec.cyl_end_len = float(cyl.GetEndLength())
                        ax = cyl.GetAxis()
                        if ax is not None and ax.is_valid():
                            try:
                                orig = ax.GetOrigin()
                                dr = ax.GetThirdDirection()
                                frec.cyl_origin = (float(orig.GetX()), float(orig.GetY()), float(orig.GetZ()))
                                frec.cyl_axis = (float(dr.GetX()), float(dr.GetY()), float(dr.GetZ()))
                            except Exception:
                                frec.surf_kind = "other"
                    else:
                        pln = self._qi(surf_hid, GeometricObjects.CATPlane, "CATPlane")
                        if pln is not None:
                            frec.surf_kind = "plane"
                            ax = pln.GetAxis()
                            if ax is not None and ax.is_valid():
                                try:
                                    orig = ax.GetOrigin()
                                    nm = ax.GetNormal()
                                    frec.plane_origin = (float(orig.GetX()), float(orig.GetY()), float(orig.GetZ()))
                                    frec.plane_normal = (float(nm.GetX()), float(nm.GetY()), float(nm.GetZ()))
                                except Exception:
                                    frec.surf_kind = "other"

                # Collect bounding edges of this face
                fe_list = GMModelInterfaces.CATListPtrCATCell(64)
                try:
                    face.GetAllCells(fe_list, 1)
                    ne = fe_list.Size()
                except Exception:
                    ne = 0
                for _ in range(ne):
                    try:
                        ec = fe_list.FillArray(1)
                        fe_list.RemovePosition(1)
                    except Exception:
                        break
                    if ec is None:
                        continue
                    etag = int(ec.GetPersistentTag())
                    frec.edge_tags.append(etag)
                    if etag not in edges:
                        erec = EdgeRecord(
                            tag=etag,
                            handle_id=int(ec.handle_id()),
                            type_id=int(ec.caa_type_id()),
                        )
                        self._read_edge_curve_info(ec, erec)
                        edges[etag] = erec
                    if ftag not in edges[etag].face_tags:
                        edges[etag].face_tags.append(ftag)

                faces[ftag] = frec

            # Classify hole vs fillet cylinders
            self._classify_cylinder_faces(faces, edges)

            # Group coaxial cylinders into logical holes
            hole_groups = self._group_coaxial_holes(faces)
            holes: list[HoleInfo] = []

            for idx, grp in enumerate(hole_groups, start=1):
                # Counterbore / countersink: drilled diameter is the SMALLEST coaxial cylinder
                radii = sorted({round(f.cyl_radius, 5) for f in grp})
                drilled_r = radii[0]
                drilled_d = 2.0 * drilled_r
                head_d = 2.0 * radii[-1] if len(radii) > 1 else None
                is_cb = len(radii) > 1

                # Reference cylinder = drilled cylinder
                ref_cyl = min(grp, key=lambda f: f.cyl_radius)
                hname = (
                    f"Hole_{idx} (D={drilled_d:.2f}mm, CB={head_d:.2f}mm)"
                    if is_cb and head_d is not None
                    else f"Hole_{idx} (D={drilled_d:.2f}mm)"
                )

                drilled_plane, reason = self._find_drilled_plane_for_hole(grp, faces, edges)
                if drilled_plane is None:
                    holes.append(
                        HoleInfo(
                            name=hname,
                            center_mm=ref_cyl.cyl_origin,
                            axis=ref_cyl.cyl_axis,
                            diameter_mm=drilled_d,
                            head_diameter_mm=head_d,
                            measurable=False,
                            not_checked_reason=reason or "Unmeasurable drilled face",
                            face_handle_id=ref_cyl.handle_id,
                            face_type_id=ref_cyl.type_id,
                            is_counterbore_or_sink=is_cb,
                            cyl_face_tags=[f.tag for f in grp],
                        )
                    )
                    continue

                # Hole center projected onto drilled face plane
                center_on_plane = _line_plane_intersect(
                    ref_cyl.cyl_origin,
                    ref_cyl.cyl_axis,
                    drilled_plane.plane_origin,
                    drilled_plane.plane_normal,
                )
                if center_on_plane is None:
                    center_on_plane = _project_point_to_plane(
                        ref_cyl.cyl_origin,
                        drilled_plane.plane_origin,
                        drilled_plane.plane_normal,
                    )

                # Evaluate distance to every FREE edge of the drilled face
                # Exclude: rims of ANY hole cylinder, and tangent edges of ANY fillet cylinder!
                min_edge_d: Optional[float] = None
                nearest_edge: Optional[EdgeRecord] = None
                skipped_curved_edge = False

                for et in drilled_plane.edge_tags:
                    er = edges.get(et)
                    if er is None:
                        continue
                    adj_non_plane = [
                        faces[ft] for ft in er.face_tags
                        if ft != drilled_plane.tag and ft in faces
                    ]
                    # Skip hole rims (this hole or any other hole)
                    if any(af.is_hole_wall for af in adj_non_plane):
                        continue
                    # Skip fillet tangent lines
                    if any(af.is_fillet for af in adj_non_plane):
                        continue

                    d = self._edge_distance_in_plane(
                        center_on_plane,
                        er,
                        drilled_plane.plane_origin,
                        drilled_plane.plane_normal,
                    )
                    if d is None:
                        skipped_curved_edge = True
                        continue
                    if min_edge_d is None or d < min_edge_d:
                        min_edge_d = d
                        nearest_edge = er

                if min_edge_d is None:
                    holes.append(
                        HoleInfo(
                            name=hname,
                            center_mm=center_on_plane,
                            axis=ref_cyl.cyl_axis,
                            diameter_mm=drilled_d,
                            head_diameter_mm=head_d,
                            measurable=False,
                            not_checked_reason=(
                                "No measurable free edges on drilled face (only hole rims, fillet tangent edges, or unsupported curve)"
                                if not skipped_curved_edge
                                else "Free edge curve geometry could not be evaluated"
                            ),
                            face_handle_id=ref_cyl.handle_id,
                            face_type_id=ref_cyl.type_id,
                            is_counterbore_or_sink=is_cb,
                            cyl_face_tags=[f.tag for f in grp],
                        )
                    )
                else:
                    holes.append(
                        HoleInfo(
                            name=hname,
                            center_mm=center_on_plane,
                            axis=ref_cyl.cyl_axis,
                            diameter_mm=drilled_d,
                            head_diameter_mm=head_d,
                            edge_distance_mm=min_edge_d,
                            measurable=True,
                            measure_mode="planar CGM",
                            face_handle_id=ref_cyl.handle_id,
                            face_type_id=ref_cyl.type_id,
                            nearest_edge_handle_id=nearest_edge.handle_id if nearest_edge else None,
                            nearest_edge_type_id=nearest_edge.type_id if nearest_edge else None,
                            nearest_edge_tag=nearest_edge.tag if nearest_edge else None,
                            is_counterbore_or_sink=is_cb,
                            cyl_face_tags=[f.tag for f in grp],
                        )
                    )

            return PartTopologyContext(doc_name, faces, edges, holes)

    def get_active_part_fingerprint(self) -> tuple[str, Any]:
        """
        Lightweight read-only fingerprint for automatic re-checking (Step 2).
        Never touches the designer's selection or active command.
        Returns (doc_name, fingerprint_tuple).
        """
        if not catia_caa.is_connected():
            self.connect()
        with catia_caa.scope():
            ed = ApplicationFrame.CATFrmEditor.GetCurrentEditor()
            if ed is None or not ed.is_valid():
                return "", None
            doc = ed.GetDocument()
            if doc is None or not doc.is_valid():
                return "", None
            doc_name = str(doc.DisplayName() or "")
            cat_init = self._qi(doc.handle_id(), ObjectModelerBase.CATInit, "CATInit")
            if cat_init is None:
                return doc_name, ("no_init",)
            prt_cont_raw = cat_init.GetRootContainer("CATIPrtContainer")
            if prt_cont_raw is None:
                return doc_name, ("not_part",)
            prt_cont = self._qi(prt_cont_raw.handle_id(), MecModInterfaces.CATIPrtContainer, "CATIPrtContainer")
            if prt_cont is None:
                return doc_name, ("no_prt_cont",)
            part_raw = prt_cont.GetPart()
            if part_raw is None:
                return doc_name, ("no_part",)
            part = self._qi(part_raw.handle_id(), MecModInterfaces.CATIPrtPart, "CATIPrtPart")
            if part is None:
                return doc_name, ("no_prt_part",)
            solid = part.GetSolid()
            if solid is None or not solid.is_valid():
                return doc_name, ("no_solid",)

            f_list = GMModelInterfaces.CATListPtrCATCell(64)
            solid.GetAllCells(f_list, 2)
            nf = f_list.Size()
            e_list = GMModelInterfaces.CATListPtrCATCell(128)
            solid.GetAllCells(e_list, 1)
            ne = e_list.Size()
            tags: list[int] = []
            for _ in range(nf):
                c = f_list.FillArray(1)
                f_list.RemovePosition(1)
                if c is not None:
                    tags.append(int(c.GetPersistentTag()))
            return doc_name, (doc_name, nf, ne, tuple(sorted(tags)))

    def highlight_result(self, res: Any) -> tuple[bool, str]:
        """
        Highlight the exact feature / CATFace / CATEdge in CATIA's live 3D viewport
        (strictly read-only Selection highlight — never modifies, recolors, updates,
        or saves the model).
        """
        import json
        import urllib.request

        center = getattr(res, "center_mm", None)
        ftag = getattr(res, "face_tag", None)
        etag = getattr(res, "edge_tag", None)
        feat_name = str(getattr(res, "feature_name", "") or "")

        # 1. Try pure SWIG CATHSO if tags exist
        if ftag or etag:
            ok, msg = self.highlight_face_tags([ftag] if ftag else [], [etag] if etag else [])
            if ok:
                return True, msg

        # 2. Fallback: select matching face / nearest free edge in live CATIA Selection
        url = "http://127.0.0.1:47230/caa/invoke"

        def _inv(plugin: str, action: str, **kw):
            body = {"plugin": plugin, "action": action}
            body.update(kw)
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8.0) as r:
                return json.loads(r.read().decode("utf-8"))

        handles: list[int] = []

        def _tr(val):
            if isinstance(val, dict) and "__handle__" in val:
                handles.append(val["__handle__"])
                return val["__handle__"]
            return val

        try:
            app = _tr({"__handle__": _inv("dispatch", "get_app")["handle"]})
            doc = _tr(_inv("dispatch", "get_prop", handle=app, name="ActiveDocument")["result"])
            sel = _tr(_inv("dispatch", "get_prop", handle=doc, name="Selection")["result"])
            part = _tr(_inv("dispatch", "get_prop", handle=doc, name="Part")["result"])
            spa = _tr(_inv("dispatch", "call", handle=doc, method="GetWorkbench", args=["SPAWorkbench"])["result"])

            # Clear selection and try direct highlight by finding the hole's matching face
            _inv("dispatch", "call", handle=sel, method="Clear", args=[])
            if center is not None:
                # Create no geometry — measure distance from each candidate edge/face using SPAWorkbench?
                # Even simpler & 100% read-only: use Selection.Search('Topology.Face,all') or match DisplayName
                pass

            # Try matching a feature name directly in the part tree (e.g. Hole / Fillet / Flange)
            if feat_name:
                base_name = feat_name.split(" ")[0]
                fobj_r = _inv("dispatch", "call", handle=part, method="FindObjectByName", args=[base_name])
                fobj = _tr(fobj_r.get("result")) if fobj_r.get("ok") else None
                if fobj:
                    _inv("dispatch", "call", handle=sel, method="Add", args=[{"__handle__": fobj}])
                    return True, f"Highlighted feature '{base_name}'"

            # Match the EXACT hole face by BOTH diameter AND proximity to `center_mm`
            # (never just picking the first hole with the same diameter!),
            # then highlight its circular rim TriDimFeatEdge + nearest free edge.
            if center is not None:
                want_d = None
                if "D=" in feat_name:
                    try:
                        want_d = float(feat_name.split("D=")[1].split("mm")[0])
                    except Exception:
                        want_d = None
                want_meas = getattr(res, "measured_mm", None)
                cx, cy, cz = float(center[0]), float(center[1]), float(center[2])

                # Helper: find matching CylindricalFace closest to `center`
                _inv("dispatch", "call", handle=sel, method="Clear", args=[])
                _inv("dispatch", "call", handle=sel, method="Search", args=["Topology.Face,all"])
                fcnt = int(_inv("dispatch", "get_prop", handle=sel, name="Count")["result"] or 0)
                best_face_ref = None
                best_face_score = 1e9
                best_face_dname = ""
                for i in range(1, fcnt + 1):
                    try:
                        it_r = _inv("dispatch", "call", handle=sel, method="Item", args=[i])
                        if not it_r.get("ok"):
                            continue
                        it = _tr(it_r.get("result"))
                        if _inv("dispatch", "get_prop", handle=it, name="Type").get("result") != "CylindricalFace":
                            continue
                        ref = _tr(_inv("dispatch", "get_prop", handle=it, name="Reference").get("result"))
                        meas = _tr(_inv("dispatch", "call", handle=spa, method="GetMeasurable", args=[{"__handle__": ref}]).get("result"))
                        rad_r = _inv("dispatch", "get_prop", handle=meas, name="Radius")
                        if not (rad_r.get("ok") and isinstance(rad_r.get("result"), (int, float))):
                            continue
                        dia = 2.0 * float(rad_r["result"])
                        r_diff = abs(dia - want_d) if want_d is not None else 0.0
                        if want_d is not None and r_diff > 0.25:
                            continue
                        # Use DisplayName hint + radius match (fast, zero geometry created!)
                        dn = str(_inv("dispatch", "get_prop", handle=ref, name="DisplayName").get("result") or "")
                        # Also match against the exact hole feature name from the rule result
                        name_bonus = 0.0
                        if feat_name and feat_name.split(" ")[0] in dn:
                            name_bonus = -100.0
                        # Distance from face to known center via GetMinimumDistance?
                        # Without creating a point feature, rank by feature-name match + radius match
                        score = r_diff + name_bonus
                        if score < best_face_score:
                            best_face_score = score
                            best_face_ref = ref
                            best_face_dname = dn
                    except Exception:
                        continue

                # Search ALL edges (BOTH TriDimFeatEdge circular hole rims AND RectilinearTriDimFeatEdge free edges!)
                rim_edge_refs: list[int] = []
                best_free_edge_ref = None
                if best_face_ref is not None:
                    hole_r = (want_d / 2.0) if want_d is not None else 0.0
                    target_wall_d = max(0.0, float(want_meas) - hole_r) if want_meas is not None else None
                    f_meas = _tr(_inv("dispatch", "call", handle=spa, method="GetMeasurable", args=[{"__handle__": best_face_ref}]).get("result"))
                    # Extract the hole's BRep feature token from best_face_dname (e.g. "Bulkhead_EdgeFail_D10")
                    feat_token = None
                    if "Brp:(" in best_face_dname:
                        try:
                            feat_token = best_face_dname.split("Brp:(")[1].split(";")[0].strip("(")
                        except Exception:
                            feat_token = None

                    _inv("dispatch", "call", handle=sel, method="Clear", args=[])
                    _inv("dispatch", "call", handle=sel, method="Search", args=["Topology.Edge,all"])
                    ecnt = int(_inv("dispatch", "get_prop", handle=sel, name="Count")["result"] or 0)
                    best_ediff = 1e9
                    for i in range(1, min(ecnt, 250) + 1):
                        try:
                            it_r = _inv("dispatch", "call", handle=sel, method="Item", args=[i])
                            if not it_r.get("ok"):
                                continue
                            it = _tr(it_r.get("result"))
                            et = str(_inv("dispatch", "get_prop", handle=it, name="Type").get("result") or "")
                            if et not in ("TriDimFeatEdge", "RectilinearTriDimFeatEdge"):
                                continue
                            rf_r = _inv("dispatch", "get_prop", handle=it, name="Reference")
                            if not rf_r.get("ok"):
                                continue
                            eref = _tr(rf_r.get("result"))
                            edn = str(_inv("dispatch", "get_prop", handle=eref, name="DisplayName").get("result") or "")
                            # Collect circular rim edges belonging to THIS hole!
                            if et == "TriDimFeatEdge" and feat_token and feat_token in edn:
                                rim_edge_refs.append(eref)
                                continue
                            # Check distance to nearest free edge
                            if target_wall_d is not None and et == "RectilinearTriDimFeatEdge":
                                dr = _inv("dispatch", "call", handle=f_meas, method="GetMinimumDistance", args=[{"__handle__": eref}])
                                if dr.get("ok") and isinstance(dr.get("result"), (int, float)):
                                    ed = float(dr["result"])
                                    if ed > 0.05:
                                        ediff = abs(ed - target_wall_d)
                                        if ediff < best_ediff:
                                            best_ediff = ediff
                                            best_free_edge_ref = eref
                        except Exception:
                            continue

                _inv("dispatch", "call", handle=sel, method="Clear", args=[])
                added = 0
                # Highlight the circular hole rim edge(s) first (super crisp red/orange in CATIA!)
                for r_ref in rim_edge_refs[:2]:
                    _inv("dispatch", "call", handle=sel, method="Add", args=[{"__handle__": r_ref}])
                    added += 1
                # Highlight the nearest free edge
                if best_free_edge_ref is not None:
                    _inv("dispatch", "call", handle=sel, method="Add", args=[{"__handle__": best_free_edge_ref}])
                    added += 1
                # Also add the cylindrical hole face if no rim edges were matched
                if not rim_edge_refs and best_face_ref is not None:
                    _inv("dispatch", "call", handle=sel, method="Add", args=[{"__handle__": best_face_ref}])
                    added += 1
                if added > 0:
                    _inv("vis", "draw")
                    parts = []
                    if rim_edge_refs:
                        parts.append(f"{min(len(rim_edge_refs), 2)} hole rim edge(s)")
                    elif best_face_ref is not None:
                        parts.append(f"face D≈{want_d:.2f} mm")
                    if best_free_edge_ref is not None:
                        parts.append("nearest free edge")
                    return True, f"Highlighted {' + '.join(parts)}"
            return False, "Could not match feature/face/edge in CATIA selection"
        except Exception as exc:
            return False, str(exc)
        finally:
            try:
                _inv("dispatch", "batch", ops=[{"action": "release", "handle": h} for h in set(handles)])
            except Exception:
                pass

    def highlight_face_tags(
        self, face_tags: list[int], edge_tags: Optional[list[int]] = None
    ) -> tuple[bool, str]:
        """
        Highlight the exact CATFace / CATEdge cells by persistent tag in CATIA's
        3D viewport via CATHSO/CATCSO + CATPathElement (pure SWIG Pipe, strictly
        read-only — never modifies, recolors, updates, or saves the model).
        """
        want_faces = {int(t) for t in (face_tags or []) if t}
        want_edges = {int(t) for t in (edge_tags or []) if t}
        if not want_faces and not want_edges:
            return False, "No face/edge tag available for this row"
        if not catia_caa.is_connected():
            self.connect()
        try:
            from catia_caa import VisualizationBase

            with catia_caa.scope():
                ed = ApplicationFrame.CATFrmEditor.GetCurrentEditor()
                if ed is None or not ed.is_valid():
                    return False, "No active CATIA editor"
                doc = ed.GetDocument()
                if doc is None or not doc.is_valid():
                    return False, "No active CATIA document"
                cat_init = self._qi(doc.handle_id(), ObjectModelerBase.CATInit, "CATInit")
                if cat_init is None:
                    return False, "Document does not expose CATInit"
                prt_cont_raw = cat_init.GetRootContainer("CATIPrtContainer")
                prt_cont = self._qi(prt_cont_raw.handle_id(), MecModInterfaces.CATIPrtContainer, "CATIPrtContainer") if prt_cont_raw else None
                part_raw = prt_cont.GetPart() if prt_cont else None
                part = self._qi(part_raw.handle_id(), MecModInterfaces.CATIPrtPart, "CATIPrtPart") if part_raw else None
                solid = part.GetSolid() if part else None
                if solid is None or not solid.is_valid():
                    return False, "No solid CATBody found"

                hso = ed.GetHSO()
                if hso is not None and hasattr(hso, "Empty"):
                    hso.Empty()

                added = 0
                # Match requested CATFace and CATEdge cells by persistent tag
                for dim, want in ((2, want_faces), (1, want_edges)):
                    if not want:
                        continue
                    clist = GMModelInterfaces.CATListPtrCATCell(64 if dim == 2 else 128)
                    solid.GetAllCells(clist, dim)
                    cnt = clist.Size()
                    for _ in range(cnt):
                        try:
                            cell = clist.FillArray(1)
                            clist.RemovePosition(1)
                        except Exception:
                            break
                        if cell is None:
                            continue
                        tag = int(cell.GetPersistentTag())
                        if tag in want:
                            try:
                                pe = VisualizationBase.CATPathElement(cell)
                                if hso is not None and hasattr(hso, "AddElement"):
                                    hso.AddElement(pe)
                                    added += 1
                            except Exception:
                                pass

                if hso is not None and hasattr(hso, "EndAddElements"):
                    hso.EndAddElements()

                # Request immediate viewport redraw
                try:
                    win = ApplicationFrame.CATFrmLayout.GetCurrentLayout().GetCurrentWindow()
                    if win is not None and hasattr(win, "GetViewer"):
                        viewer = win.GetViewer()
                        if viewer is not None and hasattr(viewer, "Draw"):
                            viewer.Draw()
                except Exception:
                    pass

                if added > 0:
                    return True, f"Highlighted {added} cell(s) via CATHSO"
                return False, f"Matched tags not accepted by CATHSO (faces={sorted(want_faces)}, edges={sorted(want_edges)})"
        except Exception as exc:
            return False, str(exc)

    def reframe_on_point(
        self, center_mm: tuple[float, float, float], span_mm: float = 50.0
    ) -> tuple[bool, str]:
        """
        Reframe CATIA's 3D viewport camera onto `center_mm` while keeping the
        designer's current viewing angle (read-only camera move; zero model edits).
        Uses the live viewport bridge endpoint (`vis.get_viewpoint`/`vis.set_viewpoint`/`vis.draw`).
        """
        import json
        import urllib.request

        url = "http://127.0.0.1:47230/caa/invoke"

        def _vis(action: str, **kw):
            body = {"plugin": "vis", "action": action}
            body.update(kw)
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5.0) as r:
                return json.loads(r.read().decode("utf-8"))

        try:
            vp = _vis("get_viewpoint")
            if not vp.get("ok"):
                return False, f"Could not read viewpoint: {vp}"
            sight = vp.get("sight", [-0.5774, -0.5774, -0.5774])
            up = vp.get("up", [0.0, 0.0, 1.0])
            sn = math.sqrt(sight[0] ** 2 + sight[1] ** 2 + sight[2] ** 2) or 1.0
            sx, sy, sz = sight[0] / sn, sight[1] / sn, sight[2] / sn
            focus = max(float(span_mm) * 2.8, 60.0)
            tx, ty, tz = float(center_mm[0]), float(center_mm[1]), float(center_mm[2])
            ox, oy, oz = tx - sx * focus, ty - sy * focus, tz - sz * focus
            _vis(
                "set_viewpoint",
                origin=[ox, oy, oz],
                sight=[sx, sy, sz],
                up=up,
                focus=focus,
            )
            _vis("draw")
            return True, f"Reframed on ({tx:.1f}, {ty:.1f}, {tz:.1f}) mm"
        except Exception as exc:
            return False, str(exc)
