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
from atelier_sl.pose_tools import (
    ACTIVE_TEST_POSE_PROP,
    TEST_POSE_DEFS,
    apply_test_pose,
    detect_current_pose,
    measure_arm_drop_degrees,
    switch_rig_pose,
)
from atelier_sl.rigging_tools import (
    auto_refine_weights_for_poses,
    bind_and_transfer_weights,
    has_auto_refine_snapshot,
    undo_auto_refine_weights,
)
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


def test_non_destructive_qa_poses():
    reset_scene()
    arm_obj, _ = import_and_normalize_kit(
        os.path.join(TOOLS_DIR, "[MESHBODY] Legacy (f) All Archetypes 2.5.3 (Standalone) Blender 4.5.blend")
    )
    orig_bind_sh = list(arm_obj.data.bones["mShoulderLeft"]["bind_mat"])
    orig_rest_sh = list(arm_obj.data.bones["mShoulderLeft"]["rest_mat"])
    orig_head = arm_obj.data.bones["mWristLeft"].head_local.copy()

    # Every preset must apply cleanly without modifying rest bones or bind/rest matrices
    for pose_id, _lbl, _desc in TEST_POSE_DEFS:
        count = apply_test_pose(arm_obj, pose_id)
        assert arm_obj.get(ACTIVE_TEST_POSE_PROP) == pose_id
        assert list(arm_obj.data.bones["mShoulderLeft"]["bind_mat"]) == orig_bind_sh
        assert list(arm_obj.data.bones["mShoulderLeft"]["rest_mat"]) == orig_rest_sh
        assert (arm_obj.data.bones["mWristLeft"].head_local - orig_head).length < 1e-6
        if pose_id != "A_POSE":
            assert count > 0, f"Expected pose {pose_id} to rotate bones on A-Pose rig"

    # Reset back to REST must zero all pose bone rotations
    apply_test_pose(arm_obj, "REST")
    assert arm_obj.get(ACTIVE_TEST_POSE_PROP) == "REST"
    for pb in arm_obj.pose.bones:
        diff = sum(abs(pb.matrix_basis[r][c] - (1.0 if r == c else 0.0)) for r in range(4) for c in range(4))
        assert diff < 1e-5, f"Pose bone {pb.name} not reset cleanly"

    print(f"[PASS] All {len(TEST_POSE_DEFS)} non-destructive QA test poses + REST verified on Legacy rig")

    # Test pose-driven auto-weight refinement on a loose skirt cylinder hanging between the legs
    import bmesh
    skirt_me = bpy.data.meshes.new("Test_Flowing_Skirt")
    bm = bmesh.new()
    rings = 10
    segs = 24
    ring_verts = []
    for r in range(rings):
        t = r / (rings - 1)
        z = 0.95 - t * 0.65
        rad = 0.16 + t * 0.10
        row = []
        for s in range(segs):
            ang = (s / segs) * 2.0 * math.pi
            row.append(bm.verts.new((rad * math.cos(ang), rad * math.sin(ang), z)))
        ring_verts.append(row)
    for r in range(rings - 1):
        for s in range(segs):
            sn = (s + 1) % segs
            bm.faces.new((ring_verts[r][s], ring_verts[r][sn], ring_verts[r+1][sn], ring_verts[r+1][s]))
    bm.to_mesh(skirt_me)
    bm.free()
    skirt = bpy.data.objects.new("Test_Flowing_Skirt", skirt_me)
    bpy.context.scene.collection.objects.link(skirt)

    body = bpy.data.objects["1. Legacy (f) Bare Foot"]
    bind_and_transfer_weights(skirt, body, arm_obj, smooth_iterations=0)

    # Verify body-aware auto-refine drops peak strain substantially while keeping SL max-4 & 0 unweighted
    idx_to_name = {vg.index: vg.name for vg in skirt.vertex_groups}
    before_sample = {
        idx_to_name[g.group]: round(g.weight, 5)
        for g in skirt.data.vertices[len(skirt.data.vertices) // 2].groups
    }
    apply_test_pose(arm_obj, "WALK")
    rrep = auto_refine_weights_for_poses(skirt, arm_obj, source_body_obj=body, rounds=8)
    assert rrep.unweighted_vertices == 0
    assert rrep.peak_strain_after < rrep.peak_strain_before, (
        f"Expected peak strain to decrease: {rrep.peak_strain_before:.3f} -> {rrep.peak_strain_after:.3f}"
    )
    assert arm_obj.get(ACTIVE_TEST_POSE_PROP) == "WALK", "Auto-refine must preserve active viewport pose"
    assert has_auto_refine_snapshot(skirt), "Expected undo snapshot to exist after auto-refine"

    # Switch poses (simulating user inspection!) and confirm Undo Auto-Refine still restores exact weights
    apply_test_pose(arm_obj, "SIT")
    n_g, n_v = undo_auto_refine_weights(skirt)
    assert not has_auto_refine_snapshot(skirt), "Snapshot should clear after undo"
    idx_to_name_after = {vg.index: vg.name for vg in skirt.vertex_groups}
    after_undo_sample = {
        idx_to_name_after[g.group]: round(g.weight, 5)
        for g in skirt.data.vertices[len(skirt.data.vertices) // 2].groups
    }
    assert after_undo_sample == before_sample, f"Undo did not restore exact weights: {before_sample} vs {after_undo_sample}"
    print(
        f"[PASS] Pose-driven auto-refine + Undo on loose skirt: "
        f"peak {rrep.peak_strain_before*100:.0f}%->{rrep.peak_strain_after*100:.0f}%, "
        f"p99 {rrep.p99_strain_before*100:.0f}%->{rrep.p99_strain_after*100:.0f}% "
        f"({rrep.refined_vertices} verts refined, undo restored {n_g} groups/{n_v} verts)"
    )


def main():
    with tempfile.TemporaryDirectory() as tmpdir:
        test_t_to_a_and_back_ebody(tmpdir)
        test_a_to_t_and_back_legacy(tmpdir)
    test_non_destructive_qa_poses()
    print("\nALL POSE SWITCHING & DAE MATH TESTS PASSED!")


if __name__ == "__main__":
    main()
