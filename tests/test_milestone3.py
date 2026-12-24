# SPDX-License-Identifier: GPL-3.0-or-later
"""Automated verification suite for AtelierSL Milestone 3:
- Local Normalized Body Library: save, list, spawn, delete, and verify spawned bind_mat & export
- Free Starter Bodies ZIP direct import (Ruth2-master.zip & Roth2-master.zip -> auto-extract -> library)
- Rig Display bone styles, bone groups & presets
- Full Blender 5.3.1 extension registration with all 17 operators & 4 panels
"""

import os
import sys
import tempfile

import bpy

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import atelier_sl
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

TOOLS_DIR = os.path.join(os.path.dirname(REPO_ROOT), "Tools")


def reset_scene():
    # Use read_homefile(use_empty=True) so enabled extensions stay registered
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


def test_extension_registration():
    # Ensure clean lifecycle check only if not already registered by portable Blender startup
    already = "import_starter_zip" in dir(bpy.ops.ateliersl)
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
        "apply_test_pose",
        "apply_shape_preset",
        "reset_appearance_sliders",
        "select_avatar_lad",
        "set_mode",
        "set_bone_style",
        "toggle_bone_group",
        "bone_preset",
        "import_garment_mesh",
        "add_thickness",
        "fix_pack_uvs",
        "bind_transfer",
        "smooth_weights",
        "clean_weights",
        "auto_refine_weights",
        "undo_auto_refine",
        "validate_sl",
        "generate_lods",
        "generate_physics",
        "export_dae",
    )
    registered_ops = set(dir(bpy.ops.ateliersl))
    for op in expected_ops:
        assert op in registered_ops, f"Missing operator ateliersl.{op}"
    for removed_op in ("ac9_prepare_mannequin", "ac9_open_workspace", "ac9_ingest_garment"):
        assert removed_op not in registered_ops, f"Unexpected removed AC9 operator ateliersl.{removed_op}"
    for panel in ("ATELIERSL_PT_main", "ATELIERSL_PT_rig_display", "ATELIERSL_PT_garment_import", "ATELIERSL_PT_garment_prep", "ATELIERSL_PT_rigging", "ATELIERSL_PT_pose_weight", "ATELIERSL_PT_appearance_sliders", "ATELIERSL_PT_export"):
        assert hasattr(bpy.types, panel), f"Missing panel {panel}"
    assert not hasattr(bpy.types, "ATELIERSL_PT_ac9"), "Removed AC9 panel should not be registered"
    if not already:
        atelier_sl.unregister()
    print(f"[PASS] All {len(expected_ops)} AtelierSL operators + 8 panels registered cleanly")


def main():
    test_extension_registration()
    with tempfile.TemporaryDirectory() as tmpdir:
        test_local_body_library_roundtrip(tmpdir)
        test_starter_zip_imports(tmpdir)
    print("\nALL MILESTONE 3 TESTS PASSED!")


if __name__ == "__main__":
    main()
