# SPDX-License-Identifier: GPL-3.0-or-later
"""Automated tests for AtelierSL lossless T-Pose <-> A-Pose switching and DAE bind math."""

import math
import os
import sys
import tempfile
import xml.etree.ElementTree as ET

import bpy
from mathutils import Vector

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from atelier_sl.kit_importer import import_and_normalize_kit
from atelier_sl.pose_tools import detect_current_pose, measure_arm_drop_degrees, switch_rig_pose
from atelier_sl.sl_dae_exporter import COLLADA_NS, export_sl_dae
from atelier_sl.sl_skeleton import matrix_from_col_major

TOOLS_DIR = os.path.join(os.path.dirname(REPO_ROOT), "Tools")
NS = {"c": COLLADA_NS}


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def get_coords(me: bpy.types.Mesh) -> list[float]:
    coords = [0.0] * (len(me.vertices) * 3)
    me.vertices.foreach_get("co", coords)
    return coords


def max_vertex_diff(a: list[float], b: list[float]) -> float:
    return max(abs(x - y) for x, y in zip(a, b))


def get_bind_rot_x_deg(arm_obj: bpy.types.Object, bone_name: str) -> float:
    bm = matrix_from_col_major(arm_obj.data.bones[bone_name]["bind_mat"])
    _, rot, _ = bm.decompose()
    return math.degrees(rot.to_euler('XYZ').x)


def test_t_to_a_and_back_ebody(tmpdir: str):
    reset_scene()
    arm_obj, krep = import_and_normalize_kit(
        os.path.join(TOOLS_DIR, "eBODY CURVY and CLASSIC Creator KIt for Blender 2.8 AVASTAR v1.1.blend")
    )
    assert krep.detected_pose == "T_POSE"
    body = bpy.data.objects["eBODY Curvy Body"]
    hands = bpy.data.objects["eBODY Curvy Hands"]
    orig_body_co = get_coords(body.data)
    orig_hands_z = max(v.co.z for v in hands.data.vertices)
    orig_rest_sh = list(arm_obj.data.bones["mShoulderLeft"]["rest_mat"])

    # Switch T-Pose -> A-Pose
    rep_a = switch_rig_pose(arm_obj, "A_POSE")
    assert rep_a.new_pose == "A_POSE"
    drop = measure_arm_drop_degrees(arm_obj)
    assert abs(drop - 45.0) < 1.0, f"Expected ~45 deg arm drop, got {drop}"

    # Verify SL bind_mat rotation matches Legacy/LaraX (-45 deg left, +45 deg right)
    rx_l = get_bind_rot_x_deg(arm_obj, "mShoulderLeft")
    rx_r = get_bind_rot_x_deg(arm_obj, "mShoulderRight")
    assert abs(rx_l - (-45.0)) < 0.5, f"Expected mShoulderLeft bind rot X ~ -45, got {rx_l}"
    assert abs(rx_r - 45.0) < 0.5, f"Expected mShoulderRight bind rot X ~ +45, got {rx_r}"

    # Verify L_UPPER_ARM scale preserved
    _, _, lua_sca = matrix_from_col_major(arm_obj.data.bones["L_UPPER_ARM"]["bind_mat"]).decompose()
    assert abs(lua_sca.x - 0.05) < 0.01 and abs(lua_sca.y - 0.17) < 0.01 and abs(lua_sca.z - 0.05) < 0.01

    # Verify rest_mat unchanged
    assert list(arm_obj.data.bones["mShoulderLeft"]["rest_mat"]) == orig_rest_sh

    # Verify hands actually dropped downward in Z (~0.30m drop)
    new_hands_z = max(v.co.z for v in hands.data.vertices)
    assert orig_hands_z - new_hands_z > 0.25, f"Hands did not drop: {orig_hands_z} -> {new_hands_z}"

    # Verify rigged export from switched A-Pose succeeds cleanly
    dae_out = os.path.join(tmpdir, "ebody_apose.dae")
    drep = export_sl_dae(dae_out, [body], rotate_to_sl_forward=True, export_rigged=True)
    assert drep.is_rigged and drep.joint_count > 10
    ET.parse(dae_out)

    # Switch back A-Pose -> T-Pose and verify 100% lossless restoration
    rep_t = switch_rig_pose(arm_obj, "T_POSE")
    assert rep_t.new_pose == "T_POSE"
    diff = max_vertex_diff(orig_body_co, get_coords(body.data))
    assert diff < 1e-6, f"Round-trip vertex drift {diff} > 1e-6!"
    assert abs(get_bind_rot_x_deg(arm_obj, "mShoulderLeft")) < 0.1

    print(
        f"[PASS] eBODY T->A->T round-trip: A-pose drop={drop:.2f} deg, "
        f"bind_rot L={rx_l:.2f}/R={rx_r:.2f}, hands_Z {orig_hands_z:.2f}->{new_hands_z:.2f}, "
        f"lossless_diff={diff:.2e}"
    )


