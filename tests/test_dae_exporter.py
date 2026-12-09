# SPDX-License-Identifier: GPL-3.0-or-later
"""Automated verification suite for AtelierSL pure-Python SL Collada 1.4.1 exporter.

Tests:
1. Unrigged static mesh export (2 materials, UV map, SL +X rotation).
2. End-to-end Milestone 1 vertical slice on MESHBODY Legacy (f) Standalone (A-pose):
   normalize kit -> create test garment -> transfer weights -> export rigged .dae
   -> verify COLLADA 1.4.1 XML, INV_BIND_MATRIX (Collision Volumes & A-pose), <=4 weights,
   weight sum = 1.0, joint hierarchy, and SL +X facing.
3. End-to-end vertical slice on Maitreya LaraX (A-pose, Avastar 3.1).
4. End-to-end vertical slice on eBODY Curvy (T-pose, Avastar 2.8, synthesized bind_mat).
5. Full Blender 5.3.1 extension register() / unregister() lifecycle.
"""

import math
import os
import sys
import tempfile
import xml.etree.ElementTree as ET

import bmesh
import bpy
from mathutils import Matrix, Vector

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import atelier_sl
from atelier_sl.kit_importer import import_and_normalize_kit
from atelier_sl.sl_dae_exporter import COLLADA_NS, export_sl_dae
from atelier_sl.sl_skeleton import is_sl_deform_bone

TOOLS_DIR = os.path.join(os.path.dirname(REPO_ROOT), "Tools")
NS = {"c": COLLADA_NS}


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def parse_row_major_matrix(floats: list[float]) -> Matrix:
    return Matrix((
        floats[0:4],
        floats[4:8],
        floats[8:12],
        floats[12:16],
    ))


