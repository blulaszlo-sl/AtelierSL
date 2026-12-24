# SPDX-License-Identifier: GPL-3.0-or-later
"""Rigging, smart weight transfer, smoothing, and Second Life weight hygiene tools.

Provides deterministic, context-safe operators for:
- One-click binding a garment to an AtelierSL normalized SL rig and transferring
  weights from a normalized body mesh (Nearest Face Interpolated).
- Topological weight smoothing across all SL vertex groups (works in Object Mode
  and headless without requiring Weight Paint viewport context).
- Enforcing Second Life's hard max-4 bone influences per vertex, normalizing
  weights to 1.0, stripping non-SL bone groups, and pruning unused empty groups.
"""

from __future__ import annotations

from dataclasses import dataclass
import heapq

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .pose_tools import ACTIVE_TEST_POSE_PROP, apply_test_pose
from .sl_skeleton import is_sl_deform_bone

SL_MAX_WEIGHTS = 4
_LEFT_LEG_BONES = frozenset({
    "mHipLeft", "mKneeLeft", "mAnkleLeft", "mFootLeft", "mToeLeft",
    "L_UPPER_LEG", "L_LOWER_LEG", "L_FOOT",
})
_RIGHT_LEG_BONES = frozenset({
    "mHipRight", "mKneeRight", "mAnkleRight", "mFootRight", "mToeRight",
    "R_UPPER_LEG", "R_LOWER_LEG", "R_FOOT",
})
DEFAULT_QA_REFINE_POSES = (
    "WALK",
    "SIT",
    "LEG_SPREAD",
    "ARMS_UP",
    "ARMS_DOWN",
    "TORSO_TWIST",
)

# In-memory snapshot of exact pre-auto-refine weights per object name:
# {obj_name: (vertex_count, group_names, vert_weights)}
_PRE_REFINE_WEIGHT_SNAPSHOTS: dict[str, tuple[int, list[str], list[dict[str, float]]]] = {}


@dataclass
class PoseWeightRefineReport:
    mesh_name: str
    poses_evaluated: tuple[str, ...]
    rounds: int
    peak_strain_before: float
    peak_strain_after: float
    p99_strain_before: float
    p99_strain_after: float
    refined_vertices: int
    active_groups: int
    clamped_vertices: int
    unweighted_vertices: int


@dataclass
class WeightCleanReport:
    mesh_name: str
    active_groups: int
    pruned_groups: int
    stripped_non_sl_groups: int
    clamped_vertices: int
    unweighted_vertices: int


@dataclass
class RiggingReport:
    garment_name: str
    source_body_name: str
    armature_name: str
    active_groups: int
    pruned_groups: int
    clamped_vertices: int
    unweighted_vertices: int
    smooth_iterations: int


def _read_vertex_weights(obj: bpy.types.Object, valid_bone_names: set[str] | None = None):
    """Read per-vertex weights as list[dict[group_name, float]] plus non-SL group names."""
    me = obj.data
    idx_to_name = {vg.index: vg.name for vg in obj.vertex_groups}
    non_sl_names = set()
    for vg in obj.vertex_groups:
        if not is_sl_deform_bone(vg.name):
            non_sl_names.add(vg.name)
        elif valid_bone_names is not None and vg.name not in valid_bone_names:
            non_sl_names.add(vg.name)

    vert_weights: list[dict[str, float]] = []
    for v in me.vertices:
        wmap: dict[str, float] = {}
        for g in v.groups:
            name = idx_to_name.get(g.group)
            if name is None or name in non_sl_names:
                continue
            if g.weight > 0.0:
                wmap[name] = float(g.weight)
        vert_weights.append(wmap)
    return vert_weights, non_sl_names


def _write_vertex_weights(
    obj: bpy.types.Object,
    vert_weights: list[dict[str, float]],
    prune_empty: bool = True,
) -> tuple[int, int]:
    """Replace obj's vertex groups cleanly from per-vertex weight dicts.

    Returns:
        (active_group_count, pruned_group_count)
    """
    prev_group_count = len(obj.vertex_groups)

    # Collect actually-used group names in stable order (preserving existing order where possible)
    used_names: list[str] = []
    used_set: set[str] = set()
    for wmap in vert_weights:
        for name, w in wmap.items():
            if w > 0.0 and name not in used_set:
                used_set.add(name)

    for vg in obj.vertex_groups:
        if vg.name in used_set:
            used_names.append(vg.name)
    for name in sorted(used_set):
        if name not in used_names:
            used_names.append(name)

    # Rebuild vertex groups cleanly
    obj.vertex_groups.clear()
    name_to_vg = {name: obj.vertex_groups.new(name=name) for name in used_names}

    # Batch per-group assignments for speed
    group_entries: dict[str, list[tuple[int, float]]] = {name: [] for name in used_names}
    for vi, wmap in enumerate(vert_weights):
        for name, w in wmap.items():
            if w > 0.0 and name in group_entries:
                group_entries[name].append((vi, w))

    for name, entries in group_entries.items():
        vg = name_to_vg[name]
        for vi, w in entries:
            vg.add((vi,), w, 'REPLACE')

    pruned = max(0, prev_group_count - len(used_names)) if prune_empty else 0
    return len(used_names), pruned


