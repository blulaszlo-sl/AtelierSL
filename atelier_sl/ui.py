# SPDX-License-Identifier: GPL-3.0-or-later
"""AtelierSL Blender 5+ N-panel UI and operators."""

from __future__ import annotations

import json
import os

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .appearance_sliders import (
    SHAPE_PRESETS,
    SL_SLIDER_DEFS,
    apply_appearance_sliders,
    get_avatar_lad,
    reset_appearance_sliders_on_rig,
)
from .body_library import (
    delete_library_kit,
    import_starter_zip,
    list_library_kits,
    save_kit_to_library,
    spawn_kit_from_library,
)
from .garment_importer import (
    SUPPORTED_FORMATS,
    import_garment_mesh,
)
from .garment_prep import (
    add_garment_thickness,
    fix_and_pack_uvs,
)
from .kit_importer import import_and_normalize_kit
from .pose_tools import (
    ACTIVE_TEST_POSE_PROP,
    TEST_POSE_DEFS,
    apply_test_pose,
    detect_current_pose,
    switch_rig_pose,
)
from .rig_display import (
    BONE_GROUP_DEFS,
    apply_visibility_preset,
    count_visible_bones,
    ensure_bone_collections,
    set_bone_display_style,
    toggle_bone_group_visibility,
)
from .rigging_tools import (
    auto_refine_weights_for_poses,
    bind_and_transfer_weights,
    clean_and_limit_weights,
    has_auto_refine_snapshot,
    reset_rig_pose_transforms,
    smooth_weights,
    undo_auto_refine_weights,
)
from .sl_dae_exporter import export_sl_dae
from .sl_prep import generate_lods, generate_physics_hull, validate_meshes_for_sl

# Cache for dynamic EnumProperty items (Blender requires keeping string references alive)
_LIBRARY_ENUM_CACHE: list[tuple[str, str, str]] = []


def _library_enum_items(self, context):
    global _LIBRARY_ENUM_CACHE
    entries = list_library_kits()
    if not entries:
        _LIBRARY_ENUM_CACHE = [("NONE", "(Library is empty)", "Save or import a body kit first")]
    else:
        _LIBRARY_ENUM_CACHE = [
            (
                e.slug,
                f"{e.kit_name} [{e.pose}]",
                f"{e.bone_count} SL bones, {e.mesh_count} meshes ({e.source_file})",
            )
            for e in entries
        ]
    return _LIBRARY_ENUM_CACHE


def _resolve_active_rig(context: bpy.types.Context) -> bpy.types.Object | None:
    """Find the active AtelierSL rig from active/selected object, or sole scene rig."""
    active = context.active_object
    if active is not None:
        if active.type == 'ARMATURE' and "atelier_kit_meta" in active:
            return active
        if active.parent is not None and active.parent.type == 'ARMATURE' and "atelier_kit_meta" in active.parent:
            return active.parent
        for mod in active.modifiers:
            if mod.type == 'ARMATURE' and mod.object is not None and "atelier_kit_meta" in mod.object:
                return mod.object

    rigs = [o for o in context.scene.objects if o.type == 'ARMATURE' and "atelier_kit_meta" in o]
    if len(rigs) == 1:
        return rigs[0]
    visible_rigs = [r for r in rigs if r.visible_get()]
    if len(visible_rigs) == 1:
        return visible_rigs[0]
    return None


