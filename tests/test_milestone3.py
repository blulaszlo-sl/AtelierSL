# SPDX-License-Identifier: GPL-3.0-or-later
"""Automated verification suite for AtelierSL Milestone 3:
- Local Normalized Body Library: save, list, spawn, delete, and verify spawned bind_mat & export
- Free Starter Bodies ZIP direct import (Ruth2-master.zip & Roth2-master.zip -> auto-extract -> library)
- AC9 Cloth Sim Bridge: read-only companion state detection, A-Pose collision mannequin prep
  (+ auto-assignment to scene.ac9_cloth_sim.body when AC9 is loaded), draped garment ingestion
  with UVMap preservation + UVMap_Flattened shape-key stripping + seam welding -> 1-click rig -> DAE
- Full Blender 5.3.1 extension registration with all 17 operators & 4 collapsible panels
"""

import os
import sys
import tempfile
import xml.etree.ElementTree as ET

import bmesh
import bpy
from mathutils import Matrix

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import atelier_sl
from atelier_sl.ac9_bridge import (
    AC9_FLAT_SHAPEKEY,
    get_ac9_status,
    ingest_ac9_garment,
    is_ac9_available,
    prepare_ac9_mannequin,
)
from atelier_sl.body_library import (
    delete_library_kit,
    import_starter_zip,
    list_library_kits,
    save_kit_to_library,
    spawn_kit_from_library,
)
from atelier_sl.kit_importer import import_and_normalize_kit
from atelier_sl.rig_display import (
    apply_visibility_preset,
    count_visible_bones,
    set_bone_display_style,
    toggle_bone_group_visibility,
)
from atelier_sl.rigging_tools import bind_and_transfer_weights
from atelier_sl.sl_dae_exporter import export_sl_dae
from atelier_sl.sl_prep import validate_meshes_for_sl

TOOLS_DIR = os.path.join(os.path.dirname(REPO_ROOT), "Tools")


def reset_scene():
    # Use read_homefile(use_empty=True) so enabled extensions (AC9, AtelierSL) stay registered
    bpy.ops.wm.read_homefile(use_empty=True)


def test_local_body_library_roundtrip(tmpdir: str):
    lib_dir = os.path.join(tmpdir, "library")
    reset_scene()

    # 1. Normalize Maitreya LaraX and save to local library
    arm_obj, krep = import_and_normalize_kit(
        os.path.join(TOOLS_DIR, "Maitreya_MeshBodyKit_LaraX_2024_B33-A31.blend"),
        kit_name="Maitreya LaraX",
    )
    # Verify Rig Display defaults & controls
    assert arm_obj.data.display_type == 'STICK'
    assert arm_obj.show_in_front is True
    vis, total = count_visible_bones(arm_obj)
    assert total == 159 and 40 <= vis <= 70, f"Unexpected Clothing default visible bones: {vis}/{total}"
    set_bone_display_style(arm_obj, 'OCTAHEDRAL')
    assert arm_obj.data.display_type == 'OCTAHEDRAL'
    set_bone_display_style(arm_obj, 'STICK')
    apply_visibility_preset(arm_obj, 'VOLUME_ONLY')
    v_vol, _ = count_visible_bones(arm_obj)
    assert v_vol == 26, f"Expected 26 Collision Volumes visible, got {v_vol}"
    toggle_bone_group_visibility(arm_obj, "SL_Hands")
    v_plus_hands, _ = count_visible_bones(arm_obj)
    assert v_plus_hands == 56, f"Expected 26+30=56 visible after toggling SL_Hands, got {v_plus_hands}"
    apply_visibility_preset(arm_obj, 'CLOTHING')

    entry = save_kit_to_library(arm_obj, library_dir=lib_dir)
    assert os.path.isfile(entry.blend_path)
    assert os.path.isfile(entry.meta_path)
    assert entry.pose == "A_POSE"
    assert entry.bone_count == 159

    # 2. List library entries
    listed = list_library_kits(library_dir=lib_dir)
    assert len(listed) == 1 and listed[0].slug == entry.slug

    # 3. Reset to empty scene & spawn from library in 1 click!
    reset_scene()
    spawned_arm, spawned_meshes = spawn_kit_from_library(entry.slug, library_dir=lib_dir)
    assert spawned_arm is not None and len(spawned_arm.data.bones) == 159
    assert len(spawned_meshes) == krep.mesh_count
    assert "bind_mat" in spawned_arm.data.bones["PELVIS"]
    assert "rest_mat" in spawned_arm.data.bones["PELVIS"]
    assert "atelier_kit_meta" in spawned_arm

    # 4. Delete from library and confirm empty
    assert delete_library_kit(entry.slug, library_dir=lib_dir)
    assert len(list_library_kits(library_dir=lib_dir)) == 0
    print(
        f"[PASS] Body Library round-trip: saved & spawned '{entry.kit_name}' "
        f"({os.path.getsize(entry.blend_path) if os.path.exists(entry.blend_path) else 0}B cleaned, "
        f"{len(spawned_meshes)} meshes, bind_mat intact)"
    )


