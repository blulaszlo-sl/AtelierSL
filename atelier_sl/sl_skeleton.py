# SPDX-License-Identifier: GPL-3.0-or-later
"""Second Life skeleton taxonomy and matrix helpers.

Implements standard Second Life Bento and Collision Volume bone recognition,
canonical coordinate transforms between Blender Front (-Y) workspace and
Second Life native (+X forward) space, and column-major/row-major 4x4 matrix
serialization compatible with Blender's legacy Keep Bind Info convention.
"""

import math
from mathutils import Euler, Matrix, Vector

# Canonical Second Life Collision Volume bones (fitted mesh deformers).
# Each entry maps bone name -> (default_scale_sl_xyz, default_rot_sl_deg_xyz)
# in SL native (+X forward, +Y left, +Z up) coordinate space.
SL_COLLISION_VOLUMES = {
    "PELVIS": ((0.12, 0.16, 0.17), (0.0, 8.0, 0.0)),
    "BUTT": ((0.10, 0.10, 0.10), (0.0, 0.0, 0.0)),
    "BELLY": ((0.09, 0.13, 0.15), (0.0, 8.0, 0.0)),
    "LEFT_HANDLE": ((0.05, 0.05, 0.05), (0.0, 0.0, 0.0)),
    "RIGHT_HANDLE": ((0.05, 0.05, 0.05), (0.0, 0.0, 0.0)),
    "LOWER_BACK": ((0.09, 0.13, 0.15), (0.0, 0.0, 0.0)),
    "CHEST": ((0.11, 0.15, 0.20), (0.0, -10.0, 0.0)),
    "LEFT_PEC": ((0.05, 0.05, 0.05), (0.0, 4.29, 0.0)),
    "RIGHT_PEC": ((0.05, 0.05, 0.05), (0.0, 4.29, 0.0)),
    "UPPER_BACK": ((0.09, 0.13, 0.15), (0.0, 0.0, 0.0)),
    "NECK": ((0.05, 0.06, 0.08), (0.0, 0.0, 0.0)),
    "HEAD": ((0.10, 0.11, 0.11), (0.0, -15.82, 0.0)),
    "L_CLAVICLE": ((0.07, 0.14, 0.05), (0.0, 0.0, 0.0)),
    "L_UPPER_ARM": ((0.05, 0.17, 0.05), (0.0, 0.0, 0.0)),
    "L_LOWER_ARM": ((0.04, 0.14, 0.04), (0.0, 0.0, 0.0)),
    "L_HAND": ((0.05, 0.08, 0.03), (0.0, 0.0, 0.0)),
    "R_CLAVICLE": ((0.07, 0.14, 0.05), (0.0, 0.0, 0.0)),
    "R_UPPER_ARM": ((0.05, 0.17, 0.05), (0.0, 0.0, 0.0)),
    "R_LOWER_ARM": ((0.04, 0.14, 0.04), (0.0, 0.0, 0.0)),
    "R_HAND": ((0.05, 0.08, 0.03), (0.0, 0.0, 0.0)),
    "L_UPPER_LEG": ((0.09, 0.09, 0.32), (0.0, 0.0, 0.0)),
    "L_LOWER_LEG": ((0.06, 0.06, 0.25), (0.0, 0.0, 0.0)),
    "L_FOOT": ((0.15, 0.06, 0.05), (0.0, 10.0, 0.0)),
    "R_UPPER_LEG": ((0.09, 0.09, 0.32), (0.0, 0.0, 0.0)),
    "R_LOWER_LEG": ((0.06, 0.06, 0.25), (0.0, 0.0, 0.0)),
    "R_FOOT": ((0.15, 0.06, 0.05), (0.0, 10.0, 0.0)),
}

# Core + Bento m-bones recognized by Second Life.
SL_MBONE_PREFIXES = (
    "mPelvis",
    "mTorso",
    "mChest",
    "mNeck",
    "mHead",
    "mSkull",
    "mEye",
    "mSpine",
    "mCollar",
    "mShoulder",
    "mElbow",
    "mWrist",
    "mHip",
    "mKnee",
    "mAnkle",
    "mFoot",
    "mToe",
    "mFace",
    "mHand",
    "mWing",
    "mTail",
    "mGroin",
    "mHindLimb",
)

# Rotation between Blender Front (-Y forward, +X left, +Z up)
# and Second Life Native (+X forward, +Y left, +Z up).
ROT_WORKSPACE_TO_SL = Matrix.Rotation(math.radians(90.0), 4, 'Z')
ROT_SL_TO_WORKSPACE = Matrix.Rotation(math.radians(-90.0), 4, 'Z')