def _object_world_bbox(obj: bpy.types.Object) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return ((min_x, min_y, min_z), (max_x, max_y, max_z)) in world space."""
    from mathutils import Vector
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    xs = [c.x for c in corners]
    ys = [c.y for c in corners]
    zs = [c.z for c in corners]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _bbox_overlap_volume(
    a: tuple[tuple[float, float, float], tuple[float, float, float]],
    b: tuple[tuple[float, float, float], tuple[float, float, float]],
) -> float:
    """Return 3D intersection volume of two axis-aligned bounding boxes."""
    dx = max(0.0, min(a[1][0], b[1][0]) - max(a[0][0], b[0][0]))
    dy = max(0.0, min(a[1][1], b[1][1]) - max(a[0][1], b[0][1]))
    dz = max(0.0, min(a[1][2], b[1][2]) - max(a[0][2], b[0][2]))
    return dx * dy * dz


_BODY_CORE_VGROUPS = frozenset({
    "mPelvis", "mTorso", "mChest", "mHipLeft", "mHipRight",
    "PELVIS", "BELLY", "CHEST", "L_UPPER_LEG", "R_UPPER_LEG",
})
_ACCESSORY_NAME_HINTS = (
    "hand", "nail", "pedicure", "head", "eye", "lash", "brow", "teeth", "tooth", "tongue",
)


def _resolve_source_bodies(context: bpy.types.Context, rig: bpy.types.Object | None) -> list[bpy.types.Object]:
    """Return user-selected source body, or smartly auto-pick all matching visible body mesh(es) on rig.

    Supports both full-body garments (preferring the full torso/pelvis body mesh
    over high-poly extremities like Hands_DevKit) AND multi-part extremity garments
    (such as a pair of shoes overlapping separate Foot_High_L + Foot_High_R meshes).
    Excludes previously AtelierSL-rigged garments so rigging a second mesh onto
    the same avatar always transfers from the body, never from another garment.
    """
    props = getattr(context.scene, "atelier_sl", None)
    if props is not None and props.source_body is not None and props.source_body.type == 'MESH':
        return [props.source_body]

    if rig is None:
        return []

    selected_set = set(context.selected_objects)
    candidates = [
        o for o in context.scene.objects
        if o.type == 'MESH'
        and o.parent == rig
        and o not in selected_set
        and not o.get("atelier_garment", False)
        and o.visible_get()
        and len(o.vertex_groups) >= 1
    ]
    if not candidates:
        return []

    # Gather selected garment mesh(es) for 3D overlap scoring
    sel_garments = [o for o in context.selected_objects if o.type == 'MESH' and (o.parent != rig or o.get("atelier_garment", False))]
    if not sel_garments:
        sel_garments = [o for o in context.selected_objects if o.type == 'MESH']
    garment_bboxes = [_object_world_bbox(g) for g in sel_garments]

    def _score_candidate(o: bpy.types.Object) -> tuple[int, int, int, float, int]:
        bb = _object_world_bbox(o)
        z_height = bb[1][2] - bb[0][2]
        vnames = {vg.name for vg in o.vertex_groups}
        core_hits = len(vnames & _BODY_CORE_VGROUPS)
        is_full_body = int(z_height >= 0.60 and core_hits >= 3)
        overlap = sum(_bbox_overlap_volume(bb, gbb) for gbb in garment_bboxes) if garment_bboxes else 0.0
        has_overlap = int(overlap > 1e-6)
        lname = o.name.lower()
        not_accessory = int(not any(h in lname for h in _ACCESSORY_NAME_HINTS))
        return (
            has_overlap,        # 1. Must overlap selected garment when one is selected
            is_full_body,       # 2. Full torso/pelvis body beats hands/feet/head
            not_accessory,      # 3. Avoid hands/nails/head if tied
            round(overlap, 4),  # 4. Larger 3D overlap with garment
            len(o.data.vertices),
        )

    scored = sorted(candidates, key=_score_candidate, reverse=True)
    best = scored[0]
    if not garment_bboxes:
        return [best]

    # Collect all overlapping non-accessory body parts when best is NOT a full-body mesh
    # (e.g. Foot_High_L + Foot_High_R for shoes, or Hand_L + Hand_R for gloves),
    # or when another overlapping extremity (like feet on tall boots/jeans) also intersects the garment.
    best_score = _score_candidate(best)
    if best_score[0] == 0:
        return [best]

    if best_score[1] == 0:
        # Extremity garment (shoes, gloves, socks, head accessories): include all overlapping sibling parts!
        overlapping = [o for o in scored if _score_candidate(o)[0] == 1]
        return overlapping if overlapping else [best]

    # Full-body garment: return the full body mesh (plus any overlapping foot meshes if garment reaches ankles)
    result = [best]
    for o in scored[1:]:
        sc = _score_candidate(o)
        if sc[0] == 1 and sc[1] == 0 and "foot" in o.name.lower():
            result.append(o)
    return result


def _resolve_source_body(context: bpy.types.Context, rig: bpy.types.Object | None) -> bpy.types.Object | None:
    """Return the primary resolved source body mesh on rig."""
    bodies = _resolve_source_bodies(context, rig)
    return bodies[0] if bodies else None


def _resolve_weight_mesh(context: bpy.types.Context, rig: bpy.types.Object | None) -> bpy.types.Object | None:
    """Resolve the garment/mesh to enter Weight Paint mode on."""
    active = context.active_object
    if active is not None and active.type == 'MESH':
        return active

    # Fallback 1: last mesh used for weight painting in this scene
    saved_name = context.scene.get("atelier_weight_target")
    if saved_name:
        saved = context.scene.objects.get(saved_name)
        if saved is not None and saved.type == 'MESH' and saved.visible_get():
            return saved

    # Fallback 2: a selected mesh
    for o in context.selected_objects:
        if o.type == 'MESH' and o.visible_get():
            return o

    # Fallback 3: a visible mesh bound to rig that isn't the detected source body
    if rig is not None:
        source_body = _resolve_source_body(context, rig)
        bound = [
            o for o in context.scene.objects
            if o.type == 'MESH'
            and o.visible_get()
            and o != source_body
            and any(m.type == 'ARMATURE' and m.object == rig for m in o.modifiers)
        ]
        if bound:
            return bound[0]
        if source_body is not None and source_body.visible_get():
            return source_body

    return None


def _poll_source_body(self, obj: bpy.types.Object) -> bool:
    return obj is not None and obj.type == 'MESH' and len(obj.vertex_groups) > 0


class AtelierSLSceneProps(bpy.types.PropertyGroup):
    library_kit: EnumProperty(
        name="Saved Body",
        description="Choose a normalized body kit saved in your local AtelierSL Library",
        items=_library_enum_items,
    )
    source_body: PointerProperty(
        name="Source Body",
        description="Normalized body mesh to copy weights from (leave blank to auto-detect visible body)",
        type=bpy.types.Object,
        poll=_poll_source_body,
    )
    smooth_iterations: IntProperty(
        name="Smooth Passes",
        description="Number of weight-smoothing passes to run (0 disables smoothing)",
        default=2,
        min=0,
        max=10,
    )
    smooth_factor: FloatProperty(
        name="Smooth Strength",
        description="Blending strength per smoothing pass",
        default=0.5,
        min=0.05,
        max=1.0,
    )
    refine_pose_scope: EnumProperty(
        name="Refine Scope",
        description="Which poses to evaluate when automatically smoothing strained garment weights",
        items=[
            ('ALL_QA', "All QA Poses", "Evaluate Walk, Sit, Leg Spread, Arms Raised/Down, and Torso Twist together"),
            ('ACTIVE', "Current Pose", "Refine specifically for the pose currently on the rig"),
        ],
        default='ALL_QA',
    )
    refine_rounds: IntProperty(
        name="Passes",
        description="Number of pose-strain feedback smoothing rounds (higher = softer skirt/fold transitions)",
        default=10,
        min=2,
        max=24,
    )
    thickness_mode: EnumProperty(
        name="Thickness Mode",
        description="How to make a single-sided garment double-sided for Second Life backface culling",
        items=[
            ('HEMS_LINING', "Hem & Cuff Lining", "Extrude an inward-facing lining only around open hems, cuffs, and necklines (recommended for SL)"),
            ('FULL_SOLIDIFY', "Full Thin Solidify", "Create a full thin inner shell with rim (best for capes, scarves, or open coats)"),
        ],
        default='HEMS_LINING',
    )
    thickness_mm: FloatProperty(
        name="Thick (mm)",
        description="Rim/shell inward offset thickness in millimeters",
        default=2.0,
        min=0.5,
        max=10.0,
        precision=1,
    )
    lining_depth_cm: FloatProperty(
        name="Depth (cm)",
        description="How far inside hems, cuffs, and necklines the inner lining extends (Hem & Cuff Lining mode)",
        default=3.5,
        min=0.8,
        max=12.0,
        precision=1,
    )
    uv_pack_mode: EnumProperty(
        name="UV Pack Mode",
        description="Pack each SL material face into its own [0, 1] tile (recommended for SL & TextureCraft/Substance) or combine all into one tile",
        items=[
            ('PER_MATERIAL', "Per Material [0-1]", "Pack each material face independently inside [0, 1] (matches SL faces & PBR texture sets)"),
            ('UNIFIED', "Single Tile [0-1]", "Pack every island on the mesh into one shared [0, 1] atlas"),
        ],
        default='PER_MATERIAL',
    )
    uv_pack_margin: FloatProperty(
        name="Margin",
        description="Padding margin between packed UV islands (fraction of UV tile)",
        default=0.015,
        min=0.002,
        max=0.05,
        precision=3,
    )
    import_strip_rig: BoolProperty(
        name="Strip Rigs & Weights",
        description="Remove imported armatures, skeletons, empties, cameras/lights, Armature modifiers, and stale vertex groups",
        default=True,
    )
    import_auto_fix_cm: BoolProperty(
        name="Auto-Fix CM Scale",
        description="Automatically scale 100x centimeter-exported cloth-sim files (FashionCraft / Marvelous Designer) to meters",
        default=True,
    )


_UPDATING_APPEARANCE_SLIDERS = False


def _collect_slider_values(sliders_pg) -> dict[str, float]:
    return {prop: float(getattr(sliders_pg, prop, default_ui)) for prop, _pid, _lbl, _cat, default_ui in SL_SLIDER_DEFS}


def _apply_scene_sliders(context: bpy.types.Context, rig: bpy.types.Object | None = None) -> int:
    sliders_pg = getattr(context.scene, "atelier_sl_sliders", None)
    if sliders_pg is None:
        return 0
    target_rig = rig or _resolve_active_rig(context)
    if target_rig is None:
        return 0
    vals = _collect_slider_values(sliders_pg)
    affected = apply_appearance_sliders(target_rig, vals, custom_lad_path=sliders_pg.avatar_lad_path)
    context.view_layer.update()
    return affected


def _reset_slider_props_to_default(sliders_pg) -> None:
    global _UPDATING_APPEARANCE_SLIDERS
    _UPDATING_APPEARANCE_SLIDERS = True
    try:
        for prop, _pid, _lbl, _cat, default_ui in SL_SLIDER_DEFS:
            setattr(sliders_pg, prop, default_ui)
    finally:
        _UPDATING_APPEARANCE_SLIDERS = False


def _on_appearance_slider_changed(self, context):
    if _UPDATING_APPEARANCE_SLIDERS:
        return
    _apply_scene_sliders(context)


def _slider_prop(name: str, default: float):
    return FloatProperty(
        name=name,
        description=f"Second Life '{name}' Appearance Slider preview (0-100, non-destructive)",
        default=default,
        min=0.0,
        max=100.0,
        precision=0,
        step=100,
        update=_on_appearance_slider_changed,
    )


class AtelierSLAppearanceSliders(bpy.types.PropertyGroup):
    avatar_lad_path: StringProperty(
        name="avatar_lad.xml",
        description="Optional custom path to Second Life / Firestorm avatar_lad.xml (leave blank to auto-detect)",
        default="",
        subtype='FILE_PATH',
        update=_on_appearance_slider_changed,
    )
    slider_tab: EnumProperty(
        name="Category",
        items=[
            ('BODY', "Body", "Height, Body Thickness, Body Fat, Head Size"),
            ('TORSO', "Torso", "Breasts, Shoulders, Torso Length/Muscles, Belly, Love Handles, Arms, Neck"),
            ('LEGS', "Legs", "Hip Width/Length, Butt Size, Saddle Bags, Leg Muscles/Length, Foot Size"),
        ],
        default='TORSO',
    )
    # Body
    sl_height: _slider_prop("Height", 53.0)
    sl_thickness: _slider_prop("Body Thickness", 32.0)
    sl_body_fat: _slider_prop("Body Fat", 0.0)
    sl_head_size: _slider_prop("Head Size", 50.0)
    # Torso
    sl_breast_size: _slider_prop("Breast Size", 50.0)
    sl_breast_buoyancy: _slider_prop("Breast Buoyancy", 43.0)
    sl_breast_cleavage: _slider_prop("Breast Cleavage", 19.0)
    sl_torso_muscles: _slider_prop("Torso Muscles", 50.0)
    sl_shoulders: _slider_prop("Shoulders", 41.0)
    sl_torso_length: _slider_prop("Torso Length", 50.0)
    sl_belly_size: _slider_prop("Belly Size", 0.0)
    sl_love_handles: _slider_prop("Love Handles", 33.0)
    sl_arm_length: _slider_prop("Arm Length", 80.0)
    sl_hand_size: _slider_prop("Hand Size", 50.0)
    sl_neck_thickness: _slider_prop("Neck Thickness", 42.0)
    sl_neck_length: _slider_prop("Neck Length", 50.0)
    # Legs
    sl_hip_width: _slider_prop("Hip Width", 53.0)
    sl_hip_length: _slider_prop("Hip Length", 50.0)
    sl_butt_size: _slider_prop("Butt Size", 25.0)
    sl_saddle_bags: _slider_prop("Saddle Bags", 14.0)
    sl_leg_muscles: _slider_prop("Leg Muscles", 50.0)
    sl_leg_length: _slider_prop("Leg Length", 50.0)
    sl_foot_size: _slider_prop("Foot Size", 25.0)


# ---------------------------------------------------------------------------
# Section 1 Operators: Dev-Kit Normalization, Local Library & Pose Switching
# ---------------------------------------------------------------------------

class ATELIERSL_OT_import_kit(bpy.types.Operator, ImportHelper):
    """Import and normalize a Second Life vendor developer kit (.blend)"""
    bl_idname = "ateliersl.import_kit"
    bl_label = "Import & Normalize Dev Kit"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".blend"
    filter_glob: StringProperty(default="*.blend", options={'HIDDEN'})
    kit_name: StringProperty(
        name="Kit Name (Optional)",
        description="Leave blank to derive from the .blend filename",
        default="",
    )
    save_to_library: BoolProperty(
        name="Save to Local Body Library",
        description="Save the normalized kit into your local AtelierSL Library for 1-click reuse",
        default=True,
    )

    def execute(self, context):
        try:
            arm_obj, report = import_and_normalize_kit(
                filepath=self.filepath,
                context=context,
                kit_name=self.kit_name or None,
            )
            saved_msg = ""
            if self.save_to_library:
                entry = save_kit_to_library(arm_obj, kit_name=report.kit_name)
                saved_msg = f" (saved to library as '{entry.slug}')"
        except Exception as exc:
            self.report({'ERROR'}, f"Kit import failed: {exc}")
            return {'CANCELLED'}

        self.report(
            {'INFO'},
            f"Normalized '{report.kit_name}': {report.bone_count} SL bones "
            f"({report.source_facing} -> -Y, {report.detected_pose}), "
            f"{report.mesh_count} meshes.{saved_msg}",
        )
        return {'FINISHED'}


class ATELIERSL_OT_import_starter_zip(bpy.types.Operator, ImportHelper):
    """Import a free Ruth2-master.zip or Roth2-master.zip directly without manual extraction"""
    bl_idname = "ateliersl.import_starter_zip"
    bl_label = "Import Ruth2 / Roth2 ZIP"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".zip"
    filter_glob: StringProperty(default="*.zip", options={'HIDDEN'})
    save_to_library: BoolProperty(
        name="Save to Local Body Library",
        description="Save the normalized starter body to your local library for future projects",
        default=True,
    )

    def execute(self, context):
        try:
            arm_obj, report, entry = import_starter_zip(
                zip_path=self.filepath,
                context=context,
                save_to_lib=self.save_to_library,
            )
        except Exception as exc:
            self.report({'ERROR'}, f"Starter ZIP import failed: {exc}")
            return {'CANCELLED'}

        extra = f" & saved to library ('{entry.slug}')" if entry else ""
        self.report(
            {'INFO'},
            f"Imported starter body '{report.kit_name}' ({report.bone_count} SL bones, "
            f"{report.mesh_count} meshes){extra}.",
        )
        return {'FINISHED'}


class ATELIERSL_OT_save_to_library(bpy.types.Operator):
    """Save the active normalized AtelierSL body kit into your Local Body Library"""
    bl_idname = "ateliersl.save_to_library"
    bl_label = "Save Kit to Library"
    bl_options = {'REGISTER'}

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "No normalized AtelierSL rig found in scene.")
            return {'CANCELLED'}
        try:
            entry = save_kit_to_library(rig)
        except Exception as exc:
            self.report({'ERROR'}, f"Failed to save kit: {exc}")
            return {'CANCELLED'}

        self.report(
            {'INFO'},
            f"Saved '{entry.kit_name}' ({entry.pose}, {entry.mesh_count} meshes) to Local Body Library.",
        )
        return {'FINISHED'}


class ATELIERSL_OT_spawn_library_kit(bpy.types.Operator):
    """Spawn the chosen normalized body kit from your Local Body Library into the scene"""
    bl_idname = "ateliersl.spawn_library_kit"
    bl_label = "Spawn Body"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        slug = context.scene.atelier_sl.library_kit
        if not slug or slug == "NONE":
            self.report({'ERROR'}, "No saved body kits in your Local Library yet.")
            return {'CANCELLED'}
        try:
            arm_obj, meshes = spawn_kit_from_library(slug, context=context)
        except Exception as exc:
            self.report({'ERROR'}, f"Failed to spawn kit '{slug}': {exc}")
            return {'CANCELLED'}

        self.report({'INFO'}, f"Spawned '{arm_obj.name}' ({len(meshes)} meshes) from Local Library.")
        return {'FINISHED'}


class ATELIERSL_OT_delete_library_kit(bpy.types.Operator):
    """Remove the chosen body kit from your Local Body Library"""
    bl_idname = "ateliersl.delete_library_kit"
    bl_label = "Remove Saved Body"
    bl_options = {'REGISTER'}

    def execute(self, context):
        slug = context.scene.atelier_sl.library_kit
        if not slug or slug == "NONE":
            return {'CANCELLED'}
        if delete_library_kit(slug):
            self.report({'INFO'}, f"Removed '{slug}' from Local Body Library.")
            return {'FINISHED'}
        self.report({'WARNING'}, f"Library entry '{slug}' was not found.")
        return {'CANCELLED'}


class ATELIERSL_OT_switch_pose(bpy.types.Operator):
    """Switch the active AtelierSL body & rig cleanly between T-Pose and A-Pose"""
    bl_idname = "ateliersl.switch_pose"
    bl_label = "Switch Rig Pose"
    bl_options = {'REGISTER', 'UNDO'}

    target_pose: EnumProperty(
        name="Target Pose",
        items=[
            ('A_POSE', "A-Pose (45°)", "Lower arms 45° into A-Pose (best for cloth draping & Legacy/LaraX)"),
            ('T_POSE', "T-Pose (0°)", "Raise arms horizontal into T-Pose (SL default / Lara 5.3 / eBODY / Ruth2)"),
        ],
        default='A_POSE',
    )

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "Select an AtelierSL body rig (or one of its meshes) first.")
            return {'CANCELLED'}

        try:
            report = switch_rig_pose(rig, self.target_pose, context=context)
        except Exception as exc:
            self.report({'ERROR'}, f"Pose switch failed: {exc}")
            return {'CANCELLED'}

        self.report(
            {'INFO'},
            f"Switched '{report.armature_name}' to {report.new_pose} "
            f"({report.updated_meshes} meshes, {report.updated_bones} arm bones updated).",
        )
        return {'FINISHED'}


class ATELIERSL_OT_reset_pose(bpy.types.Operator):
    """Clear all Pose Mode bone rotations and locations back to Rest Pose"""
    bl_idname = "ateliersl.reset_pose"
    bl_label = "Reset to Rest Pose"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "No AtelierSL rig found in scene.")
            return {'CANCELLED'}
        count = reset_rig_pose_transforms(rig)
        rig[ACTIVE_TEST_POSE_PROP] = "REST"
        sliders_pg = getattr(context.scene, "atelier_sl_sliders", None)
        if sliders_pg is not None:
            _reset_slider_props_to_default(sliders_pg)
        context.view_layer.update()
        self.report({'INFO'}, f"Reset {count} pose bones on '{rig.name}' back to Rest Pose.")
        return {'FINISHED'}


class ATELIERSL_OT_apply_test_pose(bpy.types.Operator):
    """Apply a non-destructive Pose Mode test pose for weight painting and deformation checks"""
    bl_idname = "ateliersl.apply_test_pose"
    bl_label = "Apply Test Pose"
    bl_options = {'REGISTER', 'UNDO'}

    pose_id: StringProperty(name="Pose ID", default="A_POSE")

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "No AtelierSL rig found in scene.")
            return {'CANCELLED'}
        try:
            rotated = apply_test_pose(rig, self.pose_id, context=context)
            # Re-compose any active SL Appearance Sliders on top of the test pose
            _apply_scene_sliders(context, rig)
        except Exception as exc:
            self.report({'ERROR'}, f"Could not apply test pose: {exc}")
            return {'CANCELLED'}

        label = dict((pid, lbl) for pid, lbl, _ in TEST_POSE_DEFS).get(self.pose_id, self.pose_id)
        self.report({'INFO'}, f"Applied test pose '{label}' ({rotated} bones posed, rest pose unchanged).")
        return {'FINISHED'}


class ATELIERSL_OT_apply_shape_preset(bpy.types.Operator):
    """Apply a 1-click Second Life body shape preset to stress-test fitted mesh clothing"""
    bl_idname = "ateliersl.apply_shape_preset"
    bl_label = "Apply Shape Preset"
    bl_options = {'REGISTER', 'UNDO'}

    preset_id: StringProperty(name="Preset ID", default="DEFAULT")

    def execute(self, context):
        global _UPDATING_APPEARANCE_SLIDERS
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "No AtelierSL rig found in scene.")
            return {'CANCELLED'}
        preset = SHAPE_PRESETS.get(self.preset_id)
        if preset is None:
            self.report({'ERROR'}, f"Unknown shape preset '{self.preset_id}'.")
            return {'CANCELLED'}

        label, overrides = preset
        sliders_pg = context.scene.atelier_sl_sliders
        _UPDATING_APPEARANCE_SLIDERS = True
        try:
            for prop, _pid, _lbl, _cat, default_ui in SL_SLIDER_DEFS:
                setattr(sliders_pg, prop, overrides.get(prop, default_ui))
        finally:
            _UPDATING_APPEARANCE_SLIDERS = False

        affected = _apply_scene_sliders(context, rig)
        self.report({'INFO'}, f"Applied SL shape preset '{label}' ({affected} bones scaled/offset, non-destructive).")
        return {'FINISHED'}


class ATELIERSL_OT_reset_appearance_sliders(bpy.types.Operator):
    """Reset all Second Life Appearance Sliders back to neutral defaults (keeps active Test Pose)"""
    bl_idname = "ateliersl.reset_appearance_sliders"
    bl_label = "Reset Sliders"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig = _resolve_active_rig(context)
        sliders_pg = context.scene.atelier_sl_sliders
        _reset_slider_props_to_default(sliders_pg)
        if rig is not None:
            reset_appearance_sliders_on_rig(rig)
            context.view_layer.update()
        self.report({'INFO'}, "Reset all SL Appearance Sliders to neutral rest defaults.")
        return {'FINISHED'}


class ATELIERSL_OT_select_avatar_lad(bpy.types.Operator, ImportHelper):
    """Select a Second Life or Firestorm avatar_lad.xml file for live Appearance Slider definitions"""
    bl_idname = "ateliersl.select_avatar_lad"
    bl_label = "Load avatar_lad.xml"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".xml"
    filter_glob: StringProperty(default="*.xml", options={'HIDDEN'})

    def execute(self, context):
        try:
            lad = get_avatar_lad(self.filepath, force_reload=True)
        except Exception as exc:
            self.report({'ERROR'}, f"Failed to parse avatar_lad.xml: {exc}")
            return {'CANCELLED'}
        context.scene.atelier_sl_sliders.avatar_lad_path = self.filepath
        _apply_scene_sliders(context)
        self.report({'INFO'}, f"Loaded {lad.source_label} ({len(lad.params)} skeletal/volume params).")
        return {'FINISHED'}


class ATELIERSL_OT_set_mode(bpy.types.Operator):
    """Switch cleanly between Object Mode, Pose Mode (active SL rig), and Weight Paint Mode (garment)"""
    bl_idname = "ateliersl.set_mode"
    bl_label = "Switch Interaction Mode"
    bl_options = {'REGISTER'}

    target_mode: EnumProperty(
        name="Mode",
        items=[
            ('OBJECT', "Object", "Switch to Object Mode"),
            ('POSE', "Pose", "Select the active AtelierSL rig and switch to Pose Mode"),
            ('WEIGHT_PAINT', "Weight", "Select the garment mesh and switch to Weight Paint Mode"),
        ],
        default='OBJECT',
    )

    def execute(self, context):
        rig = _resolve_active_rig(context)
        active = context.active_object

        # Remember active mesh before switching away so Weight button returns right to it
        if active is not None and active.type == 'MESH':
            context.scene["atelier_weight_target"] = active.name

        if self.target_mode == 'OBJECT':
            if context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            return {'FINISHED'}

        if self.target_mode == 'POSE':
            if rig is None:
                self.report({'ERROR'}, "No AtelierSL rig found in scene.")
                return {'CANCELLED'}
            if context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            for o in list(context.selected_objects):
                o.select_set(False)
            if rig.hide_viewport:
                rig.hide_viewport = False
            rig.select_set(True)
            context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode='POSE')
            return {'FINISHED'}

        if self.target_mode == 'WEIGHT_PAINT':
            mesh_obj = _resolve_weight_mesh(context, rig)
            if mesh_obj is None:
                self.report({'ERROR'}, "Select a mesh object first to enter Weight Paint Mode.")
                return {'CANCELLED'}
            context.scene["atelier_weight_target"] = mesh_obj.name
            if context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            for o in list(context.selected_objects):
                o.select_set(False)
            # Also select the rig when present so Ctrl+Click bone selection works in Weight Paint
            if rig is not None and rig.visible_get():
                rig.select_set(True)
            mesh_obj.select_set(True)
            context.view_layer.objects.active = mesh_obj
            bpy.ops.object.mode_set(mode='WEIGHT_PAINT')
            return {'FINISHED'}

        return {'CANCELLED'}


class ATELIERSL_OT_set_bone_style(bpy.types.Operator):
    """Switch armature bone display style (Octahedral, Stick, or Wire)"""
    bl_idname = "ateliersl.set_bone_style"
    bl_label = "Set Bone Display Style"
    bl_options = {'REGISTER', 'UNDO'}

    style: EnumProperty(
        name="Style",
        items=[
            ('OCTAHEDRAL', "Octahedral", "Standard Blender octahedral bones"),
            ('STICK', "Stick", "Clean thin stick bones (recommended for clothing rigging)"),
            ('WIRE', "Wire", "Minimal wireframe bones"),
        ],
        default='STICK',
    )

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "No AtelierSL rig found in scene.")
            return {'CANCELLED'}
        set_bone_display_style(rig, self.style)
        return {'FINISHED'}


class ATELIERSL_OT_toggle_bone_group(bpy.types.Operator):
    """Show or hide a specific Second Life bone group"""
    bl_idname = "ateliersl.toggle_bone_group"
    bl_label = "Toggle Bone Group"
    bl_options = {'REGISTER', 'UNDO'}

    group_id: StringProperty(name="Group ID", default="SL_Torso")

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "No AtelierSL rig found in scene.")
            return {'CANCELLED'}
        try:
            toggle_bone_group_visibility(rig, self.group_id)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class ATELIERSL_OT_bone_preset(bpy.types.Operator):
    """Apply a Second Life bone visibility preset"""
    bl_idname = "ateliersl.bone_preset"
    bl_label = "Bone Visibility Preset"
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(
        name="Preset",
        items=[
            ('CLOTHING', "Clothing", "Show Torso, Arms, Legs, and Collision Volumes (hide Face/Hands/Wings)"),
            ('SL_BASE', "SL Base", "Show only SL base skeletal m-bones (Torso, Arms, Legs)"),
            ('VOLUME_ONLY', "Volume", "Show only Fitted Mesh Collision Volume bones"),
            ('ALL', "All", "Show all SL bones including Bento Hands, Face, Wings, and Tail"),
            ('NONE', "None", "Hide all bone groups"),
        ],
        default='CLOTHING',
    )

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "No AtelierSL rig found in scene.")
            return {'CANCELLED'}
        apply_visibility_preset(rig, self.preset)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Section 2 Operators: Garment Mesh Import (DAE, OBJ, FBX, glTF/GLB, STL, PLY)
# ---------------------------------------------------------------------------

class ATELIERSL_OT_import_garment_mesh(bpy.types.Operator, ImportHelper):
    """Import a garment mesh (.dae, .obj, .fbx, .glb/.gltf, .stl, .ply) and strip foreign rigs/weights"""
    bl_idname = "ateliersl.import_garment_mesh"
    bl_label = "Import Garment Mesh"
    bl_options = {'REGISTER', 'UNDO'}

    file_format: EnumProperty(
        name="Format",
        items=[
            ('AUTO', "All Supported", "Auto-detect .dae, .obj, .fbx, .glb, .gltf, .stl, .ply"),
            ('DAE', "Collada (.dae)", "Pure-Python Collada 1.4.1/1.5 mesh importer (strips skeletons & weights)"),
            ('OBJ', "Wavefront OBJ (.obj)", "Import Wavefront OBJ mesh"),
            ('FBX', "FBX (.fbx)", "Import FBX mesh (strips foreign rigs & empties)"),
            ('GLTF', "glTF / GLB (.glb/.gltf)", "Import glTF 2.0 / GLB mesh"),
            ('STL', "STL (.stl)", "Import STL mesh"),
            ('PLY', "PLY (.ply)", "Import PLY mesh"),
        ],
        default='AUTO',
    )
    filter_glob: StringProperty(
        default="*.dae;*.obj;*.fbx;*.glb;*.gltf;*.stl;*.ply",
        options={'HIDDEN'},
    )
    strip_rig: BoolProperty(
        name="Strip Rigs & Weights",
        description="Remove imported skeletons, armatures, empties, lights/cameras, and stale vertex groups",
        default=True,
    )
    auto_fix_cm_scale: BoolProperty(
        name="Auto-Fix CM Scale (100x -> m)",
        description="Automatically scale meshes taller than 8m by 0.01 (for cm-scale cloth-sim exports)",
        default=True,
    )

    def invoke(self, context, event):
        fmt_info = SUPPORTED_FORMATS.get(self.file_format, SUPPORTED_FORMATS["AUTO"])
        self.filter_glob = fmt_info[1]
        props = getattr(context.scene, "atelier_sl", None)
        if props is not None:
            self.strip_rig = props.import_strip_rig
            self.auto_fix_cm_scale = props.import_auto_fix_cm
        return super().invoke(context, event)

    def execute(self, context):
        try:
            rep = import_garment_mesh(
                filepath=self.filepath,
                context=context,
                strip_rig=self.strip_rig,
                auto_fix_cm_scale=self.auto_fix_cm_scale,
                apply_transforms=True,
            )
        except Exception as exc:
            self.report({'ERROR'}, f"Mesh import failed: {exc}")
            return {'CANCELLED'}

        extras = []
        if rep.stripped_objects > 0 or rep.stripped_vertex_groups > 0:
            extras.append(
                f"stripped {rep.stripped_armatures} rig(s), {rep.stripped_objects} non-mesh obj(s), "
                f"{rep.stripped_vertex_groups} vgroup(s)"
            )
        if rep.auto_scaled_cm:
            extras.append("auto-scaled cm->m (0.01x)")
        extra_str = f" ({'; '.join(extras)})" if extras else ""
        names = ", ".join(rep.imported_meshes[:3]) + ("..." if len(rep.imported_meshes) > 3 else "")
        self.report(
            {'INFO'},
            f"Imported {rep.format_used}: {names} ({rep.total_vertices:,} verts, {rep.total_faces:,} faces){extra_str}",
        )
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Section 3 Operators: Garment Mesh Prep (SL Lining & Texturing UVs)
# ---------------------------------------------------------------------------

class ATELIERSL_OT_add_thickness(bpy.types.Operator):
    """Add SL-safe Hem & Cuff Inner Lining or Full Thin Solidify to prevent backface invisibility"""
    bl_idname = "ateliersl.add_thickness"
    bl_label = "Add SL Thickness / Lining"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        if not meshes:
            self.report({'ERROR'}, "Select a garment mesh object first.")
            return {'CANCELLED'}
        props = context.scene.atelier_sl
        for obj in meshes:
            try:
                rep = add_garment_thickness(
                    obj=obj,
                    mode=props.thickness_mode,
                    thickness_mm=props.thickness_mm,
                    lining_depth_cm=props.lining_depth_cm,
                    context=context,
                )
            except Exception as exc:
                self.report({'ERROR'}, f"Thickness/lining failed on '{obj.name}': {exc}")
                return {'CANCELLED'}
            extra = f" ({rep.boundary_loops_lined} opening loops lined)" if rep.mode == "HEMS_LINING" else ""
            self.report(
                {'INFO'},
                f"Updated '{rep.mesh_name}' [{rep.mode}]: +{rep.added_faces} faces{extra} "
                f"(total {rep.faces_after} faces).",
            )
        return {'FINISHED'}


class ATELIERSL_OT_fix_pack_uvs(bpy.types.Operator):
    """Fix negative/flipped/stacked UVs and pack cleanly inside [0, 1] for TextureCraft & Substance Painter"""
    bl_idname = "ateliersl.fix_pack_uvs"
    bl_label = "Fix & Pack UVs [0-1]"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        if not meshes:
            self.report({'ERROR'}, "Select a garment mesh object first.")
            return {'CANCELLED'}
        props = context.scene.atelier_sl
        for obj in meshes:
            try:
                rep = fix_and_pack_uvs(
                    obj=obj,
                    mode=props.uv_pack_mode,
                    margin=props.uv_pack_margin,
                    fix_negative_v=True,
                    context=context,
                )
            except Exception as exc:
                self.report({'ERROR'}, f"UV fix/pack failed on '{obj.name}': {exc}")
                return {'CANCELLED'}
            flip_note = ", flipped -V upright" if rep.flipped_negative_v else ""
            self.report(
                {'INFO'},
                f"Packed '{rep.mesh_name}' ({rep.islands_packed} islands across {rep.groups_packed} tile(s){flip_note}): "
                f"U=[{rep.u_range[0]:.3f}..{rep.u_range[1]:.3f}], V=[{rep.v_range[0]:.3f}..{rep.v_range[1]:.3f}].",
            )
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Section 3 Operators: Rigging & Weight Hygiene
# ---------------------------------------------------------------------------

class ATELIERSL_OT_bind_transfer(bpy.types.Operator):
    """One-click bind selected garment(s) to the SL rig and transfer + clean weights from body"""
    bl_idname = "ateliersl.bind_transfer"
    bl_label = "Bind & Transfer Weights"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "Import or spawn a body kit first so an AtelierSL rig is in the scene.")
            return {'CANCELLED'}

        source_bodies = _resolve_source_bodies(context, rig)
        if not source_bodies:
            self.report({'ERROR'}, "No visible source body found. Pick a Source Body mesh in the panel.")
            return {'CANCELLED'}
        source_body = source_bodies[0]
        extra_bodies = source_bodies[1:]
        source_set = set(source_bodies)

        garments = [o for o in context.selected_objects if o.type == 'MESH' and o not in source_set]
        if not garments:
            self.report({'ERROR'}, "Select your garment mesh(es) first (do not select only the body).")
            return {'CANCELLED'}

        props = context.scene.atelier_sl
        total_groups = 0
        src_desc = source_body.name
        for garment in garments:
            try:
                rep = bind_and_transfer_weights(
                    garment_obj=garment,
                    source_body_obj=source_body,
                    arm_obj=rig,
                    context=context,
                    smooth_iterations=props.smooth_iterations,
                    smooth_factor=props.smooth_factor,
                    extra_source_bodies=extra_bodies,
                )
                total_groups = rep.active_groups
                src_desc = rep.source_body_name
                if rep.unweighted_vertices > 0:
                    self.report(
                        {'WARNING'},
                        f"'{garment.name}' has {rep.unweighted_vertices} unweighted vertices.",
                    )
            except Exception as exc:
                self.report({'ERROR'}, f"Failed on '{garment.name}': {exc}")
                return {'CANCELLED'}

        self.report(
            {'INFO'},
            f"Bound {len(garments)} garment(s) from '{src_desc}' "
            f"({total_groups} SL bones, {props.smooth_iterations} smooth passes, max 4 weights/vert).",
        )
        return {'FINISHED'}


class ATELIERSL_OT_smooth_weights(bpy.types.Operator):
    """Smooth weights on selected mesh(es) and re-enforce SL 4-bone limit"""
    bl_idname = "ateliersl.smooth_weights"
    bl_label = "Smooth Weights"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        if not meshes:
            self.report({'ERROR'}, "Select at least one mesh object.")
            return {'CANCELLED'}

        rig = _resolve_active_rig(context)
        props = context.scene.atelier_sl
        iters = max(1, props.smooth_iterations)
        for obj in meshes:
            rep = smooth_weights(
                obj,
                iterations=iters,
                factor=props.smooth_factor,
                arm_obj=rig,
            )
            self.report(
                {'INFO'},
                f"Smoothed '{obj.name}' ({iters}x): {rep.active_groups} SL groups, "
                f"{rep.clamped_vertices} verts clamped to <=4.",
            )
        return {'FINISHED'}


class ATELIERSL_OT_clean_weights(bpy.types.Operator):
    """Enforce SL weight hygiene: max 4 bones/vert, normalize to 1.0, prune unused/non-SL groups"""
    bl_idname = "ateliersl.clean_weights"
    bl_label = "Clean & Limit (Max 4)"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        if not meshes:
            self.report({'ERROR'}, "Select at least one mesh object.")
            return {'CANCELLED'}

        rig = _resolve_active_rig(context)
        for obj in meshes:
            rep = clean_and_limit_weights(obj, arm_obj=rig)
            self.report(
                {'INFO'},
                f"Cleaned '{obj.name}': {rep.active_groups} SL groups "
                f"(pruned {rep.pruned_groups}, clamped {rep.clamped_vertices} verts).",
            )
        return {'FINISHED'}


class ATELIERSL_OT_auto_refine_weights(bpy.types.Operator):
    """Automatically smooth jagged weight folds detected across test poses (optional, undoable)"""
    bl_idname = "ateliersl.auto_refine_weights"
    bl_label = "Auto-Refine Weights for Poses"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "No AtelierSL rig found in scene.")
            return {'CANCELLED'}

        mesh_obj = _resolve_weight_mesh(context, rig)
        if mesh_obj is None:
            self.report({'ERROR'}, "Select your rigged garment mesh first.")
            return {'CANCELLED'}

        props = context.scene.atelier_sl
        pose_ids = ["CURRENT"] if props.refine_pose_scope == 'ACTIVE' else None

        if pose_ids == ["CURRENT"] and rig.get(ACTIVE_TEST_POSE_PROP, "REST") == "REST":
            # Check if any bone was manually rotated in Pose Mode
            has_manual_pose = any(
                any(abs(pb.matrix_basis[r][c] - (1.0 if r == c else 0.0)) > 1e-4 for r in range(4) for c in range(4))
                for pb in rig.pose.bones
            )
            if not has_manual_pose:
                self.report({'WARNING'}, "Rig is in Rest Pose — apply a test pose first, or switch scope to 'All QA Poses'.")
                return {'CANCELLED'}

        source_body = _resolve_source_body(context, rig)
        if source_body == mesh_obj:
            source_body = None

        try:
            rep = auto_refine_weights_for_poses(
                obj=mesh_obj,
                arm_obj=rig,
                source_body_obj=source_body,
                pose_ids=pose_ids,
                rounds=props.refine_rounds,
                context=context,
            )
        except Exception as exc:
            self.report({'ERROR'}, f"Auto-refine failed: {exc}")
            return {'CANCELLED'}

        self.report(
            {'INFO'},
            f"Auto-refined '{rep.mesh_name}' ({len(rep.poses_evaluated)} pose(s), {rep.refined_vertices} verts): "
            f"peak strain {rep.peak_strain_before*100:.0f}% -> {rep.peak_strain_after*100:.0f}%, "
            f"p99 {rep.p99_strain_before*100:.0f}% -> {rep.p99_strain_after*100:.0f}% (max 4 weights/vert).",
        )
        return {'FINISHED'}


class ATELIERSL_OT_undo_auto_refine(bpy.types.Operator):
    """Restore the garment's exact weights from before the last Auto-Refine (even after switching poses)"""
    bl_idname = "ateliersl.undo_auto_refine"
    bl_label = "Undo Auto-Refine"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig = _resolve_active_rig(context)
        mesh_obj = _resolve_weight_mesh(context, rig)
        if mesh_obj is None:
            self.report({'ERROR'}, "No target garment mesh found.")
            return {'CANCELLED'}
        if not has_auto_refine_snapshot(mesh_obj):
            self.report({'WARNING'}, f"No Auto-Refine snapshot available to undo on '{mesh_obj.name}'.")
            return {'CANCELLED'}
        try:
            n_groups, n_verts = undo_auto_refine_weights(mesh_obj, context=context)
        except Exception as exc:
            self.report({'ERROR'}, f"Undo Auto-Refine failed: {exc}")
            return {'CANCELLED'}

        self.report(
            {'INFO'},
            f"Restored pre-Auto-Refine weights on '{mesh_obj.name}' ({n_groups} groups, {n_verts} verts).",
        )
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Section 3 Operators: Pre-Flight Validator, LODs, Physics & SL Collada Export
# ---------------------------------------------------------------------------

