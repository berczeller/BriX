# BriX

![Blender](https://img.shields.io/badge/Blender-5.2%2B-7fd3ff?style=flat-square) ![3ds Max](https://img.shields.io/badge/3ds%20Max-2027-ff8fa3?style=flat-square) ![Windows](https://img.shields.io/badge/Windows-x64-1a9fff?style=flat-square) ![Python](https://img.shields.io/badge/Python-3-c4a7ff?style=flat-square) ![Version](https://img.shields.io/badge/version-0.4.0-ffc36b?style=flat-square) ![License](https://img.shields.io/badge/license-GPL--3.0--or--later-6fd6a0?style=flat-square)

---

Every FBX trip from Blender to 3ds Max ended with me fixing pivots and smoothing by hand and rebuilding each material from scratch. I wanted one button that drops the scene into the Max I already have open, looking the way it did in Blender, with the textures wired up. Later I needed the same thing in the other direction, so Max got a panel too.

## Features

### Geometry

- Sends visible or selected objects to a running 3ds Max, or launches a new one when none is found.
- Sends from 3ds Max back to Blender with the same options, from a dockable BriX panel.
- Meshes, curves, text, surfaces and metaballs are converted with all modifiers applied.
- Rotation and scale are baked into the mesh, pivots stay in place and 1 m stays 1 m whatever the system units are.
- Empties become Dummy helpers with their full transform and a box sized to the empty's display size.
- Parenting is rebuilt in every direction: meshes under empties, empties under meshes, empties under empties.
- Realize all instances, preserve compatible instances or share identical meshes. Different baked rotations and scales can require separate meshes.
- Collections become nested Max layers, Dummy helpers or both, and Max layers become collections, empties or both.
- Sharp edges, flat faces and custom normal splits become smoothing groups, with optional explicit normals.
- Weighted normals become each app's own Weighted Normals modifier (**From Modifier**, **All Meshes** or **Off**), with the Blender mode and smoothing groups respected, so the mesh under it stays editable.

### Materials

- One Multi/Sub-Object per object, with material IDs in Blender slot order and one shared Max material per Blender material.
- PBR Material (Metal/Rough) sub-materials with textures picked up by file name suffix, packed maps included.
- Max PBR Material, Physical Material and Standard are rebuilt in Blender as Principled BSDF.
- Reuse materials by name or source ID, rebuild them for the objects you send, or always create new materials.

### Transfers

- Choose a running destination and open the transfer report to check timings, counts and warnings.
- Send changes only after a successful transfer. BriX keeps parent trees together.
- Replace previous sends by source ID after the new objects pass validation. Sending adds ID metadata to the source scene.

## Requirements

- Windows x64.
- Blender 5.2 or newer.
- 3ds Max 2027.

## Install

1. Download `BriX-0.4.0.zip` from the Releases page.
2. In Blender, go to **Edit > Preferences > Get Extensions**, open the dropdown at the top right, pick **Install from Disk...** and select the zip.
3. In **Edit > Preferences > Add-ons > BriX**, set **3ds Max executable** if your `3dsmax.exe` isn't at `C:\Program Files\Autodesk\3ds Max 2027\3dsmax.exe`.
4. Leave **Max user scripts folder** empty unless the label says "not found" or your Max uses a language folder other than `ENU`. Then point it at your `scripts` folder.
5. Click **Install 3ds Max Listener** and restart 3ds Max. The MAXScript Listener prints `[BriX] listener v0.4.0 running` and the BriX panel docks on the right.

> [!NOTE]
> GitHub's automatic "Source code" archives are not installable add-ons. Use the release zip.

The listener goes into `scripts\BriX` and `scripts\startup`. Click **Install 3ds Max Listener** again after every add-on update so Max gets the new version. If you close the Max panel, bring it back with the **BriX** macro (category **BriX** in **Customize > Hotkey Editor**).

## Usage

1. Open the **BriX** tab in the 3D Viewport sidebar (**N**).
2. Pick **Visible Objects** or **Selected Objects** and click **Send to 3ds Max**.
3. To go back, use the BriX panel in Max. Blender receives by default; turn it off with **Receive from 3ds Max** in the add-on preferences.

Choose a destination if several sessions are open. **Send changes only** requires **Replace previous sends** and compares against successful transfers in this session. Turn it off for a full refresh after editing the destination. Deleting an object at the source leaves its copy in the destination.

Update both sides together. The first transfer from 0.4.0 leaves older name-tagged copies untouched. Save the source file to keep its IDs. Moving or renaming the source file starts a separate transfer history.

## Texture names

Textures are read from the material's Image Texture nodes, node groups included. Suffixes are case-insensitive.

| Slot | Suffixes | Single letter (last part only) |
|---|---|---|
| Base Color (sRGB) | `_bc`, `_basecolor`, `_base_color`, `_albedo`, `_alb`, `_diffuse`, `_diff`, `_dif`, `_col`, `_color`, `_colour` | `_d` |
| AO | `_ao`, `_occlusion`, `_ambientocclusion`, `_occ` | |
| Normal (OpenGL, Flip Green on) | `_nrm`, `_normal`, `_norm`, `_nor`, `_nml`, `_nm`, `_normalgl` | `_n` |
| Normal (DirectX, Flip Green off) | `_normaldx`, `_normal_dx`, `_nrmdx`, `_ndx` | |
| Metalness | `_metallic`, `_metalness`, `_metal`, `_met`, `_mtl` | `_m` |
| Roughness | `_roughness`, `_rough`, `_rgh` | `_r` |
| Glossiness (inverted, only without a roughness map) | `_glossiness`, `_gloss`, `_gls`, `_smoothness`, `_smooth` | |
| Emission (sRGB) | `_emissive`, `_emission`, `_emit`, `_em`, `_glow` | |
| Opacity | `_opacity`, `_alpha`, `_transparency`, `_opac` | `_a` |
| Height | `_height`, `_disp`, `_displacement` | |

| Packed suffix | Red | Green | Blue | Alpha |
|---|---|---|---|---|
| `_orm`, `_arm`, `_occlusionroughnessmetallic` | AO | Roughness | Metalness | |
| `_mra` | Metalness | Roughness | AO | |
| `_rma` | Roughness | Metalness | AO | |
| `_maskmap` (Unity HDRP) | Metalness | AO | | Smoothness |
| `_mg` | Metalness (RGB) | | | Glossiness |
| `_sg`, `_specgloss` | Specular colour (RGB, sRGB) | | | Glossiness |

- Single letters (`_D`, `_N`, `_M`, `_R`, `_A`) only count as the last part of the name, and the first part of a name never counts, so `metal_plate.png` isn't taken for a metalness map and `alpha_bc.png` stays a base colour.
- A material with a `_sg` map becomes a **PBR Material (Spec/Gloss)** in Max instead of Metal/Rough: base colour, specular colour from the RGB and glossiness from the alpha. Sent back to Blender, the specular colour drives Principled's Specular Tint (scaled so the reflectance matches) and the glossiness is inverted into roughness.
- Height maps go into the Max displacement slot with the slot off and the amount at 0, so they're kept with the material without changing the look. In Blender they're kept unconnected.
- With a base colour map, the Max material's base colour is set to white, since Max multiplies the two and Blender ignores the colour once a map is connected.
- Packed maps are split with Color Correction maps, which every renderer supports. A single map always wins over a packed one.
- Missing maps are looked up next to the found ones: with only `rock_bc.png` connected, `rock_mg.tga` or `rock_Normal.png` in the same folder is picked up too.
- Packed, generated and painted images go to `%LOCALAPPDATA%\BriX\Assets`, the project folder or a custom folder. Enable **Collect external textures** to copy linked files too. Keep these files while your scenes use them.
- Materials without textures keep their Principled base color, metallic and roughness values.
- From Max, maps split through Color Correction or OSL channel outputs are read back as the right image channel, and AO maps are kept in the Blender material unconnected, since Principled has no AO input.
- Standard materials in Max with only a diffuse map pick up the other maps next to it by suffix.

## Known limits

- Cameras, lights, armatures and grease pencil aren't sent. Curves and text without faces (no bevel or extrude) are skipped.
- From Max, shapes (splines, text) aren't sent. Add an Extrude or make them renderable and convert them first.
- Hierarchy is only kept between sent objects. Children of a parent that isn't sent come in at the root with their world position.
- Mesh pivots keep their position but are world-aligned, because rotation is baked into the mesh. Empties keep their full rotation.
- Smoothing groups can't hold smooth custom normals. **Keep custom normals (explicit)** brings them in exactly, but explicit normals in Max break as soon as you edit the topology.
- Objects in Blender's root collection go to the current Max layer, and Max's default layer `0` goes to the active collection.
- Name matching is case-sensitive. Choose **Rebuild sent materials** to pick up source edits while leaving other material users alone.
- If Max is busy for a long time (rendering, for example), the listener heartbeat goes stale and Blender launches a new Max. Wait for Max to be idle, or tick **Open in new 3ds Max**.
- If a PBR property name differs in your Max build, BriX logs which slot it couldn't set, along with the material's property list.

## Troubleshooting

| Problem | Fix |
|---|---|
| "No running 3ds Max listener and 3dsmax.exe not found" | Set the executable path in the add-on preferences. |
| "No running Blender with BriX found and blender.exe not found" | Set the path to `blender.exe` under **Settings** in the Max panel. Empty means auto-detect: the last Blender that ran BriX, or the newest one in Program Files. |
| Nothing happens in Max | Check that the listener is running (MAXScript Listener, or the status line in the Blender panel). Job files sit in `%TEMP%\BriX`. |
| Nothing happens in Blender | Check **Receive from 3ds Max** in the add-on preferences and the status line in the Max panel. A Blender busy rendering doesn't pick up jobs until it's idle. |
| Other errors | Blender notes go to the system console (**Window > Toggle System Console**). Max errors go to the MAXScript Listener (**F11**). |

## Credits

**Author:** Tom Berczeller

## License

Released under the [GNU General Public License v3.0 or later](LICENSE), © 2026 Tom Berczeller.

Blender is a trademark of the Blender Foundation. 3ds Max is a trademark of Autodesk, Inc. BriX is not affiliated with either.
