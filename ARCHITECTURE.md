# AtelierSL — Technical Architecture

## 1. Overview & Design Principles

**AtelierSL** is an open-source Blender 5+ extension (`GPL-3.0-or-later`) that provides a unified, body-agnostic, start-to-finish workflow for designing, fitting, rigging, validating, and exporting Second Life (SL) rigged and unrigged mesh content entirely inside Blender.

### Core Principles
1. **Zero Proprietary Assets or Code (Bring Your Own Kit / BYOK):**
   Vendor developer kits (Maitreya, MESHBODY Legacy, eBODY, EVE, etc.) are copyrighted and governed by strict EULAs forbidding redistribution of meshes or weights. AtelierSL ships **no vendor meshes, weights, or third-party addon code** (no Avastar code, no MESHBODY assets). Instead, users point AtelierSL at their own legally acquired `.blend` dev kit, and AtelierSL normalizes it locally into a unified internal library.
2. **Modern Blender First (Blender 5.2+ / 5.3.1):**
   Blender 4.5 LTS was the final version to include Blender's legacy C++ OpenCOLLADA exporter, while modern Blender 5.2+ workflows and extensions move forward without it. Rather than splitting workflows across multiple Blender versions, AtelierSL targets **Blender 5.2+** and includes a dedicated, pure-Python **Second Life Collada 1.4.1 (`.dae`) exporter** tailored specifically to SL's rigged/fitted-mesh/Bento requirements.
3. **One Canonical Workspace Convention:**
   Vendor kits disagree on Blender version (`2.79` through `4.5`), facing axis (`+X` vs `-Y`), rest pose (`A-pose` vs `T-pose`), and rig complexity (`148` clean deform bones vs `418` Avastar control/IK bones). AtelierSL normalizes every kit into a single clean workspace format while preserving exact SL bind/rest transform math.
4. **Cloth-Simulator Agnostic Design:**
   AtelierSL does not hard-code or depend on any single cloth simulation tool. Because every normalized body lives in standard Blender `-Y` forward, 1:1 metric space (and switches cleanly between A-Pose and T-Pose), garments imported from **Marvelous Designer**, **Fashion Craft**, **AC9 Cloth Sim**, CLO3D, or modeled directly in Blender all enter the exact same rigging, validation, and `.dae` export pipeline. See [Tutorial.md](Tutorial.md).

---

## 2. Empirical Audit of Target Vendor Dev Kits

All six reference developer kits were inspected directly inside **Blender 5.3.1**. Critically, **every kit—including Blender 2.79 files—loads cleanly in Blender 5.3.1**, proving that legacy kits can be normalized in-place without requiring legacy Blender installations.

| Vendor Kit | Saved In | Rig Origin | Deform / Total Bones | Facing Axis | Rest Pose | Bind Info Present | Clutter to Strip |
|---|---|---|---|---|---|---|---|
| **[MESHBODY] Legacy (f) 2.5.3** | 4.5 | Standalone | 159 / 159 (`133 m*`, `26 CV`) | **+X** (SL native) | **A-pose** (`mWrist Z≈1.20`) | `bind_mat`, `rest_mat` on all 159 bones | None |
| **[MESHBODY] Legacy (m) 2.5.3** | 4.5 | Standalone | 148 / 148 (`127 m*`, `21 CV`) | **+X** (SL native) | **A-pose** (`mWrist Z≈1.23`) | `bind_mat`, `rest_mat` on all 148 bones (male torso Z-scale `1.05`) | None |
| **Maitreya LaraX (2024)** | 3.3.6 | Avastar 3.1 | 159 / 418 (`133 m*`, `27 CV`) | **-Y** (Blender front) | **A-pose** (`mWrist Z≈1.20`) | `bind_mat`, `rest_mat` (139 bones) + `scale0/rot0/pos0/mat0` | 258 control bones, 25 `CustomShape_*` wires |
| **Maitreya Lara 5.3 (2020)** | 2.79 | Avastar 2.x | 292 / 380 (`133 m*`, `27 CV`) | **-Y** (Blender front) | **T-pose** (`mWrist Z≈1.52`) | `scale0/rot0/pos0/mat0` (no `bind_mat`) | 220 control bones, 19 `CustomShape_*` wires |
| **eBODY Curvy & Classic v1.1** | 2.90 | Avastar 2.x | 155 / 418 (`133 m*`, `27 CV`) | **-Y** (Blender front) | **T-pose** (`mWrist Z≈1.52`) | `scale0/rot0/pos0/mat0` (no `bind_mat`) | 258 control bones, 43 `CustomShape_*` wires |
| **EVE Cristal & Ruby** | 2.79 | Avastar 2.x | 217 / 392 (`133 m*`, `27 CV`) | **-Y** (Blender front) | **T-pose** (`mWrist Z≈1.52`) | `scale0/rot0/pos0/mat0` (no `bind_mat`) | 232 control bones, broken legacy constraints |
| **Ruth2 v4 / v3 (Free Open-Source)** | 2.83 | Partial / Avastar | 128–159 (`102–133 m*`, `26 CV`) | **-Y** (Blender front) | **T-pose** | Synthesized SL bind/rest matrices | Legacy Avastar ctrl bones (v3) |
| **Roth2 v2 (Free Open-Source)** | 2.80 | Partial / Avastar | 123 (`97 m*`, `26 CV`) | **-Y** (Blender front) | **T-pose** | Synthesized SL bind/rest matrices | None |