class ATELIERSL_OT_validate_sl(bpy.types.Operator):
    """Validate selected mesh(es) against Second Life upload rules"""
    bl_idname = "ateliersl.validate_sl"
    bl_label = "Check SL Readiness"
    bl_options = {'REGISTER'}

    def execute(self, context):
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        if not meshes:
            self.report({'ERROR'}, "Select at least one mesh object to validate.")
            return {'CANCELLED'}

        rep = validate_meshes_for_sl(meshes)
        context.scene["atelier_last_validation"] = json.dumps({
            "mesh_count": rep.mesh_count,
            "triangles": rep.total_triangles,
            "errors": rep.error_count,
            "warnings": rep.warning_count,
            "is_ready": rep.is_ready,
            "issues": [
                {"severity": i.severity, "mesh": i.mesh_name, "msg": i.message}
                for i in rep.issues[:6]
            ],
        })

        if rep.is_ready and rep.warning_count == 0:
            self.report({'INFO'}, f"SL Pre-Flight PASSED: {rep.mesh_count} mesh(es), {rep.total_triangles} tris, 0 issues.")
        elif rep.is_ready:
            self.report({'WARNING'}, f"SL Pre-Flight: 0 errors, {rep.warning_count} warning(s). Check AtelierSL panel.")
        else:
            self.report({'ERROR'}, f"SL Pre-Flight FAILED: {rep.error_count} error(s), {rep.warning_count} warning(s).")
        return {'FINISHED'}


