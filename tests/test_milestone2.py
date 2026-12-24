# SPDX-License-Identifier: GPL-3.0-or-later
"""Automated verification suite for AtelierSL Milestone 2:
- One-click bind_and_transfer_weights (on real bundled t-shirt + Legacy (f))
- Topological smooth_weights & clean_and_limit_weights (max 4 SL weights, normalize, prune)
- Pre-flight SL validator (positive & negative cases: >8 mats, >4 weights, non-SL groups, unweighted)
- LOD generator (MED / LOW / LOWEST) + SL material parity check + LOD rigged DAE export
- Unrigged convex-hull physics generator
- Full extension registration lifecycle with all Milestone 2 operators
"""

import os
import sys
import tempfile
import xml.etree.ElementTree as ET

import bpy

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import atelier_sl
from atelier_sl.kit_importer import import_and_normalize_kit
from atelier_sl.rigging_tools import (
    bind_and_transfer_weights,
    clean_and_limit_weights,
    reset_rig_pose_transforms,
    smooth_weights,
)
from atelier_sl.sl_dae_exporter import export_sl_dae
from atelier_sl.sl_prep import (
    generate_lods,
    generate_physics_hull,
    validate_lod_material_parity,
    validate_meshes_for_sl,
)

TOOLS_DIR = os.path.join(os.path.dirname(REPO_ROOT), "Tools")
TSHIRT_OBJ = os.path.join(REPO_ROOT, "resources", "short-t-shirt-larax-retopo.Legacy.obj")


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def test_real_tshirt_one_click_pipeline(tmpdir: str):
    reset_scene()
    assert os.path.isfile(TSHIRT_OBJ), f"Missing test t-shirt: {TSHIRT_OBJ}"

    # 1. Normalize Legacy (f) Standalone
    arm_obj, _ = import_and_normalize_kit(
        os.path.join(TOOLS_DIR, "[MESHBODY] Legacy (f) All Archetypes 2.5.3 (Standalone) Blender 4.5.blend")
    )
    body = bpy.data.objects["1. Legacy (f) Bare Foot"]

    # 2. Import bundled test t-shirt OBJ
    before = set(bpy.data.objects)
    bpy.ops.wm.obj_import(filepath=TSHIRT_OBJ)
    imported = [o for o in bpy.data.objects if o not in before and o.type == 'MESH']
    assert len(imported) == 1
    tshirt = imported[0]

    # 3. One-click bind & transfer weights + 2 smooth passes
    rep = bind_and_transfer_weights(
        garment_obj=tshirt,
        source_body_obj=body,
        arm_obj=arm_obj,
        smooth_iterations=2,
        smooth_factor=0.5,
    )
    assert rep.active_groups > 5
    assert rep.unweighted_vertices == 0, f"Expected 0 unweighted verts, got {rep.unweighted_vertices}"
    assert tshirt.parent == arm_obj

    # Verify strict SL weight invariants on every vertex
    for v in tshirt.data.vertices:
        ws = [g.weight for g in v.groups if g.weight > 1e-6]
        assert 1 <= len(ws) <= 4, f"Vert {v.index} has {len(ws)} weights"
        assert abs(sum(ws) - 1.0) < 1e-3, f"Vert {v.index} weight sum {sum(ws)} != 1.0"

    # 4. Pre-flight validate t-shirt (must pass with 0 errors!)
    vrep = validate_meshes_for_sl([tshirt])
    assert vrep.is_ready, f"Expected t-shirt ready, got issues: {vrep.issues}"

    # 5. Generate LODs (MED / LOW / LOWEST) and verify material parity & rigged export
    lrep = generate_lods(tshirt)
    assert len(lrep.lod_names) == 3
    lod_objs = [bpy.data.objects[n] for n in lrep.lod_names]
    tshirt.data.calc_loop_triangles()
    high_tris = len(tshirt.data.loop_triangles)
    med_tris = lrep.lod_triangle_counts[lrep.lod_names[0]]
    low_tris = lrep.lod_triangle_counts[lrep.lod_names[1]]
    lowest_tris = lrep.lod_triangle_counts[lrep.lod_names[2]]
    assert high_tris > med_tris > low_tris > lowest_tris > 0, (
        f"LOD triangles not strictly decreasing: {high_tris}, {med_tris}, {low_tris}, {lowest_tris}"
    )

    parity_issues = validate_lod_material_parity(tshirt, lod_objs)
    assert len(parity_issues) == 0, f"LOD material parity failed: {parity_issues}"

    # Export High + MED LODs to .dae and verify valid XML
    high_dae = os.path.join(tmpdir, "tshirt_high.dae")
    med_dae = os.path.join(tmpdir, "tshirt_med.dae")
    d_high = export_sl_dae(high_dae, [tshirt])
    d_med = export_sl_dae(med_dae, [lod_objs[0]])
    assert d_high.is_rigged and d_med.is_rigged
    ET.parse(high_dae)
    ET.parse(med_dae)

    # 6. Test Pose Mode reset helper
    arm_obj.pose.bones["mShoulderLeft"].rotation_euler = (0.5, 0.2, 0.1)
    reset_rig_pose_transforms(arm_obj)
    assert arm_obj.pose.bones["mShoulderLeft"].matrix_basis.to_euler().x == 0.0

    print(
        f"[PASS] Real t-shirt 1-click pipeline: {rep.active_groups} SL bones, 0 unweighted, "
        f"SL Pre-Flight ready (errors={vrep.error_count}, warns={vrep.warning_count}), "
        f"LODs H={high_tris}/M={med_tris}/L={low_tris}/LL={lowest_tris} tris"
    )


