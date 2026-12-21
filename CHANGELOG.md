# Changelog

All notable changes to this project are documented here. The format follows Keep a Changelog and the project uses Semantic Versioning.

## [0.4.0] - 2026-12-21

### Added
- Choose a receiving session, view transfer reports and send only changed object trees.
- Preserve compatible instances and choose how to reuse or rebuild materials.
- Store textures in a persistent cache, the project folder or a custom folder.

### Changed
- BriX stores source IDs for replacement. Update both sides and reinstall the Max listener. Older name-tagged copies stay in place.
- Blender compares split normals in batches. Max caches layer and material lookups during each transfer.

### Fixed
- A failed FBX import leaves previous objects in place. Layer names can no longer match unrelated meshes.
- Temporary file cleanup leaves texture folders alone. Blender keeps separate image settings for colour and data maps.

## [0.3.0] - 2026-12-10

### Added
- Specular/glossiness maps (`_sg`, `_specgloss`): RGB specular colour and glossiness in the alpha. They build a PBR Material (Spec/Gloss) in Max, and Spec/Gloss materials from Max come back to Blender with the same reflectance.
- More suffixes: `_em` for emission, `_a` for opacity (as the last part of the name only), and `_height`, `_disp` and `_displacement` for height maps, kept in the Max displacement slot at zero strength.

### Fixed
- The active colour attribute is now the first one in the FBX, so Max reads it as vertex colour channel 0 when a mesh has several.
- The base colour of a Max PBR material is white when a base colour map is connected. Max multiplies the two, so the Blender value tinted the texture.

## [0.2.0] - 2026-11-26

### Added
- Send from 3ds Max to Blender, with a dockable BriX panel in Max that has the same options as the Blender one, and a receiver in the Blender add-on that imports with materials, pivots, smoothing, helpers and layers.
- Max materials (PBR Metal/Rough, Physical, Standard) rebuilt in Blender as Principled BSDF, packed channels and DirectX normal maps included.
- Many more texture suffixes, covering Substance, Quixel, Unreal and Unity names such as `_BaseColor`, `_Albedo`, `_D`, `_Normal`, `_N`, `_NormalDX`, `_Roughness`, `_Metallic`, `_Glossiness`, `_Emissive` and `_Opacity`.
- Packed ORM/ARM, MRA, RMA and Unity MaskMap maps, split into their channels in Max with Color Correction maps.
- Collections can become Max layers (now nested like the collections), Dummy helpers, or both.
- Meshes with a Weighted Normal modifier get the native 3ds Max Weighted Normals modifier on top of the Editable Poly, and the other way around, so weighted normals stay editable.
- Materials that already exist in the receiving scene are matched by name and used as they are, in both directions, so sends no longer create duplicates (copies with the same name in Max, `.001` copies in Blender). Turn it off with **Reuse materials by name**.

### Fixed
- The glossiness switch of PBR materials is now set with its real values (1 glossiness, 2 roughness).

## [0.1.2] - 2026-11-25

### Changed
- Empties now come into 3ds Max as Dummy helpers instead of Point helpers, with the box sized to the empty's display size.

## [0.1.1] - 2026-11-25

### Fixed
- Texture folders of old jobs in `%TEMP%\BriX` are now cleaned up after 24 hours instead of piling up.

## [0.1.0] - 2026-11-25

### Added
- One-click send of visible or selected objects from Blender to 3ds Max 2027.
- Meshes, curves, text, surfaces and metaballs, with modifiers, rotation and scale baked and pivots kept in place.
- Empties as Point helpers with their full transform, display style and size, with the hierarchy rebuilt in Max.
- Collection instances and Geometry Nodes instances sent as real objects.
- Blender collections as Max layers.
- Normal splits converted to smoothing groups, with optional explicit normals.
- Multi/Sub-Object materials with PBR Metal/Rough sub-materials and textures found by suffix (`_bc`, `_ao`, `_nrm`, `_mg`), including packed and unsaved images.
- Listener for a running 3ds Max, or a fresh Max launched when none is found, with a version check in the Blender panel.
- Replace previous sends by object name.
