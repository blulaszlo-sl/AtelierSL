# SPDX-License-Identifier: GPL-3.0-or-later
"""Lossless T-Pose <-> A-Pose switcher for AtelierSL normalized Second Life rigs.

Allows switching any normalized body kit (whether originally authored in T-pose
like eBODY / EVE / Maitreya Lara / Ruth2 / Roth2, or A-pose like MESHBODY Legacy
and Maitreya LaraX) cleanly between T-Pose (0 deg arms) and A-Pose (45 deg arms)
for garment draping, fitting, and rigging.

Key invariants preserved:
- Original rest geometry (stored in a native 'atelier_orig_co' mesh attribute)
  and original bone bind_mat/head/tail are snapshotted once so repeated
  T <-> A switches are 100% lossless with zero cumulative armpit pinching.
- Bone 'bind_mat' matrices for the rotated arm subtrees are updated in SL (+X)
  space to match the new rest pose, while 'rest_mat' stays SL's canonical T-pose
  joint offset — ensuring exported .dae sleeves upload accurately in Second Life
  from EITHER pose.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

import bpy
from mathutils import Matrix, Vector

from .sl_skeleton import (
    ROT_SL_TO_WORKSPACE,
    ROT_WORKSPACE_TO_SL,
    matrix_from_col_major,
    matrix_to_col_major,
)

POSE_DROP_ANGLES = {
    "T_POSE": 0.0,
    "A_POSE": 45.0,
}

# Ordered non-destructive Pose Mode test poses: (id, ui_label, tooltip)
TEST_POSE_DEFS: tuple[tuple[str, str, str], ...] = (
    ("A_POSE", "A-Pose", "Non-destructive Pose Mode A-Pose (45° arms)"),
    ("T_POSE", "T-Pose", "Non-destructive Pose Mode T-Pose (0° horizontal arms)"),
    ("ARMS_DOWN", "Arms Down", "Relaxed standing arms down (~72°) to check sleeve drape"),
    ("ARMS_UP", "Arms Raised", "Arms raised overhead to inspect underarms and shoulder weights"),
    ("LEG_SPREAD", "Leg Spread", "Abduct legs (±22°) for inner-thigh, trouser, and skirt weight painting"),
    ("WALK", "Walk Stride", "Mid-stride walk pose to inspect flowing skirts and arm swing"),
    ("SIT", "Sit", "Seated pose (85° hips & knees) to check skirt, dress, and pant bending"),
    ("TORSO_TWIST", "Torso Twist", "Upper torso twist and slight bend to check waist and zipper weights"),
)

# Hierarchical order so parent bones are posed before children
_POSE_BONE_ORDER = (
    "mPelvis",
    "mTorso",
    "mChest",
    "mNeck",
    "mHead",
    "mCollarLeft",
    "mShoulderLeft",
    "mElbowLeft",
    "mWristLeft",
    "mCollarRight",
    "mShoulderRight",
    "mElbowRight",
    "mWristRight",
    "mHipLeft",
    "mKneeLeft",
    "mAnkleLeft",
    "mHipRight",
    "mKneeRight",
    "mAnkleRight",
)

ORIG_CO_ATTR = "atelier_orig_co"
ORIG_RIG_PROP = "atelier_orig_rig_state"
ACTIVE_TEST_POSE_PROP = "atelier_active_test_pose"


@dataclass
class PoseSwitchReport:
    armature_name: str
    previous_pose: str
    new_pose: str
    delta_deg: float
    updated_meshes: int
    updated_bones: int


def measure_arm_drop_degrees(arm_obj: bpy.types.Object) -> float:
    """Measure the left arm downward angle (degrees from horizontal +X) in workspace."""
    bones = arm_obj.data.bones
    if "mShoulderLeft" not in bones:
        return 0.0
    sh = bones["mShoulderLeft"].head_local
    ref_name = "mElbowLeft" if "mElbowLeft" in bones else ("mWristLeft" if "mWristLeft" in bones else None)
    if ref_name is None:
        return 0.0
    ref = bones[ref_name].head_local
    v = ref - sh
    horiz = math.hypot(v.x, v.y)
    if horiz < 1e-6:
        return 0.0
    # Positive drop angle = arm angled downward (-Z)
    return math.degrees(math.atan2(-v.z, horiz))


def detect_current_pose(arm_obj: bpy.types.Object) -> str:
    """Classify the armature's current rest pose as 'A_POSE' or 'T_POSE'."""
    drop = measure_arm_drop_degrees(arm_obj)
    return "A_POSE" if drop > 20.0 else "T_POSE"