### Open-Source Starter Bodies Strategy (Ruth2 & Roth2)
Both **Ruth2** (female, with partial Maitreya Lara 5.3 fit compatibility) and **Roth2** (male) are community open-source mesh bodies licensed under **AGPL-3.0-or-later** (UV maps and base head **CC-BY** Linden Lab; original Avastar rig components are stripped completely during AtelierSL normalization).
- To keep AtelierSL's core Blender extension small and cleanly `GPL-3.0-or-later` while giving new creators an immediate starting point without proprietary vendor kits, normalized **Ruth2** and **Roth2** bodies will be offered as an **optional Starter Bodies Pack** (preserving their full upstream `LICENSE.md` and author attribution for Shin Ingen, Ada Radius, and the RuthAndRoth contributors).

### Key Technical Takeaways from the Audit
1. **How Standalone SL Kits Work Without Avastar:**
   MESHBODY's Legacy 2.5.3 Standalone kits contain **zero Python scripts**. Their entire mechanism is a clean deform-only SL skeleton (`m*` Bento bones + `UPPERCASE` Collision Volume bones) where every bone stores two 4×4 matrix custom properties:
   - `bind_mat`: the bone's world-space bind matrix (inverted to `INV_BIND_MATRIX` in Collada `<library_controllers>`).
   - `rest_mat`: the bone's parent-relative local joint matrix (written as the joint `<node><matrix>` in Collada `<library_visual_scenes>`).
   In Blender 4.5, enabling `sl+OpenSim Rigged` + `Keep Bind Info` simply consumed `bind_mat` and `rest_mat` during Collada export.
2. **Coordinate System Divergence (`+X` vs `-Y`):**
   - Second Life natively uses **+X forward, +Y left, +Z up** (1 unit = 1 meter). Legacy Standalone kits are authored in SL native (`+X` forward).
   - Blender's Front View (`Numpad 1`) and all Avastar-based dev kits use **-Y forward, +X left, +Z up** (a `-90°` Z rotation relative to SL native).
3. **Pose Divergence (`A-pose` vs `T-pose`):**
   - Modern kits (Legacy f/m, Maitreya LaraX) use an **A-pose** (`mWrist Z ≈ 1.20m`), which drapes far better for shoulder/sleeve cloth simulation.
   - Older kits (Maitreya Lara 2020, eBODY, EVE) use a **T-pose** (`mWrist Z ≈ 1.52m`).
   - Crucially, the kit's stored bind pose must stay consistent with the body mesh vertices unless explicitly re-bound; AtelierSL records `detected_pose` (`A_POSE` or `T_POSE`) as metadata on every normalized kit.

---

## 3. Coordinate & Matrix Math Specification

### Canonical Workspace Convention
Inside AtelierSL's Blender workspace:
- **Forward:** `-Y` (Blender Front View)
- **Avatar Left:** `+X`
- **Up:** `+Z`
- **Scale:** `1.0 BU = 1.0 meter`