def test_starter_zip_imports(tmpdir: str):
    lib_dir = os.path.join(tmpdir, "starter_lib")
    for zname, expected_substr in (
        ("Ruth2-master.zip", "Ruth2"),
        ("Roth2-master.zip", "Roth2"),
    ):
        zpath = os.path.join(TOOLS_DIR, zname)
        assert os.path.isfile(zpath), f"Missing starter zip: {zpath}"
        reset_scene()
        arm, krep, entry = import_starter_zip(zpath, save_to_lib=True, library_dir=lib_dir)
        assert expected_substr in krep.kit_name
        assert entry is not None and entry.is_starter
        assert len(arm.data.bones) >= 120

    listed = list_library_kits(library_dir=lib_dir)
    assert len(listed) == 2
    print(f"[PASS] Free Starter ZIP direct import: {[e.kit_name for e in listed]} saved to library")


def test_ac9_bridge_mannequin_and_garment_ingest(tmpdir: str):
    # Note: do NOT use --factory-startup if checking live AC9 extension,
    # so this test validates both with AC9 active AND standalone!
    reset_scene()

    # 1. Import eBODY (originally T-Pose!) and prepare AC9 mannequin with ensure_a_pose=True
    arm_obj, _ = import_and_normalize_kit(
        os.path.join(TOOLS_DIR, "eBODY CURVY and CLASSIC Creator KIt for Blender 2.8 AVASTAR v1.1.blend"),
        kit_name="eBODY Curvy",
    )
    body = bpy.data.objects["eBODY Curvy Body"]

    mann, mrep = prepare_ac9_mannequin(
        source_body_obj=body,
        arm_obj=arm_obj,
        ensure_a_pose=True,
        assign_to_ac9=True,
    )
    assert mrep.pose_used == "A_POSE", f"Expected mannequin in A_POSE, got {mrep.pose_used}"
    assert len(mann.modifiers) == 0, "Mannequin should be a clean static collider mesh"
    assert mann.parent is None
    assert mrep.vertex_count > 1000

    ac9_detected = is_ac9_available()
    if ac9_detected:
        status = get_ac9_status()
        assert status.installed
        assert mrep.assigned_to_ac9
        assert status.body_name == mann.name

    # 2. Simulate an AC9 draped guide mesh: two open front/back panels meeting within 0.8mm
    #    with a real UVMap AND AC9's 'UVMap_Flattened' shape key!
    me = bpy.data.meshes.new("AC9_Guide_Top")
    bm = bmesh.new()
    # Left & right halves of a tube around torso (Z 1.0..1.45) with a 0.0008m seam gap!
    # Create two adjacent curved strips that share seam positions within 0.0008m
    import math
    segs = 12
    for side in (0, 1):
        ring_bot = []
        ring_top = []
        for i in range(segs + 1):
            ang = (side * math.pi) + (i / segs) * math.pi
            # Tiny 0.4mm offset on each panel boundary so total seam gap is 0.8mm (< 1.5mm weld)
            gap = 0.0004 if (i == 0 or i == segs) else 0.0
            r = 0.19 + gap
            x = r * math.cos(ang)
            y = r * math.sin(ang)
            ring_bot.append(bm.verts.new((x, y, 1.00)))
            ring_top.append(bm.verts.new((x, y, 1.44)))
        for i in range(segs):
            bm.faces.new((ring_bot[i], ring_bot[i + 1], ring_top[i + 1], ring_top[i]))

    uv_layer = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for l in f.loops:
            l[uv_layer].uv = (l.vert.co.x + 0.5, l.vert.co.z - 1.0)
    bm.to_mesh(me)
    bm.free()

    guide_obj = bpy.data.objects.new("AC9_Guide_Top", me)
    bpy.context.scene.collection.objects.link(guide_obj)
    # Add Basis + UVMap_Flattened shape key just like AC9's export_retopo.py!
    guide_obj.shape_key_add(name="Basis")
    sk_flat = guide_obj.shape_key_add(name=AC9_FLAT_SHAPEKEY)
    for v in sk_flat.data:
        v.co.z = 0.0

    # 3. Ingest draped garment -> weld seams, strip UVMap_Flattened, preserve UVMap!
    garment, irep = ingest_ac9_garment(guide_obj, weld_seams=True, weld_distance=0.0015)
    assert irep.welded_vertices >= 4, f"Expected seam vertices to weld, got {irep.welded_vertices}"
    assert irep.has_uv_map, "Ingested AC9 garment lost its UV map!"
    assert garment.data.shape_keys is None, "Helper shape keys should be stripped on SL copy"
    assert guide_obj.data.shape_keys is not None, "Original AC9 object must stay untouched!"

    # 4. Feed ingested garment straight into 1-click Bind & Transfer -> Pre-Flight -> DAE Export!
    rrep = bind_and_transfer_weights(garment, body, arm_obj, smooth_iterations=2)
    assert rrep.unweighted_vertices == 0 and rrep.active_groups > 3
    vrep = validate_meshes_for_sl([garment])
    assert vrep.is_ready, f"Ingested AC9 garment failed SL pre-flight: {vrep.issues}"

    dae_out = os.path.join(tmpdir, "ac9_draped_top.dae")
    drep = export_sl_dae(dae_out, [garment])
    assert drep.is_rigged and drep.joint_count > 3
    ET.parse(dae_out)

    print(
        f"[PASS] AC9 Bridge end-to-end (ac9_live={ac9_detected}, assigned={mrep.assigned_to_ac9}): "
        f"mannequin={mrep.pose_used}, welded={irep.welded_vertices} seam verts, UV={irep.has_uv_map}, "
        f"rigged={rrep.active_groups} bones, DAE={drep.total_triangles} tris"
    )


