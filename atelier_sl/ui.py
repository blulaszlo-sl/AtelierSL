# SPDX-License-Identifier: GPL-3.0-or-later
"""AtelierSL Blender 5+ N-panel UI and operators."""

from __future__ import annotations

import json
import os

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .kit_importer import import_and_normalize_kit
from .pose_tools import detect_current_pose, switch_rig_pose
from .rigging_tools import (
    bind_and_transfer_weights,
    clean_and_limit_weights,
    reset_rig_pose_transforms,
    smooth_weights,
)
from .sl_dae_exporter import export_sl_dae
from .sl_prep import generate_lods, generate_physics_hull, validate_meshes_for_sl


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
    return None


def _resolve_source_body(context: bpy.types.Context, rig: bpy.types.Object | None) -> bpy.types.Object | None:
    """Return user-selected source body, or auto-pick the sole/largest visible mesh on rig."""
    props = getattr(context.scene, "atelier_sl", None)
    if props is not None and props.source_body is not None and props.source_body.type == 'MESH':
        return props.source_body

    if rig is None:
        return None

    selected_set = set(context.selected_objects)
    candidates = [
        o for o in context.scene.objects
        if o.type == 'MESH'
        and o.parent == rig
        and o not in selected_set
        and o.visible_get()
        and len(o.vertex_groups) >= 10
    ]
    if not candidates:
        return None
    # Prefer the largest visible body mesh (e.g. main body over nails/socks)
    candidates.sort(key=lambda o: len(o.data.vertices), reverse=True)
    return candidates[0]


def _poll_source_body(self, obj: bpy.types.Object) -> bool:
    return obj is not None and obj.type == 'MESH' and len(obj.vertex_groups) > 0


class AtelierSLSceneProps(bpy.types.PropertyGroup):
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

    def execute(self, context):
        try:
            arm_obj, report = import_and_normalize_kit(
                filepath=self.filepath,
                context=context,
                kit_name=self.kit_name or None,
            )
        except Exception as exc:
            self.report({'ERROR'}, f"Kit import failed: {exc}")
            return {'CANCELLED'}

        self.report(
            {'INFO'},
            f"Normalized '{report.kit_name}': {report.bone_count} SL bones "
            f"({report.source_facing} -> -Y, {report.detected_pose}), "
            f"{report.mesh_count} meshes.",
        )
        return {'FINISHED'}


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
    bl_label = "Reset Test Pose"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "No AtelierSL rig found in scene.")
            return {'CANCELLED'}
        count = reset_rig_pose_transforms(rig)
        self.report({'INFO'}, f"Reset {count} pose bones on '{rig.name}' back to Rest Pose.")
        return {'FINISHED'}


class ATELIERSL_OT_bind_transfer(bpy.types.Operator):
    """One-click bind selected garment(s) to the SL rig and transfer + clean weights from body"""
    bl_idname = "ateliersl.bind_transfer"
    bl_label = "Bind & Transfer Weights"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig = _resolve_active_rig(context)
        if rig is None:
            self.report({'ERROR'}, "Import a body dev kit first so an AtelierSL rig is in the scene.")
            return {'CANCELLED'}

        source_body = _resolve_source_body(context, rig)
        if source_body is None:
            self.report({'ERROR'}, "No visible source body found. Pick a Source Body mesh in the panel.")
            return {'CANCELLED'}

        garments = [o for o in context.selected_objects if o.type == 'MESH' and o != source_body]
        if not garments:
            self.report({'ERROR'}, "Select your garment mesh(es) first (do not select only the body).")
            return {'CANCELLED'}

        props = context.scene.atelier_sl
        total_groups = 0
        for garment in garments:
            try:
                rep = bind_and_transfer_weights(
                    garment_obj=garment,
                    source_body_obj=source_body,
                    arm_obj=rig,
                    context=context,
                    smooth_iterations=props.smooth_iterations,
                    smooth_factor=props.smooth_factor,
                )
                total_groups = rep.active_groups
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
            f"Bound {len(garments)} garment(s) from '{source_body.name}' "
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


