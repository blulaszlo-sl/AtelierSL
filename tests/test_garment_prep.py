# SPDX-License-Identifier: GPL-3.0-or-later
"""Automated tests for AtelierSL Garment Prep tools:
- Pattern-Space Quad Remesh (handles folded-over front/back UVs, preserves quad detail islands)
- SL-Safe Double-Sided Thickness (Hem & Cuff Inner Lining + Full Thin Solidify, lockstep weights)
- Texturing-Ready UV Fix & Pack (fixes negative V, unstacks overlapping detail islands, packs [0, 1])
- SL Pre-Flight UV_OUT_OF_BOUNDS detection before & clear after Fix & Pack UVs
"""

import math
import os
import sys

import bmesh
import bpy
from mathutils import Vector

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from atelier_sl.garment_prep import (
    add_garment_thickness,
    fix_and_pack_uvs,
    quad_remesh_from_uv,
)
from atelier_sl.sl_prep import validate_meshes_for_sl


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_test_triangulated_tunic():
    """Create a 2-panel triangulated cylinder with FashionCraft-style negative V & folded-over UVs
    plus a small already-quad detail box (simulating a zipper tooth)."""
    me = bpy.data.meshes.new("Test_Tunic")
    bm = bmesh.new()
    uv_l = bm.loops.layers.uv.new("UVMap")

    # Front & Back panels meeting at side seams, both mapped to overlapping negative V [-1.25, 0.0]!
    nx, ny = 8, 12
    for side in (0, 1):
        grid = []
        for ix in range(nx + 1):
            col = []
            u_norm = ix / nx
            ang = (side * math.pi) + u_norm * math.pi
            for iy in range(ny + 1):
                v_norm = iy / ny
                z = 1.40 - v_norm * 0.60
                r = 0.16 + v_norm * 0.05
                v = bm.verts.new((r * math.cos(ang), r * math.sin(ang), z))
                col.append((v, u_norm * 0.80, -v_norm * 1.25))  # Negative V outside [0, 1]!
            grid.append(col)
        for ix in range(nx):
            for iy in range(ny):
                v00, u00, w00 = grid[ix][iy]
                v10, u10, w10 = grid[ix + 1][iy]
                v11, u11, w11 = grid[ix + 1][iy + 1]
                v01, u01, w01 = grid[ix][iy + 1]
                # Triangulate (unstructured cloth-sim style)
                f1 = bm.faces.new((v00, v10, v11))
                f2 = bm.faces.new((v00, v11, v01))
                f1.material_index = 0
                f2.material_index = 0
                for lp, uv in zip(f1.loops, ((u00, w00), (u10, w10), (u11, w11))):
                    lp[uv_l].uv = uv
                for lp, uv in zip(f2.loops, ((u00, w00), (u11, w11), (u01, w01))):
                    lp[uv_l].uv = uv

    # Ensure all source cloth triangles on the tunic cylinder point radially outward (+XY)
    bm.normal_update()
    for f in bm.faces:
        if f.material_index == 0:
            c = f.calc_center_median()
            radial = Vector((c.x, c.y, 0.0))
            if f.normal.dot(radial) < 0.0:
                f.normal_flip()
    bm.normal_update()

    # Weld side seams so front & back share edges with folded-over UVs (just like FashionCraft!)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-4)

    # Add 2 stacked identical quad boxes on material 1 (simulating zipper teeth with overlapping UVs)
    for z_off in (1.30, 1.28):
        ret = bmesh.ops.create_cube(bm, size=0.004)
        for v in ret["verts"]:
            v.co.y += 0.18
            v.co.z += z_off
        for f in bm.faces:
            if all(v in ret["verts"] for v in f.verts):
                f.material_index = 1
                for lp, uv in zip(f.loops, ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9))):
                    lp[uv_l].uv = uv

    bm.to_mesh(me)
    bm.free()
    m0 = bpy.data.materials.new("Cloth")
    m1 = bpy.data.materials.new("Metal")
    me.materials.append(m0)
    me.materials.append(m1)

    obj = bpy.data.objects.new("Test_Tunic", me)
    bpy.context.scene.collection.objects.link(obj)
    vg = obj.vertex_groups.new(name="mChest")
    vg.add(list(range(len(me.vertices))), 1.0, 'REPLACE')
    return obj


