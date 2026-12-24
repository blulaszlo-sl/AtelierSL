# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Second Life Appearance Slider preview driven by avatar_lad.xml.

Parses Linden Lab / Firestorm `avatar_lad.xml` (auto-discovered from installed
viewers, user-selected path, or compact built-in fallback extracted from
Linden Lab's open `avatar_lad.xml`) and evaluates exact Second Life skeletal
and Fitted Mesh Collision Volume transforms non-destructively in Pose Mode:

- Supports <param_skeleton> (m-bone scale + joint offset),
  <param_morph><volume_morph> (Collision Volume additive meter scale + pos),
  and <param_driver><driven> (exact Linden Lab piecewise-linear min1/max1/max2/min2).
- Maps SL native (+X forward, +Y left, +Z up) into AtelierSL's canonical
  Blender Front (-Y forward, +X left, +Z up) workspace.
- Replicates SL's LLJoint scale semantics (parent m-bone scale moves child
  joint positions without compounding scale onto child m-bones, while
  Collision Volumes inherit parent m-bone scale plus their own volume_morph).
- Strictly non-destructive: mutates only PoseBone location/scale, composes
  cleanly with Pose Mode QA Test Poses (rotations), and never alters rest pose,
  bind_mat, rest_mat, or SL Collada export geometry.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
import xml.etree.ElementTree as ET

import bpy
from mathutils import Vector

from .sl_skeleton import SL_COLLISION_VOLUMES, is_sl_collision_volume


# Curated Second Life Appearance Editor sliders (0..100 UI scale) grouped by category.
# Tuple: (prop_name, lad_param_id, ui_label, category, default_ui)
SL_SLIDER_DEFS: tuple[tuple[str, str, str, str, float], ...] = (
    # Body
    ("sl_height", "33", "Height", "BODY", 53.0),
    ("sl_thickness", "34", "Body Thickness", "BODY", 32.0),
    ("sl_body_fat", "637", "Body Fat", "BODY", 0.0),
    ("sl_head_size", "682", "Head Size", "BODY", 50.0),
    # Torso
    ("sl_breast_size", "105", "Breast Size", "TORSO", 50.0),
    ("sl_breast_buoyancy", "507", "Breast Buoyancy", "TORSO", 43.0),
    ("sl_breast_cleavage", "684", "Breast Cleavage", "TORSO", 19.0),
    ("sl_torso_muscles", "649", "Torso Muscles", "TORSO", 50.0),
    ("sl_shoulders", "36", "Shoulders", "TORSO", 41.0),
    ("sl_torso_length", "38", "Torso Length", "TORSO", 50.0),
    ("sl_belly_size", "157", "Belly Size", "TORSO", 0.0),
    ("sl_love_handles", "676", "Love Handles", "TORSO", 33.0),
    ("sl_arm_length", "693", "Arm Length", "TORSO", 80.0),
    ("sl_hand_size", "675", "Hand Size", "TORSO", 50.0),
    ("sl_neck_thickness", "683", "Neck Thickness", "TORSO", 42.0),
    ("sl_neck_length", "756", "Neck Length", "TORSO", 50.0),
    # Legs
    ("sl_hip_width", "37", "Hip Width", "LEGS", 53.0),
    ("sl_hip_length", "842", "Hip Length", "LEGS", 50.0),
    ("sl_butt_size", "795", "Butt Size", "LEGS", 25.0),
    ("sl_saddle_bags", "753", "Saddle Bags", "LEGS", 14.0),
    ("sl_leg_muscles", "652", "Leg Muscles", "LEGS", 50.0),
    ("sl_leg_length", "692", "Leg Length", "LEGS", 50.0),
    ("sl_foot_size", "515", "Foot Size", "LEGS", 25.0),
)

SL_SLIDER_BY_PROP = {row[0]: row for row in SL_SLIDER_DEFS}
SL_SLIDER_BY_ID = {row[1]: row for row in SL_SLIDER_DEFS}