def test_validator_catches_sl_errors_and_cleaner_fixes():
    reset_scene()
    # Create dummy SL armature
    arm_data = bpy.data.armatures.new("TestRig")
    arm_obj = bpy.data.objects.new("TestRig", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    for bn in ("mPelvis", "mTorso", "mChest", "PELVIS", "BELLY", "CHEST"):
        eb = arm_data.edit_bones.new(bn)
        eb.head = (0, 0, 1)
        eb.tail = (0, 0, 1.1)
    bpy.ops.object.mode_set(mode='OBJECT')

    # Create intentionally broken mesh: 10 materials, 6 weights on v0, unweighted v1, non-SL group
    bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8)
    bad = bpy.context.active_object
    bad.name = "DirtyMesh"
    bad.scale = (1.5, 1.0, 1.0)  # Unapplied scale!
    for i in range(10):
        mat = bpy.data.materials.new(f"Mat_{i}")
        bad.data.materials.append(mat)
    for pi, p in enumerate(bad.data.polygons):
        p.material_index = pi % 10

    amod = bad.modifiers.new("Arm", type='ARMATURE')
    amod.object = arm_obj

    for bn in ("mPelvis", "mTorso", "mChest", "PELVIS", "BELLY", "CHEST", "ikFakeControl"):
        vg = bad.vertex_groups.new(name=bn)
        if bn != "ikFakeControl":
            vg.add((0,), 0.2, 'REPLACE')
        else:
            vg.add((0,), 0.5, 'REPLACE')
    # Leave vertex 1..N unweighted

    rep = validate_meshes_for_sl([bad])
    codes = {i.code for i in rep.issues}
    assert not rep.is_ready
    assert "TOO_MANY_MATERIALS" in codes
    assert "UNAPPLIED_TRANSFORMS" in codes
    assert "NON_SL_VGROUPS" in codes
    assert "OVER_4_WEIGHTS" in codes
    assert "UNWEIGHTED_VERTICES" in codes

    # Run clean_and_limit_weights and verify non-SL + >4 weight issues disappear
    crep = clean_and_limit_weights(bad, arm_obj=arm_obj)
    assert crep.stripped_non_sl_groups == 1
    assert crep.clamped_vertices == 1
    rep2 = validate_meshes_for_sl([bad])
    codes2 = {i.code for i in rep2.issues}
    assert "NON_SL_VGROUPS" not in codes2
    assert "OVER_4_WEIGHTS" not in codes2

    # Test standalone smooth_weights
    srep = smooth_weights(bad, iterations=2, factor=0.5, arm_obj=arm_obj)
    assert srep.active_groups <= 4

    print(f"[PASS] Pre-Flight negative checks caught {sorted(codes)} & cleaner resolved non-SL + >4 weights")


def test_physics_hull_generator():
    reset_scene()
    bpy.ops.mesh.primitive_torus_add(major_segments=32, minor_segments=16)
    torus = bpy.context.active_object
    torus.name = "Prop_Torus"
    torus.data.calc_loop_triangles()
    src_tris = len(torus.data.loop_triangles)

    phys = generate_physics_hull(torus)
    assert phys.name == "Prop_Torus_PHYS"
    phys.data.calc_loop_triangles()
    phys_tris = len(phys.data.loop_triangles)
    assert 4 <= phys_tris < src_tris
    print(f"[PASS] Physics convex hull generated: {src_tris} tris -> {phys_tris} tris ({phys.name})")


