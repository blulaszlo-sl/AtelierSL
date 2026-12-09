# SPDX-License-Identifier: GPL-3.0-or-later
"""Automated headless verification of AtelierSL kit_importer across all local vendor kits.

Run via:
  blender.exe --background --factory-startup --python tests/test_kit_importer.py
"""

import glob
import os
import sys
import time

import bpy

# Add AtelierSL repo root to sys.path so atelier_sl can be imported directly
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from atelier_sl.kit_importer import import_and_normalize_kit
from atelier_sl.sl_skeleton import is_sl_deform_bone, matrix_from_col_major

TOOLS_DIR = os.path.join(os.path.dirname(REPO_ROOT), "Tools")


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def verify_kit(blend_path: str):
    reset_scene()
    t0 = time.perf_counter()
    arm_obj, report = import_and_normalize_kit(blend_path)
    dt = time.perf_counter() - t0

    # Assertions on normalized armature
    assert arm_obj is not None and arm_obj.type == 'ARMATURE'
    bones = arm_obj.data.bones
    assert len(bones) == report.bone_count
    assert "mPelvis" in bones
    assert all(is_sl_deform_bone(b.name) for b in bones), "Non-SL bone leaked into normalized rig!"
    assert all(b.use_deform for b in bones), "Every normalized SL bone must have use_deform=True"

    # Every bone must have valid 16-float bind_mat and rest_mat
    for b in bones:
        assert "bind_mat" in b and len(b["bind_mat"]) == 16, f"Missing bind_mat on {b.name}"
        assert "rest_mat" in b and len(b["rest_mat"]) == 16, f"Missing rest_mat on {b.name}"
        bm = matrix_from_col_major(b["bind_mat"])
        assert abs(bm.determinant()) > 1e-9, f"Singular bind_mat on {b.name}"

    # Verify normalized workspace orientation: Avatar Left must be +X (mShoulderLeft.x > mShoulderRight.x)
    if "mShoulderLeft" in bones and "mShoulderRight" in bones:
        lx = bones["mShoulderLeft"].head_local.x
        rx = bones["mShoulderRight"].head_local.x
        assert lx > rx + 0.1, f"Workspace orientation wrong: mShoulderLeft.x={lx}, mShoulderRight.x={rx}"

    # Verify normalized meshes
    child_meshes = [o for o in bpy.data.objects if o.type == 'MESH']
    assert len(child_meshes) == report.mesh_count and report.mesh_count > 0
    for m in child_meshes:
        assert not m.name.startswith("CustomShape_"), f"Widget leaked: {m.name}"
        assert m.parent == arm_obj, f"Mesh {m.name} not parented to normalized rig"
        assert len(m.modifiers) == 1 and m.modifiers[0].type == 'ARMATURE'
        assert m.modifiers[0].object == arm_obj
        for vg in m.vertex_groups:
            assert vg.name in bones, f"Non-SL vertex group '{vg.name}' leaked on {m.name}"

    print(
        f"[PASS] {report.source_file} ({dt:.2f}s) | facing={report.source_facing} -> -Y | "
        f"pose={report.detected_pose} | bones={report.bone_count} "
        f"(m={report.mbone_count}, cv={report.collision_vol_count}, stripped={report.stripped_bones_count}) | "
        f"bind_info: preserved={report.bind_preserved_count}, synth={report.bind_synthesized_count} | "
        f"meshes={report.mesh_count} (stripped_vgs={report.stripped_vgroups_count})"
    )


def main():
    blends = sorted(glob.glob(os.path.join(TOOLS_DIR, "*.blend")))
    assert blends, f"No vendor .blend kits found in {TOOLS_DIR}"
    print(f"Testing AtelierSL kit_importer on {len(blends)} vendor kits...")
    for path in blends:
        verify_kit(path)
    print(f"\nALL {len(blends)} VENDOR KITS NORMALIZED AND VERIFIED SUCCESSFULLY!")


if __name__ == "__main__":
    main()
