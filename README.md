# AtelierSL

**A free, open-source Blender 5+ studio extension for creating Second Life rigged clothing and mesh items — from start to finish.**

AtelierSL removes the headache of juggling old Blender versions, paid rigging addons, and incompatible body developer kits. Import your own Second Life body dev kits (or free open-source starter bodies like **Ruth2** and **Roth2**), switch any body cleanly between **A-Pose** and **T-Pose**, import garments from your favorite cloth simulator (such as **Marvelous Designer**, **Fashion Craft**, or **AC9 Cloth Sim**) or model them by hand, rig and clean weights, and export Second Life–ready `.dae` files directly from **Blender 5.2+**.

---

## Key Features

- **Universal Body Dev-Kit Importer & Local Body Library ("Bring Your Own Kit"):** Import almost any Second Life `.blend` dev kit—even old Blender 2.79, 2.8, or 3.3 Avastar kits or Blender 4.5 Standalone kits—straight inside Blender 5+, save it once to your **Local Body Library**, and spawn it into any future project in 1 click.
- **Direct Free Starter ZIP Import (Ruth2 & Roth2):** Point AtelierSL directly at a downloaded `Ruth2-master.zip` or `Roth2-master.zip` from GitHub—no manual zip extraction or folder digging required.
- **Built-In Garment Mesh Importer (`2. Import Garment Mesh` — including Pure-Python Collada `.dae`):** Import garments directly in **Collada (`.dae`)**, **OBJ (`.obj`)**, **FBX (`.fbx`)**, **glTF / GLB (`.glb`/`.gltf`)**, **STL**, or **PLY** right inside Blender 5.2+ (even though Blender 5.0 removed native Collada support!). Automatically strips foreign rigs, skeletons, empties, cameras/lights, and stale vertex groups, auto-scales 100× centimeter cloth-sim exports, and bakes clean transforms.
- **Simulator-Agnostic Garment Prep (`3. Garment Prep (Lining & UVs)`):** Works cleanly with mesh clothing authored in any cloth simulator (**Marvelous Designer**, **Fashion Craft**, **AC9 Cloth Sim**, CLO3D, Blender Cloth) or modeled by hand. Includes 1-click **SL-Safe Thickness / Lining** (**Hem & Cuff Lining** to fix SL backface culling without inner-torso poke-through, plus **Full Thin Solidify** for capes/open coats) and **Fix & Pack UVs [0-1]** (fixes negative-V / stacked UVs for **TextureCraft** & **Substance Painter**). See [Tutorial.md](Tutorial.md).
- **Rig Display & Color-Coded SL Bone Groups:** Cleanly switch between **Stick**, **Octahedral**, and **Wire** bones, toggle **X-Ray**, **Names**, and **Axes**, and show/hide bone categories (`Torso`, `Arms`, `Legs`, `Collision Vol`, `Hands`, `Face`, `Wings/Tail`) with 1-click presets (`Clothing`, `SL Base`, `Volume`, `All`).
- **One-Click A-Pose ↔ T-Pose Switching:** Switch any imported body cleanly between **A-Pose (45°)** and **T-Pose (0°)** for draping or fitting garments, with lossless restoration and automatic SL bind-matrix updates so sleeves upload accurately from either pose.
- **One-Click Rigging, Smart Auto-Body & Side-Aware Leg Transfer (`4. Rigging & Weights`):** Bind garments or paired accessories (shoes, boots, gloves) to the SL rig with smart multi-part Auto-Body detection (automatically combining paired meshes like `Foot_High_L` + `Foot_High_R`), automatic topological **Side-Aware Leg Weight Transfer** for jeans/pants/shorts (eliminating inner-thigh cross-bleed and crotch tearing), topological weight smoothing, max-4 bone enforcement, normalization, and unused-group pruning.
- **Weight Paint Mode Shortcuts, Non-Destructive Test Poses, Live SL Appearance Sliders & Auto-Refine:** Switch between **Object**, **Pose**, and **Weight** modes in 1 click (with an inline Object Data → Vertex Groups reminder), test garment deformation across 8 non-destructive Pose Mode presets (**A-Pose**, **T-Pose**, **Arms Down**, **Arms Raised**, **Leg Spread**, **Walk Stride**, **Sit**, **Torso Twist**), preview **23 live Second Life Appearance Sliders** driven directly by `avatar_lad.xml` (**Height**, **Body Thickness**, **Body Fat**, **Breast Size/Buoyancy/Cleavage**, **Shoulders**, **Belly**, **Love Handles**, **Hip Width**, **Butt Size**, **Saddle Bags**, **Leg/Torso Muscles**, **Arm/Leg/Torso Length**, etc.) plus 1-click **Curvy / Petite / Athletic / Plus** shape QA presets, and optionally run **Auto-Refine Weights** with 1-click **Undo**.
- **SL Pre-Flight Validator, LOD & Physics Helpers:** Catch SL upload & texturing errors *before* exporting (>8 materials, >110 joints, >4 weights/vert, unweighted vertices, unapplied transforms, missing or out-of-bounds `[0, 1]` UVs), generate matching `MED`/`LOW`/`LOWEST` LODs, and build low-poly convex-hull physics shapes for unrigged props.
- **Built-In Second Life `.dae` Exporter for Blender 5+:** Purpose-built for Second Life rigged, fitted-mesh (Bento + Collision Volumes), and unrigged uploads after Blender removed OpenCOLLADA in 5.0.
- **100% EULA-Safe:** AtelierSL never bundles copyrighted vendor body kits or third-party paid addon code.