class ATELIERSL_PT_main(bpy.types.Panel):
    bl_label = "AtelierSL"
    bl_idname = "ATELIERSL_PT_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "AtelierSL"

    def draw(self, context):
        layout = self.layout
        props = context.scene.atelier_sl
        rig = _resolve_active_rig(context)
        sel_meshes = [o for o in context.selected_objects if o.type == 'MESH']

        # ------------------------------------------------------------------
        # Section 1: Kit Normalization & Pose Switching
        # ------------------------------------------------------------------
        box = layout.box()
        box.label(text="1. Body Dev Kit (BYOK)", icon='ARMATURE_DATA')
        box.operator(ATELIERSL_OT_import_kit.bl_idname, icon='IMPORT')

        if rig is not None:
            current_pose = detect_current_pose(rig)
            try:
                meta = json.loads(rig["atelier_kit_meta"])
            except Exception:
                meta = {}
            orig_pose = meta.get("original_pose", meta.get("detected_pose", current_pose))

            col = box.column(align=True)
            col.scale_y = 0.85
            col.label(text=f"Kit: {meta.get('kit_name', rig.name)}")
            col.label(text=f"Pose: {current_pose} (orig: {orig_pose}) | Bones: {meta.get('bone_count', len(rig.data.bones))}")

            box.separator(factor=0.3)
            box.label(text="Rigging Pose:", icon='POSE_HLT')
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

        # ------------------------------------------------------------------
        # Section 2: Rigging & Weight Hygiene
        # ------------------------------------------------------------------
        box = layout.box()
        box.label(text="2. Rigging & Weights", icon='MOD_DATA_TRANSFER')
        box.prop(props, "source_body", text="Body")
        auto_body = _resolve_source_body(context, rig)
        if props.source_body is None and auto_body is not None:
            col = box.column(align=True)
            col.scale_y = 0.8
            col.label(text=f"Auto-body: {auto_body.name}")

        row = box.row(align=True)
        row.prop(props, "smooth_iterations")
        row.prop(props, "smooth_factor", slider=True)

        row = box.row()
        row.enabled = (rig is not None and len(sel_meshes) > 0)
        row.operator(ATELIERSL_OT_bind_transfer.bl_idname, icon='MOD_ARMATURE')

        row = box.row(align=True)
        row.enabled = len(sel_meshes) > 0
        row.operator(ATELIERSL_OT_smooth_weights.bl_idname, icon='SMOOTHCURVE')
        row.operator(ATELIERSL_OT_clean_weights.bl_idname, icon='BRUSH_DATA')

        if rig is not None:
            box.operator(ATELIERSL_OT_reset_pose.bl_idname, icon='LOOP_BACK')

        # ------------------------------------------------------------------
        # Section 3: SL Pre-Flight Validator & LODs
        # ------------------------------------------------------------------
        box = layout.box()
        box.label(text="3. Pre-Flight & LODs", icon='CHECKMARK')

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

        # ------------------------------------------------------------------
        # Section 4: SL Collada Export
        # ------------------------------------------------------------------
        box = layout.box()
        box.label(text="4. Second Life Export", icon='EXPORT')
        box.label(text=f"Selected Meshes: {len(sel_meshes)}")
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
    ATELIERSL_OT_import_kit,
    ATELIERSL_OT_switch_pose,
    ATELIERSL_OT_reset_pose,
    ATELIERSL_OT_bind_transfer,
    ATELIERSL_OT_smooth_weights,
    ATELIERSL_OT_clean_weights,
    ATELIERSL_OT_validate_sl,
    ATELIERSL_OT_generate_lods,
    ATELIERSL_OT_generate_physics,
    ATELIERSL_OT_export_dae,
    ATELIERSL_PT_main,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.atelier_sl = PointerProperty(type=AtelierSLSceneProps)


def unregister():
    if hasattr(bpy.types.Scene, "atelier_sl"):
        del bpy.types.Scene.atelier_sl
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