class ATELIERSL_OT_generate_lods(bpy.types.Operator):
    """Generate MED, LOW, and LOWEST LOD copies preserving weights, UVs, and materials"""
    bl_idname = "ateliersl.generate_lods"
    bl_label = "Generate LODs (Med/Low/Lowest)"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        active = context.active_object
        if active is None or active.type != 'MESH':
            self.report({'ERROR'}, "Select a mesh object as the High LOD first.")
            return {'CANCELLED'}

        try:
            rep = generate_lods(active, context=context)
        except Exception as exc:
            self.report({'ERROR'}, f"LOD generation failed: {exc}")
            return {'CANCELLED'}

        for w in rep.warnings:
            self.report({'WARNING'}, w)

        summary = ", ".join(f"{k.split('_')[-1]}={v}" for k, v in rep.lod_triangle_counts.items())
        self.report({'INFO'}, f"Created LODs in '{rep.collection_name}': {summary} tris.")
        return {'FINISHED'}


class ATELIERSL_OT_generate_physics(bpy.types.Operator):
    """Generate a lightweight convex-hull physics mesh (<name>_PHYS) for unrigged SL uploads"""
    bl_idname = "ateliersl.generate_physics"
    bl_label = "Generate Physics Hull"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        active = context.active_object
        if active is None or active.type != 'MESH':
            self.report({'ERROR'}, "Select a mesh object first.")
            return {'CANCELLED'}

        try:
            phys_obj = generate_physics_hull(active, context=context)
        except Exception as exc:
            self.report({'ERROR'}, f"Physics hull failed: {exc}")
            return {'CANCELLED'}

        phys_obj.data.calc_loop_triangles()
        self.report(
            {'INFO'},
            f"Created '{phys_obj.name}' ({len(phys_obj.data.loop_triangles)} tris convex hull).",
        )
        return {'FINISHED'}