---

## Tested Body Dev Kits

Verified in Blender 5.3.1:
- **MESHBODY Legacy** (Female & Male, Standalone 2.5.3)
- **Maitreya LaraX** (and Petite)
- **Maitreya Lara** (5.3)
- **eBODY Curvy & Classic**
- **EVE Cristal & Ruby**
- **Ruth2** (v3 & v4 — free open-source female body)
- **Roth2** (v2 — free open-source male body)

---

## What You Need Before Starting

1. **Blender 5.2.0 or newer** (developed and tested on Blender 5.3.1).
2. *(Optional)* **A Cloth Simulator / Garment Design Tool** — AtelierSL does not bundle or hard-code any specific cloth simulator, so you can design and drape garments in whichever package you prefer (or model directly in Blender) and import the resulting mesh into AtelierSL:
   - **[Marvelous Designer](https://www.marvelousdesigner.com/)** — Commercial industry-standard 2D pattern-drafting and 3D cloth simulation software (exports `.obj` / `.fbx`).
   - **[Fashion Craft](https://github.com/opopina/fashioncraft)** — Free, open-source standalone desktop 3D garment design and real-time GPU cloth simulator (Rust/wgpu) with `.obj` and `.glb`/glTF export.
   - **[AC9 Cloth Sim](https://openfashion-labs.github.io/ac9_cloth_sim/)** — Free, open-source Blender 5.2+ extension for 2D sewing patterns and GPU cloth draping directly inside Blender (Windows x64 with NVIDIA GPU).
   - *See [Tutorial.md](Tutorial.md) for step-by-step instructions on exporting mannequins and importing draped garments from each of these packages into AtelierSL.*
3. **A Second Life body `.blend` developer kit:**
   - **Proprietary vendor kits:** Use any `.blend` dev kit you have legally obtained from the body creator (Maitreya, MESHBODY Legacy, eBODY, EVE, etc.).
   - **Free open-source starter bodies (no vendor kit required):**
     - **Ruth2 (Female):** Download the ZIP from [github.com/RuthAndRoth/Ruth2](https://github.com/RuthAndRoth/Ruth2) (*Code → Download ZIP*) and click **Import Ruth2 / Roth2 ZIP** in AtelierSL—no manual unzipping needed!
     - **Roth2 (Male):** Download the ZIP from [github.com/RuthAndRoth/Roth2](https://github.com/RuthAndRoth/Roth2) (*Code → Download ZIP*) and click **Import Ruth2 / Roth2 ZIP** in AtelierSL.
4. **Included Free Test Garment:** This repository includes a ready-to-use sample t-shirt in [`resources/short-t-shirt-larax-retopo.Legacy.obj`](resources/short-t-shirt-larax-retopo.Legacy.obj) so you can practice importing, fitting, rigging, and uploading right away.

---

## Installing the AtelierSL Addon in Blender 5.2+

### From a Release `.zip` Package (Recommended for Users)
1. Download the `atelier_sl-*.zip` release archive.
2. Open **Blender 5.2+**.
3. Go to **Edit → Preferences**.
4. Click **Get Extensions** in the left sidebar.
5. Click the small downward arrow (**▾**) in the top-right corner of the Preferences window and choose **Install from Disk...**.
6. Select the `atelier_sl-*.zip` file and click **Install from Disk**.
7. Confirm **AtelierSL** appears in the list with its checkbox enabled, then close Preferences.

### From a Local Source Folder (For Testers / Developers)
If you have the `AtelierSL` repository folder on disk:
1. Locate your Blender extensions directory:
   - **Standard Windows install:** `%APPDATA%\Blender Foundation\Blender\5.3\extensions\user_default\`
   - **Portable Windows install:** `<BlenderFolder>\portable\extensions\user_default\`
2. Copy (or symlink/junction) the `atelier_sl` folder into `extensions\user_default\atelier_sl`.
3. Restart Blender, go to **Edit → Preferences → Add-ons**, search for **AtelierSL**, and check the box to enable it.

---

## Step-by-Step Guide (No Coding Required)

> **Tip:** Always test your first uploads on the **Second Life Beta Grid (Aditi)** where uploads use free test Lindens instead of spending L$ on the main grid!

### Step 1: Open the AtelierSL Panel in Blender
1. Launch **Blender 5.2+**.
2. Delete the default cube for a clean workspace (click the cube, press `X`, click **Delete**).
3. Move your mouse over the main **3D Viewport** and press the **`N`** key on your keyboard to open the right-hand sidebar.
4. Click the vertical **AtelierSL** tab on the right edge of the sidebar.
   - *Don't see the tab?* Open **Edit → Preferences → Add-ons**, search for **AtelierSL**, and verify its checkbox is ticked.

---

### Step 2: Import (or Spawn) a Body Dev Kit & Choose Your Pose
1. In the **AtelierSL** sidebar under **1. Body Kits & Library**:
   - **First time with a vendor `.blend` kit:** Click **Import & Normalize Dev Kit**, choose your `.blend` file, leave **Save to Local Body Library** checked, and click **Import & Normalize Dev Kit**.
   - **First time with free Ruth2 / Roth2:** Click **Import Ruth2 / Roth2 ZIP** and choose your downloaded `Ruth2-master.zip` or `Roth2-master.zip` directly!
   - **Next time you start a new project:** Simply pick your saved body from the **Local Body Library** dropdown and click **Spawn Body** (takes less than a second!).
2. **Optional — Switch between A-Pose and T-Pose:**
   - Click **`A-Pose (45°)`** or **`T-Pose (0°)`**.
   - **Use A-Pose (45°)** when draping in Marvelous Designer / Fashion Craft / AC9 Cloth Sim or fitting A-pose garments (like the included test t-shirt).
   - **Use T-Pose (0°)** when fitting garments authored with horizontal T-pose sleeves.
3. **Optional — Customize Rig Display:**
   - Expand the **Rig Display** sub-panel right below **1. Body Kits & Library** to toggle **Stick / Octahedral / Wire** bone style, **X-Ray / Names / Axes**, or toggle specific color-coded bone groups (`Torso / Core`, `Arms`, `Legs`, `Collision Vol`, `Hands`, `Face`, `Wings / Tail`) and quick presets (**Clothing**, **SL Base**, **Volume**, **All**).
4. **Hide extra body parts you don't need right now:** In the **Outliner** (top-right panel), expand the `AtelierSL: ...` collection and click the **eye icon** to hide extra foot heights, nails, or body archetypes until only the single body you want to fit onto is visible (for example, `1. Legacy (f) Bare Foot` or `1. LaraX_DevKit`).

> **Importing clothing from a cloth simulator?** Follow [Tutorial.md](Tutorial.md) for preparing a draping mannequin and importing mesh garments from **Marvelous Designer**, **Fashion Craft**, or **AC9 Cloth Sim** before moving to rigging below.

---

### Step 3: Test Option A — Export an Unrigged Item (Fastest First Test)
Before testing rigged clothing, try a 1-minute unrigged upload using the included test t-shirt to confirm your Blender → Second Life pipeline works:
1. Import the sample t-shirt: go to **File → Import → Wavefront (.obj)** and open `AtelierSL/resources/short-t-shirt-larax-retopo.Legacy.obj`.
   - *(Alternative: press `Shift + A` → **Mesh** → **Cube** if you want an ultra-fast geometric test.)*
2. Verify it has a UV map (check the green triangle **Data** tab → **UV Maps**; the included t-shirt already has one).
3. **Apply scale, rotation, and position:** Select the t-shirt in Object Mode and press **`Ctrl + A` → All Transforms**.
4. With **only the t-shirt selected**, look at the **AtelierSL** panel under **7. Pre-Flight, LODs & Export**. It should say `Selected Meshes: 1`.
5. Click **Export Second Life (.dae)**.
6. **Change the filename** at the bottom of the file browser (for example, `test_tshirt_unrigged.dae` — don't leave the default untitled filename), uncheck **Export Rigged / Fitted Mesh** if you want a strictly static prop, and click **Export Second Life (.dae)**.
7. Check the **Last Export** box right inside the **AtelierSL** panel to confirm it succeeded (shows filename and triangle count).
8. In Second Life, go to **Build → Upload → Mesh Model...**, select `test_tshirt_unrigged.dae`, click **Calculate weights & fee**, and **Upload**.
   - **Expected result:** The t-shirt rezzes cleanly on the ground at normal human scale, facing forward, with smooth shading and intact UVs.
   - **If upload fails or looks wrong:**
     - *Huge or tiny size?* You skipped `Ctrl + A → All Transforms` before exporting.
     - *Gray / missing texture capability?* Verify the mesh has a UV map in Blender (**Data** tab → **UV Maps**).
     - *Parsing error in SL?* Confirm you selected only a Mesh object (not a Camera, Light, or Armature) and saved with a `.dae` extension.

---

### Step 4: Test Option B — Rig & Export a Fitted Garment

#### Fast One-Click Method (Recommended)
1. **Import or create your garment positioned over the normalized body:**
   - Under **2. Import Garment Mesh**, click **Collada (.dae)**, **OBJ (.obj)**, **FBX**, **glTF/GLB**, **STL**, **PLY**, or **Import Any Mesh (Auto-Detect)** (with **Strip Rigs/Weights** and **Auto-Fix CM** enabled by default).
   - **Easiest option (included test t-shirt):** Click **OBJ (.obj)** and select `AtelierSL/resources/short-t-shirt-larax-retopo.Legacy.obj`. Make sure your imported body is in **A-Pose (45°)** (click **`A-Pose (45°)`** in the AtelierSL panel if you imported a T-pose body!). Adjust position/scale slightly if needed so it wraps cleanly around the torso and shoulders.
2. *(Optional — Cloth-Sim Garment Prep)* If your garment came from **Fashion Craft**, **Marvelous Designer**, or **AC9 Cloth Sim**, expand **3. Garment Prep (Lining & UVs)**:
   - Click **Add SL Thickness / Lining** (recommended: **Hem & Cuff Lining** so open sleeves, hems, and necklines aren't invisible from inside under Second Life's backface culling, without doubling the whole torso; or choose **Full Thin Solidify** for capes/open jackets).
   - Click **Fix & Pack UVs [0-1]** (**Per Material [0-1]** for Second Life + TextureCraft / Substance Painter) to flip negative-V pattern UVs upright and pack every island cleanly inside `[0, 1]` with padding. *(Skip UV repacking if your mesh already has finished image textures mapped to its existing UVs!)*
3. **Bind & Transfer Weights in one click:**
   - Select **only your garment mesh** in Object Mode.
   - In the **AtelierSL** panel under **4. Rigging & Weights**:
     - Leave **Body** blank to use the auto-detected visible body mesh(es) (shown as `Auto-body: ...`, including paired parts like `Foot_High_L + Foot_High_R` for shoes!), or pick a specific body mesh manually.
     - Keep **Smooth Passes** at `2` (or set `0` if you plan to run **Auto-Refine Weights** for tightest skin-lock on elbows/hips).
     - Click **Bind & Transfer Weights**.
   - AtelierSL automatically applies transforms, transfers SL bone weights from the body (using topological Side-Aware Leg Transfer for split-leg trousers/jeans and multi-part transfer for paired extremities), smooths rough transitions, enforces Second Life's max-4 weights/vertex limit, normalizes to `1.0`, prunes empty groups, and binds the garment to the `_SL_Rig`.
4. **Run SL Pre-Flight Check (and optional LODs):**
   - Still with your garment selected, under **7. Pre-Flight, LODs & Export**, click **Check SL Readiness**. Confirm the box shows **Ready (0 issues)** (if you edited weights manually later, click **Smooth Weights** or **Clean & Limit (Max 4)** to fix warnings).
   - *(Optional)* Click **Generate LODs** to create `MED`, `LOW`, and `LOWEST` copies in an `AtelierSL LODs:` collection (weights, UVs, and materials preserved) for lower Land Impact / custom LOD upload.
   - *(For unrigged props)* Click **Physics Hull** to create a lightweight `<name>_PHYS` convex hull for the SL Uploader's Physics tab.
5. **Export your rigged `.dae` file:**
   - Still under **7. Pre-Flight, LODs & Export**, confirm `Selected Meshes: 1` (only your garment selected) and click **Export Second Life (.dae)**.
   - Give your export a clear filename (e.g., `test_tshirt_legacy.dae`), keep all three default boxes checked (`Rotate to SL +X Forward`, `Export Rigged / Fitted Mesh`, `Apply Non-Armature Modifiers`), and click **Export Second Life (.dae)**.
   - Confirm the result right inside the **Last Export** box in the AtelierSL panel. *(Want Blender's full log too? Switch any editor corner to **Scripting → Info**, or on Windows click **Window → Toggle System Console**.)*

#### Manual Blender Method (Alternative)
If you prefer to perform the rigging steps manually without using the one-click button:
1. Position your garment over the body, confirm it has a UV map, and in Object Mode press **`Ctrl + A` → All Transforms**.
2. **Transfer weights:** Open the **Modifiers** tab (blue wrench) → **Add Modifier → Edit → Data Transfer** → set **Source** to the visible body mesh → check **Vertex Data** → click **Vertex Groups** → set **Mapping** to **Nearest Face Interpolated** → click **Generate Data Layers** → click the down-arrow and choose **Apply**.
3. **Connect to the SL rig:** Click **Add Modifier → Deform → Armature** → set **Object** to the `_SL_Rig`. *(Optional)* Hold `Shift`, click `_SL_Rig`, press `Ctrl + P` → **Object (Keep Transform)**.
4. Follow Steps 3–4 above to check readiness and export your `.dae`.

---

### Step 5: Checking, Smoothing & Adjusting Weights (Before Uploading)
Nearest-surface weight transfer gets you ~90% of the way there, especially on form-fitting tops. Checking and smoothing weights takes 2 minutes and prevents jagged creases in Second Life:

1. **Test movement live with Test Poses (`4. Weight Paint & Test Poses`):**
   - Click any non-destructive preset in **Test Poses** (**A-Pose**, **T-Pose**, **Arms Down**, **Arms Raised**, **Leg Spread**, **Walk Stride**, **Sit**, **Torso Twist**) to check how your garment deforms—you can even switch poses while staying in **Weight Paint** mode!
   - *(Optional — Body-Aware Auto-Refine + Undo)* If flowing skirts, sleeves, or underarms show jagged folds in Walk/Sit/Arms Raised, click **Auto-Refine Weights** (`All QA Poses` or `Current Pose`). AtelierSL locks skin-hugging areas (`≤ 1.8 cm`, such as elbows, ribs, and buttocks) to prevent poke-through while smoothing loose strained regions (flowing skirt pleats, wide sleeves), keeping SL's max-4 bone limit intact. Click **Undo** right beside it at any time—even after switching poses to inspect—to restore your exact previous weights.
   - Or click the **Pose** mode shortcut button to manually rotate individual bones (`mShoulderLeft`, `mTorso`, `mHipLeft`) with `R`.
   - When finished testing, click **Reset to Rest Pose** to snap cleanly back to rest pose.
2. **Inspect & paint bone weights in Weight Paint Mode:**
   - Click the **Weight** mode shortcut button under **4. Weight Paint & Test Poses** (it automatically remembers your garment mesh and returns straight to it even after posing the rig).
   - As shown in the panel tip, open the green triangle **Object Data** tab in the Properties panel → **Vertex Groups** to pick any bone (`mChest`, `mShoulderLeft`, `mHipLeft`, `LEFT_PEC`, `BELLY`, etc.) and view its heat map (**Dark Blue** = 0%, **Green/Yellow** = medium, **Red** = 100%).
3. **Smooth rough weight transitions:**
   - While in **Weight Paint** mode, open the top **Weights** menu → **Smooth**.
   - In the small Adjust Last Operation box (bottom-left of the 3D Viewport), set:
     - **Subset:** `All Groups` (or `Active Group` if fixing just one bone)
     - **Factor:** `0.5`
     - **Iterations:** `2` to `4`
   - This blends harsh seams around armpits, shoulders, and waistlines.
4. **Enforce Second Life's 4-Bone Limit & Normalize:**
   - Still in **Weight Paint** mode, go to **Weights → Limit Total**, set **Subset** to `All Groups` and **Limit** to **`4`** (Second Life allows at most 4 bones per vertex; AtelierSL's exporter also enforces this automatically, but doing it before smoothing gives cleaner results).
   - Go to **Weights → Normalize All** (uncheck *Lock Active* so every vertex's weights add up cleanly to `1.0`).
5. **Hand-paint spot fixes (optional):**
   - If a stray spot on the sleeve is weighted to `CHEST`, select `CHEST` in Vertex Groups, pick the **Subtract** (or **Draw** with Weight `0.0`) brush, and gently brush it away—or use the **Blur** brush to soften sharp edges.
   - Return to **Object Mode** (`Ctrl + Tab` → **Object Mode**) and re-export your `.dae`.

---

### Step 6: Upload & Verify in Second Life (or Firestorm)
1. In your Second Life viewer, go to **Build → Upload → Mesh Model...** and choose your `.dae` file.
2. Give the item a name at the top.
3. Click the **Upload Options** (or **Rigging**) tab:
   - For **rigged clothing**, check **`[x] Include skin weight`**.
   - Leave **`[ ] Include joint positions`** **UNCHECKED** for standard clothing (only check that for custom-proportioned non-human avatars).
   - *(Preview check: Your garment should appear cleanly shaped on the preview model without exploding or stretching.)*
4. Click **Calculate weights & fee**, then click **Upload**.
5. Right-click the uploaded item in your Inventory → **Wear** (or **Add**).
6. **Verify fitted mesh:** Open **Edit Shape** and move your **Appearance Sliders** (Body Fat, Breast Size, Hips, Torso Muscle), and walk/sit/dance to confirm the garment moves smoothly with your body!

---

### Common First-Test Pitfalls
- **"Selected Meshes: 0" / Export button greyed out:** Make sure you clicked your garment mesh in **Object Mode** (not the Armature skeleton).
- **Garment uploaded sideways or backwards:** Make sure **Rotate to SL +X Forward** is checked in the export dialog.
- **Sleeves bent upward or downward 45° in SL:** Make sure you used AtelierSL's **`A-Pose (45°)` / `T-Pose (0°)`** buttons rather than posing the armature manually without updating bind matrices.
- **No "Include skin weight" option in SL Uploader:** Make sure your garment has an **Armature** modifier pointing to the `_SL_Rig` and that you clicked **Generate Data Layers** + **Apply** on the Data Transfer modifier before exporting.
- **Export warning about >8 materials:** Second Life allows a maximum of 8 material faces per mesh object. Merge extra materials before uploading.

---

## Roadmap

- [x] **Architecture & Multi-Kit Audit** (6 proprietary kits + Ruth2 & Roth2 verified in Blender 5.3.1)
- [x] **v1.0 — Milestone 1:** Extension scaffold, Universal Kit Normalizer, Lossless A-Pose ↔ T-Pose Switcher, Pure-Python SL Collada 1.4.1 Exporter + automated test suite
- [x] **v1.0 — Milestone 2:** One-click Bind & Smart Weight Transfer, Topological Smoothing & 4-bone Weight Hygiene, Pre-Flight SL Validator, LOD & Physics Hull generators
- [x] **v1.0 — Milestone 3:** Local Body Library Browser, Direct Free Starter ZIP Import (**Ruth2** & **Roth2**), **Rig Display** Bone Visibility Panel, **Import Garment Mesh** (pure-Python `.dae`, `.obj`, `.fbx`, `.glb`/`.gltf`, `.stl`, `.ply`), **Garment Prep** (SL Lining & UVs), **Weight Paint & Test Poses** (Mode Shortcuts, 8 QA Poses & Auto-Refine), and **Live SL Appearance Sliders** (`avatar_lad.xml`)
- [ ] **v1.0 — Milestone 4:** Second Life Beta Grid (Aditi) multi-body verification, [Tutorial.md](Tutorial.md) walkthroughs, & public extension `.zip` release packaging
- [ ] **v2.0:** Flow-aligned quad topology remeshing and cross-body refitting tools

---

## Contributors & Acknowledgements

- **Blu Laszlo** (`@blulaszlo-sl`) — Creator, design direction, Second Life testing, and maintainer.
- **Antigravity (Google DeepMind)** — AI engineering co-contributor (architecture, pure-Python Collada importer/exporter, rigging/weight-transfer algorithms, SL Appearance Slider engine, and automated test suite).
- **Ruth2 / Roth2 Community** — Shin Ingen, Ada Radius, and the RuthAndRoth contributors for the open-source starter bodies.

---

## Technical Documentation & License

- [Tutorial.md](Tutorial.md) — Step-by-step guide for bringing garments from Marvelous Designer, Fashion Craft, and AC9 Cloth Sim into AtelierSL.
- [TODO.md](TODO.md) — Active task list and upcoming documentation/release items.
- [ARCHITECTURE.md](ARCHITECTURE.md) — Technical architecture, vendor kit audit, matrix math, and Collada exporter specification.
- **AtelierSL Code License:** GNU General Public License v3.0 or later (`GPL-3.0-or-later`).
- **Planned Optional Starter Bodies (Ruth2 & Roth2):** Open-source avatar meshes by Shin Ingen, Ada Radius, and the RuthAndRoth community (`AGPL-3.0-or-later`, UV maps `CC-BY` Linden Lab), distributed separately/clearly attributed with their original license files intact.