# 1-Click QA Shape Presets for stress-testing rigged fitted mesh clothing
SHAPE_PRESETS: dict[str, tuple[str, dict[str, float]]] = {
    "DEFAULT": ("Default (Neutral)", {}),
    "CURVY": (
        "Curvy / Hourglass",
        {
            "sl_breast_size": 85.0,
            "sl_breast_cleavage": 45.0,
            "sl_hip_width": 78.0,
            "sl_butt_size": 82.0,
            "sl_saddle_bags": 42.0,
            "sl_body_fat": 15.0,
            "sl_thickness": 38.0,
        },
    ),
    "PETITE": (
        "Petite / Slim",
        {
            "sl_height": 22.0,
            "sl_thickness": 18.0,
            "sl_breast_size": 24.0,
            "sl_shoulders": 28.0,
            "sl_hip_width": 30.0,
            "sl_butt_size": 15.0,
            "sl_leg_length": 35.0,
            "sl_torso_length": 38.0,
        },
    ),
    "ATHLETIC": (
        "Tall / Athletic",
        {
            "sl_height": 86.0,
            "sl_shoulders": 64.0,
            "sl_torso_muscles": 82.0,
            "sl_leg_muscles": 85.0,
            "sl_leg_length": 78.0,
            "sl_arm_length": 90.0,
            "sl_butt_size": 45.0,
        },
    ),
    "VOLUPTUOUS": (
        "Plus / Voluptuous",
        {
            "sl_thickness": 76.0,
            "sl_body_fat": 68.0,
            "sl_breast_size": 95.0,
            "sl_belly_size": 58.0,
            "sl_love_handles": 72.0,
            "sl_hip_width": 84.0,
            "sl_butt_size": 90.0,
            "sl_saddle_bags": 68.0,
            "sl_leg_muscles": 65.0,
        },
    ),
}

_ARM_LONGITUDINAL_BONES = frozenset({
    "mShoulderLeft", "mShoulderRight",
    "mElbowLeft", "mElbowRight",
    "mWristLeft", "mWristRight",
    "L_UPPER_ARM", "R_UPPER_ARM",
    "L_LOWER_ARM", "R_LOWER_ARM",
})


@dataclass
class DrivenRule:
    child_id: str
    has_ramp: bool = False
    min1: float = 0.0
    max1: float = 1.0
    max2: float = 1.0
    min2: float = 1.0


@dataclass
class BoneDistortion:
    bone_name: str
    scale: tuple[float, float, float] = (0.0, 0.0, 0.0)
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass
class VolumeMorph:
    volume_name: str
    scale: tuple[float, float, float] = (0.0, 0.0, 0.0)
    pos: tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass
class LadParam:
    param_id: str
    name: str
    label: str
    value_min: float
    value_max: float
    value_default: float
    bones: list[BoneDistortion] = field(default_factory=list)
    volumes: list[VolumeMorph] = field(default_factory=list)
    driven: list[DrivenRule] = field(default_factory=list)


@dataclass
class AvatarLadData:
    source_label: str
    source_path: str
    params: dict[str, LadParam] = field(default_factory=dict)


# Module-level cache keyed by resolved path (or "__BUILTIN__")
_LAD_CACHE: dict[str, AvatarLadData] = {}


def _parse_vec3(text: str | None) -> tuple[float, float, float]:
    if not text:
        return (0.0, 0.0, 0.0)
    parts = text.split()
    if len(parts) < 3:
        return (0.0, 0.0, 0.0)
    return (float(parts[0]), float(parts[1]), float(parts[2]))