def is_sl_collision_volume(name: str) -> bool:
    """Return True if bone name is an official SL Collision Volume."""
    return name in SL_COLLISION_VOLUMES


def is_sl_mbone(name: str) -> bool:
    """Return True if bone name is an official SL base or Bento m-bone."""
    if not name.startswith("m") or len(name) < 4:
        return False
    return name.startswith(SL_MBONE_PREFIXES)


def is_sl_deform_bone(name: str) -> bool:
    """Return True if bone name is a valid Second Life deform bone (m-bone or CV)."""
    return is_sl_mbone(name) or is_sl_collision_volume(name)


def matrix_from_col_major(arr) -> Matrix:
    """Convert a 16-float column-major array (Blender bind_mat/rest_mat) to Matrix."""
    if len(arr) != 16:
        raise ValueError(f"Expected 16 floats for 4x4 matrix, got {len(arr)}")
    return Matrix((
        (arr[0], arr[4], arr[8],  arr[12]),
        (arr[1], arr[5], arr[9],  arr[13]),
        (arr[2], arr[6], arr[10], arr[14]),
        (arr[3], arr[7], arr[11], arr[15]),
    ))


def matrix_to_col_major(mat: Matrix) -> list:
    """Serialize a 4x4 Matrix into a 16-float column-major list (bind_mat/rest_mat)."""
    return [
        float(mat[0][0]), float(mat[1][0]), float(mat[2][0]), float(mat[3][0]),
        float(mat[0][1]), float(mat[1][1]), float(mat[2][1]), float(mat[3][1]),
        float(mat[0][2]), float(mat[1][2]), float(mat[2][2]), float(mat[3][2]),
        float(mat[0][3]), float(mat[1][3]), float(mat[2][3]), float(mat[3][3]),
    ]


def matrix_to_collada_row_major_str(mat: Matrix, precision: int = 6) -> str:
    """Serialize a 4x4 Matrix into COLLADA 1.4.1 row-major space-separated string."""
    fmt = f"{{:.{precision}f}}"
    vals = []
    for r in range(4):
        for c in range(4):
            v = mat[r][c]
            if abs(v) < 1e-9:
                v = 0.0
            vals.append(fmt.format(v))
    return " ".join(vals)


def synthesize_sl_bind_and_rest_matrices(
    bone_name: str,
    head_ws: Vector,
    parent_head_ws: Vector | None,
    source_scale0=None,
    source_rot0=None,
) -> tuple[Matrix, Matrix]:
    """Synthesize SL-space (+X forward) bind_mat and rest_mat for kits lacking them.

    Args:
        bone_name: Official SL bone name.
        head_ws: Bone head position in canonical Blender Front (-Y) workspace.
        parent_head_ws: Parent SL bone head position in workspace (or None for root).
        source_scale0: Optional 3-float scale vector from legacy kit (in -Y or SL space).
        source_rot0: Optional 3-float Euler rotation in radians from legacy kit.

    Returns:
        (bind_mat_sl, rest_mat_sl) both in Second Life native (+X forward) space.
    """
    head_sl = ROT_WORKSPACE_TO_SL @ head_ws
    if parent_head_ws is not None:
        parent_head_sl = ROT_WORKSPACE_TO_SL @ parent_head_ws
        rel_sl = head_sl - parent_head_sl
    else:
        rel_sl = head_sl.copy()

    # Default scale & rotation for Collision Volumes in SL (+X forward) space
    if is_sl_collision_volume(bone_name):
        default_sca, default_rot_deg = SL_COLLISION_VOLUMES[bone_name]
        # Prefer explicit canonical SL scale/rot from SL_COLLISION_VOLUMES so
        # coordinate axis swaps in legacy scale0 never invert X/Y.
        sca_vec = Vector(default_sca)
        rot_mat = Euler(
            (
                math.radians(default_rot_deg[0]),
                math.radians(default_rot_deg[1]),
                math.radians(default_rot_deg[2]),
            ),
            'XYZ',
        ).to_matrix().to_4x4()
        sca_mat = Matrix.Diagonal((sca_vec.x, sca_vec.y, sca_vec.z, 1.0))
        bind_mat_sl = Matrix.Translation(head_sl) @ rot_mat @ sca_mat
        rest_mat_sl = Matrix.Translation(rel_sl)
    else:
        # Standard m-bone in T-pose / rest pose: identity rotation/scale at head_sl
        bind_mat_sl = Matrix.Translation(head_sl)
        rest_mat_sl = Matrix.Translation(rel_sl)

    return bind_mat_sl, rest_mat_sl