def test_garment_prep_pipeline():
    reset_scene()
    obj = make_test_triangulated_tunic()

    # 1. Pre-flight MUST warn about UV_OUT_OF_BOUNDS before fixing
    v0 = validate_meshes_for_sl([obj])
    codes0 = {i.code for i in v0.issues}
    assert "UV_OUT_OF_BOUNDS" in codes0, f"Expected UV_OUT_OF_BOUNDS warning, got {codes0}"

    # 2. Pattern-Space Quad Remesh -> both front & back cloth panels remeshed into quads, metal boxes preserved!
    qrep = quad_remesh_from_uv(obj, quad_size_cm=4.0, preserve_quad_islands=True, weld_seams=True)
    assert qrep.remeshed_islands == 2, f"Expected 2 folded-over panels separated & remeshed, got {qrep.remeshed_islands}"
    assert qrep.preserved_islands >= 2, f"Expected quad detail islands preserved, got {qrep.preserved_islands}"
    assert qrep.quad_count > 100 and qrep.tri_count == 0, f"Expected pure quads, got {qrep.quad_count}q/{qrep.tri_count}t"
    # Verify 100% of remeshed outer cloth quads preserved outward normals!
    bm_chk = bmesh.new()
    bm_chk.from_mesh(obj.data)
    bm_chk.normal_update()
    cloth_f = [f for f in bm_chk.faces if f.material_index == 0]
    outward_f = sum(1 for f in cloth_f if f.normal.dot(Vector((f.calc_center_median().x, f.calc_center_median().y, 0.0))) > 0.0)
    bm_chk.free()
    assert outward_f == len(cloth_f), f"Flipped normals after quad remesh: {outward_f}/{len(cloth_f)} outward"
    print(f"[PASS] Pattern Quad Remesh: {qrep.faces_before} -> {qrep.faces_after} faces ({qrep.quad_count} quads, {qrep.remeshed_islands} panels, {outward_f}/{len(cloth_f)} outward normals)")

    # Re-assign vertex group after remesh to verify thickness preserves weights
    vg = obj.vertex_groups.new(name="mChest")
    vg.add(list(range(len(obj.data.vertices))), 1.0, 'REPLACE')

    # 3. Hem & Cuff Inner Lining -> should line top & bottom openings (2 loops) and preserve weights
    lrep = add_garment_thickness(obj, mode="HEMS_LINING", thickness_mm=2.0, lining_depth_cm=3.5)
    assert lrep.boundary_loops_lined == 2, f"Expected 2 openings lined (top+bottom), got {lrep.boundary_loops_lined}"
    assert lrep.added_faces > 30
    unweighted = sum(1 for v in obj.data.vertices if len(v.groups) == 0)
    assert unweighted == 0, f"Lining added {unweighted} unweighted vertices!"
    print(f"[PASS] Hem & Cuff Lining: lined {lrep.boundary_loops_lined} loops (+{lrep.added_faces} faces, 0 unweighted)")

    # 4. Fix & Pack UVs [0-1] per material -> flips negative V upright & packs inside [0.015, 0.985]
    urep = fix_and_pack_uvs(obj, mode="PER_MATERIAL", margin=0.015, fix_negative_v=True)
    assert urep.flipped_negative_v is True
    assert urep.groups_packed == 2
    assert urep.u_range[0] >= 0.01 and urep.u_range[1] <= 0.99
    assert urep.v_range[0] >= 0.01 and urep.v_range[1] <= 0.99
    print(
        f"[PASS] Fix & Pack UVs [0-1]: {urep.islands_packed} islands across {urep.groups_packed} mats, "
        f"U=[{urep.u_range[0]:.3f}..{urep.u_range[1]:.3f}], V=[{urep.v_range[0]:.3f}..{urep.v_range[1]:.3f}]"
    )

    # 5. Pre-flight UV_OUT_OF_BOUNDS warning MUST now be gone!
    v1 = validate_meshes_for_sl([obj])
    codes1 = {i.code for i in v1.issues}
    assert "UV_OUT_OF_BOUNDS" not in codes1, f"UV_OUT_OF_BOUNDS still present after Fix & Pack: {v1.issues}"
    print("[PASS] Pre-Flight UV_OUT_OF_BOUNDS cleared after Fix & Pack UVs")

    # 6. Full Thin Solidify smoke test on a fresh tunic
    reset_scene()
    obj2 = make_test_triangulated_tunic()
    srep = add_garment_thickness(obj2, mode="FULL_SOLIDIFY", thickness_mm=2.0)
    assert srep.faces_after > srep.faces_before * 1.9
    print(f"[PASS] Full Thin Solidify: {srep.faces_before} -> {srep.faces_after} faces")


def main():
    test_garment_prep_pipeline()
    print("\nALL GARMENT PREP TESTS PASSED!")


if __name__ == "__main__":
    main()
