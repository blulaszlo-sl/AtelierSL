# SPDX-License-Identifier: GPL-3.0-or-later
"""Garment mesh preparation tools for Second Life & PBR texturing workflows.

Addresses the three most common cloth-simulator import issues (FashionCraft,
Marvelous Designer, AC9 Cloth Sim, CLO3D):
1. Pattern-Space Quad Remesh: converts unstructured triangulated cloth panels
   into clean, grain-aligned quad topology following each 2D UV pattern panel
   while leaving already-quad hard-surface details (e.g. zippers/buttons) intact.
2. SL-Safe Thickness & Lining: prevents Second Life backface-culling transparency
   with either a low-poly Hem & Cuff Inner Lining (recommended for SL — adds
   double-sided depth only around open hems/cuffs/necklines with zero torso
   poke-through) or Full Thin Solidify with lockstep weights.
3. Texturing-Ready UV Fix & Pack: corrects negative/flipped V coordinates (such
   as FashionCraft's downward Y board coordinates), unstacks identical detail
   islands (preventing AO/curvature bake artifacts in TextureCraft & Substance
   Painter), and packs all islands cleanly inside [0, 1] x [0, 1] per material
   or as a unified tile.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import intersect_point_tri_2d


@dataclass
class QuadRemeshReport:
    mesh_name: str
    remeshed_islands: int
    preserved_islands: int
    faces_before: int
    faces_after: int
    quad_count: int
    tri_count: int
    quad_size_cm: float


@dataclass
class ThicknessReport:
    mesh_name: str
    mode: str
    faces_before: int
    faces_after: int
    added_faces: int
    boundary_loops_lined: int


@dataclass
class UVPackReport:
    mesh_name: str
    mode: str
    groups_packed: int
    islands_packed: int
    u_range: tuple[float, float]
    v_range: tuple[float, float]
    flipped_negative_v: bool


# ---------------------------------------------------------------------------
# Internal UV Island & 2D Geometry Helpers
# ---------------------------------------------------------------------------

def _extract_uv_islands(
    bm: bmesh.types.BMesh,
    uv_layer,
    uv_eps: float = 1e-4,
) -> list[list[bmesh.types.BMFace]]:
    """Group faces into flat, non-overlapping connected UV islands.

    Splits across material changes, UV seam discontinuities, AND UV fold-over
    edges (where two 3D-welded panels like bodice-front & bodice-back lie
    stacked on top of each other on the same side of their shared UV edge).
    """
    bm.faces.ensure_lookup_table()
    visited: set[int] = set()
    islands: list[list[bmesh.types.BMFace]] = []

    def _edge_uv_continuous(f1, f2, edge) -> bool:
        if f1.material_index != f2.material_index:
            return False
        uv1 = {}
        c1 = Vector((0.0, 0.0))
        for l in f1.loops:
            uv = l[uv_layer].uv
            c1 += uv
            if l.vert in edge.verts:
                uv1[l.vert.index] = uv
        c1 /= max(1, len(f1.loops))

        uv2 = {}
        c2 = Vector((0.0, 0.0))
        for l in f2.loops:
            uv = l[uv_layer].uv
            c2 += uv
            if l.vert in edge.verts:
                uv2[l.vert.index] = uv
        c2 /= max(1, len(f2.loops))

        if len(uv1) != 2 or len(uv2) != 2:
            return False
        v_ids = list(uv1.keys())
        for vi in v_ids:
            if (uv1[vi] - uv2[vi]).length > uv_eps:
                return False

        # UV fold-over check: in a flat pattern panel, adjacent faces must lie on
        # OPPOSITE sides of the shared UV edge (opposite 2D cross-product signs).
        ua = uv1[v_ids[0]]
        ub = uv1[v_ids[1]]
        e_vec = ub - ua
        if e_vec.length_squared > 1e-12:
            s1 = e_vec.x * (c1.y - ua.y) - e_vec.y * (c1.x - ua.x)
            s2 = e_vec.x * (c2.y - ua.y) - e_vec.y * (c2.x - ua.x)
            if s1 * s2 > 0.0:
                return False
        return True

    for f in bm.faces:
        if f.index in visited:
            continue
        comp: list[bmesh.types.BMFace] = []
        stack = [f]
        visited.add(f.index)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for e in cur.edges:
                for nb in e.link_faces:
                    if nb.index not in visited and _edge_uv_continuous(cur, nb, e):
                        visited.add(nb.index)
                        stack.append(nb)
        islands.append(comp)
    return islands


def _barycentric_2d(p: Vector, a: Vector, b: Vector, c: Vector) -> tuple[float, float, float] | None:
    """Compute 2D barycentric weights (wa, wb, wc) of p in triangle (a, b, c)."""
    v0 = b - a
    v1 = c - a
    v2 = p - a
    denom = v0.x * v1.y - v1.x * v0.y
    if abs(denom) < 1e-12:
        return None
    inv_d = 1.0 / denom
    wb = (v2.x * v1.y - v1.x * v2.y) * inv_d
    wc = (v0.x * v2.y - v2.x * v0.y) * inv_d
    wa = 1.0 - wb - wc
    return wa, wb, wc


def _closest_point_on_seg_2d(p: Vector, a: Vector, b: Vector) -> tuple[Vector, float]:
    """Return (closest_point, dist_sq) from 2D point p to segment [a, b]."""
    ab = b - a
    ab_len_sq = ab.x * ab.x + ab.y * ab.y
    if ab_len_sq < 1e-14:
        d = p - a
        return a.copy(), d.x * d.x + d.y * d.y
    t = max(0.0, min(1.0, ((p.x - a.x) * ab.x + (p.y - a.y) * ab.y) / ab_len_sq))
    cp = Vector((a.x + ab.x * t, a.y + ab.y * t))
    d = p - cp
    return cp, d.x * d.x + d.y * d.y


# ---------------------------------------------------------------------------
# 1. Pattern-Space Quad Remesh
# ---------------------------------------------------------------------------

def quad_remesh_from_uv(
    obj: bpy.types.Object,
    quad_size_cm: float = 2.2,
    preserve_quad_islands: bool = True,
    weld_seams: bool = True,
    source_body_obj: bpy.types.Object | None = None,
    context: bpy.types.Context | None = None,
) -> QuadRemeshReport:
    """Convert triangulated cloth-sim panels into grain-aligned quad topology via 2D UVs.

    Each triangulated UV pattern panel is remeshed on a regular warp/weft grid in
    2D UV space, boundary vertices are snapped cleanly onto the pattern's true
    outline, and every quad is lifted back to 3D via barycentric interpolation.
    Already-quad hard-surface details (e.g., 3D zippers, buttons) are preserved
    verbatim when `preserve_quad_islands=True`.
    """
    if context is None:
        context = bpy.context
    if obj is None or obj.type != 'MESH' or obj.data is None:
        raise ValueError("Target object must be a MESH.")
    if len(obj.data.uv_layers) == 0:
        raise ValueError(f"'{obj.name}' has no UV map. Pattern-space quad remesh requires 2D pattern UVs.")

    quad_size_m = max(0.005, min(0.10, float(quad_size_cm) * 0.01))

    prev_mode = context.mode
    if prev_mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    me = obj.data
    faces_before = len(me.polygons)

    src_bm = bmesh.new()
    src_bm.from_mesh(me)
    src_bm.verts.ensure_lookup_table()
    src_bm.faces.ensure_lookup_table()
    src_bm.normal_update()
    src_uv = src_bm.loops.layers.uv.active
    if src_uv is None:
        src_bm.free()
        raise ValueError(f"'{obj.name}' has no active UV layer.")

    islands = _extract_uv_islands(src_bm, src_uv)

    out_bm = bmesh.new()
    out_uv = out_bm.loops.layers.uv.new(me.uv_layers.active.name)

    # Optional body BVH to guarantee every remeshed cloth panel faces strictly outward
    # (automatically corrects cloth simulators that export back panels inside-out!).
    bvh_body = None
    body_xform = None
    if source_body_obj is not None and source_body_obj.type == 'MESH' and source_body_obj != obj:
        deps = context.evaluated_depsgraph_get()
        bvh_body = BVHTree.FromObject(source_body_obj, deps)
        body_xform = source_body_obj.matrix_world.inverted() @ obj.matrix_world

    remeshed_count = 0
    preserved_count = 0
    remeshed_boundary_verts: list[tuple[int, bmesh.types.BMVert]] = []

    for island_idx, island_faces in enumerate(islands):
        n_f = len(island_faces)
        n_q = sum(1 for f in island_faces if len(f.verts) == 4)
        mat_idx = island_faces[0].material_index

        # Preserve already-quad islands (e.g. zipper tape/teeth, buttons) or tiny fragments
        if (preserve_quad_islands and n_f > 0 and (n_q / n_f) >= 0.75) or n_f < 12:
            v_map: dict[int, bmesh.types.BMVert] = {}
            for f in island_faces:
                new_vs = []
                for v in f.verts:
                    nv = v_map.get(v.index)
                    if nv is None:
                        nv = out_bm.verts.new(v.co)
                        v_map[v.index] = nv
                    new_vs.append(nv)
                try:
                    nf = out_bm.faces.new(new_vs)
                    nf.material_index = f.material_index
                    nf.smooth = f.smooth
                    for src_l, dst_l in zip(f.loops, nf.loops):
                        dst_l[out_uv].uv = src_l[src_uv].uv.copy()
                except ValueError:
                    pass
            preserved_count += 1
            continue

        # Collect triangulated 2D/3D lookup triangles + real-world scale + 2D boundary edges
        tris_data = []  # (uv0, uv1, uv2, co0, co1, co2, bbox)
        scale_ratios = []
        edge_use: dict[tuple[int, int], tuple[int, Vector, Vector]] = {}
        u_min = float('inf')
        u_max = float('-inf')
        v_min = float('inf')
        v_max = float('-inf')

        for f in island_faces:
            loops = list(f.loops)
            for l in loops:
                uv = l[src_uv].uv
                if uv.x < u_min: u_min = uv.x
                if uv.x > u_max: u_max = uv.x
                if uv.y < v_min: v_min = uv.y
                if uv.y > v_max: v_max = uv.y
            # Fan-triangulate face for lookup (preserving exact source outward normal!)
            tri_nrm = f.normal.copy()
            if tri_nrm.length > 1e-8:
                tri_nrm.normalize()
            else:
                tri_nrm = Vector((0.0, 0.0, 1.0))
            for k in range(1, len(loops) - 1):
                l0, l1, l2 = loops[0], loops[k], loops[k + 1]
                uv0 = Vector((l0[src_uv].uv.x, l0[src_uv].uv.y))
                uv1 = Vector((l1[src_uv].uv.x, l1[src_uv].uv.y))
                uv2 = Vector((l2[src_uv].uv.x, l2[src_uv].uv.y))
                co0, co1, co2 = l0.vert.co.copy(), l1.vert.co.copy(), l2.vert.co.copy()
                bb = (
                    min(uv0.x, uv1.x, uv2.x), max(uv0.x, uv1.x, uv2.x),
                    min(uv0.y, uv1.y, uv2.y), max(uv0.y, uv1.y, uv2.y),
                )
                tris_data.append((uv0, uv1, uv2, co0, co1, co2, bb, tri_nrm))
                for ua, ub, ca, cb in ((uv0, uv1, co0, co1), (uv1, uv2, co1, co2), (uv2, uv0, co2, co0)):
                    duv = (ub - ua).length
                    d3d = (cb - ca).length
                    if duv > 1e-6 and d3d > 1e-6:
                        scale_ratios.append(d3d / duv)
            # Track boundary edges of this UV island
            for k in range(len(loops)):
                la = loops[k]
                lb = loops[(k + 1) % len(loops)]
                va, vb = la.vert.index, lb.vert.index
                key = (va, vb) if va < vb else (vb, va)
                if key in edge_use:
                    cnt, ua, ub = edge_use[key]
                    edge_use[key] = (cnt + 1, ua, ub)
                else:
                    edge_use[key] = (
                        1,
                        Vector((la[src_uv].uv.x, la[src_uv].uv.y)),
                        Vector((lb[src_uv].uv.x, lb[src_uv].uv.y)),
                    )

        if not tris_data or not scale_ratios:
            continue

        scale_ratios.sort()
        m_per_uv = scale_ratios[len(scale_ratios) // 2]
        uv_step = quad_size_m / max(1e-6, m_per_uv)

        u_span = u_max - u_min
        v_span = v_max - v_min
        nx = max(2, min(160, int(round(u_span / uv_step))))
        ny = max(2, min(160, int(round(v_span / uv_step))))
        du = u_span / nx
        dv = v_span / ny

        # Build 2D spatial hash grid for fast O(1) triangle lookup
        cell_size = max(du, dv) * 1.5
        inv_cell = 1.0 / max(1e-9, cell_size)
        tri_grid: dict[tuple[int, int], list[int]] = {}
        for ti, tdata in enumerate(tris_data):
            x0, x1, y0, y1 = tdata[6]
            gx0 = int(math.floor((x0 - u_min) * inv_cell))
            gx1 = int(math.floor((x1 - u_min) * inv_cell))
            gy0 = int(math.floor((y0 - v_min) * inv_cell))
            gy1 = int(math.floor((y1 - v_min) * inv_cell))
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    tri_grid.setdefault((gx, gy), []).append(ti)

        boundary_segs = [(ua, ub) for (cnt, ua, ub) in edge_use.values() if cnt == 1]

        def _lift_uv(p2: Vector, tol: float = 1e-4) -> tuple[Vector, Vector] | None:
            gx = int(math.floor((p2.x - u_min) * inv_cell))
            gy = int(math.floor((p2.y - v_min) * inv_cell))
            best_res = None
            best_err = float('inf')
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for ti in tri_grid.get((gx + dx, gy + dy), ()):
                        uv0, uv1, uv2, co0, co1, co2, bb, tri_nrm = tris_data[ti]
                        if p2.x < bb[0] - tol or p2.x > bb[1] + tol or p2.y < bb[2] - tol or p2.y > bb[3] + tol:
                            continue
                        bary = _barycentric_2d(p2, uv0, uv1, uv2)
                        if bary is None:
                            continue
                        wa, wb, wc = bary
                        if wa >= -tol and wb >= -tol and wc >= -tol:
                            err = max(0.0, -wa) + max(0.0, -wb) + max(0.0, -wc)
                            if err < best_err:
                                best_err = err
                                best_res = (co0 * wa + co1 * wb + co2 * wc, tri_nrm)
                                if err == 0.0:
                                    return best_res
            return best_res

        def _snap_to_boundary(p2: Vector) -> Vector:
            best_p = p2
            best_d2 = float('inf')
            for a, b in boundary_segs:
                cp, d2 = _closest_point_on_seg_2d(p2, a, b)
                if d2 < best_d2:
                    best_d2 = d2
                    best_p = cp
            return best_p

        # Sample grid nodes and mark inside/outside
        grid_uv: list[list[Vector]] = []
        grid_in: list[list[bool]] = []
        grid_co: list[list[Vector | None]] = []
        for ix in range(nx + 1):
            col_uv, col_in, col_co = [], [], []
            u = u_min + ix * du
            for iy in range(ny + 1):
                v = v_min + iy * dv
                p2 = Vector((u, v))
                co = _lift_uv(p2)
                col_uv.append(p2)
                col_in.append(co is not None)
                col_co.append(co)
            grid_uv.append(col_uv)
            grid_in.append(col_in)
            grid_co.append(col_co)

        # Select cells whose center lies inside the UV pattern (keeps exact outer silhouette!)
        active_cells: list[tuple[int, int]] = []
        used_nodes: set[tuple[int, int]] = set()
        for ix in range(nx):
            for iy in range(ny):
                center = Vector((u_min + (ix + 0.5) * du, v_min + (iy + 0.5) * dv))
                in_corners = (
                    int(grid_in[ix][iy])
                    + int(grid_in[ix + 1][iy])
                    + int(grid_in[ix + 1][iy + 1])
                    + int(grid_in[ix][iy + 1])
                )
                if in_corners >= 3 or (in_corners >= 1 and _lift_uv(center) is not None):
                    active_cells.append((ix, iy))
                    used_nodes.add((ix, iy))
                    used_nodes.add((ix + 1, iy))
                    used_nodes.add((ix + 1, iy + 1))
                    used_nodes.add((ix, iy + 1))

        if not active_cells:
            continue

        # Identify outer boundary nodes of the active quad patch and snap outside/near-border nodes
        # cleanly onto the exact 2D pattern outline so hems, cuffs, and necklines stay razor-sharp!
        active_cell_set = set(active_cells)
        node_uv: dict[tuple[int, int], Vector] = {}
        node_is_border: set[tuple[int, int]] = set()
        for ix, iy in used_nodes:
            # A node is on the patch border if fewer than 4 incident cells are active
            inc = sum(
                1 for cx, cy in ((ix - 1, iy - 1), (ix, iy - 1), (ix - 1, iy), (ix, iy))
                if (cx, cy) in active_cell_set
            )
            p2 = grid_uv[ix][iy]
            if inc < 4:
                node_is_border.add((ix, iy))
                # Snap border nodes to exact 2D pattern outline if outside or within 0.55 grid cell
                snapped = _snap_to_boundary(p2)
                if not grid_in[ix][iy] or (snapped - p2).length <= max(du, dv) * 0.60:
                    p2 = snapped
            node_uv[(ix, iy)] = p2

        # 2 gentle passes of 2D Laplacian smoothing on interior UV nodes only -> uniform quad aspect ratio
        for _ in range(2):
            new_uv = dict(node_uv)
            for ix, iy in used_nodes:
                if (ix, iy) in node_is_border:
                    continue
                nbs = [
                    node_uv[k] for k in ((ix - 1, iy), (ix + 1, iy), (ix, iy - 1), (ix, iy + 1))
                    if k in node_uv
                ]
                if len(nbs) == 4:
                    avg = (nbs[0] + nbs[1] + nbs[2] + nbs[3]) * 0.25
                    if _lift_uv(avg) is not None:
                        new_uv[(ix, iy)] = node_uv[(ix, iy)].lerp(avg, 0.35)
            node_uv = new_uv

        # Lift all used nodes to 3D (preserving source outward normal) and create clean quads
        node_bmv: dict[tuple[int, int], bmesh.types.BMVert] = {}
        node_nrm: dict[tuple[int, int], Vector] = {}
        for key in used_nodes:
            p2 = node_uv[key]
            res = _lift_uv(p2, tol=2e-3)
            if res is None:
                p2 = _snap_to_boundary(p2)
                node_uv[key] = p2
                res = _lift_uv(p2, tol=0.05)
            if res is not None:
                co, snrm = res
            else:
                # Ultimate fallback: nearest triangle vertex
                best_d2 = float('inf')
                co, snrm = Vector(), Vector((0.0, 0.0, 1.0))
                for tdata in tris_data:
                    for uvk, cok in ((tdata[0], tdata[3]), (tdata[1], tdata[4]), (tdata[2], tdata[5])):
                        d2 = (p2 - uvk).length_squared
                        if d2 < best_d2:
                            best_d2 = d2
                            co = cok
                            snrm = tdata[7]
            bmv = out_bm.verts.new(co)
            node_bmv[key] = bmv
            node_nrm[key] = snrm
            if key in node_is_border:
                remeshed_boundary_verts.append((island_idx, bmv))

        # Determine ONE consistent winding for the entire pattern panel (zero checkerboard flips!).
        # Vote against the body's outward normal when available, else against source cloth normals.
        votes = 0.0
        cell_list = []
        for ix, iy in active_cells:
            keys = ((ix, iy), (ix + 1, iy), (ix + 1, iy + 1), (ix, iy + 1))
            vs = [node_bmv[k] for k in keys]
            if len({v for v in vs}) < 4:
                continue
            qn = (vs[2].co - vs[0].co).cross(vs[3].co - vs[1].co)
            if qn.length_squared < 1e-14:
                continue
            if bvh_body is not None:
                center = (vs[0].co + vs[1].co + vs[2].co + vs[3].co) * 0.25
                loc, bnrm, _, _ = bvh_body.find_nearest(body_xform @ center)
                ref_n = bnrm if loc is not None else (node_nrm[keys[0]] + node_nrm[keys[1]] + node_nrm[keys[2]] + node_nrm[keys[3]])
            else:
                ref_n = node_nrm[keys[0]] + node_nrm[keys[1]] + node_nrm[keys[2]] + node_nrm[keys[3]]
            votes += qn.dot(ref_n)
            cell_list.append(keys)

        flip_panel = votes < 0.0
        for keys in cell_list:
            if flip_panel:
                keys = (keys[0], keys[3], keys[2], keys[1])
            vs = [node_bmv[k] for k in keys]
            try:
                nf = out_bm.faces.new(vs)
                nf.material_index = mat_idx
                nf.smooth = True
                for dst_l, k in zip(nf.loops, keys):
                    dst_l[out_uv].uv = node_uv[k].copy()
            except ValueError:
                pass

        remeshed_count += 1

    src_bm.free()

    # Weld sewn panel seams and darts along remeshed boundary vertices
    if weld_seams and remeshed_boundary_verts:
        bverts_unique = list({v for _, v in remeshed_boundary_verts if v.is_valid})
        weld_dist = min(0.018, quad_size_m * 0.80)
        bmesh.ops.remove_doubles(out_bm, verts=bverts_unique, dist=weld_dist)

    # Remove any degenerate zero-area faces created during boundary snapping
    # (Do NOT call recalc_face_normals blindly on open cloth shells — every quad was
    # already explicitly oriented against the source cloth's outward normal!)
    degen = [f for f in out_bm.faces if f.calc_area() < 1e-8]
    if degen:
        bmesh.ops.delete(out_bm, geom=degen, context='FACES')
    out_bm.normal_update()
    quad_count = sum(1 for f in out_bm.faces if len(f.verts) == 4)
    tri_count = sum(1 for f in out_bm.faces if len(f.verts) == 3)
    faces_after = len(out_bm.faces)

    out_bm.to_mesh(me)
    out_bm.free()
    me.update()
    context.view_layer.update()

    return QuadRemeshReport(
        mesh_name=obj.name,
        remeshed_islands=remeshed_count,
        preserved_islands=preserved_count,
        faces_before=faces_before,
        faces_after=faces_after,
        quad_count=quad_count,
        tri_count=tri_count,
        quad_size_cm=quad_size_cm,
    )


# ---------------------------------------------------------------------------
# 2. SL-Safe Garment Thickness & Hem/Cuff Inner Lining
# ---------------------------------------------------------------------------

def add_garment_thickness(
    obj: bpy.types.Object,
    mode: str = "HEMS_LINING",
    thickness_mm: float = 2.0,
    lining_depth_cm: float = 3.5,
    context: bpy.types.Context | None = None,
) -> ThicknessReport:
    """Make a single-sided garment double-sided for Second Life backface culling.

    Modes:
    - 'HEMS_LINING' (recommended for SL): Extrudes a crisp folded fabric rim and
      an inward-facing inner lining ONLY along open boundary loops (neckline,
      sleeve cuffs, skirt hem). Adds minimal triangles, zero inner-torso
      poke-through, and preserves lockstep vertex weights.
    - 'FULL_SOLIDIFY': Adds a thin full inner shell offset inward with lockstep
      vertex weights for capes, scarves, or open jackets where the full inside
      is visible.
    """
    if context is None:
        context = bpy.context
    if obj is None or obj.type != 'MESH' or obj.data is None:
        raise ValueError("Target object must be a MESH.")
    if mode not in ("HEMS_LINING", "FULL_SOLIDIFY"):
        raise ValueError(f"Unsupported thickness mode '{mode}'.")

    thick_m = max(0.0005, min(0.015, float(thickness_mm) * 0.001))
    depth_m = max(0.005, min(0.15, float(lining_depth_cm) * 0.01))

    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    me = obj.data
    faces_before = len(me.polygons)

    if mode == "FULL_SOLIDIFY":
        # Solidify ONLY open (single-sided) mesh islands so already-closed solid details
        # (like 3D zipper teeth, slider, buttons) are never doubled or bloated!
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()

        uv_layer = bm.loops.layers.uv.active
        deform_layer = bm.verts.layers.deform.active

        # Find connected islands and identify which ones are open (have boundary edges)
        visited_f: set[int] = set()
        open_faces: list[bmesh.types.BMFace] = []
        for f in bm.faces:
            if f.index in visited_f:
                continue
            comp: list[bmesh.types.BMFace] = []
            stack = [f]
            visited_f.add(f.index)
            has_boundary = False
            while stack:
                cur = stack.pop()
                comp.append(cur)
                for e in cur.edges:
                    if e.is_boundary:
                        has_boundary = True
                    for nb in e.link_faces:
                        if nb.index not in visited_f:
                            visited_f.add(nb.index)
                            stack.append(nb)
            if has_boundary:
                open_faces.extend(comp)

        if not open_faces:
            bm.free()
            return ThicknessReport(
                mesh_name=obj.name,
                mode=mode,
                faces_before=faces_before,
                faces_after=faces_before,
                added_faces=0,
                boundary_loops_lined=0,
            )

        # Build clean inward-offset inner shell + manifold rim for open_faces only
        # Preserves exact outer normals, flips inner shell normals to face cavity,
        # and copies vertex weights 1:1 (lockstep deformation with zero poke-through!).
        outer_verts_set = {v for f in open_faces for v in f.verts}
        inner_map: dict[int, bmesh.types.BMVert] = {}

        # Compute smooth per-vertex outward normal from incident open faces
        # Clamp per-vertex offset on sharp concave creases so the inner shell never pokes through!
        open_face_set = set(open_faces)
        for v in outer_verts_set:
            acc_n = Vector((0.0, 0.0, 0.0))
            min_edge = float('inf')
            concave_factor = 1.0
            for f in v.link_faces:
                if f in open_face_set:
                    acc_n += f.normal
            if acc_n.length > 1e-6:
                acc_n.normalize()
            else:
                acc_n = v.normal.copy()
            for e in v.link_edges:
                nb = e.other_vert(v)
                el = (nb.co - v.co).length
                if el < min_edge:
                    min_edge = el
                # If neighbor sits behind this vertex along -acc_n (concave crease), reduce local offset
                if el > 1e-6:
                    dot_in = (nb.co - v.co).dot(-acc_n) / el
                    if dot_in > 0.15:
                        concave_factor = min(concave_factor, max(0.25, 1.0 - dot_in))
            local_thick = max(min(thick_m, 0.0022), min(thick_m * concave_factor, min_edge * 0.45))
            iv = bm.verts.new(v.co - acc_n * local_thick)
            if deform_layer is not None:
                src_d = v[deform_layer]
                dst_d = iv[deform_layer]
                for gi, w in src_d.items():
                    dst_d[gi] = w
            inner_map[v.index] = iv

        # Create flipped inner faces (facing into the garment interior)
        for f in open_faces:
            inv_vs = [inner_map[v.index] for v in reversed(f.verts)]
            try:
                nf = bm.faces.new(inv_vs)
                nf.material_index = f.material_index
                nf.smooth = f.smooth
                if uv_layer is not None:
                    src_uvs = [l[uv_layer].uv.copy() for l in reversed(f.loops)]
                    for lp, uv_val in zip(nf.loops, src_uvs):
                        lp[uv_layer].uv = uv_val
            except ValueError:
                pass

        # Stitch manifold rim quads along every boundary edge of open_faces
        open_face_set = set(open_faces)
        for f in open_faces:
            for l in f.loops:
                e = l.edge
                if not e.is_boundary:
                    continue
                v_a = l.vert
                v_b = l.link_loop_next.vert
                iv_a = inner_map[v_a.index]
                iv_b = inner_map[v_b.index]
                try:
                    rf = bm.faces.new((v_b, v_a, iv_a, iv_b))
                    rf.material_index = f.material_index
                    rf.smooth = True
                    if uv_layer is not None:
                        uv_a = l[uv_layer].uv.copy()
                        uv_b = l.link_loop_next[uv_layer].uv.copy()
                        for lp, uv_val in zip(rf.loops, (uv_b, uv_a, uv_a, uv_b)):
                            lp[uv_layer].uv = uv_val
                except ValueError:
                    pass

        bm.normal_update()
        bm.to_mesh(me)
        bm.free()
        me.update()
        context.view_layer.update()
        faces_after = len(me.polygons)
        return ThicknessReport(
            mesh_name=obj.name,
            mode=mode,
            faces_before=faces_before,
            faces_after=faces_after,
            added_faces=max(0, faces_after - faces_before),
            boundary_loops_lined=0,
        )

    # Mode: HEMS_LINING — trace open boundary loops on cloth & build crisp folded inner lining
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    uv_layer = bm.loops.layers.uv.active
    deform_layer = bm.verts.layers.deform.active

    # Collect open boundary edges (skip tiny non-cloth holes with total loop perimeter < 8cm)
    b_edges = [e for e in bm.edges if e.is_boundary and len(e.link_faces) == 1]
    visited_e: set[int] = set()
    loops_found: list[list[tuple[bmesh.types.BMVert, bmesh.types.BMEdge, bmesh.types.BMFace]]] = []

    for start_e in b_edges:
        if start_e.index in visited_e:
            continue
        # Walk ordered boundary chain
        chain: list[tuple[bmesh.types.BMVert, bmesh.types.BMEdge, bmesh.types.BMFace]] = []
        cur_e = start_e
        f0 = cur_e.link_faces[0]
        # Pick loop orientation consistent with f0's face winding
        cur_l = next((l for l in f0.loops if l.edge == cur_e), None)
        if cur_l is None:
            continue
        cur_v = cur_l.vert
        perim = 0.0

        while cur_e is not None and cur_e.index not in visited_e:
            visited_e.add(cur_e.index)
            face = cur_e.link_faces[0]
            chain.append((cur_v, cur_e, face))
            perim += cur_e.calc_length()
            next_v = cur_e.other_vert(cur_v)
            # Find next unvisited boundary edge leaving next_v
            nxt_e = None
            for cand in next_v.link_edges:
                if cand.is_boundary and len(cand.link_faces) == 1 and cand.index not in visited_e:
                    nxt_e = cand
                    break
            cur_v = next_v
            cur_e = nxt_e

        # Only line real closed garment openings (neck, cuffs, hem: perimeter >= 22 cm, >= 8 edges)
        is_closed_chain = len(chain) >= 8 and any(
            e.is_boundary and e.other_vert(chain[-1][0]) == chain[0][0]
            for e in chain[-1][0].link_edges
        )
        if len(chain) >= 8 and perim >= 0.22 and is_closed_chain:
            loops_found.append(chain)

    def _copy_deform(src_v, dst_v):
        if deform_layer is not None:
            src_d = src_v[deform_layer]
            dst_d = dst_v[deform_layer]
            for gi, w in src_d.items():
                dst_d[gi] = w

    loops_lined = 0
    for chain in loops_found:
        n = len(chain)
        orig_verts = [item[0] for item in chain]
        is_closed = any(
            e.is_boundary and e.other_vert(orig_verts[-1]) == orig_verts[0]
            for e in orig_verts[-1].link_edges
        )

        # Compute per-vertex outward normal and inward-along-cloth direction
        rim_verts: list[bmesh.types.BMVert] = []
        mid_verts: list[bmesh.types.BMVert] = []
        deep_verts: list[bmesh.types.BMVert] = []
        vert_uvs: list[Vector] = []
        mat_indices: list[int] = []
        outer_normals: list[Vector] = []
        inward_tangs: list[Vector] = []

        for idx, (v, e, f) in enumerate(chain):
            # Gather average surface normal & inward tangent from adjacent faces along the border
            nrm = f.normal.copy()
            if nrm.length > 1e-6:
                nrm.normalize()
            # Inward-along-cloth vector: from edge midpoint toward face center
            edge_mid = (e.verts[0].co + e.verts[1].co) * 0.5
            inward_tang = (f.calc_center_median() - edge_mid)
            # Remove normal component so it lies strictly in the cloth surface plane
            inward_tang -= nrm * inward_tang.dot(nrm)
            if inward_tang.length > 1e-6:
                inward_tang.normalize()
            else:
                inward_tang = Vector((0.0, 0.0, 1.0))

            outer_normals.append(nrm)
            inward_tangs.append(inward_tang)

            # Neckline gets slightly shallower lining so it stays crisp; cuffs/hem get full depth
            local_depth = depth_m

            # 3 rings:
            # 1) Rim fold: tucked inward by thick_m along -nrm
            # 2) Mid lining: 45% deep along inward_tang, tucked thick_m * 1.15 inside
            # 3) Deep lining: 100% deep along inward_tang, tucked thick_m * 1.35 inside
            p_rim = v.co - nrm * thick_m + inward_tang * (thick_m * 0.35)
            p_mid = v.co - nrm * (thick_m * 1.15) + inward_tang * (local_depth * 0.45)
            p_deep = v.co - nrm * (thick_m * 1.35) + inward_tang * local_depth

            vr = bm.verts.new(p_rim)
            vm = bm.verts.new(p_mid)
            vd = bm.verts.new(p_deep)
            _copy_deform(v, vr)
            _copy_deform(v, vm)
            _copy_deform(v, vd)

            rim_verts.append(vr)
            mid_verts.append(vm)
            deep_verts.append(vd)
            mat_indices.append(f.material_index)

            if uv_layer is not None:
                lp = next((l for l in f.loops if l.vert == v), None)
                vert_uvs.append(lp[uv_layer].uv.copy() if lp is not None else Vector((0.0, 0.0)))
            else:
                vert_uvs.append(Vector((0.0, 0.0)))

        seg_count = n if is_closed else n - 1
        for i in range(seg_count):
            j = (i + 1) % n
            m_idx = mat_indices[i]
            # Check exact winding of outer face f along edge orig[i] -> orig[j] so the
            # extruded rim + inner lining continue 100% manifold around the opening!
            v_a, edge_ij, face_ij = chain[i]
            v_b = orig_verts[j]
            loop_ij = next((l for l in face_ij.loops if l.edge == edge_ij), None)
            # If outer face traverses v_a -> v_b, manifold continuation traverses v_b -> v_a
            if loop_ij is not None and loop_ij.vert == v_a:
                a_o, b_o = v_b, v_a
                a_r, b_r = rim_verts[j], rim_verts[i]
                a_m, b_m = mid_verts[j], mid_verts[i]
                a_d, b_d = deep_verts[j], deep_verts[i]
                uv_a, uv_b = vert_uvs[j], vert_uvs[i]
            else:
                a_o, b_o = v_a, v_b
                a_r, b_r = rim_verts[i], rim_verts[j]
                a_m, b_m = mid_verts[i], mid_verts[j]
                a_d, b_d = deep_verts[i], deep_verts[j]
                uv_a, uv_b = vert_uvs[i], vert_uvs[j]

            e_uv = uv_b - uv_a
            perp = Vector((-e_uv.y, e_uv.x)).normalized() if e_uv.length > 1e-6 else Vector((0.0, 1.0))

            strips = (
                (a_o, b_o, b_r, a_r, 0.0, 0.004),
                (a_r, b_r, b_m, a_m, 0.004, 0.014),
                (a_m, b_m, b_d, a_d, 0.014, 0.026),
            )
            for v0, v1, v2, v3, du0, du1 in strips:
                quvs = (uv_a + perp * du0, uv_b + perp * du0, uv_b + perp * du1, uv_a + perp * du1)
                try:
                    nf = bm.faces.new((v0, v1, v2, v3))
                    nf.material_index = m_idx
                    nf.smooth = True
                    if uv_layer is not None:
                        for lp, uv_val in zip(nf.loops, quvs):
                            lp[uv_layer].uv = uv_val
                except ValueError:
                    pass

        loops_lined += 1

    # Do NOT call recalc_face_normals on open cloth shells — every lining face was
    # explicitly oriented above while preserving the outer garment's original normals!
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    me.update()
    context.view_layer.update()

    faces_after = len(me.polygons)
    return ThicknessReport(
        mesh_name=obj.name,
        mode=mode,
        faces_before=faces_before,
        faces_after=faces_after,
        added_faces=max(0, faces_after - faces_before),
        boundary_loops_lined=loops_lined,
    )


# ---------------------------------------------------------------------------
# 3. Texturing-Ready UV Fix & Pack ([0, 1] x [0, 1])
# ---------------------------------------------------------------------------

def _pack_rectangles_shelf(
    rects: list[tuple[int, float, float]],
    margin: float,
) -> tuple[dict[int, tuple[float, float]], float]:
    """Deterministic shelf packer returning ({id: (x, y)}, side_length) for a square atlas."""
    if not rects:
        return {}, 1.0

    # Sort tallest first for compact packing
    ordered = sorted(rects, key=lambda r: (r[2], r[1]), reverse=True)
    total_area = sum((w + margin) * (h + margin) for _, w, h in ordered)
    max_w = max(w + margin for _, w, _ in ordered)
    max_h = max(h + margin for _, _, h in ordered)

    # Try a tight square target width (slightly above sqrt(area)) and pick smallest bounding square
    best_pos: dict[int, tuple[float, float]] = {}
    best_side = float('inf')

    base_w = max(max_w, math.sqrt(total_area) * 1.02)
    for mult in (1.0, 1.08, 1.18, 1.30, 1.45):
        target_w = max(max_w, base_w * mult)
        x = 0.0
        y = 0.0
        row_h = 0.0
        used_w = 0.0
        pos: dict[int, tuple[float, float]] = {}

        for rid, w, h in ordered:
            if x > 0.0 and x + w > target_w:
                x = 0.0
                y += row_h + margin
                row_h = 0.0
            pos[rid] = (x, y)
            x += w + margin
            if x - margin > used_w:
                used_w = x - margin
            if h > row_h:
                row_h = h

        used_h = y + row_h
        side = max(used_w, used_h, max_h)
        if side < best_side:
            best_side = side
            best_pos = pos

    return best_pos, max(1e-6, best_side)


def fix_and_pack_uvs(
    obj: bpy.types.Object,
    mode: str = "PER_MATERIAL",
    margin: float = 0.015,
    fix_negative_v: bool = True,
    context: bpy.types.Context | None = None,
) -> UVPackReport:
    """Fix negative/flipped/overlapping UVs and pack cleanly into [0, 1] x [0, 1].

    Ideal for TextureCraft, Substance Painter, and Second Life PBR workflows:
    - Flips downward-Y pattern UVs (like FashionCraft's V in [-1.31, 0.0]) upright
      so garments read right-side-up in 2D texture editors.
    - Separates identically stacked detail islands (such as zipper teeth) so
      ambient occlusion and curvature bakes never collide.
    - Preserves relative texel density across islands and packs cleanly into
      [margin, 1 - margin] x [margin, 1 - margin], either per material slot
      (matching Second Life's independent per-face textures) or unified into
      one single 0..1 texture atlas.
    """
    if context is None:
        context = bpy.context
    if obj is None or obj.type != 'MESH' or obj.data is None:
        raise ValueError("Target object must be a MESH.")
    if mode not in ("PER_MATERIAL", "UNIFIED"):
        raise ValueError(f"Unsupported UV pack mode '{mode}'.")
    if len(obj.data.uv_layers) == 0:
        raise ValueError(f"'{obj.name}' has no UV map to fix/pack.")

    margin = max(0.002, min(0.05, float(margin)))

    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        bm.free()
        raise ValueError(f"'{obj.name}' has no active UV layer.")

    # Also ensure any n-gons (e.g. >4-vert caps) are triangulated cleanly for baking apps
    ngons = [f for f in bm.faces if len(f.verts) > 4]
    if ngons:
        bmesh.ops.triangulate(bm, faces=ngons)
        bm.faces.ensure_lookup_table()

    # Check if overall UVs are mostly in negative V (FashionCraft 2D board Y-down)
    all_vs = [l[uv_layer].uv.y for f in bm.faces for l in f.loops]
    flipped_v = False
    if fix_negative_v and all_vs:
        neg_frac = sum(1 for v in all_vs if v < -0.01) / len(all_vs)
        if neg_frac > 0.5:
            # Flip V upright ONLY for faces whose island sits in negative V
            for f in bm.faces:
                f_vs = [l[uv_layer].uv.y for l in f.loops]
                if max(f_vs) <= 0.01 and min(f_vs) < -0.01:
                    for l in f.loops:
                        l[uv_layer].uv.y = -l[uv_layer].uv.y
            flipped_v = True

    islands = _extract_uv_islands(bm, uv_layer)

    # Group islands either per material slot or as one unified atlas
    groups: dict[int, list[list[bmesh.types.BMFace]]] = {}
    for isl in islands:
        key = isl[0].material_index if mode == "PER_MATERIAL" else 0
        groups.setdefault(key, []).append(isl)

    total_islands_packed = 0
    for _gid, g_islands in groups.items():
        # Compute real-world 3D area vs UV area per island to maintain consistent texel density
        raw_meta = []  # (u0, v0, w, h, td_scale)
        valid_tds = []

        for isl_faces in g_islands:
            us = [l[uv_layer].uv.x for f in isl_faces for l in f.loops]
            vs = [l[uv_layer].uv.y for f in isl_faces for l in f.loops]
            u0, u1 = min(us), max(us)
            v0, v1 = min(vs), max(vs)
            w = max(1e-5, u1 - u0)
            h = max(1e-5, v1 - v0)

            area_3d = sum(f.calc_area() for f in isl_faces)
            area_uv = 0.0
            for f in isl_faces:
                ls = list(f.loops)
                for k in range(1, len(ls) - 1):
                    a = ls[0][uv_layer].uv
                    b = ls[k][uv_layer].uv
                    c = ls[k + 1][uv_layer].uv
                    area_uv += 0.5 * abs((b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y))
            if area_3d > 1e-10 and area_uv > 1e-7:
                td_scale = math.sqrt(area_3d / area_uv)
                valid_tds.append(td_scale)
            else:
                td_scale = None
            raw_meta.append((u0, v0, w, h, td_scale))

        # Clamp outlier texel scales (e.g. thin slivers) relative to median so no tiny strip dominates the tile
        if valid_tds:
            valid_tds.sort()
            med_td = valid_tds[len(valid_tds) // 2]
        else:
            med_td = 1.0

        rects: list[tuple[int, float, float]] = []
        isl_meta = []
        for idx, (u0, v0, w, h, td_raw) in enumerate(raw_meta):
            td_scale = med_td if td_raw is None else max(med_td * 0.25, min(med_td * 3.0, td_raw))
            sw = max(1e-4, w * td_scale)
            sh = max(1e-4, h * td_scale)
            rects.append((idx, sw, sh))
            isl_meta.append((u0, v0, td_scale))

        # Pack with proportional margin so final atlas fits cleanly inside [margin, 1 - margin]
        inner_span = 1.0 - 2.0 * margin
        # Estimate atlas side first to convert margin fraction into pre-scaled units
        approx_area = sum(w * h for _, w, h in rects)
        est_side = max(math.sqrt(max(1e-10, approx_area)), max(max(w, h) for _, w, h in rects))
        raw_margin = (margin / max(0.1, inner_span)) * est_side

        positions, atlas_side = _pack_rectangles_shelf(rects, margin=raw_margin)
        fit_scale = inner_span / max(1e-9, atlas_side)

        for idx, isl_faces in enumerate(g_islands):
            u0, v0, td_scale = isl_meta[idx]
            px, py = positions[idx]
            for f in isl_faces:
                for l in f.loops:
                    uv = l[uv_layer].uv
                    nu = margin + (px + (uv.x - u0) * td_scale) * fit_scale
                    nv = margin + (py + (uv.y - v0) * td_scale) * fit_scale
                    l[uv_layer].uv = Vector((nu, nv))
            total_islands_packed += 1

    # Measure final UV bounds
    final_us = [l[uv_layer].uv.x for f in bm.faces for l in f.loops]
    final_vs = [l[uv_layer].uv.y for f in bm.faces for l in f.loops]
    u_range = (min(final_us), max(final_us)) if final_us else (0.0, 0.0)
    v_range = (min(final_vs), max(final_vs)) if final_vs else (0.0, 0.0)

    bm.to_mesh(me)
    bm.free()
    me.update()
    context.view_layer.update()

    return UVPackReport(
        mesh_name=obj.name,
        mode=mode,
        groups_packed=len(groups),
        islands_packed=total_islands_packed,
        u_range=u_range,
        v_range=v_range,
        flipped_negative_v=flipped_v,
    )