### Normalization Transform (Kit Import)
When ingesting a vendor `.blend`:
1. **Detect facing direction** using bone landmarks (`mToeLeft - mAnkleLeft` or `mWristLeft - mWristRight` vector):
   - If `dot(left_vec, +Y) > 0.5` → kit is **SL Native (`+X` forward)**. Apply rotation $R_z(-90^\circ)$ to align into Blender `-Y` front workspace.
   - If `dot(left_vec, +X) > 0.5` → kit is already **Blender Front (`-Y` forward)**. Rotation is $I$.
2. **Extract SL Deform Skeleton:**
   - Keep only official Second Life Bento (`m*`) and Collision Volume (`PELVIS`, `BELLY`, `CHEST`, `LEFT_PEC`, `RIGHT_PEC`, `BUTT`, `UPPER_BACK`, `LOWER_BACK`, `L_UPPER_ARM`, etc.) bones, stripping all Avastar control/IK/structure bones and broken constraints/drivers.
   - Re-parent every retained bone to its nearest retained SL ancestor so the hierarchy matches Linden Lab's `avatar_skeleton.xml` tree.
3. **Preserve or Synthesize `bind_mat` & `rest_mat`:**
   - **Case A (Existing `bind_mat` & `rest_mat`, e.g. Legacy Standalone, LaraX):** Preserve the matrices verbatim, transformed cleanly into canonical workspace space (`M' = R @ M @ R^-1` for local `rest_mat` where needed, or `M_bind' = R @ M_bind` for world `bind_mat`).
   - **Case B (Legacy Avastar kits without `bind_mat`, e.g. Lara 2020, eBODY, EVE):** Synthesize `bind_mat` and `rest_mat` directly from the bone's rest head position and SL's standard Collision Volume bind scales (from `scale0` / `avatar_skeleton.xml` defaults), storing them in the exact same `atelier_bind_mat` / `bind_mat` and `atelier_rest_mat` / `rest_mat` schema so the exporter treats **every kit identically**.
4. **Extract & Categorize Body Meshes:**
   - Discard `CustomShape_*` wireframes and zero-polygon helpers.
   - Retain all real body/archetype/foot/hand/nail/sock reference meshes, parented cleanly to the normalized SL armature with clean `ARMATURE` modifiers and intact vertex groups.
   - Store kit metadata (`atelier_kit_meta` JSON property on the armature: `kit_name`, `source_blender_version`, `source_facing`, `detected_pose`, `bone_count`, `archetypes`).

### Collada 1.4.1 Export Transform (Workspace `-Y` → SL `+X`)
At export time, `sl_dae_exporter` applies the SL forward rotation $R_{\text{SL}} = R_z(+90^\circ)$ cleanly across:
- Vertex positions & normals (or via `<bind_shape_matrix>` / geometry coordinates so the mesh lands facing `+X` in SL with zero awkward rotations),
- Joint `<node><matrix>` transforms (`rest_mat`), and
- `<source id="...-bind_poses">` (`INV_BIND_MATRIX = inverse(bind_mat_SL)`).

Because we control both `INV_BIND_MATRIX` and joint `<matrix>` directly in Python, we guarantee:
- Exact SL Collision Volume scale preservation (preventing "exploded/crushed fitted mesh" bugs),
- Deterministic joint hierarchy matching SL's `avatar_skeleton.xml`,
- Strict ≤4 vertex bone influences (sorted by weight descending and re-normalized to sum to `1.0`),
- Clean handling of both **Rigged/Fitted Mesh** and **Unrigged Static Mesh** exports.

---

## 4. External Cloth Simulator Interoperability

