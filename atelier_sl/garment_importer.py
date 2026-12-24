# SPDX-License-Identifier: GPL-3.0-or-later
"""Garment mesh importer for Second Life workflows (Blender 5.2+ compatible).

Provides:
- Pure-Python Collada (.dae) 1.4.1 / 1.5 mesh importer (Blender 5.0+ removed
  native Collada support). Supports <instance_geometry> and rigged
  <instance_controller><skin> (extracting clean bind-pose mesh geometry while
  stripping skeletons/armatures/weights), multi-material faces, UVs, diffuse
  colors, and linked texture images.
- Unified wrappers around Blender 5.x native importers for Wavefront OBJ
  (.obj), FBX (.fbx), glTF / GLB (.glb/.gltf), STL (.stl), and PLY (.ply).
- Automatic post-import cleanup tailored for AtelierSL: strips foreign rigs,
  skeletons, empties, lights, cameras, Armature modifiers, and stale vertex
  groups; auto-corrects centimeter-scale (100x) cloth-sim exports; and bakes
  clean identity transforms ready for Garment Prep and Rigging.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET

import bmesh
import bpy
from mathutils import Matrix, Vector


SUPPORTED_FORMATS: dict[str, tuple[str, str]] = {
    "AUTO": ("All Supported Meshes", "*.dae;*.obj;*.fbx;*.glb;*.gltf;*.stl;*.ply"),
    "DAE": ("Collada (.dae)", "*.dae"),
    "OBJ": ("Wavefront OBJ (.obj)", "*.obj"),
    "FBX": ("FBX (.fbx)", "*.fbx"),
    "GLTF": ("glTF / GLB (.glb, .gltf)", "*.glb;*.gltf"),
    "STL": ("STL (.stl)", "*.stl"),
    "PLY": ("PLY (.ply)", "*.ply"),
}

_EXT_TO_FORMAT = {
    ".dae": "DAE",
    ".obj": "OBJ",
    ".fbx": "FBX",
    ".glb": "GLTF",
    ".gltf": "GLTF",
    ".stl": "STL",
    ".ply": "PLY",
}


@dataclass
class GarmentImportReport:
    filepath: str
    format_used: str
    imported_meshes: list[str]
    total_vertices: int
    total_faces: int
    stripped_objects: int
    stripped_armatures: int
    stripped_vertex_groups: int
    auto_scaled_cm: bool
    materials_created: int


# ---------------------------------------------------------------------------
# Pure-Python Collada (.dae) Mesh Importer (strips skeletons & skin weights)
# ---------------------------------------------------------------------------

def _tag(el: ET.Element) -> str:
    """Return local XML tag name without namespace URI."""
    t = el.tag
    return t.rsplit("}", 1)[-1] if "}" in t else t


def _find_child(parent: ET.Element, name: str) -> ET.Element | None:
    for ch in parent:
        if _tag(ch) == name:
            return ch
    return None


def _find_children(parent: ET.Element, name: str) -> list[ET.Element]:
    return [ch for ch in parent if _tag(ch) == name]


def _find_descendants(parent: ET.Element, name: str) -> list[ET.Element]:
    return [el for el in parent.iter() if _tag(el) == name]


def _parse_floats(text: str | None) -> list[float]:
    if not text:
        return []
    return [float(tok) for tok in text.split()]


def _parse_ints(text: str | None) -> list[int]:
    if not text:
        return []
    return [int(tok) for tok in text.split()]


def _matrix_from_floats(vals: list[float]) -> Matrix:
    """Build a 4x4 Blender Matrix from 16 Collada row-major floats."""
    if len(vals) != 16:
        return Matrix.Identity(4)
    return Matrix((
        (vals[0], vals[1], vals[2], vals[3]),
        (vals[4], vals[5], vals[6], vals[7]),
        (vals[8], vals[9], vals[10], vals[11]),
        (vals[12], vals[13], vals[14], vals[15]),
    ))


def _eval_node_local_matrix(node: ET.Element) -> Matrix:
    """Evaluate Collada <node> transform stack (<matrix>, <translate>, <rotate>, <scale>)."""
    mat = Matrix.Identity(4)
    for ch in node:
        t = _tag(ch)
        if t == "matrix":
            vals = _parse_floats(ch.text)
            if len(vals) == 16:
                mat = mat @ _matrix_from_floats(vals)
        elif t == "translate":
            vals = _parse_floats(ch.text)
            if len(vals) >= 3:
                mat = mat @ Matrix.Translation((vals[0], vals[1], vals[2]))
        elif t == "rotate":
            vals = _parse_floats(ch.text)
            if len(vals) >= 4:
                axis = Vector((vals[0], vals[1], vals[2]))
                if axis.length > 1e-8:
                    mat = mat @ Matrix.Rotation(math.radians(vals[3]), 4, axis.normalized())
        elif t == "scale":
            vals = _parse_floats(ch.text)
            if len(vals) >= 3:
                smat = Matrix.Identity(4)
                smat[0][0] = vals[0]
                smat[1][1] = vals[1]
                smat[2][2] = vals[2]
                mat = mat @ smat
    return mat


def _resolve_image_path(uri: str, dae_dir: str) -> str | None:
    """Resolve a Collada <init_from> image URI to an existing local file path if possible."""
    raw = (uri or "").strip()
    if not raw:
        return None
    if raw.startswith("file://"):
        parsed = urlparse(raw)
        path = unquote(parsed.path)
        # Strip leading slash before Windows drive letter (e.g. /C:/foo -> C:/foo)
        if len(path) >= 3 and path[0] == "/" and path[2] == ":":
            path = path[1:]
        if os.path.isfile(path):
            return path
        raw = os.path.basename(path)
    else:
        raw = unquote(raw)
        if os.path.isfile(raw):
            return raw

    cand = os.path.normpath(os.path.join(dae_dir, raw))
    if os.path.isfile(cand):
        return cand
    cand_base = os.path.join(dae_dir, os.path.basename(raw))
    if os.path.isfile(cand_base):
        return cand_base
    return None


def _parse_dae_materials(root: ET.Element, dae_dir: str) -> dict[str, bpy.types.Material]:
    """Parse <library_images>, <library_effects>, and <library_materials> into Blender Materials."""
    # 1. Images: id -> resolved filepath
    images: dict[str, str | None] = {}
    for lib_img in _find_children(root, "library_images"):
        for img in _find_children(lib_img, "image"):
            iid = img.attrib.get("id", "")
            init_from = _find_child(img, "init_from")
            if iid and init_from is not None and init_from.text:
                images[iid] = _resolve_image_path(init_from.text, dae_dir)

    # 2. Effects: id -> (rgba_tuple | None, image_path | None)
    effects: dict[str, tuple[tuple[float, float, float, float] | None, str | None]] = {}
    for lib_eff in _find_children(root, "library_effects"):
        for eff in _find_children(lib_eff, "effect"):
            eid = eff.attrib.get("id", "")
            if not eid:
                continue
            surfaces: dict[str, str] = {}
            samplers: dict[str, str] = {}
            for np in _find_descendants(eff, "newparam"):
                sid = np.attrib.get("sid", "")
                if not sid:
                    continue
                surf = _find_child(np, "surface")
                if surf is not None:
                    ini = _find_child(surf, "init_from")
                    if ini is not None and ini.text:
                        surfaces[sid] = ini.text.strip()
                samp = _find_child(np, "sampler2D")
                if samp is not None:
                    src = _find_child(samp, "source")
                    if src is not None and src.text:
                        samplers[sid] = src.text.strip()

            diff_rgba = None
            diff_img = None
            for diff in _find_descendants(eff, "diffuse"):
                col_el = _find_child(diff, "color")
                if col_el is not None:
                    vals = _parse_floats(col_el.text)
                    if len(vals) >= 3:
                        diff_rgba = (vals[0], vals[1], vals[2], vals[3] if len(vals) >= 4 else 1.0)
                tex_el = _find_child(diff, "texture")
                if tex_el is not None:
                    tex_ref = tex_el.attrib.get("texture", "")
                    img_id = surfaces.get(samplers.get(tex_ref, ""), tex_ref)
                    diff_img = images.get(img_id)
                if diff_rgba is not None or diff_img is not None:
                    break

            effects[eid] = (diff_rgba, diff_img)

    # 3. Materials: id -> Blender Material
    mat_map: dict[str, bpy.types.Material] = {}
    for lib_mat in _find_children(root, "library_materials"):
        for mat_el in _find_children(lib_mat, "material"):
            mid = mat_el.attrib.get("id", "")
            mname = mat_el.attrib.get("name") or mid or "Collada_Material"
            if not mid:
                continue
            inst_eff = _find_child(mat_el, "instance_effect")
            eff_id = inst_eff.attrib.get("url", "").lstrip("#") if inst_eff is not None else ""
            diff_rgba, diff_img = effects.get(eff_id, (None, None))

            bmat = bpy.data.materials.new(name=mname)
            bmat.use_nodes = True
            nt = bmat.node_tree
            bsdf = next((n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'), None)
            if bsdf is not None:
                if diff_rgba is not None:
                    bsdf.inputs["Base Color"].default_value = diff_rgba
                if diff_img is not None and os.path.isfile(diff_img):
                    try:
                        img_db = bpy.data.images.load(diff_img, check_existing=True)
                        tex_node = nt.nodes.new(type='ShaderNodeTexImage')
                        tex_node.image = img_db
                        tex_node.location = (-320, 260)
                        nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
                    except Exception:
                        pass
            mat_map[mid] = bmat

    return mat_map


def _parse_geometry_sources(mesh_el: ET.Element) -> dict[str, tuple[list[float], int]]:
    """Parse <source> float arrays inside a Collada <mesh> element -> {id: (floats, stride)}."""
    sources: dict[str, tuple[list[float], int]] = {}
    for src in _find_children(mesh_el, "source"):
        sid = src.attrib.get("id", "")
        if not sid:
            continue
        fa = _find_child(src, "float_array")
        if fa is None:
            continue
        vals = _parse_floats(fa.text)
        stride = 3
        tc = _find_child(src, "technique_common")
        if tc is not None:
            acc = _find_child(tc, "accessor")
            if acc is not None and "stride" in acc.attrib:
                try:
                    stride = max(1, int(acc.attrib["stride"]))
                except ValueError:
                    stride = 3
        sources[sid] = (vals, stride)
    return sources


def _build_mesh_from_dae_geometry(
    geom_el: ET.Element,
    obj_name: str,
    world_mat: Matrix,
    symbol_to_mat_id: dict[str, str],
    mat_map: dict[str, bpy.types.Material],
) -> tuple[bpy.types.Object | None, int]:
    """Convert a Collada <geometry> into a Blender MESH object with UVs & materials."""
    mesh_el = _find_child(geom_el, "mesh")
    if mesh_el is None:
        return None, 0

    sources = _parse_geometry_sources(mesh_el)

    # Parse <vertices> mapping (always includes POSITION, may also include TEXCOORD/NORMAL)
    verts_el = _find_child(mesh_el, "vertices")
    if verts_el is None:
        return None, 0
    verts_id = verts_el.attrib.get("id", "")
    pos_src_id = ""
    vert_extra_uv: list[tuple[str, str]] = []  # (set_key, src_id)
    for inp in _find_children(verts_el, "input"):
        sem = inp.attrib.get("semantic", "")
        src = inp.attrib.get("source", "").lstrip("#")
        if sem == "POSITION":
            pos_src_id = src
        elif sem == "TEXCOORD":
            vert_extra_uv.append((inp.attrib.get("set", "0"), src))

    if pos_src_id not in sources:
        return None, 0
    pos_floats, pos_stride = sources[pos_src_id]
    n_pos = len(pos_floats) // pos_stride
    if n_pos == 0:
        return None, 0

    # Collect primitive batches (<triangles>, <polylist>, <polygons>)
    prim_tags = ("triangles", "polylist", "polygons")
    prim_els = [ch for ch in mesh_el if _tag(ch) in prim_tags]
    if not prim_els:
        return None, 0

    # Transform vertex positions directly into Blender Z-up meter space
    flip_winding = world_mat.determinant() < 0.0
    bm = bmesh.new()
    bm_verts = []
    for i in range(n_pos):
        base = i * pos_stride
        p = Vector((
            pos_floats[base],
            pos_floats[base + 1] if pos_stride > 1 else 0.0,
            pos_floats[base + 2] if pos_stride > 2 else 0.0,
        ))
        bm_verts.append(bm.verts.new(world_mat @ p))
    bm.verts.ensure_lookup_table()

    # Track material slots and UV layers created on demand
    mat_slots: list[bpy.types.Material] = []
    mat_slot_lookup: dict[str, int] = {}
    uv_layers: dict[str, object] = {}
    extra_mats_created = 0

    def _get_uv_layer(set_key: str):
        if set_key not in uv_layers:
            lname = "UVMap" if not uv_layers else f"UVMap_{set_key}"
            uv_layers[set_key] = bm.loops.layers.uv.new(lname)
        return uv_layers[set_key]

    def _get_mat_slot(mat_symbol: str) -> int:
        nonlocal extra_mats_created
        if not mat_symbol:
            return -1
        if mat_symbol in mat_slot_lookup:
            return mat_slot_lookup[mat_symbol]
        target_id = symbol_to_mat_id.get(mat_symbol, mat_symbol)
        bmat = mat_map.get(target_id)
        if bmat is None:
            bmat = bpy.data.materials.new(name=mat_symbol)
            bmat.use_nodes = True
            mat_map[target_id] = bmat
            extra_mats_created += 1
        slot_idx = len(mat_slots)
        mat_slots.append(bmat)
        mat_slot_lookup[mat_symbol] = slot_idx
        return slot_idx

    faces_created = 0
    for prim in prim_els:
        ptag = _tag(prim)
        inputs = _find_children(prim, "input")
        if not inputs:
            continue

        vertex_offset = None
        uv_inputs: list[tuple[str, int, str]] = []  # (set_key, offset, src_id)
        max_offset = 0
        for inp in inputs:
            sem = inp.attrib.get("semantic", "")
            off = int(inp.attrib.get("offset", "0"))
            src = inp.attrib.get("source", "").lstrip("#")
            max_offset = max(max_offset, off)
            if sem == "VERTEX" and (src == verts_id or vertex_offset is None):
                vertex_offset = off
            elif sem == "TEXCOORD" and src in sources:
                uv_inputs.append((inp.attrib.get("set", "0"), off, src))

        if vertex_offset is None:
            continue
        stride = max_offset + 1
        mat_idx = _get_mat_slot(prim.attrib.get("material", ""))

        # Extract list of polygons as slices of raw index lists
        poly_chunks: list[list[int]] = []
        if ptag == "triangles":
            p_el = _find_child(prim, "p")
            idx_vals = _parse_ints(p_el.text if p_el is not None else "")
            step = 3 * stride
            for start in range(0, len(idx_vals) - step + 1, step):
                poly_chunks.append(idx_vals[start:start + step])
        elif ptag == "polylist":
            vc_el = _find_child(prim, "vcount")
            p_el = _find_child(prim, "p")
            vcounts = _parse_ints(vc_el.text if vc_el is not None else "")
            idx_vals = _parse_ints(p_el.text if p_el is not None else "")
            cursor = 0
            for vc in vcounts:
                span = vc * stride
                if vc >= 3 and cursor + span <= len(idx_vals):
                    poly_chunks.append(idx_vals[cursor:cursor + span])
                cursor += span
        elif ptag == "polygons":
            for p_el in _find_children(prim, "p"):
                idx_vals = _parse_ints(p_el.text)
                if len(idx_vals) >= 3 * stride:
                    poly_chunks.append(idx_vals)

        for chunk in poly_chunks:
            vc = len(chunk) // stride
            if vc < 3:
                continue
            v_indices = [chunk[k * stride + vertex_offset] for k in range(vc)]
            if any(vi < 0 or vi >= n_pos for vi in v_indices):
                continue

            # Deduplicate consecutive identical vertex indices (degenerate edges)
            order = list(range(vc))
            if flip_winding:
                order.reverse()

            clean_order: list[int] = []
            seen_vi: set[int] = set()
            for k in order:
                vi = v_indices[k]
                if vi not in seen_vi:
                    seen_vi.add(vi)
                    clean_order.append(k)
            if len(clean_order) < 3:
                continue

            fverts = [bm_verts[v_indices[k]] for k in clean_order]
            try:
                face = bm.faces.new(fverts)
            except ValueError:
                # Duplicate face on same verts (common in double-sided SL DAEs): clone verts so geometry isn't dropped
                dup_verts = [bm.verts.new(v.co) for v in fverts]
                try:
                    face = bm.faces.new(dup_verts)
                except ValueError:
                    continue

            face.smooth = True
            if mat_idx >= 0:
                face.material_index = mat_idx
            faces_created += 1

            # Assign per-loop UVs from primitive TEXCOORD inputs
            for set_key, uv_off, uv_src_id in uv_inputs:
                uv_floats, uv_stride = sources[uv_src_id]
                n_uv = len(uv_floats) // uv_stride
                layer = _get_uv_layer(set_key)
                for loop, k in zip(face.loops, clean_order):
                    ui = chunk[k * stride + uv_off]
                    if 0 <= ui < n_uv:
                        ub = ui * uv_stride
                        loop[layer].uv = (
                            uv_floats[ub],
                            uv_floats[ub + 1] if uv_stride > 1 else 0.0,
                        )
            # Also support TEXCOORD declared on <vertices>
            if not uv_inputs and vert_extra_uv:
                for set_key, uv_src_id in vert_extra_uv:
                    if uv_src_id not in sources:
                        continue
                    uv_floats, uv_stride = sources[uv_src_id]
                    n_uv = len(uv_floats) // uv_stride
                    layer = _get_uv_layer(set_key)
                    for loop, k in zip(face.loops, clean_order):
                        ui = v_indices[k]
                        if 0 <= ui < n_uv:
                            ub = ui * uv_stride
                            loop[layer].uv = (
                                uv_floats[ub],
                                uv_floats[ub + 1] if uv_stride > 1 else 0.0,
                            )

    if faces_created == 0:
        bm.free()
        return None, extra_mats_created

    me = bpy.data.meshes.new(name=obj_name)
    bm.to_mesh(me)
    bm.free()
    for bmat in mat_slots:
        me.materials.append(bmat)
    me.update()

    obj = bpy.data.objects.new(name=obj_name, object_data=me)
    bpy.context.collection.objects.link(obj)
    return obj, extra_mats_created


def import_dae_meshes(
    filepath: str,
    context: bpy.types.Context | None = None,
) -> tuple[list[bpy.types.Object], int]:
    """Pure-Python Collada (.dae) mesh importer for Blender 5.2+.

    Imports static (<instance_geometry>) and rigged (<instance_controller><skin>)
    mesh geometry in bind pose while stripping all skeletons, joints, and skin
    weights. Preserves UVs, multi-material faces, diffuse colors, and linked
    diffuse textures.
    """
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"Collada file not found: {filepath}")

    tree = ET.parse(filepath)
    root = tree.getroot()
    dae_dir = os.path.dirname(os.path.abspath(filepath))

    # 1. Asset metadata: unit meter scale + up_axis conversion to Blender Z-up
    unit_scale = 1.0
    up_axis = "Z_UP"
    asset_el = _find_child(root, "asset")
    if asset_el is not None:
        unit_el = _find_child(asset_el, "unit")
        if unit_el is not None and "meter" in unit_el.attrib:
            try:
                unit_scale = float(unit_el.attrib["meter"])
            except ValueError:
                unit_scale = 1.0
        up_el = _find_child(asset_el, "up_axis")
        if up_el is not None and up_el.text:
            up_axis = up_el.text.strip().upper()

    unit_mat = Matrix.Scale(unit_scale, 4)
    if up_axis == "Y_UP":
        axis_mat = Matrix.Rotation(math.pi * 0.5, 4, 'X')
    elif up_axis == "X_UP":
        axis_mat = Matrix.Rotation(-math.pi * 0.5, 4, 'Y')
    else:
        axis_mat = Matrix.Identity(4)
    root_conv = axis_mat @ unit_mat

    # 2. Index geometries, controllers (skins), and materials
    geometries: dict[str, ET.Element] = {}
    for lib_geo in _find_children(root, "library_geometries"):
        for geo in _find_children(lib_geo, "geometry"):
            gid = geo.attrib.get("id", "")
            if gid:
                geometries[gid] = geo

    # Map controller id -> (geometry_id, bind_shape_matrix)
    controllers: dict[str, tuple[str, Matrix]] = {}
    for lib_ctrl in _find_children(root, "library_controllers"):
        for ctrl in _find_children(lib_ctrl, "controller"):
            cid = ctrl.attrib.get("id", "")
            if not cid:
                continue
            skin = _find_child(ctrl, "skin")
            if skin is not None:
                src_gid = skin.attrib.get("source", "").lstrip("#")
                bsm_el = _find_child(skin, "bind_shape_matrix")
                bsm = _matrix_from_floats(_parse_floats(bsm_el.text)) if bsm_el is not None else Matrix.Identity(4)
                controllers[cid] = (src_gid, bsm)
            else:
                morph = _find_child(ctrl, "morph")
                if morph is not None:
                    src_gid = morph.attrib.get("source", "").lstrip("#")
                    controllers[cid] = (src_gid, Matrix.Identity(4))

    mat_map = _parse_dae_materials(root, dae_dir)
    created_mats = len(mat_map)

    def _extract_symbol_bindings(inst_el: ET.Element) -> dict[str, str]:
        sym_map: dict[str, str] = {}
        bm_el = _find_child(inst_el, "bind_material")
        if bm_el is None:
            return sym_map
        for im in _find_descendants(bm_el, "instance_material"):
            sym = im.attrib.get("symbol", "")
            tgt = im.attrib.get("target", "").lstrip("#")
            if sym and tgt:
                sym_map[sym] = tgt
        return sym_map

    # 3. Traverse visual scene hierarchy for mesh instances (skipping JOINT nodes)
    # List of (name, geom_id, world_mat, symbol_map)
    instances: list[tuple[str, str, Matrix, dict[str, str]]] = []

    def _walk_node(node: ET.Element, parent_mat: Matrix):
        node_type = node.attrib.get("type", "NODE").upper()
        local_mat = _eval_node_local_matrix(node)
        world_mat = parent_mat @ local_mat
        nname = node.attrib.get("name") or node.attrib.get("id") or ""

        if node_type != "JOINT":
            for ig in _find_children(node, "instance_geometry"):
                gid = ig.attrib.get("url", "").lstrip("#")
                if gid in geometries:
                    gname = nname or geometries[gid].attrib.get("name") or gid
                    instances.append((gname, gid, world_mat, _extract_symbol_bindings(ig)))

            for ic in _find_children(node, "instance_controller"):
                cid = ic.attrib.get("url", "").lstrip("#")
                if cid in controllers:
                    gid, bsm = controllers[cid]
                    if gid in geometries:
                        gname = nname or geometries[gid].attrib.get("name") or gid
                        instances.append((gname, gid, world_mat @ bsm, _extract_symbol_bindings(ic)))

        for child in _find_children(node, "node"):
            _walk_node(child, world_mat)

    for lib_vs in _find_children(root, "library_visual_scenes"):
        for vs in _find_children(lib_vs, "visual_scene"):
            for top_node in _find_children(vs, "node"):
                _walk_node(top_node, Matrix.Identity(4))

    # Fallback: if file had geometries without visual_scene instances, import all geometries directly
    if not instances:
        for gid, geo in geometries.items():
            gname = geo.attrib.get("name") or gid or os.path.splitext(os.path.basename(filepath))[0]
            instances.append((gname, gid, Matrix.Identity(4), {}))

    imported_objs: list[bpy.types.Object] = []
    for inst_name, gid, inst_mat, sym_map in instances:
        obj, extra_m = _build_mesh_from_dae_geometry(
            geometries[gid],
            inst_name,
            root_conv @ inst_mat,
            sym_map,
            mat_map,
        )
        created_mats += extra_m
        if obj is not None:
            imported_objs.append(obj)

    # Purge any parsed materials that ended up unused by all imported meshes
    for bmat in list(mat_map.values()):
        if bmat.users == 0:
            bpy.data.materials.remove(bmat)
            created_mats = max(0, created_mats - 1)

    return imported_objs, created_mats


# ---------------------------------------------------------------------------
# Unified Garment Mesh Importer + Rig/Skeleton Stripping & Normalization
# ---------------------------------------------------------------------------

def import_garment_mesh(
    filepath: str,
    context: bpy.types.Context | None = None,
    strip_rig: bool = True,
    auto_fix_cm_scale: bool = True,
    apply_transforms: bool = True,
) -> GarmentImportReport:
    """Import a garment mesh (.dae, .obj, .fbx, .glb/.gltf, .stl, .ply) ready for AtelierSL.

    Automatically strips foreign rigs, skeletons, empties, cameras, lights,
    Armature modifiers, and stale vertex groups when strip_rig=True; fixes
    100x centimeter-scale cloth-sim exports when auto_fix_cm_scale=True; and
    applies world transforms cleanly.
    """
    ctx = context or bpy.context
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"Mesh file not found: {filepath}")

    ext = os.path.splitext(filepath)[1].lower()
    fmt = _EXT_TO_FORMAT.get(ext)
    if fmt is None:
        raise ValueError(
            f"Unsupported mesh format '{ext}'. Supported: {', '.join(sorted(_EXT_TO_FORMAT.keys()))}"
        )

    # Ensure Object Mode before importing
    if ctx.mode != 'OBJECT':
        try:
            bpy.ops.object.mode_set(mode='OBJECT')
        except Exception:
            pass

    before_objs = set(bpy.data.objects)
    before_arms = set(bpy.data.armatures)
    before_mats = set(bpy.data.materials)

    dae_mats = 0
    if fmt == "DAE":
        _objs, dae_mats = import_dae_meshes(filepath, context=ctx)
    elif fmt == "OBJ":
        bpy.ops.wm.obj_import(filepath=filepath)
    elif fmt == "FBX":
        if hasattr(bpy.ops.wm, "fbx_import"):
            bpy.ops.wm.fbx_import(filepath=filepath)
        else:
            bpy.ops.import_scene.fbx(filepath=filepath)
    elif fmt == "GLTF":
        bpy.ops.import_scene.gltf(filepath=filepath)
    elif fmt == "STL":
        bpy.ops.wm.stl_import(filepath=filepath)
    elif fmt == "PLY":
        bpy.ops.wm.ply_import(filepath=filepath)

    ctx.view_layer.update()
    new_objs = [o for o in bpy.data.objects if o not in before_objs]
    new_non_meshes = [o for o in new_objs if o.type != 'MESH']

    # Identify helper custom-bone-shape meshes created by glTF/FBX rig importers (e.g. Icosphere in glTF_not_exported)
    bone_shape_meshes: set[bpy.types.Object] = set()
    for o in new_non_meshes:
        if o.type == 'ARMATURE' and o.pose is not None:
            for pb in o.pose.bones:
                if pb.custom_shape is not None and pb.custom_shape in new_objs:
                    bone_shape_meshes.add(pb.custom_shape)

    view_objs = set(ctx.view_layer.objects)
    new_meshes = [
        o for o in new_objs
        if o.type == 'MESH' and o not in bone_shape_meshes and o in view_objs
    ]
    # Include unlinked/hidden helper meshes in cleanup list when stripping rigs
    helper_meshes = [o for o in new_objs if o.type == 'MESH' and o not in new_meshes]

    if not new_meshes:
        # Clean up any stray non-mesh objects imported from an empty file
        for o in new_non_meshes + helper_meshes:
            bpy.data.objects.remove(o, do_unlink=True)
        raise RuntimeError(f"No mesh geometry was found in '{os.path.basename(filepath)}'.")

    # 1. Capture evaluated world matrices before removing parent armatures/empties
    mesh_world_mats = {o: o.matrix_world.copy() for o in new_meshes}

    stripped_objects = 0
    stripped_armatures = 0
    stripped_vgroups = 0

    if strip_rig:
        for o in new_meshes:
            wmat = mesh_world_mats[o]
            o.parent = None
            o.matrix_parent_inverse.identity()
            o.matrix_world = wmat

            # Remove Armature modifiers
            for mod in list(o.modifiers):
                if mod.type == 'ARMATURE':
                    o.modifiers.remove(mod)

            # Strip stale foreign rig vertex groups
            if len(o.vertex_groups) > 0:
                stripped_vgroups += len(o.vertex_groups)
                o.vertex_groups.clear()

        # Remove imported armatures, empties, lights, cameras, and rig bone-shape helper meshes
        for o in new_non_meshes + helper_meshes:
            if o.type == 'ARMATURE':
                stripped_armatures += 1
            bpy.data.objects.remove(o, do_unlink=True)
            stripped_objects += 1

        # Clean up empty helper collections (such as glTF_not_exported) and orphaned armature data-blocks
        for coll in list(bpy.data.collections):
            if coll.name.startswith("glTF_not_exported") and len(coll.objects) == 0 and len(coll.children) == 0:
                bpy.data.collections.remove(coll)
        for arm_db in list(bpy.data.armatures):
            if arm_db not in before_arms and arm_db.users == 0:
                bpy.data.armatures.remove(arm_db)

    ctx.view_layer.update()

    # 2. Check combined world bounding box for 100x centimeter-scale cloth-sim exports
    auto_scaled_cm = False
    if auto_fix_cm_scale:
        min_x = min_y = min_z = float("inf")
        max_x = max_y = max_z = float("-inf")
        for o in new_meshes:
            for c in o.bound_box:
                p = o.matrix_world @ Vector(c)
                min_x = min(min_x, p.x); max_x = max(max_x, p.x)
                min_y = min(min_y, p.y); max_y = max(max_y, p.y)
                min_z = min(min_z, p.z); max_z = max(max_z, p.z)
        max_dim = max(max_x - min_x, max_y - min_y, max_z - min_z)
        if max_dim > 8.0:
            scale_mat = Matrix.Scale(0.01, 4)
            for o in new_meshes:
                o.matrix_world = scale_mat @ o.matrix_world
            auto_scaled_cm = True

    # 3. Bake world transforms cleanly into mesh data so SL Pre-Flight sees identity transforms
    if apply_transforms:
        for o in new_meshes:
            wmat = o.matrix_world.copy()
            if wmat != Matrix.Identity(4):
                # Make single-user mesh data before mutating vertices
                if o.data.users > 1:
                    o.data = o.data.copy()
                o.data.transform(wmat)
                if wmat.determinant() < 0.0:
                    bm = bmesh.new()
                    bm.from_mesh(o.data)
                    bmesh.ops.reverse_faces(bm, faces=bm.faces)
                    bm.to_mesh(o.data)
                    bm.free()
                o.matrix_world.identity()
                o.data.update()

    # 4. Select & activate the imported garment mesh(es)
    for o in ctx.selected_objects:
        o.select_set(False)
    for o in new_meshes:
        o.select_set(True)
    ctx.view_layer.objects.active = new_meshes[0]
    ctx.view_layer.update()

    total_verts = sum(len(o.data.vertices) for o in new_meshes)
    total_faces = sum(len(o.data.polygons) for o in new_meshes)
    new_mats_count = dae_mats if fmt == "DAE" else len([m for m in bpy.data.materials if m not in before_mats])

    return GarmentImportReport(
        filepath=filepath,
        format_used=fmt,
        imported_meshes=[o.name for o in new_meshes],
        total_vertices=total_verts,
        total_faces=total_faces,
        stripped_objects=stripped_objects,
        stripped_armatures=stripped_armatures,
        stripped_vertex_groups=stripped_vgroups,
        auto_scaled_cm=auto_scaled_cm,
        materials_created=new_mats_count,
    )