def _collect_armature_meshes(arm_obj: bpy.types.Object) -> list[bpy.types.Object]:
    """Return all MESH objects driven by arm_obj via an ARMATURE modifier."""
    result = []
    for obj in bpy.data.objects:
        if obj.type != 'MESH' or obj.data is None:
            continue
        if any(m.type == 'ARMATURE' and m.object == arm_obj for m in obj.modifiers):
            result.append(obj)
    return result


def _collect_subtree_names(arm_data: bpy.types.Armature, root_bone_name: str) -> list[str]:
    """Return root_bone_name and all its descendant bone names."""
    if root_bone_name not in arm_data.bones:
        return []
    result = []
    stack = [arm_data.bones[root_bone_name]]
    while stack:
        b = stack.pop()
        result.append(b.name)
        stack.extend(b.children)
    return result


def _snapshot_original_state(arm_obj: bpy.types.Object, meshes: list[bpy.types.Object]):
    """Snapshot original rest pose & vertex positions once for lossless switching."""
    if ORIG_RIG_PROP not in arm_obj:
        bones_snap = {}
        for b in arm_obj.data.bones:
            bones_snap[b.name] = {
                "head": [float(b.head_local.x), float(b.head_local.y), float(b.head_local.z)],
                "tail": [float(b.tail_local.x), float(b.tail_local.y), float(b.tail_local.z)],
                "bind_mat": list(b["bind_mat"]) if ("bind_mat" in b and len(b["bind_mat"]) == 16) else None,
            }
        arm_obj[ORIG_RIG_PROP] = json.dumps({
            "orig_pose": detect_current_pose(arm_obj),
            "orig_drop_deg": measure_arm_drop_degrees(arm_obj),
            "bones": bones_snap,
        })

    for obj in meshes:
        me = obj.data
        n_verts = len(me.vertices)
        if n_verts == 0:
            continue
        if ORIG_CO_ATTR not in me.attributes:
            attr = me.attributes.new(name=ORIG_CO_ATTR, type='FLOAT_VECTOR', domain='POINT')
            coords = [0.0] * (n_verts * 3)
            me.vertices.foreach_get("co", coords)
            attr.data.foreach_set("vector", coords)


def _restore_original_state(
    arm_obj: bpy.types.Object,
    meshes: list[bpy.types.Object],
    context: bpy.types.Context,
) -> dict:
    """Restore armature bones, bind_mat, and child meshes to their exact original snapshot."""
    snap = json.loads(arm_obj[ORIG_RIG_PROP])
    bones_snap = snap["bones"]

    # Reset pose transforms first
    if arm_obj.pose:
        for pb in arm_obj.pose.bones:
            pb.matrix_basis = Matrix.Identity(4)

    # Restore bone head/tail in Edit Mode
    prev_active = context.view_layer.objects.active
    prev_selected = list(context.selected_objects)
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    for o in prev_selected:
        o.select_set(False)
    arm_obj.select_set(True)
    context.view_layer.objects.active = arm_obj

    bpy.ops.object.mode_set(mode='EDIT')
    for bname, binfo in bones_snap.items():
        eb = arm_obj.data.edit_bones.get(bname)
        if eb is not None:
            eb.head = Vector(binfo["head"])
            eb.tail = Vector(binfo["tail"])
    bpy.ops.object.mode_set(mode='OBJECT')

    # Restore original bind_mat
    for bname, binfo in bones_snap.items():
        b = arm_obj.data.bones.get(bname)
        if b is not None and binfo["bind_mat"] is not None:
            b["bind_mat"] = binfo["bind_mat"]

    # Restore original vertex positions on child meshes
    for obj in meshes:
        me = obj.data
        attr = me.attributes.get(ORIG_CO_ATTR)
        if attr is not None and len(me.vertices) == len(attr.data):
            coords = [0.0] * (len(me.vertices) * 3)
            attr.data.foreach_get("vector", coords)
            me.vertices.foreach_set("co", coords)
            me.update()

    # Restore selection
    arm_obj.select_set(False)
    for o in prev_selected:
        if o.name in bpy.data.objects:
            o.select_set(True)
    if prev_active and prev_active.name in bpy.data.objects:
        context.view_layer.objects.active = prev_active

    return snap