def _default_viewer_lad_paths() -> list[tuple[str, str]]:
    """Return common Second Life / Firestorm viewer avatar_lad.xml locations."""
    candidates: list[tuple[str, str]] = []
    if os.name == "nt":
        prog = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        for base in (prog, prog86):
            candidates.extend([
                ("Firestorm", os.path.join(base, "Firestorm-Releasex64", "character", "avatar_lad.xml")),
                ("FirestormOS", os.path.join(base, "FirestormOS-Releasex64", "character", "avatar_lad.xml")),
                ("Second Life Viewer", os.path.join(base, "SecondLifeViewer", "character", "avatar_lad.xml")),
            ])
    else:
        candidates.extend([
            ("Firestorm", "/Applications/Firestorm-Releasex64.app/Contents/Resources/character/avatar_lad.xml"),
            ("Second Life Viewer", "/Applications/Second Life Viewer.app/Contents/Resources/character/avatar_lad.xml"),
            ("Firestorm", os.path.expanduser("~/firestorm/character/avatar_lad.xml")),
        ])
    return candidates


def find_avatar_lad_xml(custom_path: str = "") -> tuple[str, str] | None:
    """Locate an avatar_lad.xml file (custom path first, then standard SL/Firestorm installs)."""
    if custom_path:
        expanded = os.path.abspath(os.path.expanduser(custom_path))
        if os.path.isfile(expanded):
            return ("Custom avatar_lad.xml", expanded)
    for label, path in _default_viewer_lad_paths():
        if os.path.isfile(path):
            return (f"avatar_lad.xml ({label})", path)
    return None


def parse_avatar_lad_xml(filepath: str, source_label: str = "avatar_lad.xml") -> AvatarLadData:
    """Parse skeletal, Collision Volume, and driver parameters from a Second Life avatar_lad.xml."""
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"avatar_lad.xml not found: {filepath}")

    root = ET.parse(filepath).getroot()
    params: dict[str, LadParam] = {}

    for p in root.iter("param"):
        pid = p.attrib.get("id")
        if not pid:
            continue

        ps = p.find("param_skeleton")
        pm = p.find("param_morph")
        pd = p.find("param_driver")

        bones: list[BoneDistortion] = []
        if ps is not None:
            for b in ps.findall("bone"):
                bname = b.attrib.get("name", "")
                if bname:
                    bones.append(BoneDistortion(
                        bone_name=bname,
                        scale=_parse_vec3(b.attrib.get("scale")),
                        offset=_parse_vec3(b.attrib.get("offset")),
                    ))

        volumes: list[VolumeMorph] = []
        if pm is not None:
            for vm in pm.findall("volume_morph"):
                vname = vm.attrib.get("name", "")
                if vname:
                    volumes.append(VolumeMorph(
                        volume_name=vname,
                        scale=_parse_vec3(vm.attrib.get("scale")),
                        pos=_parse_vec3(vm.attrib.get("pos")),
                    ))

        driven: list[DrivenRule] = []
        if pd is not None:
            for d in pd.findall("driven"):
                cid = d.attrib.get("id", "")
                if not cid:
                    continue
                has_ramp = any(k in d.attrib for k in ("min1", "max1", "max2", "min2"))
                if has_ramp:
                    driven.append(DrivenRule(
                        child_id=cid,
                        has_ramp=True,
                        min1=float(d.attrib.get("min1", "0")),
                        max1=float(d.attrib.get("max1", "1")),
                        max2=float(d.attrib.get("max2", "1")),
                        min2=float(d.attrib.get("min2", "1")),
                    ))
                else:
                    driven.append(DrivenRule(child_id=cid, has_ramp=False))

        if not (bones or volumes or driven):
            continue

        vmin = float(p.attrib.get("value_min", "0"))
        vmax = float(p.attrib.get("value_max", "1"))
        vdef_str = p.attrib.get("value_default")
        vdef = float(vdef_str) if vdef_str is not None else max(vmin, min(vmax, 0.0))

        params[pid] = LadParam(
            param_id=pid,
            name=p.attrib.get("name", pid),
            label=p.attrib.get("label") or p.attrib.get("name", pid),
            value_min=vmin,
            value_max=vmax,
            value_default=vdef,
            bones=bones,
            volumes=volumes,
            driven=driven,
        )

    return AvatarLadData(source_label=source_label, source_path=filepath, params=params)