class ATELIERSL_OT_export_dae(bpy.types.Operator, ExportHelper):
    """Export selected mesh(es) to Second Life Collada 1.4.1 (.dae)"""
    bl_idname = "ateliersl.export_dae"
    bl_label = "Export Second Life (.dae)"
    bl_options = {'REGISTER'}

    filename_ext = ".dae"
    filter_glob: StringProperty(default="*.dae", options={'HIDDEN'})

    rotate_to_sl_forward: BoolProperty(
        name="Rotate to SL +X Forward",
        description="Rotate exported meshes from AtelierSL -Y workspace to Second Life +X forward",
        default=True,
    )
    export_rigged: BoolProperty(
        name="Export Rigged / Fitted Mesh",
        description="Include Second Life skinning controller and joint hierarchy",
        default=True,
    )
    apply_modifiers: BoolProperty(
        name="Apply Non-Armature Modifiers",
        description="Apply modeling modifiers before export while preserving bind pose",
        default=True,
    )

    def execute(self, context):
        selected_meshes = [o for o in context.selected_objects if o.type == 'MESH']
        if not selected_meshes:
            self.report({'ERROR'}, "Select at least one mesh object to export.")
            return {'CANCELLED'}

        try:
            report = export_sl_dae(
                filepath=self.filepath,
                objects=selected_meshes,
                context=context,
                rotate_to_sl_forward=self.rotate_to_sl_forward,
                export_rigged=self.export_rigged,
                apply_modifiers=self.apply_modifiers,
            )
        except Exception as exc:
            self.report({'ERROR'}, f"SL DAE export failed: {exc}")
            return {'CANCELLED'}

        for w in report.warnings:
            self.report({'WARNING'}, w)

        context.scene["atelier_last_export"] = json.dumps({
            "filename": os.path.basename(report.filepath),
            "mesh_count": report.mesh_count,
            "triangles": report.total_triangles,
            "is_rigged": report.is_rigged,
            "joint_count": report.joint_count,
            "clamped_vertices": report.clamped_vertices,
            "warnings": report.warnings[:3],
        })

        mode_str = f"Rigged ({report.joint_count} joints)" if report.is_rigged else "Unrigged"
        self.report(
            {'INFO'},
            f"Exported {report.mesh_count} mesh(es) [{mode_str}, {report.total_triangles} tris] to {report.filepath}",
        )
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Collapsible AtelierSL N-Panel Sections
# ---------------------------------------------------------------------------

