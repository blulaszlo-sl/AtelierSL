# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure-Python Second Life Collada 1.4.1 (.dae) Exporter for Blender 5+.

Exports rigged (Bento + Fitted Mesh Collision Volumes) and unrigged meshes
directly to Second Life's COLLADA 1.4.1 specification without relying on
Blender's removed C++ OpenCOLLADA module.

Key SL invariants enforced:
- Z-up, 1.0 meter scale, optional +90 deg Z rotation from AtelierSL -Y workspace
  into Second Life +X forward convention.
- Uses standardized SL-space bind_mat (inverted to INV_BIND_MATRIX) and
  rest_mat (joint node local <matrix>) so A-pose, T-pose, and Collision Volume
  fitted-mesh scales upload accurately without distortion.
- Prunes <skin> joint lists to actually-weighted SL bones (respecting SL's
  110-joint-per-mesh limit) while preserving full ancestor chains in the scene.
- Enforces SL's max-4 bone weights per vertex and normalizes weights to 1.0.
- Supports up to 8 material faces per mesh with warning diagnostics.
"""

from __future__ import annotations

import datetime
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

import bpy
from mathutils import Matrix

from .sl_skeleton import (
    ROT_WORKSPACE_TO_SL,
    is_sl_deform_bone,
    matrix_from_col_major,
    matrix_to_collada_row_major_str,
)

COLLADA_NS = "http://www.collada.org/2005/11/COLLADASchema"
SL_MAX_WEIGHTS_PER_VERTEX = 4
SL_MAX_MATERIALS_PER_MESH = 8
SL_MAX_JOINTS_PER_MESH = 110


@dataclass
class DaeExportReport:
    filepath: str
    mesh_count: int
    total_vertices: int
    total_triangles: int
    is_rigged: bool
    joint_count: int
    clamped_vertices: int = 0
    unweighted_vertices: int = 0
    warnings: list[str] = field(default_factory=list)


def _sanitize_id(name: str) -> str:
    """Convert an arbitrary Blender datablock name into a valid XML NCName ID."""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
    if not cleaned or not (cleaned[0].isalpha() or cleaned[0] == "_"):
        cleaned = "id_" + cleaned
    return cleaned


def _get_armature_for_mesh(obj: bpy.types.Object) -> bpy.types.Object | None:
    for mod in obj.modifiers:
        if mod.type == 'ARMATURE' and mod.object is not None and mod.object.type == 'ARMATURE':
            return mod.object
    if obj.parent is not None and obj.parent.type == 'ARMATURE':
        return obj.parent
    return None


def _get_material_diffuse(mat: bpy.types.Material | None) -> tuple[float, float, float, float]:
    if mat is None:
        return (0.8, 0.8, 0.8, 1.0)
    if getattr(mat, "node_tree", None) is not None:
        for node in mat.node_tree.nodes:
            if node.type == 'BSDF_PRINCIPLED':
                base = node.inputs.get("Base Color")
                if base is not None and hasattr(base, "default_value"):
                    c = base.default_value
                    return (float(c[0]), float(c[1]), float(c[2]), float(c[3]))
    c = mat.diffuse_color
    return (float(c[0]), float(c[1]), float(c[2]), float(c[3]))


def _get_bone_bind_and_rest_sl(
    bone: bpy.types.Bone,
    arm_obj: bpy.types.Object,
    rotate_to_sl: bool,
) -> tuple[Matrix, Matrix]:
    """Retrieve SL-space bind_mat and rest_mat from bone properties or fallback."""
    if "bind_mat" in bone and len(bone["bind_mat"]) == 16:
        bind_mat = matrix_from_col_major(bone["bind_mat"])
    else:
        rot = ROT_WORKSPACE_TO_SL if rotate_to_sl else Matrix.Identity(4)
        head_sl = rot @ (arm_obj.matrix_world @ bone.head_local)
        bind_mat = Matrix.Translation(head_sl)

    if "rest_mat" in bone and len(bone["rest_mat"]) == 16:
        rest_mat = matrix_from_col_major(bone["rest_mat"])
    else:
        rot = ROT_WORKSPACE_TO_SL if rotate_to_sl else Matrix.Identity(4)
        head_sl = rot @ (arm_obj.matrix_world @ bone.head_local)
        if bone.parent is not None:
            p_head_sl = rot @ (arm_obj.matrix_world @ bone.parent.head_local)
            rest_mat = Matrix.Translation(head_sl - p_head_sl)
        else:
            rest_mat = Matrix.Translation(head_sl)

    return bind_mat, rest_mat


def _evaluate_mesh_in_rest(
    obj: bpy.types.Object,
    depsgraph: bpy.types.Depsgraph,
) -> tuple[bpy.types.Mesh, bpy.types.Object]:
    """Evaluate object mesh with non-armature modifiers applied in rest/bind pose."""
    arm_mods = [m for m in obj.modifiers if m.type == 'ARMATURE']
    prev_states = [(m, m.show_viewport) for m in arm_mods]
    try:
        for m, _ in prev_states:
            m.show_viewport = False
        depsgraph.update()
        eval_obj = obj.evaluated_get(depsgraph)
        me = eval_obj.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
        return me, eval_obj
    finally:
        for m, prev in prev_states:
            m.show_viewport = prev


def _append_source_float_array(
    parent: ET.Element,
    source_id: str,
    values: list[float],
    stride: int,
    params: list[tuple[str, str]],
    precision: int = 6,
):
    fmt = f"{{:.{precision}f}}"
    src = ET.SubElement(parent, "source", id=source_id)
    arr_id = f"{source_id}-array"
    arr = ET.SubElement(src, "float_array", id=arr_id, count=str(len(values)))
    arr.text = " ".join(fmt.format(0.0 if abs(v) < 1e-9 else v) for v in values)
    tc = ET.SubElement(src, "technique_common")
    acc = ET.SubElement(
        tc,
        "accessor",
        source=f"#{arr_id}",
        count=str(len(values) // stride if stride else 0),
        stride=str(stride),
    )
    for pname, ptype in params:
        attrs = {"type": ptype}
        if pname:
            attrs["name"] = pname
        ET.SubElement(acc, "param", **attrs)


def _indent_xml(elem: ET.Element, level: int = 0):
    i = "\n" + level * "  "
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = i + "  "
        if not elem.tail or not elem.tail.strip():
            elem.tail = i
        for child in elem:
            _indent_xml(child, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = i
    else:
        if level and (not elem.tail or not elem.tail.strip()):
            elem.tail = i


def export_sl_dae(
    filepath: str,
    objects: list[bpy.types.Object],
    context: bpy.types.Context | None = None,
    rotate_to_sl_forward: bool = True,
    export_rigged: bool = True,
    apply_modifiers: bool = True,
) -> DaeExportReport:
    """Export the given Blender mesh objects to a Second Life COLLADA 1.4.1 .dae file.

    Args:
        filepath: Destination .dae file path.
        objects: List of Blender MESH objects to export.
        context: Blender context (defaults to bpy.context).
        rotate_to_sl_forward: Rotate from AtelierSL -Y workspace to SL +X forward.
        export_rigged: Export skin controller & skeleton if mesh uses an SL armature.
        apply_modifiers: Evaluate non-armature modifiers before export.

    Returns:
        DaeExportReport summarizing exported geometry, joints, and warnings.
    """
    if context is None:
        context = bpy.context

    mesh_objects = [o for o in objects if o is not None and o.type == 'MESH']
    if not mesh_objects:
        raise ValueError("No MESH objects provided for SL Collada export.")

    warnings: list[str] = []
    depsgraph = context.evaluated_depsgraph_get()
    sl_rot = ROT_WORKSPACE_TO_SL if rotate_to_sl_forward else Matrix.Identity(4)

    # Root COLLADA element
    root = ET.Element(
        "COLLADA",
        xmlns=COLLADA_NS,
        version="1.4.1",
    )

    # <asset>
    asset = ET.SubElement(root, "asset")
    contrib = ET.SubElement(asset, "contributor")
    ET.SubElement(contrib, "author").text = "AtelierSL User"
    ET.SubElement(contrib, "authoring_tool").text = "AtelierSL for Blender 5+"
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ET.SubElement(asset, "created").text = now_iso
    ET.SubElement(asset, "modified").text = now_iso
    ET.SubElement(asset, "unit", name="meter", meter="1")
    ET.SubElement(asset, "up_axis").text = "Z_UP"

    lib_effects = ET.SubElement(root, "library_effects")
    lib_materials = ET.SubElement(root, "library_materials")
    lib_geometries = ET.SubElement(root, "library_geometries")
    lib_controllers = ET.SubElement(root, "library_controllers")
    lib_visual_scenes = ET.SubElement(root, "library_visual_scenes")
    visual_scene = ET.SubElement(lib_visual_scenes, "visual_scene", id="Scene", name="Scene")

    # Track unique materials across exported meshes
    material_ids: dict[str, tuple[str, bpy.types.Material | None]] = {}

    def register_material(mat: bpy.types.Material | None) -> tuple[str, str]:
        mat_name = mat.name if mat is not None else "AtelierSL_DefaultMat"
        if mat_name not in material_ids:
            mat_id = _sanitize_id(f"{mat_name}-material")
            eff_id = _sanitize_id(f"{mat_name}-effect")
            material_ids[mat_name] = (mat_id, mat)

            # Create <effect>
            eff = ET.SubElement(lib_effects, "effect", id=eff_id)
            prof = ET.SubElement(eff, "profile_COMMON")
            tech = ET.SubElement(prof, "technique", sid="common")
            lambert = ET.SubElement(tech, "lambert")
            diff = ET.SubElement(lambert, "diffuse")
            r, g, b, a = _get_material_diffuse(mat)
            ET.SubElement(diff, "color", sid="diffuse").text = f"{r:.6f} {g:.6f} {b:.6f} {a:.6f}"

            # Create <material>
            m_el = ET.SubElement(lib_materials, "material", id=mat_id, name=mat_name)
            ET.SubElement(m_el, "instance_effect", url=f"#{eff_id}")
        return material_ids[mat_name][0], mat_name

    # Shared armature tracking (SL uploads generally bind all exported rigged meshes to one rig)
    primary_arm: bpy.types.Object | None = None
    all_scene_bones: set[str] = set()
    total_vertices = 0
    total_triangles = 0
    total_clamped = 0
    total_unweighted = 0
    max_joint_count = 0

    exported_mesh_entries = []

    for obj_idx, obj in enumerate(mesh_objects):
        arm_obj = _get_armature_for_mesh(obj) if export_rigged else None
        if arm_obj is not None and primary_arm is None:
            primary_arm = arm_obj

        if apply_modifiers:
            me, eval_obj = _evaluate_mesh_in_rest(obj, depsgraph)
        else:
            eval_obj = obj
            me = obj.data.copy()

        try:
            me.calc_loop_triangles()
            verts = me.vertices
            loops = me.loops
            tris = me.loop_triangles
            if len(verts) == 0 or len(tris) == 0:
                warnings.append(f"Skipping empty mesh '{obj.name}'.")
                continue

            total_vertices += len(verts)
            total_triangles += len(tris)

            mesh_to_sl = sl_rot @ obj.matrix_world
            normal_mat = mesh_to_sl.to_3x3().inverted_safe().transposed()

            base_id = _sanitize_id(f"{obj.name}_{obj_idx}")
            geom_id = f"{base_id}-mesh"
            pos_id = f"{geom_id}-positions"
            norm_id = f"{geom_id}-normals"
            uv_id = f"{geom_id}-map-0"
            verts_id = f"{geom_id}-vertices"

            geom = ET.SubElement(lib_geometries, "geometry", id=geom_id, name=obj.name)
            mesh_el = ET.SubElement(geom, "mesh")

            # 1. Positions
            pos_floats = []
            for v in verts:
                p = mesh_to_sl @ v.co
                pos_floats.extend((p.x, p.y, p.z))
            _append_source_float_array(
                mesh_el,
                pos_id,
                pos_floats,
                3,
                [("X", "float"), ("Y", "float"), ("Z", "float")],
            )

            # 2. Normals (per triangle corner for exact sharp/smooth shading)
            norm_floats = []
            has_uv = len(me.uv_layers) > 0
            uv_data = me.uv_layers.active.data if has_uv else None
            uv_floats = []

            if not has_uv:
                warnings.append(f"Mesh '{obj.name}' has no UV map (textures will not display properly in SL).")

            # Group triangles by material_index
            tris_by_mat: dict[int, list[tuple[int, int, int, int, int, int]]] = {}
            corner_idx = 0
            for tri in tris:
                mat_i = tri.material_index
                bucket = tris_by_mat.setdefault(mat_i, [])
                tri_entry = []
                for li in tri.loops:
                    loop = loops[li]
                    vi = loop.vertex_index
                    n = (normal_mat @ loop.normal).normalized()
                    norm_floats.extend((n.x, n.y, n.z))
                    if has_uv:
                        uv = uv_data[li].uv
                        uv_floats.extend((uv.x, uv.y))
                    tri_entry.append((vi, corner_idx))
                    corner_idx += 1
                bucket.append(tri_entry)

            _append_source_float_array(
                mesh_el,
                norm_id,
                norm_floats,
                3,
                [("X", "float"), ("Y", "float"), ("Z", "float")],
            )

            if has_uv:
                _append_source_float_array(
                    mesh_el,
                    uv_id,
                    uv_floats,
                    2,
                    [("S", "float"), ("T", "float")],
                )

            # <vertices>
            v_el = ET.SubElement(mesh_el, "vertices", id=verts_id)
            ET.SubElement(v_el, "input", semantic="POSITION", source=f"#{pos_id}")

            # Check SL 8-material limit
            if len(tris_by_mat) > SL_MAX_MATERIALS_PER_MESH:
                warnings.append(
                    f"Mesh '{obj.name}' uses {len(tris_by_mat)} materials; "
                    f"Second Life supports at most {SL_MAX_MATERIALS_PER_MESH} faces per mesh."
                )

            # Emit <triangles> per material slot
            bound_materials: list[tuple[str, str]] = []
            for mat_i in sorted(tris_by_mat.keys()):
                mat = me.materials[mat_i] if mat_i < len(me.materials) else None
                mat_id, mat_name = register_material(mat)
                mat_symbol = _sanitize_id(f"{mat_name}-material")
                bound_materials.append((mat_symbol, mat_id))

                tri_list = tris_by_mat[mat_i]
                t_el = ET.SubElement(
                    mesh_el,
                    "triangles",
                    material=mat_symbol,
                    count=str(len(tri_list)),
                )
                ET.SubElement(t_el, "input", semantic="VERTEX", source=f"#{verts_id}", offset="0")
                ET.SubElement(t_el, "input", semantic="NORMAL", source=f"#{norm_id}", offset="1")
                if has_uv:
                    ET.SubElement(
                        t_el,
                        "input",
                        semantic="TEXCOORD",
                        source=f"#{uv_id}",
                        offset="2",
                        set="0",
                    )

                p_indices = []
                for tri_entry in tri_list:
                    for vi, ci in tri_entry:
                        if has_uv:
                            p_indices.extend((str(vi), str(ci), str(ci)))
                        else:
                            p_indices.extend((str(vi), str(ci)))
                ET.SubElement(t_el, "p").text = " ".join(p_indices)

            # 3. Skinning controller (if rigged)
            ctrl_id = None
            if arm_obj is not None:
                arm_bones = arm_obj.data.bones
                vg_idx_to_bone = {}
                for vg in eval_obj.vertex_groups:
                    if vg.name in arm_bones and is_sl_deform_bone(vg.name):
                        vg_idx_to_bone[vg.index] = vg.name

                # Scan vertices to discover actually-weighted SL bones & clamp to max 4
                used_bone_set: set[str] = set()
                per_vert_weights: list[list[tuple[str, float]]] = []
                for v in verts:
                    raw_w = []
                    for g in v.groups:
                        bname = vg_idx_to_bone.get(g.group)
                        if bname is not None and g.weight > 1e-6:
                            raw_w.append((bname, float(g.weight)))
                    if len(raw_w) > SL_MAX_WEIGHTS_PER_VERTEX:
                        total_clamped += 1
                        raw_w.sort(key=lambda item: item[1], reverse=True)
                        raw_w = raw_w[:SL_MAX_WEIGHTS_PER_VERTEX]
                    wsum = sum(w for _, w in raw_w)
                    if wsum > 1e-9:
                        norm_w = [(bn, w / wsum) for bn, w in raw_w]
                        for bn, _ in norm_w:
                            used_bone_set.add(bn)
                        per_vert_weights.append(norm_w)
                    else:
                        total_unweighted += 1
                        per_vert_weights.append([])

                if used_bone_set:
                    # Preserve canonical armature bone ordering
                    used_joints = [b.name for b in arm_bones if b.name in used_bone_set]
                    joint_to_idx = {bn: i for i, bn in enumerate(used_joints)}
                    max_joint_count = max(max_joint_count, len(used_joints))

                    if len(used_joints) > SL_MAX_JOINTS_PER_MESH:
                        warnings.append(
                            f"Mesh '{obj.name}' references {len(used_joints)} bones; "
                            f"Second Life supports at most {SL_MAX_JOINTS_PER_MESH} joints per mesh."
                        )

                    # Fallback bone for any unweighted vertex on a rigged mesh
                    fallback_idx = joint_to_idx.get("mPelvis", 0)
                    if total_unweighted > 0:
                        warnings.append(
                            f"Mesh '{obj.name}' had {total_unweighted} unweighted vertices "
                            f"(assigned fallback weight 1.0 to '{used_joints[fallback_idx]}')."
                        )

                    # Record used joints + all ancestors for visual_scene skeleton tree
                    for bn in used_joints:
                        cur = arm_bones[bn]
                        while cur is not None:
                            if is_sl_deform_bone(cur.name):
                                all_scene_bones.add(cur.name)
                            cur = cur.parent

                    ctrl_id = f"{base_id}-skin"
                    ctrl = ET.SubElement(lib_controllers, "controller", id=ctrl_id, name=f"{obj.name}_skin")
                    skin = ET.SubElement(ctrl, "skin", source=f"#{geom_id}")

                    # Identity bind_shape_matrix (mesh vertices are already in SL +X world bind space)
                    ET.SubElement(skin, "bind_shape_matrix").text = (
                        "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"
                    )

                    # Joint names source
                    joints_src_id = f"{ctrl_id}-joints"
                    j_src = ET.SubElement(skin, "source", id=joints_src_id)
                    j_arr_id = f"{joints_src_id}-array"
                    j_arr = ET.SubElement(j_src, "Name_array", id=j_arr_id, count=str(len(used_joints)))
                    j_arr.text = " ".join(used_joints)
                    j_tc = ET.SubElement(j_src, "technique_common")
                    j_acc = ET.SubElement(j_tc, "accessor", source=f"#{j_arr_id}", count=str(len(used_joints)), stride="1")
                    ET.SubElement(j_acc, "param", name="JOINT", type="name")

                    # Inverse bind poses source (INV_BIND_MATRIX = inverse(bind_mat_SL))
                    bp_src_id = f"{ctrl_id}-bind_poses"
                    bp_src = ET.SubElement(skin, "source", id=bp_src_id)
                    bp_arr_id = f"{bp_src_id}-array"
                    ibm_strings = []
                    for bn in used_joints:
                        bmat, _ = _get_bone_bind_and_rest_sl(arm_bones[bn], arm_obj, rotate_to_sl_forward)
                        ibm = bmat.inverted()
                        ibm_strings.append(matrix_to_collada_row_major_str(ibm))
                    bp_arr = ET.SubElement(bp_src, "float_array", id=bp_arr_id, count=str(len(used_joints) * 16))
                    bp_arr.text = " ".join(ibm_strings)
                    bp_tc = ET.SubElement(bp_src, "technique_common")
                    bp_acc = ET.SubElement(bp_tc, "accessor", source=f"#{bp_arr_id}", count=str(len(used_joints)), stride="16")
                    ET.SubElement(bp_acc, "param", name="TRANSFORM", type="float4x4")

                    # Weights source + vertex_weights
                    weight_values: list[float] = []
                    vcount_list: list[str] = []
                    v_pairs: list[str] = []
                    for vw in per_vert_weights:
                        if not vw:
                            vcount_list.append("1")
                            w_idx = len(weight_values)
                            weight_values.append(1.0)
                            v_pairs.extend((str(fallback_idx), str(w_idx)))
                        else:
                            vcount_list.append(str(len(vw)))
                            for bn, w in vw:
                                w_idx = len(weight_values)
                                weight_values.append(w)
                                v_pairs.extend((str(joint_to_idx[bn]), str(w_idx)))

                    w_src_id = f"{ctrl_id}-weights"
                    _append_source_float_array(
                        skin,
                        w_src_id,
                        weight_values,
                        1,
                        [("WEIGHT", "float")],
                    )

                    joints_el = ET.SubElement(skin, "joints")
                    ET.SubElement(joints_el, "input", semantic="JOINT", source=f"#{joints_src_id}")
                    ET.SubElement(joints_el, "input", semantic="INV_BIND_MATRIX", source=f"#{bp_src_id}")

                    vw_el = ET.SubElement(skin, "vertex_weights", count=str(len(verts)))
                    ET.SubElement(vw_el, "input", semantic="JOINT", source=f"#{joints_src_id}", offset="0")
                    ET.SubElement(vw_el, "input", semantic="WEIGHT", source=f"#{w_src_id}", offset="1")
                    ET.SubElement(vw_el, "vcount").text = " ".join(vcount_list)
                    ET.SubElement(vw_el, "v").text = " ".join(v_pairs)

            exported_mesh_entries.append({
                "node_id": _sanitize_id(obj.name),
                "name": obj.name,
                "geom_id": geom_id,
                "ctrl_id": ctrl_id,
                "bound_materials": bound_materials,
            })

        finally:
            if apply_modifiers:
                eval_obj.to_mesh_clear()
            else:
                bpy.data.meshes.remove(me)

    # Remove empty library_controllers if unrigged
    is_rigged = primary_arm is not None and len(all_scene_bones) > 0
    if not is_rigged:
        root.remove(lib_controllers)

    # Emit Skeleton Joint Hierarchy in <visual_scene>
    skeleton_root_id = "mPelvis"
    if is_rigged:
        arm_node = ET.SubElement(
            visual_scene,
            "node",
            id=_sanitize_id(primary_arm.name),
            name=primary_arm.name,
            type="NODE",
        )
        ET.SubElement(arm_node, "matrix", sid="transform").text = (
            "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"
        )

        arm_bones = primary_arm.data.bones
        # Build parent -> children map among included SL bones
        children_map: dict[str | None, list[str]] = {}
        for b in arm_bones:
            if b.name not in all_scene_bones:
                continue
            pname = b.parent.name if (b.parent is not None and b.parent.name in all_scene_bones) else None
            children_map.setdefault(pname, []).append(b.name)

        roots = children_map.get(None, [])
        if roots:
            skeleton_root_id = roots[0]

        def emit_joint_node(parent_el: ET.Element, bone_name: str):
            bone = arm_bones[bone_name]
            _, rest_mat = _get_bone_bind_and_rest_sl(bone, primary_arm, rotate_to_sl_forward)
            j_node = ET.SubElement(
                parent_el,
                "node",
                id=bone_name,
                name=bone_name,
                sid=bone_name,
                type="JOINT",
            )
            ET.SubElement(j_node, "matrix", sid="transform").text = (
                matrix_to_collada_row_major_str(rest_mat)
            )
            for child_name in children_map.get(bone_name, []):
                emit_joint_node(j_node, child_name)

        for root_bone_name in roots:
            emit_joint_node(arm_node, root_bone_name)

    # Emit Mesh Nodes in <visual_scene>
    for entry in exported_mesh_entries:
        m_node = ET.SubElement(
            visual_scene,
            "node",
            id=entry["node_id"],
            name=entry["name"],
            type="NODE",
        )
        ET.SubElement(m_node, "matrix", sid="transform").text = (
            "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"
        )
        if entry["ctrl_id"] is not None:
            inst = ET.SubElement(m_node, "instance_controller", url=f"#{entry['ctrl_id']}")
            ET.SubElement(inst, "skeleton").text = f"#{skeleton_root_id}"
        else:
            inst = ET.SubElement(m_node, "instance_geometry", url=f"#{entry['geom_id']}")

        if entry["bound_materials"]:
            bm_el = ET.SubElement(inst, "bind_material")
            tc_el = ET.SubElement(bm_el, "technique_common")
            for sym, target_id in entry["bound_materials"]:
                ET.SubElement(tc_el, "instance_material", symbol=sym, target=f"#{target_id}")

    # <scene>
    scene_el = ET.SubElement(root, "scene")
    ET.SubElement(scene_el, "instance_visual_scene", url="#Scene")

    _indent_xml(root)
    tree = ET.ElementTree(root)
    tree.write(filepath, encoding="utf-8", xml_declaration=True)

    return DaeExportReport(
        filepath=filepath,
        mesh_count=len(exported_mesh_entries),
        total_vertices=total_vertices,
        total_triangles=total_triangles,
        is_rigged=is_rigged,
        joint_count=max_joint_count,
        clamped_vertices=total_clamped,
        unweighted_vertices=total_unweighted,
        warnings=warnings,
    )