def export_compact_lad_json(lad_data: AvatarLadData, out_json_path: str) -> None:
    """Serialize the curated SL sliders + all their driven skeletal/volume children to compact JSON."""
    keep_ids: set[str] = set()
    queue = [row[1] for row in SL_SLIDER_DEFS]
    while queue:
        pid = queue.pop()
        if pid in keep_ids or pid not in lad_data.params:
            continue
        keep_ids.add(pid)
        for rule in lad_data.params[pid].driven:
            if rule.child_id not in keep_ids:
                queue.append(rule.child_id)

    payload = {}
    for pid in sorted(keep_ids, key=lambda x: int(x) if x.isdigit() else 999999):
        lp = lad_data.params[pid]
        entry: dict = {
            "name": lp.name,
            "label": lp.label,
            "min": lp.value_min,
            "max": lp.value_max,
            "def": lp.value_default,
        }
        if lp.bones:
            entry["bones"] = [
                [b.bone_name, list(b.scale), list(b.offset)]
                for b in lp.bones
            ]
        if lp.volumes:
            entry["volumes"] = [
                [v.volume_name, list(v.scale), list(v.pos)]
                for v in lp.volumes
            ]
        if lp.driven:
            entry["driven"] = [
                [r.child_id, r.has_ramp, r.min1, r.max1, r.max2, r.min2]
                for r in lp.driven
            ]
        payload[pid] = entry

    os.makedirs(os.path.dirname(os.path.abspath(out_json_path)), exist_ok=True)
    with open(out_json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))


def _load_builtin_lad_json() -> AvatarLadData:
    json_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "avatar_lad_skeletal.json")
    if not os.path.isfile(json_path):
        raise FileNotFoundError(f"Built-in SL LAD data missing: {json_path}")
    with open(json_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    params: dict[str, LadParam] = {}
    for pid, entry in raw.items():
        params[pid] = LadParam(
            param_id=pid,
            name=entry["name"],
            label=entry["label"],
            value_min=float(entry["min"]),
            value_max=float(entry["max"]),
            value_default=float(entry["def"]),
            bones=[BoneDistortion(b[0], tuple(b[1]), tuple(b[2])) for b in entry.get("bones", [])],
            volumes=[VolumeMorph(v[0], tuple(v[1]), tuple(v[2])) for v in entry.get("volumes", [])],
            driven=[DrivenRule(r[0], bool(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])) for r in entry.get("driven", [])],
        )
    return AvatarLadData(source_label="Built-in SL LAD", source_path=json_path, params=params)


def get_avatar_lad(custom_path: str = "", force_reload: bool = False) -> AvatarLadData:
    """Load and cache AvatarLadData from custom path, auto-detected viewer avatar_lad.xml, or built-in JSON."""
    found = find_avatar_lad_xml(custom_path)
    cache_key = found[1] if found is not None else "__BUILTIN__"
    if not force_reload and cache_key in _LAD_CACHE:
        return _LAD_CACHE[cache_key]

    if found is not None:
        label, xml_path = found
        try:
            data = parse_avatar_lad_xml(xml_path, source_label=label)
            _LAD_CACHE[cache_key] = data
            return data
        except Exception:
            pass

    data = _load_builtin_lad_json()
    _LAD_CACHE["__BUILTIN__"] = data
    return data


# ---------------------------------------------------------------------------
# Second Life Driver & Bone Transform Math
# ---------------------------------------------------------------------------

def _eval_driven_weight(rule: DrivenRule, input_val: float, child: LadParam) -> float:
    """Exact Linden Lab LLDriverParam::getDrivenWeight piecewise-linear ramp."""
    if not rule.has_ramp:
        return max(child.value_min, min(child.value_max, input_val))

    w = input_val
    if w < rule.min1:
        t = 0.0
    elif w < rule.max1:
        t = (w - rule.min1) / (rule.max1 - rule.min1) if rule.max1 > rule.min1 else 1.0
    elif w <= rule.max2:
        t = 1.0
    elif w < rule.min2:
        t = 1.0 - (w - rule.max2) / (rule.min2 - rule.max2) if rule.min2 > rule.max2 else 0.0
    else:
        t = 0.0

    t = max(0.0, min(1.0, t))
    return child.value_min + t * (child.value_max - child.value_min)