def clean_and_limit_weights(
    obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    max_influences: int = SL_MAX_WEIGHTS,
    min_weight: float = 1e-4,
) -> WeightCleanReport:
    """Enforce SL weight hygiene: strip non-SL groups, clamp to max 4, normalize, prune empty."""
    if obj is None or obj.type != 'MESH':
        raise ValueError("Target object must be a MESH.")

    valid_bones = set(arm_obj.data.bones.keys()) if (arm_obj and arm_obj.type == 'ARMATURE') else None
    vert_weights, non_sl_names = _read_vertex_weights(obj, valid_bone_names=valid_bones)

    clamped = 0
    unweighted = 0
    cleaned: list[dict[str, float]] = []

    for wmap in vert_weights:
        items = [(k, v) for k, v in wmap.items() if v >= min_weight]
        if len(items) > max_influences:
            clamped += 1
            items.sort(key=lambda kv: kv[1], reverse=True)
            items = items[:max_influences]
        total = sum(v for _, v in items)
        if total > 1e-9:
            cleaned.append({k: v / total for k, v in items})
        else:
            unweighted += 1
            cleaned.append({})

    active_groups, pruned_groups = _write_vertex_weights(obj, cleaned, prune_empty=True)
    return WeightCleanReport(
        mesh_name=obj.name,
        active_groups=active_groups,
        pruned_groups=pruned_groups,
        stripped_non_sl_groups=len(non_sl_names),
        clamped_vertices=clamped,
        unweighted_vertices=unweighted,
    )


def smooth_weights(
    obj: bpy.types.Object,
    iterations: int = 2,
    factor: float = 0.5,
    max_influences: int = SL_MAX_WEIGHTS,
    arm_obj: bpy.types.Object | None = None,
) -> WeightCleanReport:
    """Topologically smooth vertex weights across mesh edges and re-clamp to SL max 4.

    Works cleanly in Object Mode or headless without requiring Weight Paint mode.
    """
    if obj is None or obj.type != 'MESH':
        raise ValueError("Target object must be a MESH.")

    factor = max(0.0, min(1.0, float(factor)))
    iterations = max(0, int(iterations))

    valid_bones = set(arm_obj.data.bones.keys()) if (arm_obj and arm_obj.type == 'ARMATURE') else None
    vert_weights, non_sl_names = _read_vertex_weights(obj, valid_bone_names=valid_bones)

    if iterations > 0 and factor > 0.0 and len(obj.data.vertices) > 0:
        # Build vertex adjacency list via BMesh
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.verts.ensure_lookup_table()
        neighbors: list[list[int]] = [
            [e.other_vert(v).index for e in v.link_edges]
            for v in bm.verts
        ]
        bm.free()

        for _ in range(iterations):
            next_weights: list[dict[str, float]] = []
            for vi, wmap in enumerate(vert_weights):
                nbs = neighbors[vi]
                if not nbs:
                    next_weights.append(dict(wmap))
                    continue
                inv_n = 1.0 / len(nbs)
                # Accumulate average neighbor weights
                avg: dict[str, float] = {}
                for ni in nbs:
                    for bname, nw in vert_weights[ni].items():
                        avg[bname] = avg.get(bname, 0.0) + nw * inv_n

                # Blend self with neighbor average
                keys = set(wmap.keys()) | set(avg.keys())
                blended: dict[str, float] = {}
                for k in keys:
                    val = (1.0 - factor) * wmap.get(k, 0.0) + factor * avg.get(k, 0.0)
                    if val >= 1e-4:
                        blended[k] = val
                next_weights.append(blended)
            vert_weights = next_weights

    # Clamp to SL max 4 and normalize
    clamped = 0
    unweighted = 0
    final_weights: list[dict[str, float]] = []
    for wmap in vert_weights:
        items = [(k, v) for k, v in wmap.items() if v >= 1e-4]
        if len(items) > max_influences:
            clamped += 1
            items.sort(key=lambda kv: kv[1], reverse=True)
            items = items[:max_influences]
        total = sum(v for _, v in items)
        if total > 1e-9:
            final_weights.append({k: v / total for k, v in items})
        else:
            unweighted += 1
            final_weights.append({})

    active_groups, pruned_groups = _write_vertex_weights(obj, final_weights, prune_empty=True)
    return WeightCleanReport(
        mesh_name=obj.name,
        active_groups=active_groups,
        pruned_groups=pruned_groups,
        stripped_non_sl_groups=len(non_sl_names),
        clamped_vertices=clamped,
        unweighted_vertices=unweighted,
    )