AtelierSL intentionally stays decoupled from third-party cloth simulation add-ons and external garment design packages. Interoperability relies exclusively on standard Blender workspace conventions (`-Y` forward, `+Z` up, `1.0 BU = 1.0 m`) and standard exchange formats (`.obj`, `.fbx`, `.glb`/glTF, or in-scene Blender meshes):
- **Mannequin Export:** Any normalized body (switched to A-Pose or T-Pose as needed) can be exported directly via Blender's built-in OBJ/FBX/glTF exporters for external tools (**Marvelous Designer**, **Fashion Craft**, CLO3D), or duplicated as a static mesh inside Blender for Blender-based cloth tools (**AC9 Cloth Sim**, native Blender Cloth).
- **Garment Import & Cleanup:** Imported or converted garment meshes undergo standard cleanup (remove simulation/shape-key helpers, weld seam boundaries if needed, verify UVs and transforms) before entering AtelierSL's `rigging_tools` → `sl_prep` → `sl_dae_exporter` pipeline. Detailed workflows are documented in [Tutorial.md](Tutorial.md).

---

## 5. Module Structure

```text
AtelierSL/
├── ARCHITECTURE.md
├── README.md
├── Tutorial.md                   # Cloth simulator import guide (Marvelous Designer, Fashion Craft, AC9)
├── TODO.md                       # Active roadmap & documentation tasks
├── LICENSE                       # GPL-3.0-or-later
├── .gitignore
├── atelier_sl/                   # Blender 5+ Extension package
│   ├── blender_manifest.toml     # schema_version 1.0.0, blender_version_min 5.2.0
│   ├── __init__.py               # Extension register/unregister
│   ├── sl_skeleton.py            # Canonical SL Bento + Collision Volume hierarchy & default scales
│   ├── kit_importer.py           # Universal vendor .blend normalizer
│   ├── pose_tools.py             # Lossless A/T rest switcher + 8 non-destructive QA test poses
│   ├── appearance_sliders.py     # Live SL Appearance Slider engine driven by avatar_lad.xml (m-bones + Collision Volumes)
│   ├── data/
│   │   └── avatar_lad_skeletal.json  # Compact bundled SL LAD fallback when no SL/Firestorm viewer is installed
│   ├── rig_display.py            # Bone display styles (Stick/Octahedral/Wire) & SL Bone Collections
│   ├── body_library.py           # Local Normalized Body Library + direct Ruth2/Roth2 ZIP importer
│   ├── garment_importer.py       # Pure-Python Collada (.dae) + OBJ/FBX/glTF/STL/PLY garment importer (rig strip & cm fix)
│   ├── garment_prep.py           # SL hem lining/solidify & [0-1] UV pack (+ experimental quad_remesh_from_uv)
│   ├── rigging_tools.py          # Bind to SL rig, side-aware leg transfer, multi-source auto-body, auto-refine & 4-bone hygiene
│   ├── sl_prep.py                # Pre-flight validator (8 mats, 4 weights, [0-1] UVs, LOD parity) & LOD/Phys
│   ├── sl_dae_exporter.py        # Pure-Python SL Collada 1.4.1 exporter (rigged + unrigged)
│   └── ui.py                     # Unified 5-section N-panel UI (+ Rig Display sub-panel) & 24 operators
├── resources/                    # Bundled test garment (short-t-shirt-larax-retopo.Legacy.obj)
└── tests/                        # Headless Blender 5.3.1 automated verification suite
    ├── test_kit_importer.py      # Normalization tests across all vendor kits
    ├── test_dae_exporter.py      # Collada XML schema, matrix, weight & round-trip tests
    ├── test_pose_tools.py        # Lossless T <-> A pose switching, QA poses & Auto-Refine/Undo tests
    ├── test_garment_prep.py      # Pattern quad remesh, SL lining/solidify & [0-1] UV packing tests
    ├── test_milestone2.py        # Rigging, weight hygiene, pre-flight, LOD & physics hull tests
    └── test_milestone3.py        # Body library, Ruth2/Roth2 ZIP & Rig Display tests
```

---

## 6. Roadmap & Milestones

### Version 1.0 — Core End-to-End Pipeline
- **Milestone 1 (Complete & SL-Verified):**
  - Extension scaffold (`blender_manifest.toml`, N-panel UI).
  - `sl_skeleton.py`: Complete SL Bento + Collision Volume bone registry and SL matrix helpers.
  - `kit_importer.py`: Universal vendor `.blend` normalizer verified against all 6 proprietary test kits + Ruth2 & Roth2.
  - `pose_tools.py`: Lossless `A-Pose (45°)` ↔ `T-Pose (0°)` switcher updating SL `bind_mat` while preserving `rest_mat`.
  - `sl_dae_exporter.py`: Pure-Python SL Collada 1.4.1 exporter (rigged fitted mesh + unrigged) verified in Second Life.