def _sl_vec_to_ws_pos(v_sl: tuple[float, float, float]) -> Vector:
    """Convert SL native (+X fwd, +Y left, +Z up) offset to AtelierSL (-Y fwd, +X left, +Z up)."""
    return Vector((v_sl[1], -v_sl[0], v_sl[2]))


def _sl_vec_to_ws_scale(v_sl: tuple[float, float, float]) -> Vector:
    """Convert SL native (+X depth, +Y width, +Z height) scale delta to AtelierSL (+X width, +Y depth, +Z height)."""
    return Vector((v_sl[1], v_sl[0], v_sl[2]))


def compute_slider_bone_deltas(
    slider_ui_values: dict[str, float],
    lad_data: AvatarLadData,
) -> tuple[dict[str, Vector], dict[str, Vector], dict[str, Vector], dict[str, Vector]]:
    """Evaluate all SL sliders relative to their SL defaults.

    Returns:
        (mbone_scale_ws, mbone_offset_ws, vol_rel_scale_ws, vol_offset_ws)
        where:
        - mbone_scale_ws[name]: target non-inherited world scale multiplier Vector((Sx, Sy, Sz))
        - mbone_offset_ws[name]: target world-space position offset delta Vector((dx, dy, dz))
        - vol_rel_scale_ws[name]: target Collision Volume relative world scale multiplier Vector((Sx, Sy, Sz))
        - vol_offset_ws[name]: target Collision Volume world-space position offset delta Vector((dx, dy, dz))
    """
    mbone_scale_delta_sl: dict[str, Vector] = {}
    mbone_offset_delta_sl: dict[str, Vector] = {}
    vol_scale_def_sl: dict[str, Vector] = {}
    vol_scale_cur_sl: dict[str, Vector] = {}
    vol_pos_delta_sl: dict[str, Vector] = {}

    def _accum_param(param: LadParam, val_cur: float, val_def: float):
        dw = val_cur - val_def
        for bd in param.bones:
            if abs(dw) > 1e-7:
                s = Vector(bd.scale) * dw
                o = Vector(bd.offset) * dw
                mbone_scale_delta_sl[bd.bone_name] = mbone_scale_delta_sl.get(bd.bone_name, Vector((0, 0, 0))) + s
                mbone_offset_delta_sl[bd.bone_name] = mbone_offset_delta_sl.get(bd.bone_name, Vector((0, 0, 0))) + o
        for vm in param.volumes:
            vs = Vector(vm.scale)
            vp = Vector(vm.pos)
            vol_scale_def_sl[vm.volume_name] = vol_scale_def_sl.get(vm.volume_name, Vector((0, 0, 0))) + vs * val_def
            vol_scale_cur_sl[vm.volume_name] = vol_scale_cur_sl.get(vm.volume_name, Vector((0, 0, 0))) + vs * val_cur
            if abs(dw) > 1e-7:
                vol_pos_delta_sl[vm.volume_name] = vol_pos_delta_sl.get(vm.volume_name, Vector((0, 0, 0))) + vp * dw
        for rule in param.driven:
            child = lad_data.params.get(rule.child_id)
            if child is None:
                continue
            c_def = _eval_driven_weight(rule, val_def, child)
            c_cur = _eval_driven_weight(rule, val_cur, child)
            _accum_param(child, c_cur, c_def)

    for prop_name, pid, _lbl, _cat, default_ui in SL_SLIDER_DEFS:
        lp = lad_data.params.get(pid)
        if lp is None:
            continue
        ui_val = float(slider_ui_values.get(prop_name, default_ui))
        ui_val = max(0.0, min(100.0, ui_val))
        val_def = lp.value_default
        val_cur = lp.value_min + (ui_val / 100.0) * (lp.value_max - lp.value_min)
        # Snap exact default_ui to exact lp.value_default so rounded default_ui (e.g. 53) yields exact zero delta!
        if abs(ui_val - default_ui) < 1e-4:
            val_cur = val_def
        _accum_param(lp, val_cur, val_def)

    # Convert accumulated SL deltas into AtelierSL world-axis vectors
    mbone_scale_ws: dict[str, Vector] = {}
    for bname, s_sl in mbone_scale_delta_sl.items():
        d_ws = _sl_vec_to_ws_scale((s_sl.x, s_sl.y, s_sl.z))
        mbone_scale_ws[bname] = Vector((
            max(0.15, 1.0 + d_ws.x),
            max(0.15, 1.0 + d_ws.y),
            max(0.15, 1.0 + d_ws.z),
        ))

    mbone_offset_ws: dict[str, Vector] = {
        bname: _sl_vec_to_ws_pos((o_sl.x, o_sl.y, o_sl.z))
        for bname, o_sl in mbone_offset_delta_sl.items()
    }

    vol_rel_scale_ws: dict[str, Vector] = {}
    all_vols = set(vol_scale_def_sl.keys()) | set(vol_scale_cur_sl.keys())
    for vname in all_vols:
        base_sl = Vector(SL_COLLISION_VOLUMES[vname][0]) if vname in SL_COLLISION_VOLUMES else Vector((0.1, 0.1, 0.1))
        s_def_sl = base_sl + vol_scale_def_sl.get(vname, Vector((0, 0, 0)))
        s_cur_sl = base_sl + vol_scale_cur_sl.get(vname, Vector((0, 0, 0)))
        rel_sl = Vector((
            max(0.10, s_cur_sl.x / max(0.005, s_def_sl.x)),
            max(0.10, s_cur_sl.y / max(0.005, s_def_sl.y)),
            max(0.10, s_cur_sl.z / max(0.005, s_def_sl.z)),
        ))
        vol_rel_scale_ws[vname] = _sl_vec_to_ws_scale((rel_sl.x, rel_sl.y, rel_sl.z))

    vol_offset_ws: dict[str, Vector] = {
        vname: _sl_vec_to_ws_pos((p_sl.x, p_sl.y, p_sl.z))
        for vname, p_sl in vol_pos_delta_sl.items()
    }

    return mbone_scale_ws, mbone_offset_ws, vol_rel_scale_ws, vol_offset_ws


