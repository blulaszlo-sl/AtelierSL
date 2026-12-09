# AtelierSL

**A unified, open-source Blender 5+ studio extension for creating Second Life rigged and unrigged mesh content — from start to finish.**

AtelierSL removes the friction of juggling multiple Blender versions, paid rigging plugins, and incompatible vendor developer kits. Bring your own legally acquired Second Life body dev kits, normalize them once into a clean unified format, create and fit your garments (manually or with [AC9 Cloth Sim](https://openfashion-labs.github.io/ac9_cloth_sim/)), transfer and clean weights, validate SL upload limits, and export Second Life–ready Collada (`.dae`) files directly from **Blender 5.2+**.

---

## Why AtelierSL?

Creating mesh clothing for Second Life has historically meant:
- Keeping outdated Blender versions around (2.79, 2.8, 3.3, 4.5) just to open different vendor dev kits or access Blender's removed Collada exporter.
- Navigating inconsistent rig orientations (`+X` vs `-Y`), poses (`A-pose` vs `T-pose`), and hundreds of broken legacy control bones.
- Relying on paid third-party tools for pattern draping and SL rigged `.dae` export.

**AtelierSL unifies the entire pipeline inside modern Blender 5+:**

- **Universal Dev-Kit Normalizer (Bring Your Own Kit):** Import your own legally obtained `.blend` dev kits (whether Blender 2.79/2.8/3.3 Avastar kits or Blender 4.5 Standalone kits) and convert them locally into a single clean, deform-only Second Life skeleton with unified orientation and preserved bind matrices.
- **Pure-Python SL Collada 1.4.1 (`.dae`) Exporter:** Purpose-built for Blender 5+ (after Blender removed built-in Collada). Handles SL Bento bones, Fitted Mesh Collision Volumes (`bind_mat` / `rest_mat`), 4-influence-per-vertex enforcement, SL `+X` forward orientation, and both rigged and unrigged exports.
- **Rigging & Weight Hygiene Tools:** Fast garment binding, body-to-garment weight transfer, automatic 4-bone clamping and normalization, and pre-flight validation for SL's upload limits (8 materials, LOD material parity, UVs, transforms).
- **Optional AC9 Cloth Sim Bridge:** Seamless mannequin preparation and draped garment handoff when using the free, open-source **AC9 Cloth Sim** addon in Blender 5.2+.
- **100% EULA-Compliant & Open Source:** AtelierSL ships **zero** proprietary vendor meshes, weights, or third-party addon code. Your vendor dev kits stay strictly local on your machine.

---

## Tested Body Dev Kits (Bring Your Own Kit)

AtelierSL's normalizer is designed to be body-agnostic and is actively tested against:
- **MESHBODY Legacy** (Female & Male, Standalone 2.5.3)
- **Maitreya LaraX** (and Petite)
- **Maitreya Lara** (5.3)
- **eBODY Curvy & Classic**
- **EVE Cristal & Ruby**

*More bodies and custom user kits work out of the box via the generic SL skeleton normalizer.*

---

## Requirements

- **Blender 5.2.0 or newer** (developed and tested on Blender 5.3.1)
- *(Optional)* **AC9 Cloth Sim 0.6.1+** (Windows x64 with NVIDIA GPU) for 2D-pattern-to-3D cloth simulation
- Your own legally obtained Second Life vendor `.blend` developer kits

---

## Installation (Development / Pre-Release)

> **Status:** AtelierSL is currently in active **Milestone 1** development.

1. In Blender 5.2+, open **Edit → Preferences → Get Extensions** (or **Add-ons**).
2. Install from disk using the `atelier_sl` extension package (or symlink `atelier_sl/` into your Blender `extensions/user_default/` folder during development).
3. Open the 3D Viewport sidebar (**N** key) and select the **AtelierSL** tab.

---

## Roadmap

- [x] **Architecture & Multi-Kit Audit** (6 major SL dev kits analyzed in Blender 5.3.1)
- [x] **v1.0 — Milestone 1:** Extension scaffold, Universal Kit Normalizer, Pure-Python SL Collada 1.4.1 Exporter + automated test suite
- [ ] **v1.0 — Milestone 2:** One-click Rigging, Weight Transfer & Hygiene, Pre-Flight Validator, LOD helpers
- [ ] **v1.0 — Milestone 3:** AC9 Cloth Sim Bridge & Local Normalized Body Library browser
- [ ] **v1.0 — Milestone 4:** Second Life Beta Grid (Aditi) upload verification & public extension release
- [ ] **v2.0:** Live SL Appearance Sliders (`avatar_lad.xml`), QA pose library, and cross-body refitting tools

---

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — Detailed technical architecture, vendor kit audit, matrix/coordinate math, and exporter design.

## License

Licensed under the **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)** to match Blender's extension ecosystem.
