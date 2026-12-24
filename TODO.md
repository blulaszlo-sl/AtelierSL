# AtelierSL — TODO

## Documentation & Tutorials
- [ ] **Expand and verify [`Tutorial.md`](Tutorial.md)** — Cloth simulator import workflows into AtelierSL:
  - [ ] Verify and refine **Marvelous Designer** export/import settings (OBJ/FBX scale, weld seams, thin vs. thick, unified UVs) with screenshots.
  - [ ] Verify and refine **Fashion Craft** (`https://github.com/opopina/fashioncraft`) mannequin export and `.obj`/`.glb` garment import steps with screenshots.
  - [ ] Verify and refine **AC9 Cloth Sim** (`https://openfashion-labs.github.io/ac9_cloth_sim/`) in-Blender mannequin prep, drape freeze/copy, shape-key cleanup, and seam-weld steps with screenshots.
  - [ ] Add a brief section on retopology / triangle-budget reduction and UV packing for Second Life fitted clothing.

## Milestone 4 — Verification, Licensing & Public Release
- [ ] End-to-end Second Life Beta Grid (Aditi) upload verification across tested kits (MESHBODY Legacy, Maitreya LaraX, eBODY, EVE, Ruth2, Roth2).
- [ ] Add `LICENSE` (`GPL-3.0-or-later`) and `THIRD_PARTY_NOTICES.md` (covering Ruth2/Roth2 `AGPL-3.0-or-later` and Linden Lab `CC-BY` UV/skeleton specs) to both the repo root and the packaged `atelier_sl/` extension.
- [x] Add a repeatable extension build script (`scripts/build_extension.py` wrapping `blender --command extension validate` & `build`) to produce `dist/atelier_sl-<version>.zip`.
- [ ] Add `CHANGELOG.md` and publish to a public git remote.

## Version 2.0 / Future Development Backlog
- [ ] **Quad Topology Remeshing (Flow-Aligned Garment Retopology):** Revisit and expand automatic quad retopology for both unstructured triangulated cloth-sim garments and mixed quad/tri meshes (respecting garment seams, silhouette creases, and poly-budget targets; experimental prototype kept in `atelier_sl/garment_prep.py::quad_remesh_from_uv`).
- [x] Live Second Life Appearance Slider preview driven by `avatar_lad.xml` (23 Body/Torso/Legs SL sliders, 1-click Curvy/Petite/Athletic/Plus shape QA presets, auto-detection of Firestorm/SL `avatar_lad.xml` + compact built-in fallback).
- [x] Pure-Python Collada (`.dae`) & multi-format garment mesh importer (`.dae`, `.obj`, `.fbx`, `.glb`/`.gltf`, `.stl`, `.ply`) with automatic rig/skeleton stripping and cm→m scale detection.
- [x] Automatic topological Side-Aware Leg Weight Transfer (split-leg jeans/pants/shorts without cross-leg bleed) & Multi-Part Auto-Body support (paired feet/hands).
- [x] Leg-spread / stance pose toggle (`mHipLeft` / `mHipRight` abduction) for inner-thigh & trouser weight painting.
- [x] QA test-pose library (A-Pose, T-Pose, Arms Down, Arms Raised, Leg Spread, Walk Stride, Sit, Torso Twist) + Object/Pose/Weight mode shortcuts.
- [ ] Cross-body garment refitting helpers (Body A → Body B).
