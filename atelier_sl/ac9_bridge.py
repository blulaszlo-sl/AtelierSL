# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional AC9 Cloth Sim Bridge for AtelierSL.

Provides a clean, loosely coupled workflow between AtelierSL normalized Second
Life bodies and AC9 Cloth Sim (or any external cloth-draping tool):
- Read-only detection via AC9's public `ac9_companion_state(context)` hook.
- One-click Collision Mannequin preparation (switches body to A-Pose if desired,
  creates a clean static, manifold-ready mannequin mesh in -Y metric space, and
  assigns it to `scene.ac9_cloth_sim.body` when AC9 is installed).
- One-click Draped Garment ingestion (evaluates AC9's simulated result or
  `AC9_Guide_*` retopo mesh into a clean standalone mesh copy, welds seam edges,
  removes helper shape keys while preserving real-scale pattern UVs, and leaves
  the original AC9 simulation untouched for iteration).
"""

from __future__ import annotations

import importlib
import sys
from dataclasses import dataclass

import bmesh
import bpy
from mathutils import Matrix

from .pose_tools import detect_current_pose, switch_rig_pose

AC9_GUIDE_PREFIX = "AC9_Guide_"
AC9_FLAT_SHAPEKEY = "UVMap_Flattened"


@dataclass
class Ac9Status:
    installed: bool
    body_name: str | None = None
    result_object_name: str | None = None
    piece_count: int = 0
    has_cache: bool = False
    frozen: bool | None = None


@dataclass
class MannequinReport:
    mannequin_name: str
    source_body_name: str
    pose_used: str
    vertex_count: int
    assigned_to_ac9: bool


@dataclass
class GarmentIngestReport:
    source_name: str
    garment_name: str
    vertices_before_weld: int
    vertices_after_weld: int
    welded_vertices: int
    has_uv_map: bool


def _find_ac9_module():
    """Return the loaded ac9_cloth_sim extension module if installed and enabled."""
    for mod_name in (
        "bl_ext.user_default.ac9_cloth_sim",
        "bl_ext.blender_org.ac9_cloth_sim",
        "ac9_cloth_sim",
    ):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, "ac9_companion_state"):
            return mod
    # Fallback scan for any extension repository containing ac9_cloth_sim
    for mod_name, mod in list(sys.modules.items()):
        if mod_name.endswith(".ac9_cloth_sim") and hasattr(mod, "ac9_companion_state"):
            return mod
    return None


def is_ac9_available(context: bpy.types.Context | None = None) -> bool:
    """Return True if AC9 Cloth Sim is installed and currently registered in Blender."""
    ctx = context or bpy.context
    return hasattr(ctx.scene, "ac9_cloth_sim")


def get_ac9_status(context: bpy.types.Context | None = None) -> Ac9Status:
    """Read-only inspection of AC9 Cloth Sim state via ac9_companion_state(context)."""
    ctx = context or bpy.context
    if not hasattr(ctx.scene, "ac9_cloth_sim"):
        return Ac9Status(installed=False)
    mod = _find_ac9_module()

    status = Ac9Status(installed=True)
    if mod is not None:
        try:
            snap = mod.ac9_companion_state(ctx)
            if isinstance(snap, dict):
                placement = snap.get("placement") or {}
                execution = snap.get("execution") or {}
                status.body_name = placement.get("body")
                status.result_object_name = execution.get("result_object")
                status.piece_count = int(snap.get("piece_count") or 0)
                status.has_cache = int(execution.get("cache_modifier_count") or 0) > 0
                status.frozen = execution.get("frozen")
                return status
        except Exception:
            pass

    # Lightweight fallback via scene.ac9_cloth_sim pointer if snapshot unavailable
    ac9_props = getattr(ctx.scene, "ac9_cloth_sim", None)
    if ac9_props is not None:
        body = getattr(ac9_props, "body", None)
        status.body_name = body.name if body is not None else None
    return status


def prepare_ac9_mannequin(
    source_body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None = None,
    context: bpy.types.Context | None = None,
    ensure_a_pose: bool = True,
    assign_to_ac9: bool = True,
) -> tuple[bpy.types.Object, MannequinReport]:
    """Create a clean static collision mannequin from a normalized SL body for draping.

    Leaves the original normalized body + rig completely untouched so it remains
    ready for weight transfer once the garment drape finishes.
    """
    if context is None:
        context = bpy.context
    if source_body_obj is None or source_body_obj.type != 'MESH':
        raise ValueError("Source body must be a MESH object.")

    pose_used = "UNKNOWN"
    if arm_obj is not None and arm_obj.type == 'ARMATURE':
        if ensure_a_pose and detect_current_pose(arm_obj) != "A_POSE":
            switch_rig_pose(arm_obj, "A_POSE", context=context)
        pose_used = detect_current_pose(arm_obj)

    # Evaluate source body cleanly into a static mesh copy in world (-Y metric) space
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    eval_obj = source_body_obj.evaluated_get(depsgraph)
    eval_me = eval_obj.to_mesh()
    try:
        bm = bmesh.new()
        bm.from_mesh(eval_me)
        bm.transform(source_body_obj.matrix_world)
        # Weld any tiny duplicate vertices along UV/part seams for cleaner cloth collision
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-4)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])

        mann_name = f"{source_body_obj.name}_AC9_Mannequin"
        existing = bpy.data.objects.get(mann_name)
        if existing is not None:
            bpy.data.objects.remove(existing, do_unlink=True)

        me = bpy.data.meshes.new(mann_name)
        bm.to_mesh(me)
        bm.free()
        me.update()
    finally:
        eval_obj.to_mesh_clear()

    # Place in a dedicated collection so it never mixes with exportable garments
    coll_name = "AtelierSL: AC9 Mannequin"
    coll = bpy.data.collections.get(coll_name)
    if coll is None:
        coll = bpy.data.collections.new(coll_name)
        context.scene.collection.children.link(coll)

    mann_obj = bpy.data.objects.new(mann_name, me)
    mann_obj.matrix_world = Matrix.Identity(4)
    coll.objects.link(mann_obj)

    assigned = False
    if assign_to_ac9 and hasattr(context.scene, "ac9_cloth_sim"):
        try:
            context.scene.ac9_cloth_sim.body = mann_obj
            assigned = True
        except Exception:
            assigned = False

    return mann_obj, MannequinReport(
        mannequin_name=mann_obj.name,
        source_body_name=source_body_obj.name,
        pose_used=pose_used,
        vertex_count=len(me.vertices),
        assigned_to_ac9=assigned,
    )


def find_ac9_garment_candidate(context: bpy.types.Context | None = None) -> bpy.types.Object | None:
    """Locate the most likely AC9 draped garment object (result_object, AC9_Guide_*, or active)."""
    ctx = context or bpy.context
    status = get_ac9_status(ctx)
    if status.result_object_name:
        obj = ctx.scene.objects.get(status.result_object_name)
        if obj is not None and obj.type == 'MESH':
            return obj

    # Prefer explicit AC9 retopo guide objects if present
    for obj in ctx.scene.objects:
        if obj.type == 'MESH' and obj.name.startswith(AC9_GUIDE_PREFIX):
            return obj

    # Fallback: currently active mesh if it looks like a simulated cloth mesh
    active = ctx.active_object
    if active is not None and active.type == 'MESH':
        return active
    return None


def ingest_ac9_garment(
    source_obj: bpy.types.Object | None = None,
    context: bpy.types.Context | None = None,
    weld_seams: bool = True,
    weld_distance: float = 0.0015,
    garment_name: str | None = None,
) -> tuple[bpy.types.Object, GarmentIngestReport]:
    """Freeze & copy an AC9 draped mesh (or selected cloth mesh) into an SL-ready garment.

    Preserves flat-pattern UVs, welds open seam gaps cleanly, strips helper shape
    keys (such as UVMap_Flattened), applies world transforms, and leaves the
    original AC9 object untouched so the creator can continue iterating on patterns.
    """
    if context is None:
        context = bpy.context

    if source_obj is None:
        source_obj = find_ac9_garment_candidate(context)
    if source_obj is None or source_obj.type != 'MESH':
        raise ValueError("No AC9 draped garment or mesh object found to ingest.")

    # Temporarily ensure AC9's flat-pattern helper shape key (UVMap_Flattened) is not active
    # or soloed so we always capture the 3D draped garment, leaving source_obj untouched after.
    prev_show_only = getattr(source_obj, "show_only_shape_key", False)
    prev_active_sk = getattr(source_obj, "active_shape_key_index", 0)
    muted_keys: list[tuple[bpy.types.ShapeKey, bool]] = []
    if source_obj.data.shape_keys is not None:
        source_obj.show_only_shape_key = False
        source_obj.active_shape_key_index = 0
        for kb in source_obj.data.shape_keys.key_blocks:
            if kb.name == AC9_FLAT_SHAPEKEY or kb.name.endswith("_Flattened"):
                muted_keys.append((kb, kb.mute))
                kb.mute = True

    out_name = garment_name or f"{source_obj.name}_SL_Garment"
    bm = bmesh.new()
    src_materials = []
    try:
        context.view_layer.update()
        depsgraph = context.evaluated_depsgraph_get()
        eval_obj = source_obj.evaluated_get(depsgraph)
        eval_me = eval_obj.to_mesh(preserve_all_data_layers=False, depsgraph=depsgraph)
        try:
            bm.from_mesh(eval_me)
            src_materials = list(eval_me.materials)
        finally:
            eval_obj.to_mesh_clear()
    finally:
        for kb, was_muted in muted_keys:
            kb.mute = was_muted
        if source_obj.data.shape_keys is not None:
            source_obj.show_only_shape_key = prev_show_only
            source_obj.active_shape_key_index = prev_active_sk

    bm.transform(source_obj.matrix_world)

    verts_before = len(bm.verts)
    if weld_seams and weld_distance > 0.0 and verts_before > 0:
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=float(weld_distance))
    verts_after = len(bm.verts)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])

    # Write into a fresh mesh datablock (guaranteed zero leftover shape keys / AC9 props)
    clean_me = bpy.data.meshes.new(out_name)
    for mat in src_materials:
        clean_me.materials.append(mat)
    bm.to_mesh(clean_me)
    bm.free()
    clean_me.update()

    # Link into dedicated Garments collection
    coll_name = "AtelierSL: Garments"
    coll = bpy.data.collections.get(coll_name)
    if coll is None:
        coll = bpy.data.collections.new(coll_name)
        context.scene.collection.children.link(coll)

    garment_obj = bpy.data.objects.new(out_name, clean_me)
    garment_obj.matrix_world = Matrix.Identity(4)
    coll.objects.link(garment_obj)

    # Select the newly ingested garment so the creator can immediately click Bind & Transfer Weights
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in context.selected_objects:
        o.select_set(False)
    garment_obj.select_set(True)
    context.view_layer.objects.active = garment_obj

    return garment_obj, GarmentIngestReport(
        source_name=source_obj.name,
        garment_name=garment_obj.name,
        vertices_before_weld=verts_before,
        vertices_after_weld=verts_after,
        welded_vertices=max(0, verts_before - verts_after),
        has_uv_map=len(clean_me.uv_layers) > 0,
    )
