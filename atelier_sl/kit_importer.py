# SPDX-License-Identifier: GPL-3.0-or-later
"""Universal Second Life vendor dev-kit normalizer (Bring Your Own Kit).

Imports any user-supplied Second Life body developer kit (.blend) — spanning
Blender 2.79 through 5.x, Avastar or Standalone, +X or -Y facing, A-pose or
T-pose — and produces a clean, normalized deform-only SL armature + body mesh
collection in AtelierSL's canonical Blender Front (-Y) workspace while
preserving or synthesizing exact SL-space (+X) bind_mat and rest_mat matrices.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

import bpy
from mathutils import Matrix, Vector

from .rig_display import setup_rig_display_defaults
from .sl_skeleton import (
    ROT_SL_TO_WORKSPACE,
    is_sl_deform_bone,
    matrix_from_col_major,
    matrix_to_col_major,
    synthesize_sl_bind_and_rest_matrices,
)


@dataclass
class KitImportReport:
    kit_name: str
    source_file: str
    source_facing: str          # "SL_PLUS_X" or "BLENDER_MINUS_Y"
    detected_pose: str          # "A_POSE" or "T_POSE"
    armature_name: str
    bone_count: int
    mbone_count: int
    collision_vol_count: int
    bind_preserved_count: int
    bind_synthesized_count: int
    mesh_count: int
    stripped_bones_count: int
    stripped_vgroups_count: int
    mesh_names: list[str] = field(default_factory=list)


def _find_sl_armature(objects) -> bpy.types.Object | None:
    """Select the armature containing the most official SL deform bones (and mPelvis)."""
    best = None
    best_score = 0
    for obj in objects:
        if obj.type != 'ARMATURE' or obj.data is None:
            continue
        bones = obj.data.bones
        if "mPelvis" not in bones:
            continue
        score = sum(1 for b in bones if is_sl_deform_bone(b.name))
        if score > best_score:
            best_score = score
            best = obj
    return best


def _detect_facing(arm_obj: bpy.types.Object) -> str:
    """Detect whether the source armature faces +X (SL native) or -Y (Blender front)."""
    bones = arm_obj.data.bones
    mw = arm_obj.matrix_world
    # Prefer left/right shoulder or wrist or hip pairs
    for left_name, right_name in (
        ("mShoulderLeft", "mShoulderRight"),
        ("mWristLeft", "mWristRight"),
        ("mHipLeft", "mHipRight"),
    ):
        if left_name in bones and right_name in bones:
            p_l = mw @ bones[left_name].head_local
            p_r = mw @ bones[right_name].head_local
            left_vec = p_l - p_r
            if abs(left_vec.y) > abs(left_vec.x):
                return "SL_PLUS_X"
            return "BLENDER_MINUS_Y"
    return "BLENDER_MINUS_Y"


def _detect_pose(arm_obj: bpy.types.Object) -> str:
    """Detect whether the source armature is in A-pose or T-pose."""
    bones = arm_obj.data.bones
    mw = arm_obj.matrix_world
    if "mShoulderLeft" in bones and "mWristLeft" in bones:
        sh_z = (mw @ bones["mShoulderLeft"].head_local).z
        wr_z = (mw @ bones["mWristLeft"].head_local).z
        if (sh_z - wr_z) > 0.15:
            return "A_POSE"
    return "T_POSE"


def _collect_body_meshes(objects, src_arm: bpy.types.Object) -> list[bpy.types.Object]:
    """Collect real rigged body/part meshes belonging to src_arm, excluding widgets."""
    meshes = []
    for obj in objects:
        if obj.type != 'MESH' or obj.data is None:
            continue
        if obj.name.startswith("CustomShape_"):
            continue
        if len(obj.data.polygons) == 0:
            continue
        uses_arm = (obj.parent == src_arm) or any(
            m.type == 'ARMATURE' and m.object == src_arm for m in obj.modifiers
        )
        if uses_arm:
            meshes.append(obj)
    return meshes


def _nearest_sl_parent_name(src_bone: bpy.types.Bone, retained_names: set[str]) -> str | None:
    """Walk up the source bone parent chain to find the nearest retained SL ancestor."""
    p = src_bone.parent
    while p is not None:
        if p.name in retained_names:
            return p.name
        p = p.parent
    return None


def _derive_kit_name(filepath: str, custom_name: str | None = None) -> str:
    if custom_name and custom_name.strip():
        return custom_name.strip()
    base = os.path.splitext(os.path.basename(filepath))[0]
    # Clean brackets and excessive whitespace
    cleaned = base.replace("[", "").replace("]", "").strip()
    return cleaned or "ImportedKit"


def _ensure_collection(name: str, context: bpy.types.Context) -> bpy.types.Collection:
    coll = bpy.data.collections.new(name)
    context.scene.collection.children.link(coll)
    return coll


def import_and_normalize_kit(
    filepath: str,
    context: bpy.types.Context | None = None,
    kit_name: str | None = None,
) -> tuple[bpy.types.Object, KitImportReport]:
    """Import a vendor SL .blend dev kit and normalize it into the current scene.

    Returns:
        (normalized_armature_obj, KitImportReport)
    """
    if context is None:
        context = bpy.context
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"Vendor kit file not found: {filepath}")

    resolved_name = _derive_kit_name(filepath, kit_name)

    # Track existing datablocks so we can cleanly purge temporary imports afterward
    existing_objects = set(bpy.data.objects)
    existing_armatures = set(bpy.data.armatures)
    existing_meshes = set(bpy.data.meshes)

    with bpy.data.libraries.load(filepath, link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)

    loaded_objects = [o for o in data_to.objects if o is not None]
    try:
        src_arm = _find_sl_armature(loaded_objects)
        if src_arm is None:
            raise ValueError(
                f"No Second Life armature (containing mPelvis) found in '{filepath}'"
            )

        source_facing = _detect_facing(src_arm)
        detected_pose = _detect_pose(src_arm)
        to_ws = ROT_SL_TO_WORKSPACE if source_facing == "SL_PLUS_X" else Matrix.Identity(4)

        src_meshes = _collect_body_meshes(loaded_objects, src_arm)

        # Determine retained SL deform bones
        src_bones = src_arm.data.bones
        retained_bones = [b for b in src_bones if is_sl_deform_bone(b.name)]
        retained_names = {b.name for b in retained_bones}
        stripped_bones_count = len(src_bones) - len(retained_bones)

        # Cache source bone geometry & bind properties before touching edit mode
        src_mw = src_arm.matrix_world.copy()
        bone_records = {}
        for b in retained_bones:
            head_ws = to_ws @ (src_mw @ b.head_local)
            tail_ws = to_ws @ (src_mw @ b.tail_local)
            if (tail_ws - head_ws).length < 1e-4:
                tail_ws = head_ws + Vector((0.0, 0.0, 0.02))
            parent_name = _nearest_sl_parent_name(b, retained_names)
            has_bind = ("bind_mat" in b and len(b["bind_mat"]) == 16)
            has_rest = ("rest_mat" in b and len(b["rest_mat"]) == 16)
            bone_records[b.name] = {
                "head_ws": head_ws,
                "tail_ws": tail_ws,
                "parent": parent_name,
                "bind_mat": list(b["bind_mat"]) if has_bind else None,
                "rest_mat": list(b["rest_mat"]) if has_rest else None,
                "scale0": list(b["scale0"]) if ("scale0" in b and len(b["scale0"]) == 3) else None,
                "rot0": list(b["rot0"]) if ("rot0" in b and len(b["rot0"]) == 3) else None,
            }

        # Create clean normalized collection & SL armature
        kit_coll = _ensure_collection(f"AtelierSL: {resolved_name}", context)
        arm_data = bpy.data.armatures.new(f"{resolved_name}_SL_Rig")
        arm_obj = bpy.data.objects.new(f"{resolved_name}_SL_Rig", arm_data)
        kit_coll.objects.link(arm_obj)

        # Ensure object mode, make new armature active, build bones in edit mode
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for o in context.selected_objects:
            o.select_set(False)
        arm_obj.select_set(True)
        context.view_layer.objects.active = arm_obj

        bpy.ops.object.mode_set(mode='EDIT')
        ebones = arm_data.edit_bones
        created_ebones = {}
        for name, rec in bone_records.items():
            eb = ebones.new(name)
            eb.head = rec["head_ws"]
            eb.tail = rec["tail_ws"]
            eb.use_deform = True
            eb.use_connect = False
            created_ebones[name] = eb

        for name, rec in bone_records.items():
            pname = rec["parent"]
            if pname and pname in created_ebones:
                created_ebones[name].parent = created_ebones[pname]

        bpy.ops.object.mode_set(mode='OBJECT')

        # Populate standardized SL-space (+X forward) bind_mat and rest_mat
        bind_preserved = 0
        bind_synthesized = 0
        for name, rec in bone_records.items():
            bone = arm_data.bones[name]
            if rec["bind_mat"] is not None and rec["rest_mat"] is not None:
                bone["bind_mat"] = rec["bind_mat"]
                bone["rest_mat"] = rec["rest_mat"]
                bind_preserved += 1
            else:
                pname = rec["parent"]
                p_head_ws = bone_records[pname]["head_ws"] if pname in bone_records else None
                bmat, rmat = synthesize_sl_bind_and_rest_matrices(
                    bone_name=name,
                    head_ws=rec["head_ws"],
                    parent_head_ws=p_head_ws,
                    source_scale0=rec["scale0"],
                    source_rot0=rec["rot0"],
                )
                bone["bind_mat"] = matrix_to_col_major(bmat)
                bone["rest_mat"] = matrix_to_col_major(rmat)
                bind_synthesized += 1

        # Normalize and attach body meshes
        normalized_mesh_names = []
        stripped_vgroups_total = 0

        for src_m in src_meshes:
            # Copy object + mesh datablock natively in C to preserve all vertex weights fast
            orig_obj_name = src_m.name
            orig_me_name = src_m.data.name
            src_m.name = "__ateliersl_tmp_obj__"
            src_m.data.name = "__ateliersl_tmp_me__"

            new_obj = src_m.copy()
            new_me = src_m.data.copy()
            new_obj.data = new_me
            new_obj.name = orig_obj_name
            new_me.name = orig_me_name

            # Strip legacy modifiers, constraints, and non-essential custom props
            new_obj.modifiers.clear()
            new_obj.constraints.clear()
            for k in list(new_obj.keys()):
                if k != "_RNA_UI":
                    del new_obj[k]

            # Link into normalized collection
            kit_coll.objects.link(new_obj)

            # Bake workspace transform into mesh data if non-identity
            bake_mat = to_ws @ src_m.matrix_world
            is_identity = all(
                abs(bake_mat[r][c] - (1.0 if r == c else 0.0)) < 1e-6
                for r in range(4)
                for c in range(4)
            )
            if not is_identity:
                new_me.transform(bake_mat)
                new_me.update()

            new_obj.parent = None
            new_obj.matrix_world = Matrix.Identity(4)

            # Remove any non-SL vertex groups (C-level removal preserves remaining weights)
            to_remove = [vg for vg in new_obj.vertex_groups if vg.name not in retained_names]
            stripped_vgroups_total += len(to_remove)
            for vg in to_remove:
                new_obj.vertex_groups.remove(vg)

            # Parent to normalized SL armature and add single clean ARMATURE modifier
            new_obj.parent = arm_obj
            new_obj.matrix_parent_inverse = Matrix.Identity(4)
            mod = new_obj.modifiers.new(name="AtelierSL_Armature", type='ARMATURE')
            mod.object = arm_obj
            mod.use_vertex_groups = True

            normalized_mesh_names.append(new_obj.name)

        mbone_count = sum(1 for n in retained_names if n.startswith("m"))
        cv_count = len(retained_names) - mbone_count

        report = KitImportReport(
            kit_name=resolved_name,
            source_file=os.path.basename(filepath),
            source_facing=source_facing,
            detected_pose=detected_pose,
            armature_name=arm_obj.name,
            bone_count=len(retained_names),
            mbone_count=mbone_count,
            collision_vol_count=cv_count,
            bind_preserved_count=bind_preserved,
            bind_synthesized_count=bind_synthesized,
            mesh_count=len(normalized_mesh_names),
            stripped_bones_count=stripped_bones_count,
            stripped_vgroups_count=stripped_vgroups_total,
            mesh_names=normalized_mesh_names,
        )

        # Store structured metadata on normalized armature
        arm_obj["atelier_kit_meta"] = json.dumps({
            "kit_name": report.kit_name,
            "source_file": report.source_file,
            "source_facing": report.source_facing,
            "detected_pose": report.detected_pose,
            "bone_count": report.bone_count,
            "mbone_count": report.mbone_count,
            "collision_vol_count": report.collision_vol_count,
            "bind_preserved_count": report.bind_preserved_count,
            "bind_synthesized_count": report.bind_synthesized_count,
            "mesh_count": report.mesh_count,
        })

        # Apply clean creator-friendly rig display defaults (Stick + X-Ray + SL Bone Groups)
        setup_rig_display_defaults(arm_obj)

        return arm_obj, report

    finally:
        # Remove all temporarily loaded raw vendor objects/datablocks
        for obj in loaded_objects:
            if obj is not None and obj.name in bpy.data.objects and obj not in existing_objects:
                bpy.data.objects.remove(obj, do_unlink=True)
        for arm in list(bpy.data.armatures):
            if arm not in existing_armatures and arm.users == 0:
                bpy.data.armatures.remove(arm)
        for me in list(bpy.data.meshes):
            if me not in existing_meshes and me.users == 0:
                bpy.data.meshes.remove(me)