def switch_rig_pose(
    arm_obj: bpy.types.Object,
    target_pose: str,
    context: bpy.types.Context | None = None,
) -> PoseSwitchReport:
    """Switch a normalized AtelierSL armature and its meshes to 'T_POSE' or 'A_POSE'.

    Args:
        arm_obj: Normalized SL Armature object.
        target_pose: Either 'T_POSE' (0 deg arms) or 'A_POSE' (45 deg arms).
        context: Blender context (defaults to bpy.context).

    Returns:
        PoseSwitchReport describing the pose change.
    """
    if context is None:
        context = bpy.context
    if arm_obj is None or arm_obj.type != 'ARMATURE':
        raise ValueError("Target object must be an ARMATURE.")
    if target_pose not in POSE_DROP_ANGLES:
        raise ValueError(f"Unsupported pose '{target_pose}'. Expected 'T_POSE' or 'A_POSE'.")

    bones = arm_obj.data.bones
    if "mShoulderLeft" not in bones or "mShoulderRight" not in bones:
        raise ValueError("Armature is missing mShoulderLeft / mShoulderRight SL bones.")

    prev_pose = detect_current_pose(arm_obj)
    meshes = _collect_armature_meshes(arm_obj)

    # Snapshot original rest state on first switch (and for any newly bound meshes)
    _snapshot_original_state(arm_obj, meshes)

    # Always compute from exact original snapshot so repeated switches never pinch
    snap = _restore_original_state(arm_obj, meshes, context)
    orig_drop_deg = float(snap["orig_drop_deg"])
    target_drop_deg = POSE_DROP_ANGLES[target_pose]
    delta_deg = target_drop_deg - orig_drop_deg

    updated_bones_count = 0

    if abs(delta_deg) > 0.5:
        delta_rad = math.radians(delta_deg)

        # Rigid shoulder-pivot rotations in Blender -Y workspace:
        # Left arm (+X) drops toward -Z under +delta_rad around +Y.
        # Right arm (-X) drops toward -Z under -delta_rad around +Y.
        p_l = arm_obj.data.bones["mShoulderLeft"].head_local.copy()
        p_r = arm_obj.data.bones["mShoulderRight"].head_local.copy()

        m_delta_l_ws = Matrix.Translation(p_l) @ Matrix.Rotation(delta_rad, 4, 'Y') @ Matrix.Translation(-p_l)
        m_delta_r_ws = Matrix.Translation(p_r) @ Matrix.Rotation(-delta_rad, 4, 'Y') @ Matrix.Translation(-p_r)

        # Corresponding SL (+X forward) rigid deltas for updating bind_mat
        m_delta_l_sl = ROT_WORKSPACE_TO_SL @ m_delta_l_ws @ ROT_SL_TO_WORKSPACE
        m_delta_r_sl = ROT_WORKSPACE_TO_SL @ m_delta_r_ws @ ROT_SL_TO_WORKSPACE

        # Apply pose to shoulders in Pose Mode
        prev_active = context.view_layer.objects.active
        prev_selected = list(context.selected_objects)
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        pb_l = arm_obj.pose.bones["mShoulderLeft"]
        pb_r = arm_obj.pose.bones["mShoulderRight"]
        pb_l.matrix = m_delta_l_ws @ arm_obj.data.bones["mShoulderLeft"].matrix_local
        pb_r.matrix = m_delta_r_ws @ arm_obj.data.bones["mShoulderRight"].matrix_local

        context.view_layer.update()
        depsgraph = context.evaluated_depsgraph_get()

        # Bake posed arm deformation cleanly into each driven mesh's vertices
        for obj in meshes:
            # Temporarily disable non-armature modifiers so only the armature pose is baked
            non_arm_mods = [(m, m.show_viewport) for m in obj.modifiers if m.type != 'ARMATURE']
            arm_mods = [(m, m.show_viewport) for m in obj.modifiers if m.type == 'ARMATURE']
            try:
                for m, _ in non_arm_mods:
                    m.show_viewport = False
                for m, _ in arm_mods:
                    m.show_viewport = True
                depsgraph.update()
                eval_obj = obj.evaluated_get(depsgraph)
                eval_me = eval_obj.to_mesh()
                try:
                    if len(eval_me.vertices) == len(obj.data.vertices):
                        coords = [0.0] * (len(eval_me.vertices) * 3)
                        eval_me.vertices.foreach_get("co", coords)
                        obj.data.vertices.foreach_set("co", coords)
                        obj.data.update()
                finally:
                    eval_obj.to_mesh_clear()
            finally:
                for m, st in non_arm_mods:
                    m.show_viewport = st
                for m, st in arm_mods:
                    m.show_viewport = st

        # Record posed bone head/tail positions before applying to rest pose
        posed_heads_tails = {
            pb.name: (pb.head.copy(), pb.tail.copy())
            for pb in arm_obj.pose.bones
        }

        # Reset pose matrices to Identity and write new rest head/tail in Edit Mode
        for pb in arm_obj.pose.bones:
            pb.matrix_basis = Matrix.Identity(4)

        for o in prev_selected:
            o.select_set(False)
        arm_obj.select_set(True)
        context.view_layer.objects.active = arm_obj

        bpy.ops.object.mode_set(mode='EDIT')
        for bname, (h, t) in posed_heads_tails.items():
            eb = arm_obj.data.edit_bones.get(bname)
            if eb is not None:
                eb.head = h
                eb.tail = t
        bpy.ops.object.mode_set(mode='OBJECT')

        # Update bind_mat (in SL +X space) for every bone in left and right arm subtrees
        # while keeping rest_mat unchanged (SL's canonical T-pose joint hierarchy).
        left_subtree = _collect_subtree_names(arm_obj.data, "mShoulderLeft")
        right_subtree = _collect_subtree_names(arm_obj.data, "mShoulderRight")

        for bname in left_subtree:
            b = arm_obj.data.bones.get(bname)
            if b is not None and "bind_mat" in b and len(b["bind_mat"]) == 16:
                bm = matrix_from_col_major(b["bind_mat"])
                b["bind_mat"] = matrix_to_col_major(m_delta_l_sl @ bm)
                updated_bones_count += 1

        for bname in right_subtree:
            b = arm_obj.data.bones.get(bname)
            if b is not None and "bind_mat" in b and len(b["bind_mat"]) == 16:
                bm = matrix_from_col_major(b["bind_mat"])
                b["bind_mat"] = matrix_to_col_major(m_delta_r_sl @ bm)
                updated_bones_count += 1

        # Restore selection
        arm_obj.select_set(False)
        for o in prev_selected:
            if o.name in bpy.data.objects:
                o.select_set(True)
        if prev_active and prev_active.name in bpy.data.objects:
            context.view_layer.objects.active = prev_active

    # Update kit metadata on armature
    new_pose = detect_current_pose(arm_obj)
    if "atelier_kit_meta" in arm_obj:
        try:
            meta = json.loads(arm_obj["atelier_kit_meta"])
        except Exception:
            meta = {}
    else:
        meta = {}
    meta["current_pose"] = new_pose
    meta["original_pose"] = snap["orig_pose"]
    arm_obj["atelier_kit_meta"] = json.dumps(meta)

    return PoseSwitchReport(
        armature_name=arm_obj.name,
        previous_pose=prev_pose,
        new_pose=new_pose,
        delta_deg=delta_deg,
        updated_meshes=len(meshes),
        updated_bones=updated_bones_count,
    )