class ATELIERSL_PT_main(bpy.types.Panel):
    bl_label = "1. Body Kits & Library"
    bl_idname = "ATELIERSL_PT_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "AtelierSL"

    def draw_header(self, context):
        self.layout.label(text="", icon='STRIP_COLOR_05')

    def draw(self, context):
        layout = self.layout
        props = context.scene.atelier_sl
        rig = _resolve_active_rig(context)

        # Import buttons
        col = layout.column(align=True)
        col.operator(ATELIERSL_OT_import_kit.bl_idname, icon='IMPORT')
        col.operator(ATELIERSL_OT_import_starter_zip.bl_idname, icon='PACKAGE')

        # Local Body Library browser
        box = layout.box()
        box.label(text="Local Body Library", icon='ASSET_MANAGER')
        box.prop(props, "library_kit", text="")
        row = box.row(align=True)
        has_kit = props.library_kit != "NONE"
        sub = row.row(align=True)
        sub.enabled = has_kit
        sub.operator(ATELIERSL_OT_spawn_library_kit.bl_idname, icon='OUTLINER_OB_ARMATURE')
        sub.operator(ATELIERSL_OT_delete_library_kit.bl_idname, text="", icon='TRASH')
        if rig is not None:
            box.operator(ATELIERSL_OT_save_to_library.bl_idname, icon='FILE_TICK')

        # Active rig metadata + Pose switcher
        if rig is not None:
            box = layout.box()
            current_pose = detect_current_pose(rig)
            try:
                meta = json.loads(rig["atelier_kit_meta"])
            except Exception:
                meta = {}
            orig_pose = meta.get("original_pose", meta.get("detected_pose", current_pose))

            col = box.column(align=True)
            col.scale_y = 0.85
            col.label(text=f"Active: {meta.get('kit_name', rig.name)}", icon='ARMATURE_DATA')
            col.label(text=f"Pose: {current_pose} (orig: {orig_pose}) | {meta.get('bone_count', len(rig.data.bones))} bones")

            box.separator(factor=0.3)
            row = box.row(align=True)
            op_a = row.operator(
                ATELIERSL_OT_switch_pose.bl_idname,
                text="A-Pose (45°)",
                depress=(current_pose == "A_POSE"),
            )
            op_a.target_pose = 'A_POSE'
            op_t = row.operator(
                ATELIERSL_OT_switch_pose.bl_idname,
                text="T-Pose (0°)",
                depress=(current_pose == "T_POSE"),
            )
            op_t.target_pose = 'T_POSE'


