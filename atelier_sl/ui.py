# SPDX-License-Identifier: GPL-3.0-or-later
"""AtelierSL Blender 5+ N-panel UI and operators."""

from __future__ import annotations

import json
import os

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .kit_importer import import_and_normalize_kit
from .pose_tools import detect_current_pose, switch_rig_pose
from .sl_dae_exporter import export_sl_dae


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

    # Fallback: if there is an AtelierSL rig anywhere in the scene, use the first one
    rigs = [o for o in context.scene.objects if o.type == 'ARMATURE' and "atelier_kit_meta" in o]
    if len(rigs) == 1:
        return rigs[0]
    return None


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

        # Persist last export status on scene so it remains visible right in the N-panel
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

        # Section 1: Kit Normalization & Pose Switching
        box = layout.box()
        box.label(text="1. Body Dev Kit (BYOK)", icon='ARMATURE_DATA')
        box.operator(ATELIERSL_OT_import_kit.bl_idname, icon='IMPORT')

        rig = _resolve_active_rig(context)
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

            # Pose Switch buttons (A-Pose / T-Pose)
            box.separator(factor=0.4)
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

        # Section 2: SL Collada Export
        box = layout.box()
        box.label(text="2. Second Life Export", icon='EXPORT')
        sel_meshes = [o for o in context.selected_objects if o.type == 'MESH']
        box.label(text=f"Selected Meshes: {len(sel_meshes)}")
        row = box.row()
        row.enabled = len(sel_meshes) > 0
        row.operator(ATELIERSL_OT_export_dae.bl_idname, icon='FILE_3D')

        # Persistent Last Export Summary (so users never miss Blender's fleeting status bar)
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
    ATELIERSL_OT_import_kit,
    ATELIERSL_OT_switch_pose,
    ATELIERSL_OT_export_dae,
    ATELIERSL_PT_main,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
