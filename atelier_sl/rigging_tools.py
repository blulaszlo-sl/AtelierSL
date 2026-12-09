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

import bmesh
import bpy
from mathutils import Matrix

from .sl_skeleton import is_sl_deform_bone

SL_MAX_WEIGHTS = 4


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


def bind_and_transfer_weights(
    garment_obj: bpy.types.Object,
    source_body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object,
    context: bpy.types.Context | None = None,
    smooth_iterations: int = 2,
    smooth_factor: float = 0.5,
    apply_transforms: bool = True,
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

        # Create matching SL vertex groups from source body
        arm_bone_names = set(arm_obj.data.bones.keys())
        for vg in source_body_obj.vertex_groups:
            if vg.name in arm_bone_names and is_sl_deform_bone(vg.name):
                garment_obj.vertex_groups.new(name=vg.name)

        # 3. Apply Data Transfer (Nearest Face Interpolated)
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

        # 5. Bind to normalized SL armature
        garment_obj.parent = arm_obj
        garment_obj.matrix_parent_inverse = Matrix.Identity(4)
        amod = garment_obj.modifiers.new(name="AtelierSL_Armature", type='ARMATURE')
        amod.object = arm_obj
        amod.use_vertex_groups = True

        return RiggingReport(
            garment_name=garment_obj.name,
            source_body_name=source_body_obj.name,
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