class ATELIERSL_PT_rig_display(bpy.types.Panel):
    bl_label = "Rig Display"
    bl_idname = "ATELIERSL_PT_rig_display"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "AtelierSL"
    bl_parent_id = "ATELIERSL_PT_main"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return _resolve_active_rig(context) is not None

    def draw(self, context):
        layout = self.layout
        rig = _resolve_active_rig(context)
        if rig is None:
            return
        arm = rig.data

        # Bone Display Style (Octahedral / Stick / Wire)
        layout.label(text="Bone Display Style", icon='BONE_DATA')
        row = layout.row(align=True)
        for style_id, label in (('OCTAHEDRAL', "Octahedral"), ('STICK', "Stick"), ('WIRE', "Wire")):
            op = row.operator(
                ATELIERSL_OT_set_bone_style.bl_idname,
                text=label,
                depress=(arm.display_type == style_id),
            )
            op.style = style_id

        # X-Ray / Names / Axes / Show Rig toggles
        row = layout.row(align=True)
        row.prop(rig, "show_in_front", text="X-Ray", toggle=True)
        row.prop(arm, "show_names", text="Names", toggle=True)
        row.prop(arm, "show_axes", text="Axes", toggle=True)
        row.prop(rig, "hide_viewport", text="", icon='HIDE_ON' if rig.hide_viewport else 'HIDE_OFF', toggle=True)

        # SL Bone Groups (2-column eye-icon grid)
        vis_count, total_count = count_visible_bones(rig)
        layout.separator(factor=0.3)
        layout.label(text=f"Bone Visibility ({vis_count}/{total_count})", icon='OUTLINER_OB_ARMATURE')

        colls = arm.collections
        grid = layout.grid_flow(row_major=True, columns=2, even_columns=True, even_rows=True, align=True)
        for gid, label, default_vis in BONE_GROUP_DEFS:
            bc = colls.get(gid)
            is_vis = bc.is_visible if bc is not None else default_vis
            op = grid.operator(
                ATELIERSL_OT_toggle_bone_group.bl_idname,
                text=label,
                icon='HIDE_OFF' if is_vis else 'HIDE_ON',
                depress=is_vis,
            )
            op.group_id = gid

        # Quick visibility presets
        layout.separator(factor=0.3)
        row = layout.row(align=True)
        for preset_id, label in (('CLOTHING', "Clothing"), ('SL_BASE', "SL Base"), ('VOLUME_ONLY', "Volume"), ('ALL', "All")):
            op = row.operator(ATELIERSL_OT_bone_preset.bl_idname, text=label)
            op.preset = preset_id


class ATELIERSL_PT_garment_import(bpy.types.Panel):
    bl_label = "2. Import Garment Mesh"
    bl_idname = "ATELIERSL_PT_garment_import"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "AtelierSL"

    def draw_header(self, context):
        self.layout.label(text="", icon='STRIP_COLOR_04')

    def draw(self, context):
        layout = self.layout
        props = context.scene.atelier_sl

        # Primary SL formats: Collada (.dae) & Wavefront OBJ (.obj)
        row = layout.row(align=True)
        row.scale_y = 1.15
        op_dae = row.operator(
            ATELIERSL_OT_import_garment_mesh.bl_idname,
            text="Collada (.dae)",
            icon='IMPORT',
        )
        op_dae.file_format = 'DAE'
        op_obj = row.operator(
            ATELIERSL_OT_import_garment_mesh.bl_idname,
            text="OBJ (.obj)",
            icon='IMPORT',
        )
        op_obj.file_format = 'OBJ'

        # Other popular 3D garment / cloth-sim / sculpt formats
        row = layout.row(align=True)
        for fmt_id, lbl in (('FBX', "FBX"), ('GLTF', "glTF/GLB"), ('STL', "STL"), ('PLY', "PLY")):
            op = row.operator(ATELIERSL_OT_import_garment_mesh.bl_idname, text=lbl)
            op.file_format = fmt_id

        # Auto-detect file browser
        op_auto = layout.operator(
            ATELIERSL_OT_import_garment_mesh.bl_idname,
            text="Import Any Mesh (Auto-Detect)",
            icon='FILE_3D',
        )
        op_auto.file_format = 'AUTO'

        # Cleanup toggles
        row = layout.row(align=True)
        row.prop(props, "import_strip_rig", text="Strip Rigs/Weights", toggle=True)
        row.prop(props, "import_auto_fix_cm", text="Auto-Fix CM", toggle=True)


class ATELIERSL_PT_garment_prep(bpy.types.Panel):
    bl_label = "3. Garment Prep (Lining & UVs)"
    bl_idname = "ATELIERSL_PT_garment_prep"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "AtelierSL"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.label(text="", icon='STRIP_COLOR_03')

    def draw(self, context):
        layout = self.layout
        props = context.scene.atelier_sl
        sel_meshes = [o for o in context.selected_objects if o.type == 'MESH']
        has_mesh = len(sel_meshes) > 0

        # 1. SL-Safe Double-Sided Lining / Solidify
        box = layout.box()
        box.label(text="Double-Sided for SL (Backface Fix)", icon='MOD_SOLIDIFY')
        box.prop(props, "thickness_mode", text="")
        row = box.row(align=True)
        row.prop(props, "thickness_mm")
        if props.thickness_mode == 'HEMS_LINING':
            row.prop(props, "lining_depth_cm")
        sub = box.row()
        sub.enabled = has_mesh
        sub.operator(ATELIERSL_OT_add_thickness.bl_idname, icon='MOD_SOLIDIFY')

        # 2. Texturing-Ready UV Fix & Pack
        box = layout.box()
        box.label(text="Texturing UVs (TextureCraft / Substance)", icon='UV')
        row = box.row(align=True)
        row.prop(props, "uv_pack_mode", text="")
        row.prop(props, "uv_pack_margin")
        sub = box.row()
        sub.enabled = has_mesh
        sub.operator(ATELIERSL_OT_fix_pack_uvs.bl_idname, icon='UV_SYNC_SELECT')


class ATELIERSL_PT_rigging(bpy.types.Panel):
    bl_label = "4. Rigging & Weights"
    bl_idname = "ATELIERSL_PT_rigging"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "AtelierSL"

    def draw_header(self, context):
        self.layout.label(text="", icon='STRIP_COLOR_02')

    def draw(self, context):
        layout = self.layout
        props = context.scene.atelier_sl
        rig = _resolve_active_rig(context)
        sel_meshes = [o for o in context.selected_objects if o.type == 'MESH']

        layout.prop(props, "source_body", text="Body")
        auto_bodies = _resolve_source_bodies(context, rig)
        if props.source_body is None and auto_bodies:
            col = layout.column(align=True)
            col.scale_y = 0.8
            names = " + ".join(o.name for o in auto_bodies[:3]) + ("..." if len(auto_bodies) > 3 else "")
            col.label(text=f"Auto-body: {names}")

        row = layout.row(align=True)
        row.prop(props, "smooth_iterations")
        row.prop(props, "smooth_factor", slider=True)

        row = layout.row()
        row.enabled = (rig is not None and len(sel_meshes) > 0)
        row.operator(ATELIERSL_OT_bind_transfer.bl_idname, icon='MOD_ARMATURE')

        row = layout.row(align=True)
        row.enabled = len(sel_meshes) > 0
        row.operator(ATELIERSL_OT_smooth_weights.bl_idname, icon='SMOOTHCURVE')
        row.operator(ATELIERSL_OT_clean_weights.bl_idname, icon='BRUSH_DATA')


class ATELIERSL_PT_pose_weight(bpy.types.Panel):
    bl_label = "5. Weight Paint & Test Poses"
    bl_idname = "ATELIERSL_PT_pose_weight"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "AtelierSL"

    def draw_header(self, context):
        self.layout.label(text="", icon='STRIP_COLOR_06')

    def draw(self, context):
        layout = self.layout
        rig = _resolve_active_rig(context)
        cur_mode = context.mode

        # Quick Mode Shortcuts (Object / Pose / Weight Paint)
        box = layout.box()
        box.label(text="Mode Shortcuts", icon='MODIFIER')
        row = box.row(align=True)

        op_obj = row.operator(
            ATELIERSL_OT_set_mode.bl_idname,
            text="Object",
            icon='OBJECT_DATAMODE',
            depress=(cur_mode == 'OBJECT'),
        )
        op_obj.target_mode = 'OBJECT'

        sub_pose = row.row(align=True)
        sub_pose.enabled = (rig is not None)
        op_pose = sub_pose.operator(
            ATELIERSL_OT_set_mode.bl_idname,
            text="Pose",
            icon='POSE_HLT',
            depress=(cur_mode == 'POSE'),
        )
        op_pose.target_mode = 'POSE'

        sub_wp = row.row(align=True)
        sub_wp.enabled = (_resolve_weight_mesh(context, rig) is not None)
        op_wp = sub_wp.operator(
            ATELIERSL_OT_set_mode.bl_idname,
            text="Weight",
            icon='WPAINT_HLT',
            depress=(cur_mode == 'PAINT_WEIGHT'),
        )
        op_wp.target_mode = 'WEIGHT_PAINT'

        # Instruction box for selecting bones via Object Data -> Vertex Groups
        tip = box.box()
        col = tip.column(align=True)
        col.scale_y = 0.85
        col.label(text="In Weight Mode, select bones in:", icon='INFO')
        row_tip = col.row(align=True)
        row_tip.label(text="Object Data", icon='MESH_DATA')
        row_tip.label(text="Vertex Groups", icon='GROUP_VERTEX')
        if cur_mode == 'PAINT_WEIGHT' and context.active_object is not None and context.active_object.type == 'MESH':
            vg = context.active_object.vertex_groups.active
            if vg is not None:
                col.label(text=f"Active Group: {vg.name}", icon='BONE_DATA')

        # Non-destructive Test Poses for Weight Painting & Deformation QA
        box = layout.box()
        box.label(text="Test Poses (Non-Destructive)", icon='ARMATURE_DATA')
        if rig is None:
            col = box.column(align=True)
            col.scale_y = 0.85
            col.label(text="Import or spawn a body rig first.", icon='INFO')
            return

        active_pose = rig.get(ACTIVE_TEST_POSE_PROP, "REST")
        grid = box.grid_flow(row_major=True, columns=2, even_columns=True, even_rows=True, align=True)
        for pose_id, label, _desc in TEST_POSE_DEFS:
            op = grid.operator(
                ATELIERSL_OT_apply_test_pose.bl_idname,
                text=label,
                depress=(active_pose == pose_id),
            )
            op.pose_id = pose_id

        box.separator(factor=0.3)
        box.operator(ATELIERSL_OT_reset_pose.bl_idname, icon='LOOP_BACK')

        # Optional Pose-Driven Auto-Weight Refinement
        props = context.scene.atelier_sl
        target_mesh = _resolve_weight_mesh(context, rig)
        box = layout.box()
        box.label(text="Auto-Refine Weights (Optional)", icon='SHADERFX')
        row = box.row(align=True)
        row.prop(props, "refine_pose_scope", text="")
        row.prop(props, "refine_rounds")
        row = box.row(align=True)
        sub_run = row.row(align=True)
        sub_run.enabled = (target_mesh is not None and len(target_mesh.vertex_groups) > 0)
        sub_run.operator(ATELIERSL_OT_auto_refine_weights.bl_idname, text="Auto-Refine Weights", icon='MOD_SMOOTH')
        sub_undo = row.row(align=True)
        sub_undo.enabled = has_auto_refine_snapshot(target_mesh)
        sub_undo.operator(ATELIERSL_OT_undo_auto_refine.bl_idname, text="Undo", icon='LOOP_BACK')


