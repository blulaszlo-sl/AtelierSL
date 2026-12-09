# SPDX-License-Identifier: GPL-3.0-or-later
"""Local Normalized Body Library and Free Starter Body (Ruth2/Roth2) Manager.

Lets creators normalize a proprietary vendor dev kit (or free Ruth2/Roth2 zip)
once, save the clean deform-only SL rig and body meshes to a compressed local
library (.blend + .json metadata), and spawn any body into future projects in
a single click.

Zero proprietary meshes are ever bundled with AtelierSL; the library lives
strictly in the user's local Blender datafiles folder (or a custom directory).
"""

from __future__ import annotations

import datetime
import json
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass, field

import bpy

from .kit_importer import KitImportReport, import_and_normalize_kit
from .pose_tools import detect_current_pose

# Known canonical skeleton-bearing .blend paths inside upstream Ruth2 / Roth2 GitHub ZIPs
STARTER_ZIP_TARGETS = {
    "ruth2": (
        "Ruth2_v4/Ruth2v4Dev_PartialLindenSkeleton.blend",
        "Ruth2_v3/ru2_DevKit_v3.blend",
    ),
    "roth2": (
        "Mesh/Roth2V2DevWithArmature.blend",
        "Roth2V2DevWithArmature.blend",
    ),
}


@dataclass
class LibraryKitEntry:
    slug: str
    kit_name: str
    blend_path: str
    meta_path: str
    pose: str
    bone_count: int
    mesh_count: int
    source_file: str
    saved_at: str
    is_starter: bool = False
    mesh_names: list[str] = field(default_factory=list)


def get_default_library_dir() -> str:
    """Return the default user-local AtelierSL body library directory (created if missing)."""
    lib_dir = bpy.utils.user_resource('DATAFILES', path=os.path.join("atelier_sl", "library"), create=True)
    os.makedirs(lib_dir, exist_ok=True)
    return lib_dir


def _slugify(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip()).strip("_").lower()
    return slug or "sl_body_kit"


def _collect_kit_objects(arm_obj: bpy.types.Object) -> list[bpy.types.Object]:
    """Collect the normalized SL armature and all its rigged child meshes."""
    objs = [arm_obj]
    for obj in bpy.data.objects:
        if obj.type != 'MESH':
            continue
        if obj.parent == arm_obj or any(
            m.type == 'ARMATURE' and m.object == arm_obj for m in obj.modifiers
        ):
            objs.append(obj)
    return objs


def save_kit_to_library(
    arm_obj: bpy.types.Object,
    kit_name: str | None = None,
    library_dir: str | None = None,
    is_starter: bool = False,
) -> LibraryKitEntry:
    """Save a normalized AtelierSL armature and its body meshes to the local library."""
    if arm_obj is None or arm_obj.type != 'ARMATURE':
        raise ValueError("Target must be a normalized AtelierSL ARMATURE object.")

    lib_dir = library_dir or get_default_library_dir()
    os.makedirs(lib_dir, exist_ok=True)

    meta = {}
    if "atelier_kit_meta" in arm_obj:
        try:
            meta = json.loads(arm_obj["atelier_kit_meta"])
        except Exception:
            meta = {}

    resolved_name = (kit_name or meta.get("kit_name") or arm_obj.name).strip()
    slug = _slugify(resolved_name)
    blend_path = os.path.join(lib_dir, f"{slug}.blend")
    meta_path = os.path.join(lib_dir, f"{slug}.json")

    kit_objects = _collect_kit_objects(arm_obj)
    mesh_objs = [o for o in kit_objects if o.type == 'MESH']

    # Build minimal self-contained datablock set for bpy.data.libraries.write
    datablocks: set = set(kit_objects)
    datablocks.add(arm_obj.data)
    for m in mesh_objs:
        if m.data is not None:
            datablocks.add(m.data)
            for mat in m.data.materials:
                if mat is not None:
                    datablocks.add(mat)

    bpy.data.libraries.write(blend_path, datablocks, fake_user=False, compress=True)

    current_pose = detect_current_pose(arm_obj)
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry_data = {
        "slug": slug,
        "kit_name": resolved_name,
        "pose": current_pose,
        "bone_count": len(arm_obj.data.bones),
        "mesh_count": len(mesh_objs),
        "mesh_names": [m.name for m in mesh_objs],
        "source_file": meta.get("source_file", ""),
        "saved_at": now_iso,
        "is_starter": bool(is_starter),
    }
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(entry_data, fh, indent=2)

    return LibraryKitEntry(
        slug=slug,
        kit_name=resolved_name,
        blend_path=blend_path,
        meta_path=meta_path,
        pose=current_pose,
        bone_count=entry_data["bone_count"],
        mesh_count=entry_data["mesh_count"],
        source_file=entry_data["source_file"],
        saved_at=now_iso,
        is_starter=bool(is_starter),
        mesh_names=entry_data["mesh_names"],
    )