def _sample_bvh_barycentric_weights(
    bvh: BVHTree,
    tris_list: list[tuple[int, int, int]],
    b_vert_co: list[Vector],
    b_vert_w: list[dict[str, float]],
    pt: Vector,
) -> dict[str, float]:
    """Query nearest triangle in bvh and return barycentric-interpolated vertex weights."""
    loc, _nrm, idx, _dist = bvh.find_nearest(pt)
    if loc is None or idx is None:
        return {}
    i0, i1, i2 = tris_list[idx]
    a, b, c = b_vert_co[i0], b_vert_co[i1], b_vert_co[i2]
    v0 = b - a
    v1 = c - a
    v2 = loc - a
    d00 = v0.dot(v0)
    d01 = v0.dot(v1)
    d11 = v1.dot(v1)
    d20 = v2.dot(v0)
    d21 = v2.dot(v1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-14:
        wa, wb, wc = 1.0, 0.0, 0.0
    else:
        wb = max(0.0, min(1.0, (d11 * d20 - d01 * d21) / denom))
        wc = max(0.0, min(1.0, (d00 * d21 - d01 * d20) / denom))
        wa = max(0.0, 1.0 - wb - wc)
        s = wa + wb + wc
        wa, wb, wc = wa / s, wb / s, wc / s
    out: dict[str, float] = {}
    for w_bary, vi in ((wa, i0), (wb, i1), (wc, i2)):
        if w_bary <= 1e-6:
            continue
        for k, wv in b_vert_w[vi].items():
            out[k] = out.get(k, 0.0) + wv * w_bary
    return out


def _detect_split_leg_garment(garment_obj: bpy.types.Object, arm_obj: bpy.types.Object) -> bool:
    """Return True if garment has two separate pant/trouser legs below the hip (not a skirt/dress)."""
    bones = arm_obj.data.bones
    if "mHipLeft" not in bones or "mKneeLeft" not in bones:
        return False
    hip_z = (arm_obj.matrix_world @ bones["mHipLeft"].head_local).z
    knee_z = (arm_obj.matrix_world @ bones["mKneeLeft"].head_local).z
    me = garment_obj.data
    mw = garment_obj.matrix_world

    # Check if garment extends down into the thighs/knees on BOTH sides
    has_left_thigh = False
    has_right_thigh = False
    leg_span = hip_z - knee_z
    mid_z_lo = knee_z + leg_span * 0.05
    mid_z_hi = knee_z + leg_span * 0.38  # Strictly mid-thigh to knee (well below crotch!)
    for v in me.vertices:
        p = mw @ v.co
        if mid_z_lo <= p.z <= mid_z_hi:
            if p.x > 0.04:
                has_left_thigh = True
            elif p.x < -0.04:
                has_right_thigh = True
        if has_left_thigh and has_right_thigh:
            break
    if not (has_left_thigh and has_right_thigh):
        return False

    # If edges cross x = 0 (or a centerline seam vertex bridges both sides) at mid-thigh/knee height,
    # it's a skirt/dress (NOT split pants/jeans!)
    bm = bmesh.new()
    bm.from_mesh(me)
    cross_at_mid = False
    for e in bm.edges:
        p0 = mw @ e.verts[0].co
        p1 = mw @ e.verts[1].co
        z_mid = 0.5 * (p0.z + p1.z)
        if mid_z_lo <= z_mid <= mid_z_hi and ((p0.x < -0.004 and p1.x > 0.004) or (p1.x < -0.004 and p0.x > 0.004)):
            cross_at_mid = True
            break
    if not cross_at_mid:
        for v in bm.verts:
            p = mw @ v.co
            if mid_z_lo <= p.z <= mid_z_hi and abs(p.x) <= 0.004:
                has_neg = False
                has_pos = False
                for e in v.link_edges:
                    ox = (mw @ e.other_vert(v).co).x
                    if ox < -0.004:
                        has_neg = True
                    elif ox > 0.004:
                        has_pos = True
                if has_neg and has_pos:
                    cross_at_mid = True
                    break
    bm.free()
    return not cross_at_mid


def _transfer_weights_side_aware_legs(
    garment_obj: bpy.types.Object,
    source_body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object,
    context: bpy.types.Context,
) -> bool:
    """Transfer weights for split-leg garments (jeans/pants/shorts) without cross-leg bleed.

    Uses geodesic topological flood-fill from the lower legs to classify Left vs Right
    leg membership even when inner thighs touch or slightly cross X=0 in rest pose,
    queries pure Left-side / Right-side body BVH trees, gently smooths any true
    topological crotch bridge, and synchronizes coincident unwelded seam vertices
    without ever merging across opposite inner thighs.
    """
    deps = context.evaluated_depsgraph_get()
    b_ev = source_body_obj.evaluated_get(deps)
    b_me = b_ev.to_mesh()
    b_me.calc_loop_triangles()

    arm_bones = set(arm_obj.data.bones.keys())
    b_vg_names = {
        vg.index: vg.name
        for vg in source_body_obj.vertex_groups
        if vg.name in arm_bones and is_sl_deform_bone(vg.name)
    }
    b_vert_co = [source_body_obj.matrix_world @ v.co for v in b_me.vertices]
    b_vert_w = [
        {b_vg_names[g.group]: float(g.weight) for g in v.groups if g.group in b_vg_names and g.weight > 1e-5}
        for v in b_me.vertices
    ]

    left_tris: list[tuple[int, int, int]] = []
    right_tris: list[tuple[int, int, int]] = []
    all_tris: list[tuple[int, int, int]] = []
    for tri in b_me.loop_triangles:
        v0, v1, v2 = tri.vertices[0], tri.vertices[1], tri.vertices[2]
        all_tris.append((v0, v1, v2))
        tri_bones = set().union(b_vert_w[v0].keys(), b_vert_w[v1].keys(), b_vert_w[v2].keys())
        cx = (b_vert_co[v0].x + b_vert_co[v1].x + b_vert_co[v2].x) / 3.0
        if cx >= -0.002 and not (tri_bones & _RIGHT_LEG_BONES):
            left_tris.append((v0, v1, v2))
        if cx <= 0.002 and not (tri_bones & _LEFT_LEG_BONES):
            right_tris.append((v0, v1, v2))
    b_ev.to_mesh_clear()

    if not left_tris or not right_tris or not all_tris:
        return False

    bvh_left = BVHTree.FromPolygons(b_vert_co, left_tris)
    bvh_right = BVHTree.FromPolygons(b_vert_co, right_tris)
    bvh_all = BVHTree.FromPolygons(b_vert_co, all_tris)

    me = garment_obj.data
    mw = garment_obj.matrix_world
    n_verts = len(me.vertices)
    hip_z = (arm_obj.matrix_world @ arm_obj.data.bones["mHipLeft"].head_local).z
    knee_z = (arm_obj.matrix_world @ arm_obj.data.bones["mKneeLeft"].head_local).z

    # Detect the body's true pelvis/crotch transition height from its own weights
    # (on avatars with touching inner thighs, pure leg weights extend well above inner-thigh contact)
    body_crotch_zs = [
        p.z
        for p, w in zip(b_vert_co, b_vert_w)
        if abs(p.x) < 0.015
        and knee_z < p.z <= hip_z
        and (w.get("mPelvis", 0.0) + w.get("PELVIS", 0.0)) >= 0.25
    ]
    z_body_crotch = min(body_crotch_zs) if body_crotch_zs else (hip_z - (hip_z - knee_z) * 0.18)

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    world_pts = [mw @ v.co for v in bm.verts]
    raw_adj: list[list[tuple[int, float]]] = [
        [(e.other_vert(v).index, (world_pts[v.index] - world_pts[e.other_vert(v).index]).length) for e in v.link_edges]
        for v in bm.verts
    ]

    # Geodesic multi-source Dijkstra along raw mesh edges from unambiguous Left/Right leg regions.
    # This classifies inner-thigh vertices that graze or cross X=0 onto their true topological leg!
    side = [0] * n_verts  # +1 = Left leg, -1 = Right leg, 0 = torso/unclassified
    gdist = [float("inf")] * n_verts
    heap: list[tuple[float, int, int]] = []
    seed_z_hi = hip_z - (hip_z - knee_z) * 0.10
    z_walk_hi = hip_z + 0.06
    for i, p in enumerate(world_pts):
        if p.z < seed_z_hi:
            if p.x > 0.04:
                gdist[i] = 0.0
                side[i] = 1
                heapq.heappush(heap, (0.0, i, 1))
            elif p.x < -0.04:
                gdist[i] = 0.0
                side[i] = -1
                heapq.heappush(heap, (0.0, i, -1))

    while heap:
        d, u, s = heapq.heappop(heap)
        if d > gdist[u]:
            continue
        for nb, elen in raw_adj[u]:
            if world_pts[nb].z > z_walk_hi:
                continue
            nd = d + elen
            if nd < gdist[nb]:
                gdist[nb] = nd
                side[nb] = s
                heapq.heappush(heap, (nd, nb, s))

    # Classify any remaining disconnected islands below hip_z by their component centroid X
    visited_unassigned: set[int] = set()
    for i in range(n_verts):
        if side[i] != 0 or world_pts[i].z > z_walk_hi or i in visited_unassigned:
            continue
        comp: list[int] = []
        stack = [i]
        visited_unassigned.add(i)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb, _ in raw_adj[cur]:
                if side[nb] == 0 and world_pts[nb].z <= z_walk_hi and nb not in visited_unassigned:
                    visited_unassigned.add(nb)
                    stack.append(nb)
        mean_x = sum(world_pts[vi].x for vi in comp) / len(comp)
        comp_side = 1 if mean_x >= 0.0 else -1
        for vi in comp:
            side[vi] = comp_side

    # Find true topological crotch-bridge edges where Left (+1) and Right (-1) wavefronts actually meet
    crotch_seed: set[int] = set()
    for e in bm.edges:
        u, v = e.verts[0].index, e.verts[1].index
        if side[u] * side[v] == -1 and min(world_pts[u].z, world_pts[v].z) <= hip_z + 0.03:
            crotch_seed.add(u)
            crotch_seed.add(v)
    bm.free()

    # Build side-safe coincident vertex groups (within 0.6mm):
    # - Above z_body_crotch: sync across L/R so fly & center-back seams stay locked together
    # - Below z_body_crotch: ONLY sync same-side vertices so grazing opposite inner thighs never merge!
    nbs: list[set[int]] = [{nb for nb, _ in raw_adj[i]} for i in range(n_verts)]
    kd = KDTree(n_verts)
    for i, p in enumerate(world_pts):
        kd.insert(p, i)
    kd.balance()

    coincident_groups: list[list[int]] = []
    seen_coin: set[int] = set()
    for i, p in enumerate(world_pts):
        if i in seen_coin:
            continue
        raw_hits = [idx for (_co, idx, _d) in kd.find_range(p, 0.0006)]
        if len(raw_hits) <= 1:
            continue
        if p.z >= z_body_crotch - 0.005:
            buckets = [raw_hits]
        else:
            pos_b = [idx for idx in raw_hits if side[idx] == 1]
            neg_b = [idx for idx in raw_hits if side[idx] == -1]
            zero_b = [idx for idx in raw_hits if side[idx] == 0]
            buckets = [b for b in (pos_b, neg_b, zero_b) if len(b) > 1]
        for grp in buckets:
            for a in grp:
                seen_coin.add(a)
                for b in grp:
                    if a != b:
                        nbs[a].add(b)
            coincident_groups.append(grp)

    # Expand 2 topological rings around true welded crotch-bridge edges (if any exist)
    crotch_zone: set[int] = set(crotch_seed)
    frontier = set(crotch_seed)
    for _ in range(2):
        nxt: set[int] = set()
        for i in frontier:
            for nb in nbs[i]:
                if nb not in crotch_zone and world_pts[nb].z >= z_body_crotch - 0.04:
                    crotch_zone.add(nb)
                    nxt.add(nb)
        frontier = nxt

    # Pure topological side-aware BVH weight sampling
    vw: list[dict[str, float]] = []
    for i, pt in enumerate(world_pts):
        if pt.z > z_body_crotch + 0.03:
            wmap = _sample_bvh_barycentric_weights(bvh_all, all_tris, b_vert_co, b_vert_w, pt)
        elif side[i] == 1:
            wmap = _sample_bvh_barycentric_weights(bvh_left, left_tris, b_vert_co, b_vert_w, pt)
        elif side[i] == -1:
            wmap = _sample_bvh_barycentric_weights(bvh_right, right_tris, b_vert_co, b_vert_w, pt)
        else:
            wmap = _sample_bvh_barycentric_weights(bvh_all, all_tris, b_vert_co, b_vert_w, pt)

        items = sorted(((k, val) for k, val in wmap.items() if val >= 1e-4), key=lambda kv: kv[1], reverse=True)[:SL_MAX_WEIGHTS]
        tot = sum(val for _, val in items)
        vw.append({k: val / tot for k, val in items} if tot > 1e-9 else {})

    # Gentle localized smooth ONLY on true topological crotch-bridge seam (for welded trousers)
    if crotch_zone:
        for _ in range(3):
            next_vw = list(vw)
            for i in crotch_zone:
                if not nbs[i]:
                    continue
                avg: dict[str, float] = {}
                inv_n = 1.0 / len(nbs[i])
                for nb in nbs[i]:
                    for k, val in vw[nb].items():
                        avg[k] = avg.get(k, 0.0) + val * inv_n
                blended = {k: 0.50 * vw[i].get(k, 0.0) + 0.50 * avg.get(k, 0.0) for k in set(vw[i]) | set(avg)}
                items = sorted(((k, val) for k, val in blended.items() if val >= 1e-4), key=lambda kv: kv[1], reverse=True)[:SL_MAX_WEIGHTS]
                tot = sum(val for _, val in items)
                if tot > 1e-9:
                    next_vw[i] = {k: val / tot for k, val in items}
            vw = next_vw

    # Synchronize side-safe coincident unwelded seam vertices so adjacent panel edges deform in lockstep
    for grp in coincident_groups:
        avg: dict[str, float] = {}
        inv_g = 1.0 / len(grp)
        for vi in grp:
            for k, val in vw[vi].items():
                avg[k] = avg.get(k, 0.0) + val * inv_g
        items = sorted(((k, val) for k, val in avg.items() if val >= 1e-4), key=lambda kv: kv[1], reverse=True)[:SL_MAX_WEIGHTS]
        tot = sum(val for _, val in items)
        if tot > 1e-9:
            synced = {k: val / tot for k, val in items}
            for vi in grp:
                vw[vi] = dict(synced)

    _write_vertex_weights(garment_obj, vw, prune_empty=True)
    return True


def _transfer_weights_multi_source(
    garment_obj: bpy.types.Object,
    source_body_objs: list[bpy.types.Object],
    arm_obj: bpy.types.Object,
    context: bpy.types.Context,
) -> bool:
    """Transfer SL weights from multiple overlapping body meshes (e.g. Foot_High_L + Foot_High_R).

    Combines evaluated world-space triangles from all source meshes and uses pure
    Left/Right BVH separation when sources span both sides of X=0 so paired
    extremities (shoes, boots, gloves, cuffs) never cross-contaminate across X=0.
    """
    deps = context.evaluated_depsgraph_get()
    arm_bones = set(arm_obj.data.bones.keys())

    b_vert_co: list[Vector] = []
    b_vert_w: list[dict[str, float]] = []
    left_tris: list[tuple[int, int, int]] = []
    right_tris: list[tuple[int, int, int]] = []
    all_tris: list[tuple[int, int, int]] = []

    for src_obj in source_body_objs:
        if src_obj is None or src_obj.type != 'MESH' or src_obj == garment_obj:
            continue
        ev = src_obj.evaluated_get(deps)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        mw = src_obj.matrix_world
        vg_names = {
            vg.index: vg.name
            for vg in src_obj.vertex_groups
            if vg.name in arm_bones and is_sl_deform_bone(vg.name)
        }
        offset = len(b_vert_co)
        for v in me.vertices:
            b_vert_co.append(mw @ v.co)
            b_vert_w.append(
                {vg_names[g.group]: float(g.weight) for g in v.groups if g.group in vg_names and g.weight > 1e-5}
            )
        for tri in me.loop_triangles:
            i0 = offset + tri.vertices[0]
            i1 = offset + tri.vertices[1]
            i2 = offset + tri.vertices[2]
            all_tris.append((i0, i1, i2))
            cx = (b_vert_co[i0].x + b_vert_co[i1].x + b_vert_co[i2].x) / 3.0
            if cx >= -0.002:
                left_tris.append((i0, i1, i2))
            if cx <= 0.002:
                right_tris.append((i0, i1, i2))
        ev.to_mesh_clear()

    if not all_tris:
        return False

    bvh_all = BVHTree.FromPolygons(b_vert_co, all_tris)
    use_lr = bool(left_tris and right_tris)
    bvh_left = BVHTree.FromPolygons(b_vert_co, left_tris) if use_lr else bvh_all
    bvh_right = BVHTree.FromPolygons(b_vert_co, right_tris) if use_lr else bvh_all

    gmw = garment_obj.matrix_world
    vw: list[dict[str, float]] = []
    for v in garment_obj.data.vertices:
        pt = gmw @ v.co
        if use_lr and pt.x > 0.002:
            wmap = _sample_bvh_barycentric_weights(bvh_left, left_tris, b_vert_co, b_vert_w, pt)
        elif use_lr and pt.x < -0.002:
            wmap = _sample_bvh_barycentric_weights(bvh_right, right_tris, b_vert_co, b_vert_w, pt)
        else:
            wmap = _sample_bvh_barycentric_weights(bvh_all, all_tris, b_vert_co, b_vert_w, pt)

        items = sorted(((k, val) for k, val in wmap.items() if val >= 1e-4), key=lambda kv: kv[1], reverse=True)[:SL_MAX_WEIGHTS]
        tot = sum(val for _, val in items)
        vw.append({k: val / tot for k, val in items} if tot > 1e-9 else {})

    _write_vertex_weights(garment_obj, vw, prune_empty=True)
    return True


def bind_and_transfer_weights(
    garment_obj: bpy.types.Object,
    source_body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object,
    context: bpy.types.Context | None = None,
    smooth_iterations: int = 2,
    smooth_factor: float = 0.5,
    apply_transforms: bool = True,
    side_aware_legs: bool = True,
    extra_source_bodies: list[bpy.types.Object] | None = None,
) -> RiggingReport:
    """One-click bind garment to normalized SL rig and transfer + clean weights from body."""
    if context is None:
        context = bpy.context
    if garment_obj is None or garment_obj.type != 'MESH':
        raise ValueError("Garment must be a MESH object.")
    if source_body_obj is None or source_body_obj.type != 'MESH':
        raise ValueError("Source body must be a MESH object.")
    if arm_obj is None or arm_obj.type != 'ARMATURE':
        raise ValueError("Target rig must be an ARMATURE object.")
    if garment_obj == source_body_obj:
        raise ValueError("Garment and source body cannot be the same object.")

    prev_active = context.view_layer.objects.active
    prev_selected = list(context.selected_objects)
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    try:
        # 1. Bake object transforms into mesh vertices cleanly if requested
        if apply_transforms:
            mw = garment_obj.matrix_world.copy()
            is_identity = all(
                abs(mw[r][c] - (1.0 if r == c else 0.0)) < 1e-6
                for r in range(4)
                for c in range(4)
            )
            if not is_identity:
                garment_obj.data.transform(mw)
                garment_obj.data.update()
            garment_obj.parent = None
            garment_obj.matrix_world = Matrix.Identity(4)

        # 2. Clear existing vertex groups and old Armature/DataTransfer modifiers
        garment_obj.vertex_groups.clear()
        for mod in list(garment_obj.modifiers):
            if mod.type in {'ARMATURE', 'DATA_TRANSFER'}:
                garment_obj.modifiers.remove(mod)

        # 3. Transfer weights:
        #    - Multi-source BVH transfer when garment spans multiple body parts (e.g. Foot_High_L + Foot_High_R)
        #    - Pure Side-Aware Leg Transfer for split-leg garments (jeans/pants/shorts)
        #    - Standard Blender Data Transfer (POLYINTERP_NEAREST) for single-body tops/dresses/skirts
        extra_sources = [o for o in (extra_source_bodies or []) if o is not None and o != source_body_obj and o != garment_obj]
        used_custom_transfer = False
        if extra_sources:
            used_custom_transfer = _transfer_weights_multi_source(
                garment_obj=garment_obj,
                source_body_objs=[source_body_obj, *extra_sources],
                arm_obj=arm_obj,
                context=context,
            )
        elif side_aware_legs and _detect_split_leg_garment(garment_obj, arm_obj):
            used_custom_transfer = _transfer_weights_side_aware_legs(
                garment_obj=garment_obj,
                source_body_obj=source_body_obj,
                arm_obj=arm_obj,
                context=context,
            )

        if not used_custom_transfer:
            # Create matching SL vertex groups from source body
            arm_bone_names = set(arm_obj.data.bones.keys())
            for vg in source_body_obj.vertex_groups:
                if vg.name in arm_bone_names and is_sl_deform_bone(vg.name):
                    garment_obj.vertex_groups.new(name=vg.name)

            for o in context.selected_objects:
                o.select_set(False)
            garment_obj.select_set(True)
            context.view_layer.objects.active = garment_obj

            dt = garment_obj.modifiers.new(name="AtelierSL_WeightTransfer", type='DATA_TRANSFER')
            dt.object = source_body_obj
            dt.use_vert_data = True
            dt.data_types_verts = {'VGROUP_WEIGHTS'}
            dt.vert_mapping = 'POLYINTERP_NEAREST'
            bpy.ops.object.modifier_apply(modifier=dt.name)

        # 4. Smooth + enforce SL 4-bone limit, normalize, and prune empty groups
        if smooth_iterations > 0:
            clean_rep = smooth_weights(
                garment_obj,
                iterations=smooth_iterations,
                factor=smooth_factor,
                max_influences=SL_MAX_WEIGHTS,
                arm_obj=arm_obj,
            )
        else:
            clean_rep = clean_and_limit_weights(
                garment_obj,
                arm_obj=arm_obj,
                max_influences=SL_MAX_WEIGHTS,
            )

        # 5. Bind to normalized SL armature and tag as an AtelierSL-rigged garment
        garment_obj.parent = arm_obj
        garment_obj.matrix_parent_inverse = Matrix.Identity(4)
        garment_obj["atelier_garment"] = True
        amod = garment_obj.modifiers.new(name="AtelierSL_Armature", type='ARMATURE')
        amod.object = arm_obj
        amod.use_vertex_groups = True

        src_label = (
            " + ".join([source_body_obj.name, *(o.name for o in extra_sources)])
            if extra_sources
            else source_body_obj.name
        )
        return RiggingReport(
            garment_name=garment_obj.name,
            source_body_name=src_label,
            armature_name=arm_obj.name,
            active_groups=clean_rep.active_groups,
            pruned_groups=clean_rep.pruned_groups,
            clamped_vertices=clean_rep.clamped_vertices,
            unweighted_vertices=clean_rep.unweighted_vertices,
            smooth_iterations=smooth_iterations,
        )
    finally:
        for o in context.selected_objects:
            o.select_set(False)
        for o in prev_selected:
            if o.name in bpy.data.objects:
                o.select_set(True)
        if prev_active and prev_active.name in bpy.data.objects:
            context.view_layer.objects.active = prev_active


def reset_rig_pose_transforms(arm_obj: bpy.types.Object) -> int:
    """Clear all Pose Mode bone rotations/locations/scales back to Rest Pose."""
    if arm_obj is None or arm_obj.type != 'ARMATURE' or arm_obj.pose is None:
        return 0
    count = 0
    for pb in arm_obj.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)
        count += 1
    return count