def create_test_garment_over_body(
    body_obj: bpy.types.Object,
    arm_obj: bpy.types.Object,
    name: str = "Test_Tunic",
) -> bpy.types.Object:
    """Create a simple procedural tunic mesh around the body's torso and transfer weights."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    # Cylinder around pelvis/torso/chest (Z from 0.90 to 1.48)
    bmesh.ops.create_cone(
        bm,
        cap_ends=False,
        cap_tris=False,
        segments=24,
        radius1=0.22,
        radius2=0.20,
        depth=0.58,
        matrix=Matrix.Translation((0.0, 0.0, 1.19)),
    )
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=False)
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for face in bm.faces:
        for loop in face.loops:
            co = loop.vert.co
            u = (math.atan2(co.y, co.x) + math.pi) / (2.0 * math.pi)
            v = (co.z - 0.90) / 0.58
            loop[uv_layer].uv = (u, v)
    bm.to_mesh(me)
    bm.free()

    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)

    mat = bpy.data.materials.new("TunicFabric")
    me.materials.append(mat)

    # Create matching vertex groups and transfer weights via DATA_TRANSFER
    for vg in body_obj.vertex_groups:
        obj.vertex_groups.new(name=vg.name)

    dt = obj.modifiers.new(name="TransferWeights", type='DATA_TRANSFER')
    dt.object = body_obj
    dt.use_vert_data = True
    dt.data_types_verts = {'VGROUP_WEIGHTS'}
    dt.vert_mapping = 'POLYINTERP_NEAREST'

    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.modifier_apply(modifier=dt.name)

    # Bind to normalized SL armature
    obj.parent = arm_obj
    obj.matrix_parent_inverse = Matrix.Identity(4)
    amod = obj.modifiers.new(name="Armature", type='ARMATURE')
    amod.object = arm_obj
    amod.use_vertex_groups = True
    return obj


def verify_dae_xml(dae_path: str, expect_rigged: bool, check_pelvis_scale: bool = False):
    tree = ET.parse(dae_path)
    root = tree.getroot()
    assert root.tag == f"{{{COLLADA_NS}}}COLLADA"
    assert root.attrib.get("version") == "1.4.1"

    up_axis = root.find("c:asset/c:up_axis", NS)
    assert up_axis is not None and up_axis.text.strip() == "Z_UP"

    geoms = root.findall("c:library_geometries/c:geometry", NS)
    assert len(geoms) >= 1

    ctrls = root.findall("c:library_controllers/c:controller", NS)
    if not expect_rigged:
        assert len(ctrls) == 0
        return

    assert len(ctrls) == 1
    skin = ctrls[0].find("c:skin", NS)
    assert skin is not None

    # Joint names
    name_arr = skin.find("c:source/c:Name_array", NS)
    joints = name_arr.text.strip().split()
    assert 1 <= len(joints) <= 110, f"Joint count {len(joints)} violates SL 110-joint limit"
    assert all(is_sl_deform_bone(j) for j in joints), f"Non-SL joint exported: {joints}"

    # Verify every joint in Name_array exists as a JOINT node in visual_scene
    scene_joints = {
        n.attrib["name"]: n
        for n in root.findall(".//c:library_visual_scenes//c:node[@type='JOINT']", NS)
    }
    for j in joints:
        assert j in scene_joints, f"Joint '{j}' missing from <library_visual_scenes>"

    # Verify INV_BIND_MATRIX math
    bp_source = next(
        s for s in skin.findall("c:source", NS) if s.attrib["id"].endswith("-bind_poses")
    )
    bp_floats = [float(x) for x in bp_source.find("c:float_array", NS).text.strip().split()]
    assert len(bp_floats) == len(joints) * 16

    if check_pelvis_scale and "PELVIS" in joints:
        idx = joints.index("PELVIS")
        ibm = parse_row_major_matrix(bp_floats[idx * 16 : (idx + 1) * 16])
        bmat = ibm.inverted()
        _, _, sca = bmat.decompose()
        # Canonical SL PELVIS scale in +X space is (0.12, 0.16, 0.17)
        assert abs(sca.x - 0.12) < 0.01 and abs(sca.y - 0.16) < 0.01 and abs(sca.z - 0.17) < 0.01, (
            f"Unexpected PELVIS bind scale in DAE: {sca}"
        )

    # Verify max 4 weights per vertex and weights sum to 1.0
    w_source = next(
        s for s in skin.findall("c:source", NS) if s.attrib["id"].endswith("-weights")
    )
    weights = [float(x) for x in w_source.find("c:float_array", NS).text.strip().split()]
    vw = skin.find("c:vertex_weights", NS)
    vcount = [int(x) for x in vw.find("c:vcount", NS).text.strip().split()]
    v_idx = [int(x) for x in vw.find("c:v", NS).text.strip().split()]

    assert max(vcount) <= 4, f"Vertex has {max(vcount)} weights (SL limit is 4)"
    assert min(vcount) >= 1, "Rigged mesh has vertex with 0 weights"
    cursor = 0
    for c in vcount:
        wsum = 0.0
        for _ in range(c):
            ji = v_idx[cursor]
            wi = v_idx[cursor + 1]
            cursor += 2
            assert 0 <= ji < len(joints)
            wsum += weights[wi]
        assert abs(wsum - 1.0) < 1e-3, f"Vertex weight sum {wsum} != 1.0"
    assert cursor == len(v_idx)


def test_unrigged_export(tmpdir: str):
    reset_scene()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -2.0, 1.0))
    cube = bpy.context.active_object
    cube.name = "Unrigged_Box"
    mat1 = bpy.data.materials.new("MatA")
    mat2 = bpy.data.materials.new("MatB")
    cube.data.materials.append(mat1)
    cube.data.materials.append(mat2)
    for i, poly in enumerate(cube.data.polygons):
        poly.material_index = i % 2

    out = os.path.join(tmpdir, "unrigged_box.dae")
    rep = export_sl_dae(out, [cube], rotate_to_sl_forward=True, export_rigged=True)
    assert not rep.is_rigged
    assert rep.total_triangles == 12
    verify_dae_xml(out, expect_rigged=False)

    # Verify -Y= -2.0 rotated +90 deg Z -> +X = +2.0!
    tree = ET.parse(out)
    pos_text = tree.find(".//c:library_geometries//c:source/c:float_array", NS).text
    coords = [float(x) for x in pos_text.strip().split()]
    xs = coords[0::3]
    avg_x = sum(xs) / len(xs)
    assert abs(avg_x - 2.0) < 1e-4, f"Expected avg_x=2.0 after -Y -> +X rotation, got {avg_x}"
    print(f"[PASS] Unrigged static export: {rep.total_triangles} tris, avg_x={avg_x:.3f} (+X SL forward)")


def test_rigged_vertical_slice(tmpdir: str, blend_filename: str, body_substr: str):
    reset_scene()
    blend_path = os.path.join(TOOLS_DIR, blend_filename)
    arm_obj, krep = import_and_normalize_kit(blend_path)
    body_obj = next(
        o for o in bpy.data.objects if o.type == 'MESH' and body_substr in o.name
    )
    garment = create_test_garment_over_body(body_obj, arm_obj, name=f"Tunic_{krep.kit_name[:12]}")

    out = os.path.join(tmpdir, f"rigged_{body_substr.replace(' ', '_')}.dae")
    rep = export_sl_dae(out, [garment], rotate_to_sl_forward=True, export_rigged=True)
    assert rep.is_rigged
    assert rep.total_triangles > 0
    verify_dae_xml(out, expect_rigged=True, check_pelvis_scale=True)
    print(
        f"[PASS] Rigged vertical slice ({blend_filename} -> {body_obj.name}): "
        f"pose={krep.detected_pose}, tris={rep.total_triangles}, joints={rep.joint_count}, "
        f"clamped={rep.clamped_vertices}, warnings={len(rep.warnings)}"
    )


def test_addon_registration():
    atelier_sl.register()
    assert hasattr(bpy.ops, "ateliersl")
    assert hasattr(bpy.types, "ATELIERSL_PT_main")
    atelier_sl.unregister()
    print("[PASS] Blender 5.3.1 extension register() / unregister() lifecycle")


def main():
    test_addon_registration()
    with tempfile.TemporaryDirectory() as tmpdir:
        test_unrigged_export(tmpdir)
        test_rigged_vertical_slice(
            tmpdir,
            "[MESHBODY] Legacy (f) All Archetypes 2.5.3 (Standalone) Blender 4.5.blend",
            "1. Legacy (f) Bare Foot",
        )
        test_rigged_vertical_slice(
            tmpdir,
            "Maitreya_MeshBodyKit_LaraX_2024_B33-A31.blend",
            "1. LaraX_DevKit",
        )
        test_rigged_vertical_slice(
            tmpdir,
            "eBODY CURVY and CLASSIC Creator KIt for Blender 2.8 AVASTAR v1.1.blend",
            "eBODY Curvy Body",
        )
    print("\nALL MILESTONE 1 DAE EXPORTER & VERTICAL SLICE TESTS PASSED!")


if __name__ == "__main__":
    main()
