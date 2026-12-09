# SPDX-License-Identifier: GPL-3.0-or-later
"""Rig Display & SL Bone Group Visibility controls for AtelierSL.

Uses Blender 5's native Armature Bone Collections and display settings to keep
the 159-bone Second Life Bento + Collision Volume skeleton clean and readable
while fitting, rigging, and weight-painting garments.
"""

from __future__ import annotations

import bpy

from .sl_skeleton import is_sl_collision_volume

# Ordered Bone Collection definitions: (collection_id, ui_label, default_visible_for_clothing)
BONE_GROUP_DEFS = (
    ("SL_Torso", "Torso / Core", True),
    ("SL_Arms", "Arms", True),
    ("SL_Legs", "Legs", True),
    ("SL_Volume", "Collision Vol", True),
    ("SL_Hands", "Hands (Bento)", False),
    ("SL_Face", "Face (Bento)", False),
    ("SL_Extra", "Wings / Tail", False),
)

BONE_GROUP_LABELS = {gid: label for gid, label, _ in BONE_GROUP_DEFS}

_ARM_PREFIXES = ("mCollar", "mShoulder", "mElbow", "mWrist")
_LEG_PREFIXES = ("mHip", "mKnee", "mAnkle", "mFoot", "mToe")
_EXTRA_PREFIXES = ("mWing", "mTail", "mHindLimb")

# Color palettes per bone category (Blender 5 BoneColor.palette themes)
_GROUP_PALETTES = {
    "SL_Torso": "THEME04",   # Clean blue (SL Base)
    "SL_Arms": "THEME04",
    "SL_Legs": "THEME04",
    "SL_Volume": "THEME09",  # Warm amber/gold (Fitted Mesh Collision Volumes)
    "SL_Hands": "THEME03",   # Soft green (Bento)
    "SL_Face": "THEME03",
    "SL_Extra": "THEME06",   # Purple (Wings/Tail/Hind)
}


def classify_sl_bone_group(bone_name: str) -> str:
    """Map an SL deform bone name to its AtelierSL Bone Collection group ID."""
    if is_sl_collision_volume(bone_name):
        return "SL_Volume"
    if bone_name.startswith("mHand"):
        return "SL_Hands"
    if bone_name.startswith("mFace"):
        return "SL_Face"
    if bone_name.startswith(_ARM_PREFIXES):
        return "SL_Arms"
    if bone_name.startswith(_LEG_PREFIXES):
        return "SL_Legs"
    if bone_name.startswith(_EXTRA_PREFIXES):
        return "SL_Extra"
    return "SL_Torso"


def ensure_bone_collections(
    arm_obj: bpy.types.Object,
    apply_clothing_defaults: bool = False,
) -> dict[str, int]:
    """Organize every bone on arm_obj into clean SL Bone Collections + color themes.

    Returns:
        Dict mapping group_id -> number of bones assigned.
    """
    if arm_obj is None or arm_obj.type != 'ARMATURE' or arm_obj.data is None:
        return {}

    arm = arm_obj.data
    colls = arm.collections

    # Check if already initialized
    already_setup = all(gid in colls for gid, _, _ in BONE_GROUP_DEFS)

    group_colls: dict[str, bpy.types.BoneCollection] = {}
    for gid, _label, default_vis in BONE_GROUP_DEFS:
        bc = colls.get(gid)
        if bc is None:
            bc = colls.new(gid)
            bc.is_visible = default_vis
        elif apply_clothing_defaults:
            bc.is_visible = default_vis
        group_colls[gid] = bc

    counts = {gid: 0 for gid, _, _ in BONE_GROUP_DEFS}
    if not already_setup or apply_clothing_defaults:
        for bone in arm.bones:
            gid = classify_sl_bone_group(bone.name)
            bc = group_colls[gid]
            bc.assign(bone)
            bone.color.palette = _GROUP_PALETTES.get(gid, "THEME04")
            counts[gid] += 1
    else:
        for gid, bc in group_colls.items():
            counts[gid] = len(bc.bones)

    return counts


def setup_rig_display_defaults(arm_obj: bpy.types.Object):
    """Apply clean creator-friendly rig display defaults on a freshly normalized SL rig."""
    if arm_obj is None or arm_obj.type != 'ARMATURE':
        return
    arm_obj.data.display_type = 'STICK'
    arm_obj.show_in_front = True
    arm_obj.data.show_names = False
    arm_obj.data.show_axes = False
    ensure_bone_collections(arm_obj, apply_clothing_defaults=True)


def set_bone_display_style(arm_obj: bpy.types.Object, style: str):
    """Set armature bone display style ('OCTAHEDRAL', 'STICK', 'WIRE', 'BBONE', 'ENVELOPE')."""
    if arm_obj is None or arm_obj.type != 'ARMATURE':
        raise ValueError("Target must be an ARMATURE.")
    valid = {'OCTAHEDRAL', 'STICK', 'WIRE', 'BBONE', 'ENVELOPE'}
    if style not in valid:
        raise ValueError(f"Invalid bone display style '{style}'.")
    arm_obj.data.display_type = style


def toggle_bone_group_visibility(arm_obj: bpy.types.Object, group_id: str) -> bool:
    """Toggle visibility of a specific SL Bone Collection; returns new visibility state."""
    ensure_bone_collections(arm_obj, apply_clothing_defaults=False)
    bc = arm_obj.data.collections.get(group_id)
    if bc is None:
        raise ValueError(f"Unknown bone group '{group_id}'.")
    bc.is_visible = not bc.is_visible
    return bc.is_visible


def apply_visibility_preset(arm_obj: bpy.types.Object, preset: str):
    """Apply a named visibility preset ('CLOTHING', 'SL_BASE', 'VOLUME_ONLY', 'ALL', 'NONE')."""
    ensure_bone_collections(arm_obj, apply_clothing_defaults=False)
    colls = arm_obj.data.collections

    if preset == 'CLOTHING':
        visible = {"SL_Torso", "SL_Arms", "SL_Legs", "SL_Volume"}
    elif preset == 'SL_BASE':
        visible = {"SL_Torso", "SL_Arms", "SL_Legs"}
    elif preset == 'VOLUME_ONLY':
        visible = {"SL_Volume"}
    elif preset == 'ALL':
        visible = {gid for gid, _, _ in BONE_GROUP_DEFS}
    elif preset == 'NONE':
        visible = set()
    else:
        raise ValueError(f"Unknown visibility preset '{preset}'.")

    for gid, _, _ in BONE_GROUP_DEFS:
        bc = colls.get(gid)
        if bc is not None:
            bc.is_visible = gid in visible


def count_visible_bones(arm_obj: bpy.types.Object) -> tuple[int, int]:
    """Return (visible_bone_count, total_bone_count) across AtelierSL bone collections."""
    if arm_obj is None or arm_obj.type != 'ARMATURE':
        return (0, 0)
    colls = arm_obj.data.collections
    total = len(arm_obj.data.bones)
    if not any(gid in colls for gid, _, _ in BONE_GROUP_DEFS):
        return (total, total)
    vis = 0
    for gid, _, _ in BONE_GROUP_DEFS:
        bc = colls.get(gid)
        if bc is not None and bc.is_visible:
            vis += len(bc.bones)
    return (vis, total)