def has_auto_refine_snapshot(obj: bpy.types.Object | None) -> bool:
    """Return True if an Undo snapshot exists for obj's pre-auto-refine weights."""
    if obj is None or obj.type != 'MESH' or obj.data is None:
        return False
    snap = _PRE_REFINE_WEIGHT_SNAPSHOTS.get(obj.name)
    return snap is not None and snap[0] == len(obj.data.vertices)


def undo_auto_refine_weights(
    obj: bpy.types.Object,
    context: bpy.types.Context | None = None,
) -> tuple[int, int]:
    """Restore obj's exact vertex weights from before the last Auto-Refine call.

    Works even after switching test poses or changing modes to inspect the mesh.
    Returns (restored_group_count, vertex_count).
    """
    if context is None:
        context = bpy.context
    if obj is None or obj.type != 'MESH' or obj.data is None:
        raise ValueError("Target object must be a MESH.")

    snap = _PRE_REFINE_WEIGHT_SNAPSHOTS.get(obj.name)
    if snap is None or snap[0] != len(obj.data.vertices):
        raise ValueError(f"No matching Auto-Refine weight snapshot available for '{obj.name}'.")

    n_verts, group_names, saved_weights = snap

    obj.vertex_groups.clear()
    name_to_vg = {name: obj.vertex_groups.new(name=name) for name in group_names}
    group_entries: dict[str, list[tuple[int, float]]] = {name: [] for name in group_names}
    for vi, wmap in enumerate(saved_weights):
        for name, w in wmap.items():
            if w > 0.0 and name in group_entries:
                group_entries[name].append((vi, w))
    for name, entries in group_entries.items():
        vg = name_to_vg[name]
        for vi, w in entries:
            vg.add((vi,), w, 'REPLACE')

    _PRE_REFINE_WEIGHT_SNAPSHOTS.pop(obj.name, None)
    obj.data.update()
    context.view_layer.update()
    return len(group_names), n_verts