def test_extension_registration():
    # Ensure clean lifecycle check only if not already registered by portable Blender startup
    already = hasattr(bpy.ops, "ateliersl") and hasattr(bpy.ops.ateliersl, "import_starter_zip")
    if not already:
        atelier_sl.register()
    expected_ops = (
        "import_kit",
        "import_starter_zip",
        "save_to_library",
        "spawn_library_kit",
        "delete_library_kit",
        "switch_pose",
        "reset_pose",
        "set_bone_style",
        "toggle_bone_group",
        "bone_preset",
        "ac9_prepare_mannequin",
        "ac9_open_workspace",
        "ac9_ingest_garment",
        "bind_transfer",
        "smooth_weights",
        "clean_weights",
        "validate_sl",
        "generate_lods",
        "generate_physics",
        "export_dae",
    )
    for op in expected_ops:
        assert hasattr(bpy.ops.ateliersl, op), f"Missing operator ateliersl.{op}"
    for panel in ("ATELIERSL_PT_main", "ATELIERSL_PT_rig_display", "ATELIERSL_PT_ac9", "ATELIERSL_PT_rigging", "ATELIERSL_PT_export"):
        assert hasattr(bpy.types, panel), f"Missing panel {panel}"
    if not already:
        atelier_sl.unregister()
    print(f"[PASS] All {len(expected_ops)} AtelierSL operators + 4 collapsible panels registered cleanly")


def main():
    test_extension_registration()
    with tempfile.TemporaryDirectory() as tmpdir:
        test_local_body_library_roundtrip(tmpdir)
        test_starter_zip_imports(tmpdir)
        test_ac9_bridge_mannequin_and_garment_ingest(tmpdir)
    print("\nALL MILESTONE 3 TESTS PASSED!")


if __name__ == "__main__":
    main()