- **Milestone 2 (Complete & SL-Verified):**
  - `rigging_tools.py`: One-click garment binding, Data Transfer weight transfer from normalized body, topological weight smoothing, max-4 bone weight limiter & normalizer, and Pose Mode reset helper.
  - `sl_prep.py`: Pre-flight validator (materials ≤8, UVs, transforms, >4 influences, >110 joints, unweighted vertices, LOD material parity) + LOD (`MED`/`LOW`/`LOWEST`) and unrigged convex-hull physics generators.
- **Milestone 3 (Complete — Ready for User Hands-On Testing):**
  - `body_library.py`: Local Normalized Body Library (compressed `.blend` + `.json` save/list/spawn/delete) + direct `Ruth2-master.zip` / `Roth2-master.zip` starter importer.
  - `rig_display.py`: Blender 5 native Bone Collections & color-coded SL bone visibility grid (`Torso`, `Arms`, `Legs`, `Collision Vol`, `Hands`, `Face`, `Wings/Tail`), display styles (`Octahedral`/`Stick`/`Wire`), flags (`X-Ray`/`Names`/`Axes`), and presets (`Clothing`/`SL Base`/`Volume`/`All`).
  - `garment_prep.py`: Dedicated **2. Garment Prep (Quads, Lining & UVs)** panel with 1-click **Pattern Quad Remesh** (separating folded-over UV seams and projecting clean grain-aligned quads per pattern panel while preserving quad hard-surface details), **SL Thickness / Lining** (`HEMS_LINING` for low-poly double-sided hems/cuffs/necklines with lockstep weights + `FULL_SOLIDIFY`), and **Fix & Pack UVs [0-1]** (flipping negative-V board coordinates upright and packing islands cleanly per material or unified for TextureCraft / Substance Painter).
  - `pose_tools.py`, `rigging_tools.py` & `ui.py`: Dedicated **4. Weight Paint & Test Poses** panel with 1-click **Object / Pose / Weight** mode shortcuts (auto-targeting the SL rig or remembered garment mesh, plus inline Object Data → Vertex Groups instruction), 8 non-destructive Pose Mode QA presets (`A-Pose`, `T-Pose`, `Arms Down`, `Arms Raised`, `Leg Spread`, `Walk Stride`, `Sit`, `Torso Twist`) + `Reset to Rest Pose`, and optional body-aware **Auto-Refine Weights** + **Undo** (skin-locked `≤ 1.8 cm` to prevent poke-through while smoothing loose flowing regions).
- **Milestone 4 (Next — Packaging, Documentation, Licensing & Multi-Body Release):**
  - End-to-end user testing of Milestone 3 (Body Library, Rig Display, cloth-sim garment import → rig → SL/Aditi upload) across Legacy, Maitreya LaraX, eBODY, EVE, and Ruth2/Roth2, resolving any edge cases.
  - Expand [Tutorial.md](Tutorial.md) with verified walkthroughs for Marvelous Designer, Fashion Craft, and AC9 Cloth Sim (see [TODO.md](TODO.md)).
  - Include full open-source license & attribution files inside both the repo and the packaged `atelier_sl/` extension (`LICENSE` for `GPL-3.0-or-later` + `THIRD_PARTY_NOTICES.md` covering Ruth2/Roth2 `AGPL-3.0-or-later` and Linden Lab `CC-BY` UV/skeleton specs).
  - Add a repeatable build script (`blender --command extension build`) to produce a verified public release `.zip` (`atelier_sl-1.0.0.zip`), add `CHANGELOG.md`, and push to a non-GitHub git remote.

### Version 2.0 — Appearance Sliders & Multi-Body Refitting
- Live SL **Appearance Slider** simulation driven directly by Linden Lab's public `avatar_lad.xml` bone/collision-volume transforms.
- Cross-body refitting helpers (adapt a garment fitted for Body A onto Body B).