class ATELIERSL_PT_appearance_sliders(bpy.types.Panel):
    bl_label = "6. SL Appearance & Sliders"
    bl_idname = "ATELIERSL_PT_appearance_sliders"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "AtelierSL"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.label(text="", icon='STRIP_COLOR_07')

    def draw(self, context):
        layout = self.layout
        rig = _resolve_active_rig(context)
        sliders = context.scene.atelier_sl_sliders

        # Source indicator + Load custom avatar_lad.xml button
        try:
            lad = get_avatar_lad(sliders.avatar_lad_path)
            src_lbl = lad.source_label
        except Exception:
            src_lbl = "SL LAD unavailable"

        row = layout.row(align=True)
        row.scale_y = 0.85
        row.label(text=src_lbl, icon='FILE_TEXT')
        row.operator(ATELIERSL_OT_select_avatar_lad.bl_idname, text="", icon='FILE_FOLDER')

        if rig is None:
            box = layout.box()
            box.scale_y = 0.85
            box.label(text="Import or spawn a body rig first.", icon='INFO')
            return

        # 1-Click Shape Presets
        box = layout.box()
        box.label(text="Shape QA Presets", icon='MOD_CAST')
        grid = box.grid_flow(row_major=True, columns=2, even_columns=True, even_rows=True, align=True)
        for pid, short_lbl in (
            ("CURVY", "Curvy"),
            ("PETITE", "Petite"),
            ("ATHLETIC", "Tall / Athletic"),
            ("VOLUPTUOUS", "Plus / Full"),
        ):
            op = grid.operator(ATELIERSL_OT_apply_shape_preset.bl_idname, text=short_lbl)
            op.preset_id = pid
        box.operator(ATELIERSL_OT_reset_appearance_sliders.bl_idname, icon='LOOP_BACK')

        # Category tabs (Body / Torso / Legs)
        row = layout.row(align=True)
        row.prop(sliders, "slider_tab", expand=True)

        # Live 0-100 SL sliders for active category
        col = layout.column(align=True)
        active_cat = sliders.slider_tab
        for prop, _pid, lbl, cat, _def in SL_SLIDER_DEFS:
            if cat == active_cat:
                col.prop(sliders, prop, text=lbl, slider=True)

        note = layout.row()
        note.scale_y = 0.8
        note.label(text="Non-destructive preview (exports rest pose)", icon='INFO')


class ATELIERSL_PT_export(bpy.types.Panel):
    bl_label = "7. Pre-Flight, LODs & Export"
    bl_idname = "ATELIERSL_PT_export"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "AtelierSL"

    def draw_header(self, context):
        self.layout.label(text="", icon='STRIP_COLOR_01')

    def draw(self, context):
        layout = self.layout
        sel_meshes = [o for o in context.selected_objects if o.type == 'MESH']

        # Pre-flight validation
        box = layout.box()
        row = box.row()
        row.enabled = len(sel_meshes) > 0
        row.operator(ATELIERSL_OT_validate_sl.bl_idname, icon='VIEWZOOM')

        if "atelier_last_validation" in context.scene:
            try:
                val = json.loads(context.scene["atelier_last_validation"])
                sub = box.box()
                col = sub.column(align=True)
                col.scale_y = 0.85
                if val.get("is_ready") and val.get("warnings", 0) == 0:
                    col.label(text=f"Ready ({val.get('triangles', 0)} tris, 0 issues)", icon='CHECKMARK')
                elif val.get("is_ready"):
                    col.label(text=f"Ready w/ {val.get('warnings', 0)} warning(s)", icon='ERROR')
                else:
                    col.label(text=f"{val.get('errors', 0)} error(s), {val.get('warnings', 0)} warn(s)", icon='CANCEL')
                for iss in val.get("issues", []):
                    ic = 'CANCEL' if iss["severity"] == "ERROR" else 'ERROR'
                    col.label(text=f"{iss['mesh']}: {iss['msg']}", icon=ic)
            except Exception:
                pass

        row = box.row(align=True)
        row.enabled = (context.active_object is not None and context.active_object.type == 'MESH')
        row.operator(ATELIERSL_OT_generate_lods.bl_idname, text="Generate LODs", icon='MOD_DECIM')
        row.operator(ATELIERSL_OT_generate_physics.bl_idname, text="Physics Hull", icon='MESH_ICOSPHERE')

        # SL Collada Export
        box = layout.box()
        box.label(text=f"Selected Meshes: {len(sel_meshes)}", icon='EXPORT')
        row = box.row()
        row.enabled = len(sel_meshes) > 0
        row.operator(ATELIERSL_OT_export_dae.bl_idname, icon='FILE_3D')

        if "atelier_last_export" in context.scene:
            try:
                ex = json.loads(context.scene["atelier_last_export"])
                sub = box.box()
                col = sub.column(align=True)
                col.scale_y = 0.85
                mode_lbl = f"Rigged ({ex.get('joint_count', 0)} joints)" if ex.get("is_rigged") else "Unrigged"
                col.label(text=f"Last Export: {ex.get('filename', '?')}", icon='CHECKMARK')
                col.label(text=f"{mode_lbl} | {ex.get('triangles', 0)} tris")
                if ex.get("clamped_vertices", 0) > 0:
                    col.label(text=f"Clamped >4 weights: {ex['clamped_vertices']} verts")
                for w in ex.get("warnings", []):
                    col.label(text=w, icon='ERROR')
            except Exception:
                pass


_CLASSES = (
    AtelierSLSceneProps,
    AtelierSLAppearanceSliders,
    ATELIERSL_OT_import_kit,
    ATELIERSL_OT_import_starter_zip,
    ATELIERSL_OT_save_to_library,
    ATELIERSL_OT_spawn_library_kit,
    ATELIERSL_OT_delete_library_kit,
    ATELIERSL_OT_switch_pose,
    ATELIERSL_OT_reset_pose,
    ATELIERSL_OT_apply_test_pose,
    ATELIERSL_OT_apply_shape_preset,
    ATELIERSL_OT_reset_appearance_sliders,
    ATELIERSL_OT_select_avatar_lad,
    ATELIERSL_OT_set_mode,
    ATELIERSL_OT_set_bone_style,
    ATELIERSL_OT_toggle_bone_group,
    ATELIERSL_OT_bone_preset,
    ATELIERSL_OT_import_garment_mesh,
    ATELIERSL_OT_add_thickness,
    ATELIERSL_OT_fix_pack_uvs,
    ATELIERSL_OT_bind_transfer,
    ATELIERSL_OT_smooth_weights,
    ATELIERSL_OT_clean_weights,
    ATELIERSL_OT_auto_refine_weights,
    ATELIERSL_OT_undo_auto_refine,
    ATELIERSL_OT_validate_sl,
    ATELIERSL_OT_generate_lods,
    ATELIERSL_OT_generate_physics,
    ATELIERSL_OT_export_dae,
    ATELIERSL_PT_main,
    ATELIERSL_PT_rig_display,
    ATELIERSL_PT_garment_import,
    ATELIERSL_PT_garment_prep,
    ATELIERSL_PT_rigging,
    ATELIERSL_PT_pose_weight,
    ATELIERSL_PT_appearance_sliders,
    ATELIERSL_PT_export,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.atelier_sl = PointerProperty(type=AtelierSLSceneProps)
    bpy.types.Scene.atelier_sl_sliders = PointerProperty(type=AtelierSLAppearanceSliders)


def unregister():
    if hasattr(bpy.types.Scene, "atelier_sl_sliders"):
        del bpy.types.Scene.atelier_sl_sliders
    if hasattr(bpy.types.Scene, "atelier_sl"):
        del bpy.types.Scene.atelier_sl
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
