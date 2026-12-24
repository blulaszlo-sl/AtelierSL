# SPDX-License-Identifier: GPL-3.0-or-later
"""Automated verification suite for AtelierSL Garment Mesh Importer:
- Pure-Python Collada (.dae) round-trip from rigged SL DAE (strips skeleton/skin/vgroups, preserves UVs & materials)
- Y_UP + centimeter-unit Collada (.dae) polylist with quads + linked texture image
- Wavefront OBJ (.obj) import with automatic 100x cm -> m scale detection
- glTF / GLB (.glb) import with foreign Armature / Camera / Light / Vertex Group stripping
"""

import os
import sys
import tempfile

import bmesh
import bpy
from mathutils import Vector

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from atelier_sl.garment_importer import import_garment_mesh
from atelier_sl.sl_dae_exporter import export_sl_dae


def reset_scene():
    bpy.ops.wm.read_homefile(use_empty=True)


def _create_rigged_multi_mat_mesh():
    """Create a minimal rigged 2-material mesh with UVs + SL armature for DAE/GLB tests."""
    arm_data = bpy.data.armatures.new("Foreign_SL_Rig")
    arm_obj = bpy.data.objects.new("Foreign_SL_Rig", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode='EDIT')
    b0 = arm_data.edit_bones.new("mPelvis")
    b0.head = (0.0, 0.0, 1.0)
    b0.tail = (0.0, 0.0, 1.1)
    b1 = arm_data.edit_bones.new("mTorso")
    b1.head = (0.0, 0.0, 1.1)
    b1.tail = (0.0, 0.0, 1.3)
    b1.parent = b0
    bpy.ops.object.mode_set(mode='OBJECT')

    me = bpy.data.meshes.new("TestDress")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.6)
    for v in bm.verts:
        v.co.z += 1.0
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for fi, f in enumerate(bm.faces):
        f.material_index = 0 if fi < 3 else 1
        for li, loop in enumerate(f.loops):
            loop[uv_layer].uv = ((li % 2) * 0.8 + 0.1, (li // 2) * 0.8 + 0.1)
    bm.to_mesh(me)
    bm.free()

    m0 = bpy.data.materials.new("Fabric_Front")
    m0.use_nodes = True
    m1 = bpy.data.materials.new("Fabric_Trim")
    m1.use_nodes = True
    me.materials.append(m0)
    me.materials.append(m1)

    obj = bpy.data.objects.new("TestDress", me)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = arm_obj
    mod = obj.modifiers.new(name="Armature", type='ARMATURE')
    mod.object = arm_obj
    vg0 = obj.vertex_groups.new(name="mPelvis")
    vg1 = obj.vertex_groups.new(name="mTorso")
    for i, v in enumerate(me.vertices):
        if v.co.z < 1.0:
            vg0.add((i,), 1.0, 'REPLACE')
        else:
            vg1.add((i,), 1.0, 'REPLACE')
    return arm_obj, obj


def test_dae_rigged_roundtrip_strips_skeleton(tmpdir: str):
    reset_scene()
    arm_obj, dress_obj = _create_rigged_multi_mat_mesh()
    dae_path = os.path.join(tmpdir, "rigged_dress.dae")

    exp_rep = export_sl_dae(dae_path, [dress_obj], export_rigged=True)
    assert exp_rep.is_rigged and os.path.isfile(dae_path)

    # Import into a completely blank scene via pure-Python DAE importer
    reset_scene()
    rep = import_garment_mesh(dae_path, strip_rig=True, auto_fix_cm_scale=True)
    assert rep.format_used == "DAE"
    assert len(rep.imported_meshes) == 1
    assert len([o for o in bpy.data.objects if o.type == 'ARMATURE']) == 0, "Skeleton must be stripped"

    imp_obj = bpy.data.objects[rep.imported_meshes[0]]
    assert len(imp_obj.vertex_groups) == 0, "Stale vertex groups must be stripped"
    assert not any(m.type == 'ARMATURE' for m in imp_obj.modifiers), "Armature modifiers must be stripped"
    assert len(imp_obj.data.polygons) == 12, f"Expected 12 triangles, got {len(imp_obj.data.polygons)}"
    assert len(imp_obj.data.materials) == 2, f"Expected 2 materials, got {len(imp_obj.data.materials)}"
    assert len(imp_obj.data.uv_layers) >= 1, "UVMap must be preserved"

    # Verify geometry bounds match original cube centered at Z=1.0, size=0.6 (Z=[0.7..1.3])
    zs = [v.co.z for v in imp_obj.data.vertices]
    assert abs(min(zs) - 0.7) < 1e-3 and abs(max(zs) - 1.3) < 1e-3, f"Unexpected Z range: {min(zs)}..{max(zs)}"
    mat_indices = {p.material_index for p in imp_obj.data.polygons}
    assert mat_indices == {0, 1}, f"Expected both materials used, got {mat_indices}"
    print(f"[PASS] Pure-Python DAE rigged round-trip: {rep.total_vertices} verts, {rep.total_faces} tris, 2 mats, 0 rigs/vgroups")


def test_dae_yup_cm_polylist_and_texture(tmpdir: str):
    reset_scene()
    # Create a tiny valid PNG beside the DAE so image resolution is verified
    img_path = os.path.join(tmpdir, "silk_diffuse.png")
    img = bpy.data.images.new("tmp_tex", width=4, height=4)
    img.filepath_raw = img_path
    img.file_format = 'PNG'
    img.save()
    bpy.data.images.remove(img)

    # Synthetic Y_UP + meter="0.01" (cm) Collada 1.4.1 quad panel (like Marvelous Designer / Maya)
    dae_xml = """<?xml version="1.0" encoding="utf-8"?>
<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">
  <asset>
    <unit name="centimeter" meter="0.01"/>
    <up_axis>Y_UP</up_axis>
  </asset>
  <library_images>
    <image id="img_silk"><init_from>silk_diffuse.png</init_from></image>
  </library_images>
  <library_effects>
    <effect id="eff_silk">
      <profile_COMMON>
        <newparam sid="surf_silk"><surface type="2D"><init_from>img_silk</init_from></surface></newparam>
        <newparam sid="samp_silk"><sampler2D><source>surf_silk</source></sampler2D></newparam>
        <technique sid="common">
          <phong><diffuse><texture texture="samp_silk" texcoord="UVMap"/></diffuse></phong>
        </technique>
      </profile_COMMON>
    </effect>
  </library_effects>
  <library_materials>
    <material id="mat_silk" name="Silk_Panel"><instance_effect url="#eff_silk"/></material>
  </library_materials>
  <library_geometries>
    <geometry id="geo_panel" name="SilkPanel">
      <mesh>
        <source id="pos">
          <float_array id="pos_arr" count="12">-20 80 0 20 80 0 20 140 0 -20 140 0</float_array>
          <technique_common><accessor source="#pos_arr" count="4" stride="3"><param name="X" type="float"/><param name="Y" type="float"/><param name="Z" type="float"/></accessor></technique_common>
        </source>
        <source id="uv">
          <float_array id="uv_arr" count="8">0 0 1 0 1 1 0 1</float_array>
          <technique_common><accessor source="#uv_arr" count="4" stride="2"><param name="S" type="float"/><param name="T" type="float"/></accessor></technique_common>
        </source>
        <vertices id="verts"><input semantic="POSITION" source="#pos"/></vertices>
        <polylist count="1" material="sym_silk">
          <input semantic="VERTEX" source="#verts" offset="0"/>
          <input semantic="TEXCOORD" source="#uv" offset="1" set="0"/>
          <vcount>4</vcount>
          <p>0 0 1 1 2 2 3 3</p>
        </polylist>
      </mesh>
    </geometry>
  </library_geometries>
  <library_visual_scenes>
    <visual_scene id="Scene">
      <node id="PanelNode" name="MD_SilkPanel">
        <instance_geometry url="#geo_panel">
          <bind_material><technique_common><instance_material symbol="sym_silk" target="#mat_silk"/></technique_common></bind_material>
        </instance_geometry>
      </node>
    </visual_scene>
  </library_visual_scenes>
</COLLADA>
"""
    dae_path = os.path.join(tmpdir, "md_panel.dae")
    with open(dae_path, "w", encoding="utf-8") as f:
        f.write(dae_xml)

    rep = import_garment_mesh(dae_path)
    obj = bpy.data.objects[rep.imported_meshes[0]]
    assert len(obj.data.polygons) == 1 and len(obj.data.polygons[0].vertices) == 4, "Quad polylist must stay a quad"
    zs = [v.co.z for v in obj.data.vertices]
    # Y_UP [80..140] cm -> Z_UP [0.80..1.40] m
    assert abs(min(zs) - 0.80) < 1e-4 and abs(max(zs) - 1.40) < 1e-4, f"Expected Z=[0.80..1.40], got {min(zs)}..{max(zs)}"
    mat = obj.data.materials[0]
    tex_nodes = [n for n in mat.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image is not None]
    assert len(tex_nodes) == 1, "Diffuse image texture node must be linked"
    print(f"[PASS] Y_UP cm DAE polylist: quad preserved, Z=[{min(zs):.2f}..{max(zs):.2f}]m, texture '{tex_nodes[0].image.name}' linked")


def test_obj_auto_fix_cm_scale(tmpdir: str):
    reset_scene()
    # Write a 120-unit tall OBJ (simulating cm-scale FashionCraft / MD export)
    obj_path = os.path.join(tmpdir, "cm_skirt.obj")
    with open(obj_path, "w", encoding="utf-8") as f:
        f.write("v -25 50 0\nv 25 50 0\nv 25 170 0\nv -25 170 0\nf 1 2 3 4\n")

    rep = import_garment_mesh(obj_path, auto_fix_cm_scale=True, apply_transforms=True)
    assert rep.format_used == "OBJ"
    assert rep.auto_scaled_cm is True, "120-unit OBJ must trigger cm->m auto-scale"
    obj = bpy.data.objects[rep.imported_meshes[0]]
    zs = [v.co.z for v in obj.data.vertices]
    assert abs((max(zs) - min(zs)) - 1.20) < 1e-3, f"Expected 1.20m height, got {max(zs)-min(zs)}"
    assert tuple(obj.scale) == (1.0, 1.0, 1.0), "Transforms must be baked cleanly"
    print(f"[PASS] OBJ cm->m auto-scale: height={max(zs)-min(zs):.2f}m, identity transforms")


def test_glb_import_strips_foreign_rig(tmpdir: str):
    reset_scene()
    arm_obj, dress_obj = _create_rigged_multi_mat_mesh()
    # Also add a light & camera to prove clutter stripping
    cam_data = bpy.data.cameras.new("Cam")
    cam_obj = bpy.data.objects.new("Cam", cam_data)
    bpy.context.scene.collection.objects.link(cam_obj)

    glb_path = os.path.join(tmpdir, "rigged_dress.glb")
    bpy.ops.export_scene.gltf(filepath=glb_path, export_format='GLB')

    reset_scene()
    rep = import_garment_mesh(glb_path, strip_rig=True)
    assert rep.format_used == "GLTF"
    assert len(rep.imported_meshes) == 1
    assert rep.stripped_armatures >= 1, f"Expected stripped armature >= 1, got {rep.stripped_armatures}"
    assert rep.stripped_vertex_groups >= 2, f"Expected stripped vgroups >= 2, got {rep.stripped_vertex_groups}"
    assert len([o for o in bpy.data.objects if o.type != 'MESH']) == 0, "All non-mesh clutter must be removed"
    imp_obj = bpy.data.objects[rep.imported_meshes[0]]
    assert len(imp_obj.vertex_groups) == 0
    assert not any(m.type == 'ARMATURE' for m in imp_obj.modifiers)
    print(f"[PASS] GLB foreign rig strip: stripped {rep.stripped_armatures} rig, {rep.stripped_objects} non-mesh, {rep.stripped_vertex_groups} vgroups")


def main():
    with tempfile.TemporaryDirectory() as tmpdir:
        test_dae_rigged_roundtrip_strips_skeleton(tmpdir)
        test_dae_yup_cm_polylist_and_texture(tmpdir)
        test_obj_auto_fix_cm_scale(tmpdir)
        test_glb_import_strips_foreign_rig(tmpdir)
    print("\nALL GARMENT IMPORTER TESTS PASSED!")


if __name__ == "__main__":
    main()
