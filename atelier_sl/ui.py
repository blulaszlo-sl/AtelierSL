# SPDX-License-Identifier: GPL-3.0-or-later
"""AtelierSL Blender 5+ N-panel UI and operators (Milestone 1)."""

from __future__ import annotations

import json

import bpy
from bpy.props import BoolProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .kit_importer import import_and_normalize_kit
from .sl_dae_exporter import export_sl_dae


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

        # Section 1: Kit Normalization
        box = layout.box()
        box.label(text="1. Body Dev Kit (BYOK)", icon='ARMATURE_DATA')
        box.operator(ATELIERSL_OT_import_kit.bl_idname, icon='IMPORT')

        # Display metadata if active object is an AtelierSL normalized rig (or child of one)
        active = context.active_object
        rig = None
        if active is not None:
            if active.type == 'ARMATURE' and "atelier_kit_meta" in active:
                rig = active
            elif active.parent is not None and "atelier_kit_meta" in active.parent:
                rig = active.parent

        if rig is not None:
            try:
                meta = json.loads(rig["atelier_kit_meta"])
                col = box.column(align=True)
                col.scale_y = 0.85
                col.label(text=f"Kit: {meta.get('kit_name', '?')}")
                col.label(text=f"Pose: {meta.get('detected_pose', '?')} | Bones: {meta.get('bone_count', 0)}")
                col.label(text=f"Source Facing: {meta.get('source_facing', '?')} -> -Y")
            except Exception:
                pass

        # Section 2: SL Collada Export
        box = layout.box()
        box.label(text="2. Second Life Export", icon='EXPORT')
        sel_meshes = [o for o in context.selected_objects if o.type == 'MESH']
        box.label(text=f"Selected Meshes: {len(sel_meshes)}")
        row = box.row()
        row.enabled = len(sel_meshes) > 0
        row.operator(ATELIERSL_OT_export_dae.bl_idname, icon='FILE_3D')


_CLASSES = (
    ATELIERSL_OT_import_kit,
    ATELIERSL_OT_export_dae,
    ATELIERSL_PT_main,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