def test_extension_lifecycle():
    atelier_sl.register()
    for op_name in (
        "import_kit",
        "switch_pose",
        "reset_pose",
        "bind_transfer",
        "smooth_weights",
        "clean_weights",
        "validate_sl",
        "generate_lods",
        "generate_physics",
        "export_dae",
    ):
        assert hasattr(bpy.ops.ateliersl, op_name), f"Missing operator ateliersl.{op_name}"
    assert hasattr(bpy.context.scene, "atelier_sl")
    atelier_sl.unregister()
    print("[PASS] All 10 AtelierSL operators + SceneProps register/unregister cleanly")


def test_side_aware_split_leg_weight_transfer():
    from atelier_sl.rigging_tools import _detect_split_leg_garment
    import bmesh

    reset_scene()

    # Build minimal SL lower-body armature (matches Lara/Ruth proportions)
    arm_data = bpy.data.armatures.new("SL_LegTest_Arm")
    arm_obj = bpy.data.objects.new("SL_LegTest_Arm", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode='EDIT')
    eb = arm_data.edit_bones

    def _add_bone(name, head, tail, parent=None):
        b = eb.new(name)
        b.head = head
        b.tail = tail
        if parent is not None:
            b.parent = parent
        return b

    pelvis = _add_bone("mPelvis", (0.0, 0.0, 1.00), (0.0, 0.0, 1.08))
    _add_bone("PELVIS", (0.0, 0.0, 1.00), (0.0, 0.0, 1.05), pelvis)
    hl = _add_bone("mHipLeft", (0.08, 0.0, 1.00), (0.08, 0.0, 0.54), pelvis)
    _add_bone("L_UPPER_LEG", (0.08, 0.0, 1.00), (0.08, 0.0, 0.54), hl)
    _add_bone("mKneeLeft", (0.08, 0.0, 0.54), (0.08, 0.0, 0.10), hl)
    hr = _add_bone("mHipRight", (-0.08, 0.0, 1.00), (-0.08, 0.0, 0.54), pelvis)
    _add_bone("R_UPPER_LEG", (-0.08, 0.0, 1.00), (-0.08, 0.0, 0.54), hr)
    _add_bone("mKneeRight", (-0.08, 0.0, 0.54), (-0.08, 0.0, 0.10), hr)
    bpy.ops.object.mode_set(mode='OBJECT')

    # Build close-legged body mesh (left & right cylinders touching at x=0, plus pelvis band)
    def _make_leg_cylinder_bm(bm, cx, z0, z1, r, segs=16, rings=10, inner_bulge=0.0):
        import math
        ring_verts = []
        for ri in range(rings + 1):
            t = ri / rings
            z = z0 + (z1 - z0) * t
            rv = []
            for si in range(segs):
                ang = 2.0 * math.pi * si / segs
                x = cx + r * math.cos(ang)
                y = r * math.sin(ang)
                # Optional slight inner-thigh bulge near top of thigh (crossing x=0 by inner_bulge)
                if inner_bulge > 0.0 and 0.78 <= z <= 0.86:
                    if cx > 0 and x < cx - r * 0.85:
                        x -= inner_bulge
                    elif cx < 0 and x > cx + r * 0.85:
                        x += inner_bulge
                rv.append(bm.verts.new((x, y, z)))
            ring_verts.append(rv)
        for ri in range(rings):
            for si in range(segs):
                s2 = (si + 1) % segs
                bm.faces.new((ring_verts[ri][si], ring_verts[ri][s2], ring_verts[ri + 1][s2], ring_verts[ri + 1][si]))

    body_me = bpy.data.meshes.new("CloseLegBody")
    bm = bmesh.new()
    _make_leg_cylinder_bm(bm, cx=0.075, z0=0.45, z1=0.92, r=0.074)
    _make_leg_cylinder_bm(bm, cx=-0.075, z0=0.45, z1=0.92, r=0.074)
    _make_leg_cylinder_bm(bm, cx=0.0, z0=0.92, z1=1.10, r=0.14)
    bm.to_mesh(body_me)
    bm.free()
    body_obj = bpy.data.objects.new("CloseLegBody", body_me)
    bpy.context.scene.collection.objects.link(body_obj)
    vg_l = body_obj.vertex_groups.new(name="L_UPPER_LEG")
    vg_r = body_obj.vertex_groups.new(name="R_UPPER_LEG")
    vg_p = body_obj.vertex_groups.new(name="mPelvis")
    for i, v in enumerate(body_me.vertices):
        if v.co.z >= 0.92:
            vg_p.add((i,), 1.0, 'REPLACE')
        elif v.co.x >= 0.0:
            vg_l.add((i,), 1.0, 'REPLACE')
        else:
            vg_r.add((i,), 1.0, 'REPLACE')

    # Build split-leg trousers whose inner thighs slightly graze past x=0 by 3mm!
    pants_me = bpy.data.meshes.new("SplitLegTrousers")
    bm = bmesh.new()
    _make_leg_cylinder_bm(bm, cx=0.075, z0=0.45, z1=0.93, r=0.075, inner_bulge=0.003)
    left_vert_count = len(bm.verts)
    _make_leg_cylinder_bm(bm, cx=-0.075, z0=0.45, z1=0.93, r=0.075, inner_bulge=0.003)
    right_vert_end = len(bm.verts)
    _make_leg_cylinder_bm(bm, cx=0.0, z0=0.94, z1=1.08, r=0.145)
    bm.to_mesh(pants_me)
    bm.free()
    pants_obj = bpy.data.objects.new("SplitLegTrousers", pants_me)
    bpy.context.scene.collection.objects.link(pants_obj)

    # Build skirt cylinder crossing x=0 at mid-thigh
    skirt_me = bpy.data.meshes.new("MidThighSkirt")
    bm = bmesh.new()
    _make_leg_cylinder_bm(bm, cx=0.0, z0=0.50, z1=1.05, r=0.18)
    bm.to_mesh(skirt_me)
    bm.free()
    skirt_obj = bpy.data.objects.new("MidThighSkirt", skirt_me)
    bpy.context.scene.collection.objects.link(skirt_obj)

    assert _detect_split_leg_garment(pants_obj, arm_obj) is True, "Trousers must be detected as split-leg"
    assert _detect_split_leg_garment(skirt_obj, arm_obj) is False, "Skirt must NOT be detected as split-leg"

    # Verify our test fixture genuinely has x-crossing inner-thigh vertices!
    left_crossing = [i for i in range(left_vert_count) if pants_me.vertices[i].co.x < -0.001]
    right_crossing = [i for i in range(left_vert_count, right_vert_end) if pants_me.vertices[i].co.x > 0.001]
    assert left_crossing and right_crossing, "Fixture must include X-crossing inner-thigh vertices"

    report = bind_and_transfer_weights(pants_obj, body_obj, arm_obj, smooth_iterations=0)
    assert report.unweighted_vertices == 0

    vg_map = {vg.index: vg.name for vg in pants_obj.vertex_groups}
    for i in range(left_vert_count):
        if pants_me.vertices[i].co.z < 0.90:
            w = {vg_map[g.group]: g.weight for g in pants_me.vertices[i].groups if g.weight > 1e-3}
            assert "R_UPPER_LEG" not in w, f"Left-leg vertex {i} (x={pants_me.vertices[i].co.x:+.4f}) contaminated with R_UPPER_LEG: {w}"
    for i in range(left_vert_count, right_vert_end):
        if pants_me.vertices[i].co.z < 0.90:
            w = {vg_map[g.group]: g.weight for g in pants_me.vertices[i].groups if g.weight > 1e-3}
            assert "L_UPPER_LEG" not in w, f"Right-leg vertex {i} (x={pants_me.vertices[i].co.x:+.4f}) contaminated with L_UPPER_LEG: {w}"

    print(
        f"[PASS] Side-aware split-leg transfer cleanly separated {len(left_crossing)} L + "
        f"{len(right_crossing)} R X-crossing inner-thigh vertices with 0 cross-leg bleed"
    )


def main():
    test_extension_lifecycle()
    test_validator_catches_sl_errors_and_cleaner_fixes()
    test_physics_hull_generator()
    test_side_aware_split_leg_weight_transfer()
    with tempfile.TemporaryDirectory() as tmpdir:
        test_real_tshirt_one_click_pipeline(tmpdir)
    print("\nALL MILESTONE 2 TESTS PASSED!")


if __name__ == "__main__":
    main()