def _world_scale_to_bone_local(bone: bpy.types.Bone, target_ws: Vector) -> Vector:
    """Map an AtelierSL world-axis scale Vector((Sx, Sy, Sz)) into a Blender bone's local axes."""
    if bone.name in _ARM_LONGITUDINAL_BONES:
        # SL arm length is along world X in T-pose, which corresponds to the arm bone's longitudinal local Y axis
        # even when the kit is in A-Pose (45 deg)!
        return Vector((target_ws.y, target_ws.x, target_ws.z))

    rot = bone.matrix_local.to_3x3().normalized()
    out = []
    for axis_i in range(3):
        u = rot.col[axis_i]
        # Exact axis projection when aligned, smooth ellipsoid radius when tilted
        mag = math.sqrt((target_ws.x * u.x) ** 2 + (target_ws.y * u.y) ** 2 + (target_ws.z * u.z) ** 2)
        out.append(max(0.05, mag))
    return Vector((out[0], out[1], out[2]))


def apply_appearance_sliders(
    arm_obj: bpy.types.Object,
    slider_ui_values: dict[str, float],
    custom_lad_path: str = "",
) -> int:
    """Apply SL Appearance Sliders non-destructively to arm_obj's PoseBone locations & scales.

    Preserves existing PoseBone rotations so QA Test Poses (Walk, Sit, Leg Spread)
    compose seamlessly with live SL Appearance Slider previews.

    Returns:
        Number of pose bones with non-neutral slider transforms applied.
    """
    if arm_obj is None or arm_obj.type != 'ARMATURE' or arm_obj.pose is None:
        return 0

    lad_data = get_avatar_lad(custom_lad_path)
    mbone_scale_ws, mbone_offset_ws, vol_rel_scale_ws, vol_offset_ws = compute_slider_bone_deltas(
        slider_ui_values, lad_data
    )

    bones = arm_obj.data.bones
    pbones = arm_obj.pose.bones

    # Build topological root-to-leaf bone order so parent cumulative Blender scale is known
    order: list[bpy.types.Bone] = []
    visited: set[str] = set()

    def _visit(b: bpy.types.Bone):
        if b.name in visited:
            return
        if b.parent is not None:
            _visit(b.parent)
        visited.add(b.name)
        order.append(b)

    for b in bones:
        _visit(b)

    # Track each bone's resulting world-space scale (for exact parent-scale compensation)
    world_scale: dict[str, Vector] = {}
    affected = 0

    for b in order:
        pb = pbones.get(b.name)
        if pb is None:
            continue

        is_cv = is_sl_collision_volume(b.name)
        parent_ws = world_scale.get(b.parent.name, Vector((1.0, 1.0, 1.0))) if b.parent is not None else Vector((1.0, 1.0, 1.0))

        if is_cv:
            # Collision Volumes in SL inherit parent m-bone scale PLUS their own volume_morph scale
            own_vol = vol_rel_scale_ws.get(b.name, Vector((1.0, 1.0, 1.0)))
            target_ws = Vector((
                parent_ws.x * own_vol.x,
                parent_ws.y * own_vol.y,
                parent_ws.z * own_vol.z,
            ))
            offset_ws = vol_offset_ws.get(b.name, Vector((0.0, 0.0, 0.0)))
        else:
            # m-bones do NOT inherit parent m-bone scale (only child position moves with parent scale)
            target_ws = mbone_scale_ws.get(b.name, Vector((1.0, 1.0, 1.0)))
            offset_ws = mbone_offset_ws.get(b.name, Vector((0.0, 0.0, 0.0)))

        # Compute local pose scale compensating for Blender's inherit_scale when parent is scaled
        if b.parent is not None and b.inherit_scale != 'NONE':
            rel_ws = Vector((
                target_ws.x / max(0.05, parent_ws.x),
                target_ws.y / max(0.05, parent_ws.y),
                target_ws.z / max(0.05, parent_ws.z),
            ))
        else:
            rel_ws = target_ws

        local_scale = _world_scale_to_bone_local(b, rel_ws)
        pb.scale = local_scale
        world_scale[b.name] = target_ws

        # Convert world-space offset delta into bone-local translation
        if offset_ws.length > 1e-7:
            rot_inv = b.matrix_local.to_3x3().normalized().inverted()
            # Compensate parent scale on local offset so world offset matches exact meter delta
            if b.parent is not None and b.inherit_scale != 'NONE':
                comp_off = Vector((
                    offset_ws.x / max(0.05, parent_ws.x),
                    offset_ws.y / max(0.05, parent_ws.y),
                    offset_ws.z / max(0.05, parent_ws.z),
                ))
            else:
                comp_off = offset_ws
            pb.location = rot_inv @ comp_off
        else:
            pb.location = (0.0, 0.0, 0.0)

        if (
            abs(local_scale.x - 1.0) > 1e-4
            or abs(local_scale.y - 1.0) > 1e-4
            or abs(local_scale.z - 1.0) > 1e-4
            or offset_ws.length > 1e-6
        ):
            affected += 1

    arm_obj.update_tag()
    return affected


def reset_appearance_sliders_on_rig(arm_obj: bpy.types.Object) -> None:
    """Reset all PoseBone locations and scales back to neutral rest (preserving rotations)."""
    if arm_obj is None or arm_obj.type != 'ARMATURE' or arm_obj.pose is None:
        return
    for pb in arm_obj.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)
    arm_obj.update_tag()
