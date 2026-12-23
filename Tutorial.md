# AtelierSL Cloth Simulator Import Tutorial

This tutorial outlines how to prepare a Second Life body mannequin from **AtelierSL**, drape clothing in your preferred cloth simulator, and bring the finished garment mesh back into **AtelierSL** for rigging, weight cleanup, and Second Life `.dae` export.

Supported cloth simulation workflows covered here:
- **[Marvelous Designer](https://www.marvelousdesigner.com/)** (commercial standalone)
- **[Fashion Craft](https://github.com/opopina/fashioncraft)** (free, open-source standalone)
- **[AC9 Cloth Sim](https://openfashion-labs.github.io/ac9_cloth_sim/)** (free, open-source Blender 5.2+ extension)

> **Important Rule for All Simulators:** Keep your body mannequin at **1:1 metric scale** (`1.0 BU = 1.0 meter`) and in the **same pose** (`A-Pose` or `T-Pose`) when draping and when returning to AtelierSL. Do not move or rescale the AtelierSL body rig between exporting the mannequin and importing the garment.

---

## Step 1: Prepare the Body Mannequin in AtelierSL

1. Open **Blender 5.2+** and open the **AtelierSL** sidebar (`N` key → **AtelierSL** tab).
2. Under **1. Body Kits & Library**, import your body dev kit (or spawn a saved body from your **Local Body Library**).
3. **Choose your draping pose:**
   - Click **`A-Pose (45°)`** (recommended for almost all sleeves, jackets, tops, and dresses—gives cleaner shoulder and underarm drapes).
   - *(Optional)* Click **`T-Pose (0°)`** only if your pattern library specifically expects horizontal arms.
4. In the **Outliner**, hide extra body variants (alternate feet, nails, archetypes) so only the single target body mesh is visible.
5. **Create or export your mannequin:**
   - **For external apps (Marvelous Designer, Fashion Craft):**
     1. Select **only** the visible body mesh in Object Mode.
     2. Go to **File → Export → Wavefront (.obj)** (or **glTF 2.0 (.glb)** for Fashion Craft if preferred).
     3. Check **Selection Only** and **Apply Modifiers** so the exported avatar reflects the current A-Pose/T-Pose cleanly.
     4. Keep Scale at `1.0` (meters), Forward Axis `-Z` / Up Axis `Y` (standard OBJ convention so the avatar stands upright facing forward in external cloth sims).
   - **For in-Blender tools (AC9 Cloth Sim or Blender's built-in Cloth modifier):**
     1. Select the visible body mesh and duplicate it (`Shift + D`, then `Right-Click` to leave it in place).
     2. Unparent the duplicate (`Alt + P` → **Clear and Keep Transformation**), apply/convert it to a static mesh (**Object → Convert → Mesh**), and move it to a separate collection (e.g., `Mannequin`).
     3. *(Optional)* In Edit Mode (`Tab`), select all (`A`) and run **Mesh → Clean Up → Merge by Distance** (`0.0001 m`) and **Mesh → Normals → Recalculate Outside** (`Shift + N`) to prevent cloth snagging on UV seam splits.
     4. Hide the original rigged SL body while draping—never delete it, because you will copy weights from it in Step 4.

---

## Step 2: Export / Bring Your Draped Garment into AtelierSL

Follow the section below that matches your cloth simulator.

### Option A: Marvelous Designer
1. **In Marvelous Designer:**
   - Import your exported mannequin `.obj` as an **Avatar** at **Meter (`m`)** scale (verify the avatar height is ~1.6–1.9 m, not 160 m or 1.6 cm).
   - Draft, sew, and drape your garment onto the avatar.
   - *(Recommended for SL)* Use **Remesh / Quad** or keep particle distance moderate (e.g., `10–15 mm`)—or plan to retopologize in Blender—so your final mesh stays well within Second Life's triangle budget (ideally under ~10,000–25,000 tris for fitted clothing).
   - Arrange your 2D patterns inside the `0–1` UV tile in Marvelous Designer's **UV Editor**.
   - Export via **File → Export → OBJ (Selected)** (or **FBX**):
     - **Single Object** (or Multiple Objects only if you intentionally want separate SL linkset parts)
     - **Thin** (for most SL garments—use **Thick** sparingly or add controlled solidify/edge-lip geometry in Blender to save triangles)
     - **Weld** (welds sewn pattern seams into a continuous mesh so weights transfer cleanly across seams)
     - **Scale:** `m` (100% / 1.0 to match Blender meters)
     - **Unified UV Coordinates** checked (so your flat-pattern UVs stay packed inside `0–1`)
2. **Back in Blender (AtelierSL scene):**
   - Go to **File → Import → Wavefront (.obj)** (or **FBX**) and select your exported garment.
   - Confirm the garment sits cleanly over the AtelierSL body in the exact same pose and scale.
   - If the garment came in 100× too big or too small, fix the unit mismatch (`m` vs `cm` / `mm`) on export or scale around the World Origin `(0, 0, 0)` before applying transforms.

### Option B: Fashion Craft (`github.com/opopina/fashioncraft`)
1. **In Fashion Craft:**
   - Load your exported AtelierSL mannequin (`.obj` or `.glb`) into Fashion Craft and verify it stands upright at human metric scale.
   - Draft your 2D sewing patterns (or import DXF-AAMA/ASTM patterns), assign seams, and run the GPU cloth simulation until the drape settles cleanly.
   - Lay out your UVs in Fashion Craft's UV editor so textures/logos map cleanly.
   - Export the draped garment as **`.obj`** or **`.glb` / glTF**.
2. **Back in Blender (AtelierSL scene):**
   - Import via **File → Import → Wavefront (.obj)** or **File → Import → glTF 2.0 (.glb/.gltf)**.
   - Confirm the garment aligns directly on top of your AtelierSL body mesh. If Fashion Craft exported with an axis rotation or offset, align it to the body in Object Mode (do not move the body/rig).
   - If pattern panels were exported with unwelded seam edges, weld them in Step 3 using **Merge by Distance** so vertices do not split open when the avatar moves in Second Life.

### Option C: AC9 Cloth Sim (`openfashion-labs.github.io/ac9_cloth_sim`)
1. **Inside the same Blender 5.2+ scene:**
   - Assign your static duplicate mannequin (from Step 1) as AC9 Cloth Sim's **Body** collision object.
   - Switch to AC9's pattern workspace, draft/sew your 2D garment panels, and run the cloth simulation until you are happy with the drape.
   - If you use AC9's retopology/guide export, generate your draped guide mesh; otherwise select your simulated garment mesh on the desired frame.
2. **Freeze a clean standalone copy for AtelierSL** *(keeps your original AC9 simulation editable)*:
   - Select the draped AC9 mesh in Object Mode.
   - If the mesh has helper shape keys (such as `UVMap_Flattened`), make sure **Shape Key Edit / Pin** is OFF and `UVMap_Flattened` is muted/set to `0.0` so the 3D draped shape is active.
   - Duplicate the mesh (`Shift + D`, `Right-Click`) and run **Object → Convert → Mesh** to bake the evaluated drape and modifiers into a static mesh.
   - Delete any remaining shape keys (in **Data → Shape Keys**, remove all shape keys so `Basis` / `UVMap_Flattened` don't interfere with SL export) while keeping the **UV Map** intact.
   - Move the clean copy into a dedicated `Garments` collection, hide the AC9 simulation objects and static mannequin, and unhide your original rigged AtelierSL body.

---

## Step 3: Pre-Rigging Mesh Cleanup Checklist

Before rigging any garment imported from a cloth simulator, run through this quick checklist in Blender:

1. **Apply Transforms:** Select the garment in Object Mode and press **`Ctrl + A` → All Transforms** (Location `0`, Rotation `0`, Scale `1`).
2. **Weld Open Pattern Seams (if needed):** In Edit Mode (`Tab`), press `A`, then **Mesh → Clean Up → Merge by Distance** (try `0.0005 m` to `0.0015 m`). Check visually that sewn seams closed cleanly without collapsing narrow hems or collars.
3. **Check Face Normals:** Enable **Viewport Overlays → Face Orientation**. Outside faces should be **blue** (not red). If inverted, press `A` in Edit Mode and run **`Shift + N`** (*Recalculate Outside*).
4. **Check Polygon Count / Retopology:**
   - Cloth simulators often produce dense triangulated meshes (`30k–150k+` tris). For Second Life, aim for clean quads/triangles under ~10k–25k tris (lower is better for Land Impact and viewer FPS) via remeshing, decimation, or retopology before rigging.
5. **Verify UVs & Materials:**
   - Open **Data (green triangle) → UV Maps** and confirm at least one UV map exists (pattern-based UVs from Marvelous Designer, Fashion Craft, and AC9 are great for texturing!).
   - Confirm the mesh has **8 or fewer material slots** (Second Life's hard per-mesh face limit).
6. **Delete Any Leftover Vertex Groups / Armature Modifiers:** Ensure the garment starts clean with no stale armature modifiers from another rig.

---

## Step 4: Rig, Validate & Export in AtelierSL

1. Make sure your **original rigged AtelierSL body** is visible (and your temporary static draping mannequin is hidden).
2. Select **only your cleaned garment mesh** in Object Mode.
3. Open **2. Rigging & Weights** in the **AtelierSL** sidebar:
   - Confirm `Auto-body:` shows your target SL body (or pick it in the **Body** selector).
   - Keep **Smooth Passes** at `2` (adjust `0–4` depending on mesh density).
   - Click **Bind & Transfer Weights**.
4. **Test movement & refine/paint weights (`3. Weight Paint & Test Poses`):**
   - Click any non-destructive preset in **Test Poses** (**A-Pose**, **T-Pose**, **Arms Down**, **Arms Raised**, **Leg Spread**, **Walk Stride**, **Sit**, **Torso Twist**) to inspect garment deformation.
   - *(Optional)* Click **Auto-Refine Weights for Poses** (`All QA Poses` or `Current Pose`) to automatically smooth high-strain folds across flowing skirts, inner thighs, and underarms while keeping rigid areas crisp and SL's max-4 bone limit intact.
   - Use the **Object / Pose / Weight** mode shortcut buttons to jump cleanly between posing the rig and fine-tuning weights by hand (in Weight mode, pick bones in **Object Data → Vertex Groups**), then click **Reset to Rest Pose**.
5. Open **4. Pre-Flight, LODs & Export**:
   - Select your garment and click **Check SL Readiness** — resolve any reported errors or warnings.
   - *(Optional)* Click **Generate LODs** to build matching `MED`, `LOW`, and `LOWEST` meshes.
   - Click **Export Second Life (.dae)** with **Rotate to SL +X Forward** and **Export Rigged / Fitted Mesh** checked.
6. Upload your `.dae` to Second Life (test on **Aditi / Beta Grid** first!) with **`[x] Include skin weight`** checked and **`[ ] Include joint positions`** unchecked.
