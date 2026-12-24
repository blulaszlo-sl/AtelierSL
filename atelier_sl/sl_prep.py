# SPDX-License-Identifier: GPL-3.0-or-later
"""Second Life Pre-Flight Validator, LOD Generator, and Physics Hull Helpers.

Validates meshes against Second Life upload constraints (material limits,
UV presence, transforms, triangle budgets, 4-bone vertex weight limits,
110-joint skin limits, unweighted vertices, and LOD material parity) and
generates SL-ready LOD chains (MED / LOW / LOWEST) and unrigged physics hulls.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import bmesh
import bpy
from mathutils import Matrix

from .sl_skeleton import is_sl_deform_bone

SL_MAX_MATERIALS = 8
SL_MAX_JOINTS = 110
SL_MAX_WEIGHTS = 4
SL_MAX_TRIS_PER_FACE = 65536
SL_HIGH_POLY_CLOTHING_WARN = 25000


@dataclass
class ValidationIssue:
    severity: str       # "ERROR" or "WARNING"
    mesh_name: str
    code: str
    message: str


@dataclass
class ValidationReport:
    mesh_count: int
    total_triangles: int
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "ERROR")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "WARNING")

    @property
    def is_ready(self) -> bool:
        return self.error_count == 0


@dataclass
class LodGenerationReport:
    source_name: str
    collection_name: str
    lod_names: list[str] = field(default_factory=list)
    lod_triangle_counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _find_armature(obj: bpy.types.Object) -> bpy.types.Object | None:
    for mod in obj.modifiers:
        if mod.type == 'ARMATURE' and mod.object is not None and mod.object.type == 'ARMATURE':
            return mod.object
    if obj.parent is not None and obj.parent.type == 'ARMATURE':
        return obj.parent
    return None


def _used_material_names(obj: bpy.types.Object) -> list[str]:
    """Return ordered unique material names actually assigned to polygons on obj."""
    me = obj.data
    used_indices = sorted({p.material_index for p in me.polygons})
    names = []
    for idx in used_indices:
        mat = me.materials[idx] if idx < len(me.materials) else None
        names.append(mat.name if mat is not None else "AtelierSL_DefaultMat")
    return names


def validate_meshes_for_sl(objects: list[bpy.types.Object]) -> ValidationReport:
    """Run Second Life pre-flight validation on the given mesh objects."""
    meshes = [o for o in objects if o is not None and o.type == 'MESH' and o.data is not None]
    issues: list[ValidationIssue] = []
    total_tris = 0

    for obj in meshes:
        me = obj.data
        me.calc_loop_triangles()
        n_verts = len(me.vertices)
        n_tris = len(me.loop_triangles)
        total_tris += n_tris

        if n_verts == 0 or n_tris == 0:
            issues.append(ValidationIssue("ERROR", obj.name, "EMPTY_MESH", "Mesh has no geometry."))
            continue

        # 1. Transform check (unapplied scale/rotation/location)
        scale_off = any(abs(s - 1.0) > 1e-4 for s in obj.scale)
        rot_off = any(abs(r) > 1e-4 for r in obj.rotation_euler)
        loc_off = any(abs(c) > 1e-4 for c in obj.location)
        arm_obj = _find_armature(obj)
        if scale_off or (arm_obj is not None and (rot_off or loc_off)):
            issues.append(ValidationIssue(
                "WARNING",
                obj.name,
                "UNAPPLIED_TRANSFORMS",
                "Unapplied transforms detected (run Ctrl+A -> All Transforms).",
            ))

        # 2. UV map presence & [0, 1] texturing bounds check
        if len(me.uv_layers) == 0:
            issues.append(ValidationIssue(
                "WARNING",
                obj.name,
                "NO_UV_MAP",
                "No UV map found; textures will not display properly in SL.",
            ))
        else:
            uv_data = me.uv_layers.active.data
            n_uv = len(uv_data)
            if n_uv > 0:
                flat = [0.0] * (n_uv * 2)
                uv_data.foreach_get("uv", flat)
                us = flat[0::2]
                vs = flat[1::2]
                u_min, u_max = min(us), max(us)
                v_min, v_max = min(vs), max(vs)
                if u_min < -0.005 or u_max > 1.005 or v_min < -0.005 or v_max > 1.005:
                    issues.append(ValidationIssue(
                        "WARNING",
                        obj.name,
                        "UV_OUT_OF_BOUNDS",
                        f"UVs extend outside [0, 1] (U=[{u_min:.2f}..{u_max:.2f}], V=[{v_min:.2f}..{v_max:.2f}]) — run Fix & Pack UVs before texturing.",
                    ))

        # 3. Material count & per-material triangle limit
        tris_per_mat: dict[int, int] = {}
        for tri in me.loop_triangles:
            tris_per_mat[tri.material_index] = tris_per_mat.get(tri.material_index, 0) + 1

        used_mat_count = len(tris_per_mat)
        if used_mat_count > SL_MAX_MATERIALS:
            issues.append(ValidationIssue(
                "ERROR",
                obj.name,
                "TOO_MANY_MATERIALS",
                f"Uses {used_mat_count} materials (Second Life limit is {SL_MAX_MATERIALS}).",
            ))

        if len(me.materials) > used_mat_count:
            unused = len(me.materials) - used_mat_count
            issues.append(ValidationIssue(
                "WARNING",
                obj.name,
                "UNUSED_MATERIAL_SLOTS",
                f"Has {unused} unused material slot(s); remove to avoid LOD material mismatches.",
            ))

        for mat_idx, count in tris_per_mat.items():
            if count > SL_MAX_TRIS_PER_FACE:
                issues.append(ValidationIssue(
                    "ERROR",
                    obj.name,
                    "MAT_TRI_LIMIT",
                    f"Material slot {mat_idx} has {count} triangles (SL limit is {SL_MAX_TRIS_PER_FACE}).",
                ))

        if arm_obj is not None and n_tris > SL_HIGH_POLY_CLOTHING_WARN:
            issues.append(ValidationIssue(
                "WARNING",
                obj.name,
                "HIGH_POLY_CLOTHING",
                f"High triangle count ({n_tris} tris) may increase Avatar Complexity in SL.",
            ))

        # 4. Rigged mesh checks
        if arm_obj is not None:
            arm_bones = arm_obj.data.bones
            vg_to_name = {vg.index: vg.name for vg in obj.vertex_groups}
            non_sl_groups = [
                vg.name for vg in obj.vertex_groups
                if not is_sl_deform_bone(vg.name) or vg.name not in arm_bones
            ]
            if non_sl_groups:
                issues.append(ValidationIssue(
                    "WARNING",
                    obj.name,
                    "NON_SL_VGROUPS",
                    f"{len(non_sl_groups)} non-SL vertex group(s) present (run Clean Weights).",
                ))

            used_bones: set[str] = set()
            over_4 = 0
            unweighted = 0
            for v in me.vertices:
                valid_w = [
                    (vg_to_name[g.group], g.weight)
                    for g in v.groups
                    if g.group in vg_to_name
                    and is_sl_deform_bone(vg_to_name[g.group])
                    and vg_to_name[g.group] in arm_bones
                    and g.weight > 1e-6
                ]
                if len(valid_w) == 0:
                    unweighted += 1
                else:
                    if len(valid_w) > SL_MAX_WEIGHTS:
                        over_4 += 1
                    for bn, _ in valid_w:
                        used_bones.add(bn)

            if len(used_bones) == 0:
                issues.append(ValidationIssue(
                    "ERROR",
                    obj.name,
                    "NO_WEIGHTS",
                    "Rigged mesh has zero SL bone weights (transfer weights before exporting).",
                ))
            else:
                if len(used_bones) > SL_MAX_JOINTS:
                    issues.append(ValidationIssue(
                        "ERROR",
                        obj.name,
                        "TOO_MANY_JOINTS",
                        f"References {len(used_bones)} SL bones (SL limit is {SL_MAX_JOINTS} per mesh).",
                    ))
                if unweighted > 0:
                    issues.append(ValidationIssue(
                        "ERROR",
                        obj.name,
                        "UNWEIGHTED_VERTICES",
                        f"{unweighted} vertex/vertices have no SL bone weight (will deform badly in SL).",
                    ))
                if over_4 > 0:
                    issues.append(ValidationIssue(
                        "WARNING",
                        obj.name,
                        "OVER_4_WEIGHTS",
                        f"{over_4} vertex/vertices have >4 bone weights (run Clean Weights or exporter will clamp).",
                    ))

            missing_bind = sum(
                1 for bn in used_bones
                if "bind_mat" not in arm_bones[bn] or "rest_mat" not in arm_bones[bn]
            )
            if missing_bind > 0:
                issues.append(ValidationIssue(
                    "WARNING",
                    obj.name,
                    "MISSING_BIND_INFO",
                    f"Rig is missing bind_mat/rest_mat on {missing_bind} used bone(s).",
                ))

    return ValidationReport(
        mesh_count=len(meshes),
        total_triangles=total_tris,
        issues=issues,
    )


def validate_lod_material_parity(
    high_obj: bpy.types.Object,
    lod_objects: list[bpy.types.Object],
) -> list[ValidationIssue]:
    """Verify every lower LOD uses the exact same material set as the High LOD (SL requirement)."""
    issues: list[ValidationIssue] = []
    high_mats = set(_used_material_names(high_obj))
    for lod in lod_objects:
        if lod is None or lod.type != 'MESH':
            continue
        lod_mats = set(_used_material_names(lod))
        missing = high_mats - lod_mats
        extra = lod_mats - high_mats
        if missing:
            issues.append(ValidationIssue(
                "ERROR",
                lod.name,
                "LOD_MISSING_MATERIALS",
                f"Missing material(s) present on High LOD: {sorted(missing)}",
            ))
        if extra:
            issues.append(ValidationIssue(
                "ERROR",
                lod.name,
                "LOD_EXTRA_MATERIALS",
                f"Has extra material(s) not on High LOD: {sorted(extra)}",
            ))
    return issues


def generate_lods(
    source_obj: bpy.types.Object,
    context: bpy.types.Context | None = None,
    ratios: tuple[tuple[str, float], ...] = (
        ("MED", 0.50),
        ("LOW", 0.25),
        ("LOWEST", 0.12),
    ),
) -> LodGenerationReport:
    """Generate MED, LOW, and LOWEST LOD copies of source_obj preserving weights & UVs."""
    if context is None:
        context = bpy.context
    if source_obj is None or source_obj.type != 'MESH':
        raise ValueError("Source object for LOD generation must be a MESH.")

    prev_active = context.view_layer.objects.active
    prev_selected = list(context.selected_objects)
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    coll_name = f"AtelierSL LODs: {source_obj.name}"
    lod_coll = bpy.data.collections.get(coll_name)
    if lod_coll is None:
        lod_coll = bpy.data.collections.new(coll_name)
        context.scene.collection.children.link(lod_coll)

    high_mats = set(_used_material_names(source_obj))
    lod_names: list[str] = []
    lod_tris: dict[str, int] = {}
    warnings: list[str] = []

    try:
        for suffix, ratio in ratios:
            lod_name = f"{source_obj.name}_{suffix}"
            # Remove stale LOD with same name if re-generating
            existing = bpy.data.objects.get(lod_name)
            if existing is not None:
                bpy.data.objects.remove(existing, do_unlink=True)

            lod_obj = source_obj.copy()
            lod_obj.data = source_obj.data.copy()
            lod_obj.name = lod_name
            lod_obj.data.name = lod_name
            lod_coll.objects.link(lod_obj)

            # Temporarily disable Armature modifiers while applying Decimate in bind pose
            arm_mods = [(m, m.show_viewport) for m in lod_obj.modifiers if m.type == 'ARMATURE']
            for m, _ in arm_mods:
                m.show_viewport = False

            for o in context.selected_objects:
                o.select_set(False)
            lod_obj.select_set(True)
            context.view_layer.objects.active = lod_obj

            dec = lod_obj.modifiers.new(name="AtelierSL_Decimate", type='DECIMATE')
            dec.decimate_type = 'COLLAPSE'
            dec.ratio = max(0.02, min(0.95, float(ratio)))
            dec.use_collapse_triangulate = False
            bpy.ops.object.modifier_apply(modifier=dec.name)

            for m, prev in arm_mods:
                m.show_viewport = prev

            lod_obj.data.calc_loop_triangles()
            lod_names.append(lod_obj.name)
            lod_tris[lod_obj.name] = len(lod_obj.data.loop_triangles)

            # Check SL material parity
            lod_mats = set(_used_material_names(lod_obj))
            missing = high_mats - lod_mats
            if missing:
                warnings.append(
                    f"{lod_obj.name} lost material(s) {sorted(missing)} during decimation; "
                    f"SL requires all LODs to share the High LOD's materials."
                )

            # Hide LODs by default so they don't overlap the High LOD in viewport
            lod_obj.hide_viewport = True

        return LodGenerationReport(
            source_name=source_obj.name,
            collection_name=coll_name,
            lod_names=lod_names,
            lod_triangle_counts=lod_tris,
            warnings=warnings,
        )
    finally:
        for o in context.selected_objects:
            o.select_set(False)
        for o in prev_selected:
            if o.name in bpy.data.objects:
                o.select_set(True)
        if prev_active and prev_active.name in bpy.data.objects:
            context.view_layer.objects.active = prev_active


def generate_physics_hull(
    source_obj: bpy.types.Object,
    context: bpy.types.Context | None = None,
) -> bpy.types.Object:
    """Generate a lightweight convex-hull physics mesh (<name>_PHYS) for unrigged SL items."""
    if context is None:
        context = bpy.context
    if source_obj is None or source_obj.type != 'MESH':
        raise ValueError("Source object for physics hull must be a MESH.")

    phys_name = f"{source_obj.name}_PHYS"
    existing = bpy.data.objects.get(phys_name)
    if existing is not None:
        bpy.data.objects.remove(existing, do_unlink=True)

    bm = bmesh.new()
    for v in source_obj.data.vertices:
        bm.verts.new(v.co)
    bm.verts.ensure_lookup_table()
    res = bmesh.ops.convex_hull(bm, input=bm.verts[:])
    # Delete interior/unused vertices so only the outer convex hull shell remains
    to_del = list({
        g for g in (res.get("geom_interior", []) + res.get("geom_unused", []))
        if isinstance(g, bmesh.types.BMVert) and g.is_valid
    })
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context='VERTS')
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])

    me = bpy.data.meshes.new(phys_name)
    bm.to_mesh(me)
    bm.free()

    phys_obj = bpy.data.objects.new(phys_name, me)
    phys_obj.matrix_world = source_obj.matrix_world.copy()
    phys_obj.display_type = 'WIRE'
    context.scene.collection.objects.link(phys_obj)
    return phys_obj