def auto_refine_weights_for_poses(
    obj: bpy.types.Object,
    arm_obj: bpy.types.Object,
    source_body_obj: bpy.types.Object | None = None,
    pose_ids: tuple[str, ...] | list[str] | None = None,
    rounds: int = 10,
    sub_steps: int = 3,
    strain_threshold: float = 0.10,
    max_alpha: float = 0.85,
    skin_lock_dist: float = 0.018,
    loose_full_dist: float = 0.045,
    max_influences: int = SL_MAX_WEIGHTS,
    context: bpy.types.Context | None = None,
) -> PoseWeightRefineReport:
    """Body-aware pose-driven weight smoothing across QA test poses.

    Evaluates Linear Blend Skinning edge strain across one or more non-destructive
    QA poses (Walk, Sit, Leg Spread, Arms Up/Down, Torso Twist, or the rig's
    current active pose) and adaptively smooths weights ONLY on loose/bridging
    cloth regions (such as flowing skirt pleats between the legs or wide bell
    sleeves) while keeping skin-hugging regions (elbows, bust, ribs, buttocks,
    waist; within `skin_lock_dist` of `source_body_obj`) locked to their exact
    body-transferred weights so skin does not poke through in bent poses.
    """
    if context is None:
        context = bpy.context
    if obj is None or obj.type != 'MESH':
        raise ValueError("Target object must be a MESH.")
    if arm_obj is None or arm_obj.type != 'ARMATURE' or arm_obj.pose is None:
        raise ValueError("Target rig must be an ARMATURE.")
    if len(obj.vertex_groups) == 0:
        raise ValueError(f"'{obj.name}' has no vertex groups yet. Run Bind & Transfer Weights first.")

    rounds = max(1, int(rounds))
    sub_steps = max(1, int(sub_steps))
    strain_threshold = max(0.01, float(strain_threshold))
    max_alpha = max(0.1, min(0.95, float(max_alpha)))

    # Snapshot current Pose Mode state so the user's viewport pose is preserved verbatim
    prev_pose_mats = {pb.name: pb.matrix_basis.copy() for pb in arm_obj.pose.bones}
    prev_active_tag = arm_obj.get(ACTIVE_TEST_POSE_PROP, "REST")

    me = obj.data
    n_verts = len(me.vertices)
    rest_co = [v.co.copy() for v in me.vertices]

    pose_skin_mats: dict[str, dict[str, Matrix]] = {}
    used_pose_ids: list[str] = []
    loose_factor = [1.0] * n_verts

    try:
        # Compute rest-pose distance from garment vertices to the body mesh so
        # tight skin-hugging areas stay locked (preventing elbow/rib/hip poke-through!)
        if source_body_obj is not None and source_body_obj.type == 'MESH':
            apply_test_pose(arm_obj, "REST", context=context)
            deps = context.evaluated_depsgraph_get()
            bvh_body = BVHTree.FromObject(source_body_obj, deps)
            span = max(1e-4, float(loose_full_dist) - float(skin_lock_dist))
            mw_obj = obj.matrix_world
            mw_body_inv = source_body_obj.matrix_world.inverted()
            xform = mw_body_inv @ mw_obj
            for i, co in enumerate(rest_co):
                loc, _norm, _idx, dist = bvh_body.find_nearest(xform @ co)
                if loc is not None:
                    loose_factor[i] = max(0.0, min(1.0, (dist - skin_lock_dist) / span))
                else:
                    loose_factor[i] = 1.0
            # Restore previous pose before inspecting CURRENT if needed
            for pb in arm_obj.pose.bones:
                pb.matrix_basis = prev_pose_mats[pb.name]
            arm_obj[ACTIVE_TEST_POSE_PROP] = prev_active_tag
            context.view_layer.update()

        if pose_ids is not None and len(pose_ids) == 1 and pose_ids[0] == "CURRENT":
            context.view_layer.update()
            pose_skin_mats["CURRENT"] = {
                pb.name: pb.matrix @ arm_obj.data.bones[pb.name].matrix_local.inverted()
                for pb in arm_obj.pose.bones
            }
            used_pose_ids = [str(prev_active_tag)]
        else:
            targets = list(pose_ids) if pose_ids else list(DEFAULT_QA_REFINE_POSES)
            for pid in targets:
                if pid == "REST":
                    continue
                apply_test_pose(arm_obj, pid, context=context)
                pose_skin_mats[pid] = {
                    pb.name: pb.matrix @ arm_obj.data.bones[pb.name].matrix_local.inverted()
                    for pb in arm_obj.pose.bones
                }
                used_pose_ids.append(pid)
    finally:
        for pb in arm_obj.pose.bones:
            pb.matrix_basis = prev_pose_mats[pb.name]
        arm_obj[ACTIVE_TEST_POSE_PROP] = prev_active_tag
        context.view_layer.update()

    if not pose_skin_mats:
        raise ValueError("No non-rest poses available to evaluate.")

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    edges = [
        (e.verts[0].index, e.verts[1].index, (e.verts[0].co - e.verts[1].co).length)
        for e in bm.edges
    ]
    neighbors = [[e.other_vert(v).index for e in v.link_edges] for v in bm.verts]
    bm.free()

    valid_bones = set(arm_obj.data.bones.keys())
    vw, _ = _read_vertex_weights(obj, valid_bone_names=valid_bones)

    def _measure_strain(weights_list: list[dict[str, float]]) -> tuple[list[float], float, float]:
        max_v = [0.0] * n_verts
        peak = 0.0
        for mats in pose_skin_mats.values():
            posed = [None] * n_verts
            for i, wmap in enumerate(weights_list):
                co = rest_co[i]
                if not wmap:
                    posed[i] = co
                    continue
                acc = Vector((0.0, 0.0, 0.0))
                for bname, w in wmap.items():
                    m = mats.get(bname)
                    acc += (m @ co) * w if m is not None else co * w
                posed[i] = acc
            for u, v_idx, rest_len in edges:
                if rest_len < 1e-5:
                    continue
                strain = abs((posed[u] - posed[v_idx]).length / rest_len - 1.0)
                if strain > max_v[u]:
                    max_v[u] = strain
                if strain > max_v[v_idx]:
                    max_v[v_idx] = strain
                if strain > peak:
                    peak = strain
        s_sorted = sorted(max_v)
        p99 = s_sorted[int(0.99 * (n_verts - 1))] if n_verts > 0 else 0.0
        return max_v, p99, peak

    v_strain_0, p99_before, peak_before = _measure_strain(vw)
    touched_verts: set[int] = set()

    for _round in range(rounds):
        v_strain = v_strain_0 if _round == 0 else _measure_strain(vw)[0]

        # Diffuse high-strain signal 3 rings outward for smooth feathering across wide folds
        heat = list(v_strain)
        for _ in range(3):
            new_heat = list(heat)
            for i, nbs in enumerate(neighbors):
                if nbs:
                    mx = max(heat[nb] for nb in nbs)
                    if mx * 0.72 > new_heat[i]:
                        new_heat[i] = mx * 0.72
            heat = new_heat

        for _sub in range(sub_steps):
            next_vw: list[dict[str, float]] = []
            for i, wmap in enumerate(vw):
                lf = loose_factor[i]
                h = heat[i]
                nbs = neighbors[i]
                if lf <= 1e-3 or h <= strain_threshold or not nbs:
                    next_vw.append(wmap)
                    continue
                touched_verts.add(i)
                alpha = lf * min(max_alpha, (h - strain_threshold) / 0.25)
                inv_n = 1.0 / len(nbs)
                avg: dict[str, float] = {}
                for nb in nbs:
                    for k, val in vw[nb].items():
                        avg[k] = avg.get(k, 0.0) + val * inv_n
                keys = set(wmap.keys()) | set(avg.keys())
                blended: dict[str, float] = {}
                for k in keys:
                    val = (1.0 - alpha) * wmap.get(k, 0.0) + alpha * avg.get(k, 0.0)
                    if val >= 1e-4:
                        blended[k] = val
                items = sorted(blended.items(), key=lambda kv: kv[1], reverse=True)[:max_influences]
                tot = sum(v for _, v in items)
                next_vw.append({k: v / tot for k, v in items} if tot > 1e-9 else wmap)
            vw = next_vw

    _, p99_after, peak_after = _measure_strain(vw)

    # Final SL max-4 + normalize pass and write back to mesh
    clamped = 0
    unweighted = 0
    final_weights: list[dict[str, float]] = []
    for wmap in vw:
        items = [(k, v) for k, v in wmap.items() if v >= 1e-4]
        if len(items) > max_influences:
            clamped += 1
            items.sort(key=lambda kv: kv[1], reverse=True)
            items = items[:max_influences]
        tot = sum(v for _, v in items)
        if tot > 1e-9:
            final_weights.append({k: v / tot for k, v in items})
        else:
            unweighted += 1
            final_weights.append({})

    # Snapshot exact pre-refine vertex groups & weights for 1-click Undo even after posing!
    idx_to_name_raw = {vg.index: vg.name for vg in obj.vertex_groups}
    raw_group_names = [vg.name for vg in obj.vertex_groups]
    raw_vert_weights: list[dict[str, float]] = []
    for v in me.vertices:
        rmap: dict[str, float] = {}
        for g in v.groups:
            gname = idx_to_name_raw.get(g.group)
            if gname is not None and g.weight > 0.0:
                rmap[gname] = float(g.weight)
        raw_vert_weights.append(rmap)
    _PRE_REFINE_WEIGHT_SNAPSHOTS[obj.name] = (n_verts, raw_group_names, raw_vert_weights)

    active_groups, _ = _write_vertex_weights(obj, final_weights, prune_empty=True)
    me.update()
    context.view_layer.update()

    return PoseWeightRefineReport(
        mesh_name=obj.name,
        poses_evaluated=tuple(used_pose_ids),
        rounds=rounds,
        peak_strain_before=peak_before,
        peak_strain_after=peak_after,
        p99_strain_before=p99_before,
        p99_strain_after=p99_after,
        refined_vertices=len(touched_verts),
        active_groups=active_groups,
        clamped_vertices=clamped,
        unweighted_vertices=unweighted,
    )