def test_a_to_t_and_back_legacy(tmpdir: str):
    reset_scene()
    arm_obj, krep = import_and_normalize_kit(
        os.path.join(TOOLS_DIR, "[MESHBODY] Legacy (f) All Archetypes 2.5.3 (Standalone) Blender 4.5.blend")
    )
    assert krep.detected_pose == "A_POSE"
    body = bpy.data.objects["1. Legacy (f) Bare Foot"]
    orig_body_co = get_coords(body.data)
    orig_wrist_z = arm_obj.data.bones["mWristLeft"].head_local.z
    orig_rest_sh = list(arm_obj.data.bones["mShoulderLeft"]["rest_mat"])

    # Switch A-Pose -> T-Pose
    rep_t = switch_rig_pose(arm_obj, "T_POSE")
    assert rep_t.new_pose == "T_POSE"
    drop = measure_arm_drop_degrees(arm_obj)
    assert abs(drop) < 1.0, f"Expected ~0 deg arm drop in T-Pose, got {drop}"

    # Verify SL bind_mat rotation cancelled -45/+45 back to ~0 deg!
    rx_l = get_bind_rot_x_deg(arm_obj, "mShoulderLeft")
    rx_r = get_bind_rot_x_deg(arm_obj, "mShoulderRight")
    assert abs(rx_l) < 0.5, f"Expected mShoulderLeft bind rot X ~ 0, got {rx_l}"
    assert abs(rx_r) < 0.5, f"Expected mShoulderRight bind rot X ~ 0, got {rx_r}"

    # Verify rest_mat untouched
    assert list(arm_obj.data.bones["mShoulderLeft"]["rest_mat"]) == orig_rest_sh

    # Verify wrist rose upward to T-Pose height (~1.52m)
    new_wrist_z = arm_obj.data.bones["mWristLeft"].head_local.z
    assert new_wrist_z - orig_wrist_z > 0.25, f"Wrist did not rise: {orig_wrist_z} -> {new_wrist_z}"

    # Verify rigged export from switched T-Pose succeeds cleanly
    dae_out = os.path.join(tmpdir, "legacy_tpose.dae")
    drep = export_sl_dae(dae_out, [body], rotate_to_sl_forward=True, export_rigged=True)
    assert drep.is_rigged and drep.joint_count > 10
    ET.parse(dae_out)

    # Switch back T-Pose -> A-Pose and verify 100% lossless restoration (all 58k verts!)
    rep_a = switch_rig_pose(arm_obj, "A_POSE")
    assert rep_a.new_pose == "A_POSE"
    diff = max_vertex_diff(orig_body_co, get_coords(body.data))
    assert diff < 1e-6, f"Round-trip vertex drift {diff} > 1e-6!"
    assert abs(get_bind_rot_x_deg(arm_obj, "mShoulderLeft") - (-45.0)) < 0.1

    print(
        f"[PASS] Legacy (f) A->T->A round-trip: T-pose drop={drop:.2f} deg, "
        f"bind_rot L={rx_l:.2f}/R={rx_r:.2f}, wrist_Z {orig_wrist_z:.2f}->{new_wrist_z:.2f}, "
        f"lossless_diff={diff:.2e} (58,555 verts)"
    )


def main():
    with tempfile.TemporaryDirectory() as tmpdir:
        test_t_to_a_and_back_ebody(tmpdir)
        test_a_to_t_and_back_legacy(tmpdir)
    print("\nALL POSE SWITCHING & DAE MATH TESTS PASSED!")


if __name__ == "__main__":
    main()