def _apply_workspace_bone_rotation(
    arm_obj: bpy.types.Object,
    bone_name: str,
    rot_xyz_deg: tuple[float, float, float],
    context: bpy.types.Context,
) -> bool:
    """Rotate a single PoseBone around its current posed head in armature workspace axes.

    Using armature workspace axes (-Y forward, +X left, +Z up) makes every QA
    pose behave identically across all vendor kits regardless of bone roll.
    """
    if arm_obj.pose is None:
        return False
    pb = arm_obj.pose.bones.get(bone_name)
    if pb is None:
        return False

    rx, ry, rz = (math.radians(a) for a in rot_xyz_deg)
    if abs(rx) < 1e-6 and abs(ry) < 1e-6 and abs(rz) < 1e-6:
        return False

    context.view_layer.update()
    pivot = pb.head.copy()
    rot_mat = (
        Matrix.Rotation(rz, 4, 'Z')
        @ Matrix.Rotation(ry, 4, 'Y')
        @ Matrix.Rotation(rx, 4, 'X')
    )
    delta_ws = Matrix.Translation(pivot) @ rot_mat @ Matrix.Translation(-pivot)
    pb.matrix = delta_ws @ pb.matrix
    return True


def apply_test_pose(
    arm_obj: bpy.types.Object,
    pose_id: str,
    context: bpy.types.Context | None = None,
) -> int:
    """Apply a non-destructive Pose Mode test pose for weight painting & QA.

    Never alters rest bones, bind_mat, or mesh vertices. Automatically accounts
    for whether the rig's rest pose is A-Pose (45°) or T-Pose (0°) so every
    preset produces the same visual silhouette on every body kit.

    Args:
        arm_obj: Normalized AtelierSL armature.
        pose_id: One of 'REST' or an id from TEST_POSE_DEFS.
        context: Blender context (defaults to bpy.context).

    Returns:
        Number of pose bones rotated.
    """
    if context is None:
        context = bpy.context
    if arm_obj is None or arm_obj.type != 'ARMATURE' or arm_obj.pose is None:
        raise ValueError("Target object must be an ARMATURE.")

    valid_ids = {"REST"} | {pid for pid, _, _ in TEST_POSE_DEFS}
    if pose_id not in valid_ids:
        raise ValueError(f"Unknown test pose '{pose_id}'.")

    # Always reset all pose bones cleanly first so poses never stack
    for pb in arm_obj.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)

    if pose_id == "REST":
        arm_obj[ACTIVE_TEST_POSE_PROP] = "REST"
        context.view_layer.update()
        return 0

    # Compensate shoulder drop delta relative to the rig's current rest arm angle
    rest_drop = measure_arm_drop_degrees(arm_obj)

    def _shoulder_drop_rot(target_drop_deg: float, fwd_deg: float = 0.0) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        """Return (left_xyz, right_xyz) workspace rotations for target arm drop & forward swing."""
        d = target_drop_deg - rest_drop
        # Left (+X): +Y drops arm down, -Z swings arm forward (-Y)
        # Right (-X): -Y drops arm down, +Z swings arm forward (-Y)
        return (0.0, d, -fwd_deg), (0.0, -d, fwd_deg)

    bone_rots: dict[str, tuple[float, float, float]] = {}

    if pose_id == "A_POSE":
        l_sh, r_sh = _shoulder_drop_rot(45.0)
        bone_rots["mShoulderLeft"] = l_sh
        bone_rots["mShoulderRight"] = r_sh

    elif pose_id == "T_POSE":
        l_sh, r_sh = _shoulder_drop_rot(0.0)
        bone_rots["mShoulderLeft"] = l_sh
        bone_rots["mShoulderRight"] = r_sh

    elif pose_id == "ARMS_DOWN":
        l_sh, r_sh = _shoulder_drop_rot(72.0, fwd_deg=4.0)
        bone_rots["mShoulderLeft"] = l_sh
        bone_rots["mShoulderRight"] = r_sh
        # Gentle natural elbow bend forward
        bone_rots["mElbowLeft"] = (-12.0, 0.0, -10.0)
        bone_rots["mElbowRight"] = (-12.0, 0.0, 10.0)

    elif pose_id == "ARMS_UP":
        bone_rots["mCollarLeft"] = (0.0, -12.0, 0.0)
        bone_rots["mCollarRight"] = (0.0, 12.0, 0.0)
        l_sh, r_sh = _shoulder_drop_rot(-38.0, fwd_deg=8.0)
        bone_rots["mShoulderLeft"] = l_sh
        bone_rots["mShoulderRight"] = r_sh
        bone_rots["mElbowLeft"] = (0.0, -10.0, -12.0)
        bone_rots["mElbowRight"] = (0.0, 10.0, 12.0)

    elif pose_id == "LEG_SPREAD":
        # Open stance for inner-thigh, trouser, and skirt weight painting
        # Left leg (-Z): -Y abducts outward (+X); Right leg (-Z): +Y abducts outward (-X)
        l_sh, r_sh = _shoulder_drop_rot(35.0)
        bone_rots["mShoulderLeft"] = l_sh
        bone_rots["mShoulderRight"] = r_sh
        bone_rots["mHipLeft"] = (0.0, -22.0, 0.0)
        bone_rots["mHipRight"] = (0.0, 22.0, 0.0)

    elif pose_id == "WALK":
        # Mid-stride walk: left leg forward (-X rot), right leg back (+X rot), opposite arm swing
        bone_rots["mTorso"] = (3.0, 0.0, -6.0)
        bone_rots["mChest"] = (2.0, 0.0, -8.0)
        l_sh, _ = _shoulder_drop_rot(64.0, fwd_deg=-18.0)
        _, r_sh = _shoulder_drop_rot(60.0, fwd_deg=24.0)
        bone_rots["mShoulderLeft"] = l_sh
        bone_rots["mShoulderRight"] = r_sh
        bone_rots["mElbowLeft"] = (-15.0, 0.0, -10.0)
        bone_rots["mElbowRight"] = (-28.0, 0.0, 12.0)
        bone_rots["mHipLeft"] = (-28.0, -3.0, 0.0)
        bone_rots["mKneeLeft"] = (16.0, 0.0, 0.0)
        bone_rots["mHipRight"] = (20.0, 3.0, 0.0)
        bone_rots["mKneeRight"] = (24.0, 0.0, 0.0)

    elif pose_id == "SIT":
        # Classic seated posture: thighs ~85° forward, knees ~85° bent, torso upright
        bone_rots["mTorso"] = (4.0, 0.0, 0.0)
        l_sh, r_sh = _shoulder_drop_rot(66.0, fwd_deg=18.0)
        bone_rots["mShoulderLeft"] = l_sh
        bone_rots["mShoulderRight"] = r_sh
        bone_rots["mElbowLeft"] = (-42.0, 0.0, -18.0)
        bone_rots["mElbowRight"] = (-42.0, 0.0, 18.0)
        bone_rots["mHipLeft"] = (-85.0, -5.0, 0.0)
        bone_rots["mKneeLeft"] = (85.0, 0.0, 0.0)
        bone_rots["mHipRight"] = (-85.0, 5.0, 0.0)
        bone_rots["mKneeRight"] = (85.0, 0.0, 0.0)

    elif pose_id == "TORSO_TWIST":
        # Upper-body twist + subtle side lean to test waist seams, gathers, and back zippers
        bone_rots["mTorso"] = (5.0, 8.0, 14.0)
        bone_rots["mChest"] = (4.0, 6.0, 16.0)
        l_sh, r_sh = _shoulder_drop_rot(52.0, fwd_deg=8.0)
        bone_rots["mShoulderLeft"] = l_sh
        bone_rots["mShoulderRight"] = r_sh
        bone_rots["mElbowLeft"] = (-18.0, 0.0, -14.0)
        bone_rots["mElbowRight"] = (-18.0, 0.0, 14.0)
        bone_rots["mHipLeft"] = (-8.0, -5.0, 0.0)
        bone_rots["mHipRight"] = (6.0, 5.0, 0.0)

    rotated = 0
    for bname in _POSE_BONE_ORDER:
        if bname in bone_rots:
            if _apply_workspace_bone_rotation(arm_obj, bname, bone_rots[bname], context):
                rotated += 1

    arm_obj[ACTIVE_TEST_POSE_PROP] = pose_id
    context.view_layer.update()
    return rotated
