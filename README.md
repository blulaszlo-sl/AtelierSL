# AtelierSL

**A free, open-source Blender 5+ studio extension for creating Second Life rigged clothing and mesh items — from start to finish.**

AtelierSL removes the headache of juggling old Blender versions, paid rigging addons, and incompatible body developer kits. Import your own Second Life body dev kits (or use free open-source starter bodies like **Ruth2** and **Roth2**), design your garments manually or with [AC9 Cloth Sim](https://openfashion-labs.github.io/ac9_cloth_sim/), rig and clean weights, and export Second Life–ready `.dae` files directly from **Blender 5.2+**.

---

## Key Features

- **Universal Body Dev-Kit Importer ("Bring Your Own Kit"):** Open almost any Second Life `.blend` dev kit—even old Blender 2.79, 2.8, or 3.3 Avastar kits or Blender 4.5 Standalone kits—straight inside Blender 5+. AtelierSL cleans out broken legacy controls, turns the avatar to face forward, and keeps the exact rigging data Second Life expects.
- **Built-In Second Life `.dae` Exporter for Blender 5+:** Blender removed its old Collada exporter after version 4.5. AtelierSL includes a brand-new exporter written specifically for Second Life rigged, fitted-mesh (Bento + Collision Volumes), and unrigged uploads.
- **Free Starter Bodies Planned (Ruth2 & Roth2):** For creators who do not yet own proprietary vendor kits, AtelierSL plans to offer normalized open-source **Ruth2** (female, with partial Maitreya Lara 5.3 fit compatibility) and **Roth2** (male) starter bodies with full open-source attribution.
- **Optional AC9 Cloth Sim Integration:** Works alongside the free **AC9 Cloth Sim** addon in Blender 5.2+ for 2D-pattern-to-3D cloth draping.
- **100% EULA-Safe:** AtelierSL never bundles copyrighted vendor body kits or third-party paid addon code.

---

## Tested Body Dev Kits

Verified in Blender 5.3.1:
- **MESHBODY Legacy** (Female & Male, Standalone 2.5.3)
- **Maitreya LaraX** (and Petite)
- **Maitreya Lara** (5.3)
- **eBODY Curvy & Classic**
- **EVE Cristal & Ruby**
- **Ruth2** (v3 & v4 — free open-source female starter body)
- **Roth2** (v2 — free open-source male starter body)

---

## Requirements

- **Blender 5.2.0 or newer** (developed and tested on Blender 5.3.1)
- *(Optional)* **AC9 Cloth Sim 0.6.1+** (Windows x64 with NVIDIA GPU) for sewing & draping 2D patterns
- A Second Life body `.blend` developer kit (either your own vendor kit, or a free Ruth2/Roth2 `.blend`)

---

## Step-by-Step Guide (No Coding Required)

> **Tip:** Always test your first uploads on the **Second Life Beta Grid (Aditi)** where uploads use free test Lindens instead of spending L$ on the main grid!

### Step 1: Open the AtelierSL Panel in Blender
1. Launch **Blender 5.3+**.
2. Delete the default cube if you want a clean scene (click the cube, press `X`, click **Delete**).
3. Move your mouse over the main **3D Viewport** and press the **`N`** key on your keyboard to open the right-hand sidebar.
4. Click the vertical **AtelierSL** tab on the right edge of the sidebar.
   - *Don't see the tab?* Go to **Edit → Preferences → Add-ons**, search for **AtelierSL**, and make sure its checkbox is ticked.

---

### Step 2: Import a Body Dev Kit
1. In the **AtelierSL** panel, under **1. Body Dev Kit (BYOK)**, click **Import & Normalize Dev Kit**.
2. Browse to any Second Life body `.blend` file on your computer (for example, Legacy, Maitreya Lara/LaraX, eBODY, EVE, or Ruth2/Roth2) and click **Import & Normalize Dev Kit**.
3. Wait about 1 second. AtelierSL will:
   - Strip out broken legacy rig controls and wireframe clutter.
   - Turn the body so it faces cleanly toward the front (`Numpad 1`).
   - Show a summary in the AtelierSL panel (Kit name, A-Pose or T-Pose, and bone count).
4. **Hide parts you don't need right now:** In the **Outliner** (top-right list of objects), expand the new `AtelierSL: ...` collection and click the **eye icon** to hide extra foot heights, nails, or body archetypes until only the one body you want to fit onto is visible (for example, `1. Legacy (f) Bare Foot` or `1. LaraX_DevKit`).

---

### Step 3: Test Option A — Export a Simple Unrigged Item (Fastest First Test)
Before testing rigged clothing, try a 30-second unrigged upload to confirm everything works end-to-end:
1. Press `Shift + A` → **Mesh** → **Cube** (or any mesh object you sculpted/modeled).
2. Make sure the object has a UV map (default Blender shapes already do).
3. With **only your object selected**, look at the **AtelierSL** panel under **2. Second Life Export**. It should say `Selected Meshes: 1`.
4. Click **Export Second Life (.dae)**, pick a folder and filename (e.g., `test_box.dae`), and click **Export Second Life (.dae)**.
5. Upload `test_box.dae` in Second Life (**Build → Upload → Mesh Model...**).

---

### Step 4: Test Option B — Rig & Export a Fitted Test Garment (Milestone 1 Manual Weight Transfer)
> *Note: In Milestone 2, AtelierSL will add a one-click "Bind & Transfer Weights" button. For Milestone 1 testing, you can do it in 4 quick Blender clicks below:*

1. **Create or import your garment mesh** positioned around the normalized body (for a quick test, add a cylinder around the waist/chest, delete the top and bottom cap faces, and add a few horizontal loop cuts with `Ctrl + R` so it can bend smoothly).
   - Give your garment a UV map (in **Edit Mode**, press `A` to select all, press `U` → **Smart UV Project** → **OK**).
   - Return to **Object Mode** (`Tab`).
   - Apply transforms on your garment: press `Ctrl + A` → **All Transforms**.
2. **Transfer weights from the body to your garment:**
   - Select your **garment**.
   - Open the **Modifiers** tab (blue wrench icon in the right-hand Properties panel).
   - Click **Add Modifier → Edit → Data Transfer**.
   - Set **Source** to the visible body mesh (e.g., `1. Legacy (f) Bare Foot` or `1. LaraX_DevKit`).
   - Tick **Vertex Data**, click **Vertex Groups**, and set **Mapping** to **Nearest Face Interpolated**.
   - Click **Generate Data Layers**, then click the little down-arrow next to the modifier's camera icon and click **Apply**.
3. **Connect your garment to the normalized SL skeleton:**
   - Still with your **garment** selected, click **Add Modifier → Deform → Armature**.
   - Set **Object** to the AtelierSL rig (it ends in `_SL_Rig`, e.g., `Legacy_SL_Rig`).
   - *(Optional)* Hold `Shift`, click the `_SL_Rig`, press `Ctrl + P` → **Object (Keep Transform)** so it stays organized under the rig.
4. **Export your rigged `.dae` file:**
   - Click **only your garment mesh** in the 3D Viewport (do **not** select the body mesh or the rig — `Selected Meshes: 1` should appear in the AtelierSL panel).
   - Click **Export Second Life (.dae)**.
   - In the save dialog's right-hand options sidebar, keep all three default boxes checked:
     - `[x] Rotate to SL +X Forward`
     - `[x] Export Rigged / Fitted Mesh`
     - `[x] Apply Non-Armature Modifiers`
   - Choose a filename (e.g., `test_tunic.dae`) and click **Export Second Life (.dae)**.
   - Check the bottom status bar in Blender — it will confirm e.g. `Exported 1 mesh(es) [Rigged (18 joints), 240 tris]`.

---

### Step 5: Upload & Verify in Second Life (or Firestorm)
1. In your Second Life viewer, go to **Build → Upload → Mesh Model...** and choose your `.dae` file.
2. Give the item a name at the top.
3. Click the **Upload Options** (or **Rigging**) tab:
   - For **rigged clothing**, check **`[x] Include skin weight`**.
   - Leave **`[ ] Include joint positions`** **UNCHECKED** for normal clothing (only check that for custom-proportioned non-human avatars).
   - *(Tip: If the preview shows your garment smoothly wearing on the default avatar shape without exploding or stretching to infinity, the rigging & bind matrices worked!)*
4. Click **Calculate weights & fee**, then click **Upload**.
5. Right-click the uploaded item in your Inventory → **Wear** (or **Add**), and test moving your **Appearance Sliders** (Body Fat, Breast Size, Hips, Torso Muscle) and playing an animation/walk to verify the fitted mesh moves cleanly with your avatar!

---

### Common First-Test Pitfalls
- **"Selected Meshes: 0" / Export button greyed out:** Make sure you clicked your garment mesh in Object Mode (not the Armature skeleton).
- **Garment uploaded sideways or backwards:** Make sure **Rotate to SL +X Forward** is checked in the export dialog.
- **No skin weights option in SL Uploader:** Make sure your garment has an **Armature** modifier pointing to the `_SL_Rig` and that you clicked **Generate Data Layers** + **Apply** on the Data Transfer modifier before exporting.
- **Export warning about >8 materials:** Second Life allows a maximum of 8 material faces per mesh object. Merge extra materials before uploading.

---

## Roadmap

- [x] **Architecture & Multi-Kit Audit** (6 proprietary kits + Ruth2 & Roth2 verified in Blender 5.3.1)
- [x] **v1.0 — Milestone 1:** Extension scaffold, Universal Kit Normalizer, Pure-Python SL Collada 1.4.1 Exporter + automated test suite
- [ ] **v1.0 — Milestone 2:** One-click Bind & Smart Weight Transfer, 4-bone Weight Hygiene, Pre-Flight SL Validator, LOD helpers
- [ ] **v1.0 — Milestone 3:** AC9 Cloth Sim Bridge, Local Body Library Browser, and Optional Free Starter Bodies Pack (**Ruth2** & **Roth2**)
- [ ] **v1.0 — Milestone 4:** Second Life Beta Grid (Aditi) upload verification & public extension `.zip` release
- [ ] **v2.0:** Live SL Appearance Sliders (`avatar_lad.xml`), QA pose library, and cross-body refitting tools

---

## Technical Documentation & License

- [ARCHITECTURE.md](ARCHITECTURE.md) — Technical architecture, vendor kit audit, matrix math, and Collada exporter specification.
- **AtelierSL Code License:** GNU General Public License v3.0 or later (`GPL-3.0-or-later`).
- **Planned Optional Starter Bodies (Ruth2 & Roth2):** Open-source avatar meshes by Shin Ingen, Ada Radius, and the RuthAndRoth community (`AGPL-3.0-or-later`, UV maps `CC-BY` Linden Lab), distributed separately/clearly attributed with their original license files intact.