def list_library_kits(library_dir: str | None = None) -> list[LibraryKitEntry]:
    """List all saved normalized kits in the local library directory."""
    lib_dir = library_dir or get_default_library_dir()
    if not os.path.isdir(lib_dir):
        return []

    entries: list[LibraryKitEntry] = []
    for fname in sorted(os.listdir(lib_dir)):
        if not fname.endswith(".json"):
            continue
        meta_path = os.path.join(lib_dir, fname)
        slug = os.path.splitext(fname)[0]
        blend_path = os.path.join(lib_dir, f"{slug}.blend")
        if not os.path.isfile(blend_path):
            continue
        try:
            with open(meta_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            entries.append(LibraryKitEntry(
                slug=data.get("slug", slug),
                kit_name=data.get("kit_name", slug),
                blend_path=blend_path,
                meta_path=meta_path,
                pose=data.get("pose", "UNKNOWN"),
                bone_count=int(data.get("bone_count", 0)),
                mesh_count=int(data.get("mesh_count", 0)),
                source_file=data.get("source_file", ""),
                saved_at=data.get("saved_at", ""),
                is_starter=bool(data.get("is_starter", False)),
                mesh_names=list(data.get("mesh_names", [])),
            ))
        except Exception:
            continue
    return entries


def spawn_kit_from_library(
    slug: str,
    context: bpy.types.Context | None = None,
    library_dir: str | None = None,
) -> tuple[bpy.types.Object, list[bpy.types.Object]]:
    """Append a saved normalized kit from the local library into the current scene."""
    if context is None:
        context = bpy.context
    lib_dir = library_dir or get_default_library_dir()
    blend_path = os.path.join(lib_dir, f"{slug}.blend")
    meta_path = os.path.join(lib_dir, f"{slug}.json")
    if not os.path.isfile(blend_path):
        raise FileNotFoundError(f"Library kit '{slug}' not found at {blend_path}")

    kit_name = slug
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as fh:
                kit_name = json.load(fh).get("kit_name", slug)
        except Exception:
            pass

    with bpy.data.libraries.load(blend_path, link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)

    loaded = [o for o in data_to.objects if o is not None]
    arm_obj = next((o for o in loaded if o.type == 'ARMATURE'), None)
    if arm_obj is None:
        raise ValueError(f"Saved library file '{blend_path}' contains no SL armature.")

    coll = bpy.data.collections.new(f"AtelierSL: {kit_name}")
    context.scene.collection.children.link(coll)

    meshes = []
    for obj in loaded:
        coll.objects.link(obj)
        if obj.type == 'MESH':
            meshes.append(obj)

    # Select spawned armature for immediate UI inspection
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in context.selected_objects:
        o.select_set(False)
    arm_obj.select_set(True)
    context.view_layer.objects.active = arm_obj

    return arm_obj, meshes


def delete_library_kit(slug: str, library_dir: str | None = None) -> bool:
    """Delete a saved normalized kit (.blend and .json) from the local library."""
    lib_dir = library_dir or get_default_library_dir()
    removed = False
    for ext in (".blend", ".json"):
        p = os.path.join(lib_dir, f"{slug}{ext}")
        if os.path.isfile(p):
            os.remove(p)
            removed = True
    return removed


def import_starter_zip(
    zip_path: str,
    context: bpy.types.Context | None = None,
    save_to_lib: bool = True,
    library_dir: str | None = None,
) -> tuple[bpy.types.Object, KitImportReport, LibraryKitEntry | None]:
    """Import a free Ruth2-master.zip or Roth2-master.zip directly without manual extraction.

    Auto-detects the canonical skeleton-bearing .blend inside the zip, normalizes
    it into the scene, and optionally saves it to the local Body Library.
    """
    if not os.path.isfile(zip_path):
        raise FileNotFoundError(f"Starter body ZIP not found: {zip_path}")

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        chosen_member = None
        kit_label = None

        # Check Ruth2 and Roth2 canonical targets first
        for kind, candidates in STARTER_ZIP_TARGETS.items():
            for cand in candidates:
                match = next((n for n in names if n.replace("\\", "/").endswith(cand)), None)
                if match is not None:
                    chosen_member = match
                    kit_label = "Ruth2 (Starter Female)" if kind == "ruth2" else "Roth2 (Starter Male)"
                    break
            if chosen_member is not None:
                break

        if chosen_member is None:
            raise ValueError(
                f"Could not locate a known Ruth2 or Roth2 skeleton .blend inside '{os.path.basename(zip_path)}'."
            )

        with tempfile.TemporaryDirectory(prefix="ateliersl_starter_") as tmpdir:
            extracted_path = os.path.join(tmpdir, os.path.basename(chosen_member))
            with open(extracted_path, "wb") as out_f:
                out_f.write(zf.read(chosen_member))

            arm_obj, report = import_and_normalize_kit(
                filepath=extracted_path,
                context=context,
                kit_name=kit_label,
            )

    lib_entry = None
    if save_to_lib:
        lib_entry = save_kit_to_library(
            arm_obj,
            kit_name=kit_label,
            library_dir=library_dir,
            is_starter=True,
        )

    return arm_obj, report, lib_entry
