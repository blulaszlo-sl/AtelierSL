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
- [ ] Add a repeatable extension build script (`blender --command extension build`) to produce `atelier_sl-1.0.0.zip`.
- [ ] Add `CHANGELOG.md` and publish to a public git remote.

## Version 2.0 Backlog
- [ ] Live Second Life Appearance Slider preview driven by `avatar_lad.xml`.
- [x] Leg-spread / stance pose toggle (`mHipLeft` / `mHipRight` abduction) for inner-thigh & trouser weight painting.
- [x] QA test-pose library (A-Pose, T-Pose, Arms Down, Arms Raised, Leg Spread, Walk Stride, Sit, Torso Twist) + Object/Pose/Weight mode shortcuts.
- [ ] Cross-body garment refitting helpers (Body A → Body B).
