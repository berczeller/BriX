# BriX (Blender to 3ds Max Bridge)
# Author: Tom Berczeller
# Export core: builds temporary, fully baked copies of the scene meshes,
# exports them to FBX and writes a job file for the 3ds Max listener.

import json
import os
import hashlib
from .max import brix_bridge as bridge
import tempfile
import time
import tomllib
import uuid

import bpy
import numpy as np
from mathutils import Matrix

from . import textures

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "blender_manifest.toml"), "rb") as _fh:
    ADDON_VERSION = tomllib.load(_fh)["version"]

JOB_VERSION = bridge.PROTOCOL
GEOMETRY_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}
TEMP_PREFIX = "BRIX_"
HEARTBEAT_MAX_AGE = 10.0  # seconds; a Max listener older than this is considered gone
SPLIT_DOT = 0.9999        # corner normals closer than this (~0.8 deg) count as "the same"



def job_dir():
    d = os.path.join(tempfile.gettempdir(), "BriX")
    os.makedirs(d, exist_ok=True)
    return d


# --------------------------------------------------------------------------- #
# Max listener discovery
# --------------------------------------------------------------------------- #

def running_listener():
    """Version string of a live 3ds Max listener ("?" if it doesn't report one), or None."""
    d = job_dir()
    now = time.time()
    found = None
    for f in os.listdir(d):
        if f.startswith("listener_") and f.endswith(".alive"):
            p = os.path.join(d, f)
            try:
                if now - os.path.getmtime(p) >= HEARTBEAT_MAX_AGE:
                    continue
                with open(p, "r", encoding="utf-8") as fh:
                    version = str(json.load(fh).get("version", "?"))
            except (OSError, ValueError, AttributeError):
                version = "?"
            if version == ADDON_VERSION:
                return version
            found = found or version
    return found


def cleanup_old_jobs(max_age_hours=24):
    bridge.cleanup(max_age_hours)


# --------------------------------------------------------------------------- #
# Textures
# --------------------------------------------------------------------------- #

def _image_nodes(tree, seen=None):
    seen = seen if seen is not None else set()
    if tree is None or tree.name_full in seen:
        return
    seen.add(tree.name_full)
    for n in tree.nodes:
        if n.type == 'TEX_IMAGE' and n.image is not None:
            yield n.image
        elif n.type == 'GROUP' and n.node_tree is not None:
            yield from _image_nodes(n.node_tree, seen)


def _unique_path(out_dir, name, ext):
    dst = os.path.join(out_dir, name + ext)
    k = 2
    while os.path.exists(dst):
        dst = os.path.join(out_dir, f"{name}_{k}{ext}")
        k += 1
    return dst


def _image_path(img, out_dir, log, written):
    """Absolute file path for an image. Packed and memory-only images are written
    to the job folder; `written` maps image names to files already written."""
    if img.name_full in written:
        return written[img.name_full]
    stem = bpy.path.clean_name(os.path.splitext(img.name)[0]) or "image"
    if img.packed_file is not None and not img.is_dirty:
        ext = os.path.splitext(img.filepath or img.name)[1] or ".png"
        dst = _unique_path(out_dir, stem, ext)
        try:
            with open(dst, "wb") as fh:
                fh.write(img.packed_file.data)
        except OSError as e:
            log.append(f"Could not unpack image '{img.name}': {e}")
            return None
        written[img.name_full] = dst
        return dst

    if img.source in {'FILE', 'TILED', 'SEQUENCE'} and img.filepath:
        p = os.path.normpath(bpy.path.abspath(img.filepath, library=img.library))
        if os.path.isfile(p) and not img.is_dirty:
            return p
        if img.source != 'FILE' or not img.has_data:
            log.append(f"Texture not found on disk: {p}")
            return None

    if img.source in {'FILE', 'GENERATED'} and img.has_data:
        # generated, painted or moved image: save a copy so the original keeps its state
        dst = _unique_path(out_dir, stem, ".png")
        tmp = bpy.data.images.new("BRIX_pixels", *img.size, alpha=True, float_buffer=img.is_float)
        try:
            pixels = np.empty(len(img.pixels), dtype=np.float32)
            img.pixels.foreach_get(pixels)
            # Changing the colour space resets the generated image buffer.
            tmp.colorspace_settings.name = img.colorspace_settings.name
            tmp.pixels.foreach_set(pixels)
            tmp.update()
            tmp.filepath_raw = dst
            tmp.file_format = 'PNG'
            tmp.save()
        except RuntimeError as e:
            log.append(f"Could not write image '{img.name}': {e}")
            return None
        finally:
            bpy.data.images.remove(tmp)
        log.append(f"Image '{img.name}' is not saved to disk, sent a copy from memory")
        written[img.name_full] = dst
        return dst

    log.append(f"Image '{img.name}' has no file or pixel data, skipped")
    return None


def material_info(mat, out_dir, log, written, assets, collect):
    info = {"name": mat.name, "base_color": [0.8, 0.8, 0.8, 1.0],
            "metallic": 0.0, "roughness": 0.5, "textures": {}}
    tree = mat.node_tree
    if tree is not None:
        for n in tree.nodes:
            if n.type == 'BSDF_PRINCIPLED':
                info["base_color"] = list(n.inputs["Base Color"].default_value)
                info["metallic"] = float(n.inputs["Metallic"].default_value)
                info["roughness"] = float(n.inputs["Roughness"].default_value)
                break
        for img in _image_nodes(tree):
            p = _image_path(img, out_dir, log, written)
            if p and os.path.dirname(p) == out_dir:
                p = bridge.store_asset(p, assets)
                written[img.name_full] = p
            kind = textures.classify(p) if p else None
            if kind and kind not in info["textures"]:
                info["textures"][kind] = p
    else:
        info["base_color"] = list(mat.diffuse_color)
    for p in list(info["textures"].values()):
        textures.find_siblings(p, info["textures"])
    if collect:
        info["textures"] = {k: bridge.store_asset(v, assets) for k, v in info["textures"].items()}
    info["channels"] = textures.resolve(info["textures"])
    return info


# --------------------------------------------------------------------------- #
# Mesh processing
# --------------------------------------------------------------------------- #

def _corner_normals(mesh):
    n = np.empty(len(mesh.loops) * 3, dtype=np.float32)
    mesh.corner_normals.foreach_get("vector", n)
    return n.reshape(-1, 3)


def _mark_split_edges_sharp(mesh, normals):
    """Mark every edge where the corner normals differ across faces as sharp.
    This turns sharp edges, flat faces and custom-normal splits into hard edges
    so the FBX exporter can derive matching smoothing groups."""
    nl = len(mesh.loops)
    ne = len(mesh.edges)
    if nl == 0 or ne == 0:
        return 0
    def indices(items, attr):
        buf = np.empty(len(items), dtype=np.int32)
        items.foreach_get(attr, buf)
        return buf

    lv = indices(mesh.loops, "vertex_index")
    le = indices(mesh.loops, "edge_index")
    starts = indices(mesh.polygons, "loop_start")
    nxt = np.arange(1, nl + 1, dtype=np.int32)
    nxt[starts - 1] = np.roll(starts, 1)
    # Pack each endpoint into one key. Fetch normals only for adjacent matches.
    stride = int(lv.max()) + 1
    key = np.empty(2 * nl, dtype=np.int64)
    np.multiply(le, stride, out=key[:nl], dtype=np.int64)
    key[nl:] = key[:nl] + lv[nxt]
    key[:nl] += lv
    del lv, le, starts
    order = np.argsort(key, kind="stable")
    sorted_keys = key[order]
    del key
    sharp = np.zeros(ne, dtype=bool)
    attr = mesh.attributes.get("sharp_edge")
    if attr is not None and attr.domain == 'EDGE':
        attr.data.foreach_get("value", sharp)
    before = int(sharp.sum())
    for i in range(1, len(order), 262144):
        end = min(i + 262144, len(order))
        hits = np.flatnonzero(sorted_keys[i:end] == sorted_keys[i-1:end-1]) + i
        def samples(idx):
            pos = order[idx]
            return normals[np.where(pos < nl, pos, nxt[pos % nl])]
        dots = np.einsum("ij,ij->i", samples(hits), samples(hits - 1))
        sharp[sorted_keys[hits[dots < SPLIT_DOT]] // stride] = True
    if attr is None:
        attr = mesh.attributes.new("sharp_edge", 'BOOLEAN', 'EDGE')
    attr.data.foreach_set("value", sharp)
    mesh.update()
    return int(sharp.sum()) - before


def _clear_custom_normals(mesh):
    if mesh.has_custom_normals:
        a = mesh.attributes.get("custom_normal")
        if a is not None:
            mesh.attributes.remove(a)
    mesh.update()


def _loop_keys(mesh):
    nl = len(mesh.loops)
    lv = np.empty(nl, dtype=np.int64); mesh.loops.foreach_get("vertex_index", lv)
    pt = np.empty(len(mesh.polygons), dtype=np.int64); mesh.polygons.foreach_get("loop_total", pt)
    poly_of = np.repeat(np.arange(len(pt)), pt)
    return poly_of * (len(mesh.vertices) + 1) + lv


def build_export_mesh(obj_eval, mw, label, keep_explicit, log, depsgraph, geometry_instance=False):
    """Return (mesh, location, sharp edges added) with modifiers applied, rotation+scale
    from `mw` baked in, pivot location preserved and shading converted.
    Returns None when the object has no faces (a curve without bevel, for example)."""
    if geometry_instance:
        # Geometry Nodes instance: its data is the instanced geometry, while
        # new_from_object would re-evaluate the owner object instead
        mesh = obj_eval.data.copy()
    else:
        mesh = bpy.data.meshes.new_from_object(obj_eval, preserve_all_data_layers=True, depsgraph=depsgraph)
    if not mesh.polygons:
        bpy.data.meshes.remove(mesh)
        return None
    try:
        return _bake_mesh(mesh, mw, label, keep_explicit, log)
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise


def _bake_mesh(mesh, mw, label, keep_explicit, log):
    mesh.name = TEMP_PREFIX + "mesh"
    loc, _rot, _scale = mw.decompose()
    rs = mw.to_3x3()

    normals = _corner_normals(mesh)
    added = _mark_split_edges_sharp(mesh, normals)

    # normals into the new (rotation/scale baked) space
    if keep_explicit:
        nmat = np.array(rs.inverted_safe().transposed(), dtype=np.float64)
        wn = normals.astype(np.float64) @ nmat.T
        ln = np.linalg.norm(wn, axis=1, keepdims=True)
        ln[ln == 0] = 1.0
        wn = (wn / ln).astype(np.float32)

        keys_before = _loop_keys(mesh) if rs.determinant() < 0 else None

    mesh.transform(rs.to_4x4())
    if rs.determinant() < 0:
        # mirrored object: fix the winding, then re-map the per-corner normals
        mesh.flip_normals()
        if keep_explicit:
            keys_after = _loop_keys(mesh)
            src = np.argsort(keys_before, kind="stable")
            pos = np.searchsorted(keys_before[src], keys_after)
            pos = np.clip(pos, 0, len(src) - 1)
            wn = wn[src[pos]]
        log.append(f"'{label}': negative scale, winding flipped")

    _clear_custom_normals(mesh)
    if keep_explicit:
        mesh.normals_split_custom_set(wn.tolist())
    mesh.update()
    return mesh, loc, added


# --------------------------------------------------------------------------- #
# Main entry
# --------------------------------------------------------------------------- #

def collect_objects(context, scope):
    vl = context.view_layer
    objs = []
    for ob in vl.objects:
        if ob.type not in GEOMETRY_TYPES and ob.type != 'EMPTY':
            continue
        if ob.name.startswith(TEMP_PREFIX) or not ob.visible_get(view_layer=vl):
            continue
        if scope == 'SELECTED' and not ob.select_get(view_layer=vl):
            continue
        objs.append(ob)
    return objs


def _collection_name(ob, scene):
    """First collection of an object, None for the scene's root collection."""
    for c in ob.users_collection:
        if c != scene.collection:
            return c.name
    return None


def _collection_parents(scene):
    """collection name -> parent collection name (None under the root)."""
    parents = {}
    stack = [(c, None) for c in scene.collection.children]
    while stack:
        c, parent = stack.pop()
        if c.name in parents:
            continue
        parents[c.name] = parent
        stack.extend((child, c.name) for child in c.children)
    return parents


def _weighted_info(ob, mode):
    """Settings for a 3ds Max Weighted Normals modifier, or None.
    AUTO: objects with an active Weighted Normal modifier. ALL: every mesh."""
    if mode == 'OFF':
        return None
    for md in getattr(ob, "modifiers", ()):
        if md.type == 'WEIGHTED_NORMAL' and md.show_viewport:
            return {"mode": md.mode, "weight": md.weight, "keep_sharp": md.keep_sharp}
    if mode == 'ALL':
        return {"mode": 'FACE_AREA_WITH_ANGLE', "weight": 50, "keep_sharp": True}
    return None


def _unique_name(base, used):
    name, k = base, 1
    while name in used:
        name = f"{base}.{k:03d}"
        k += 1
    used.add(name)
    return name


def _empty_info(ob, unit):
    """Empties are rebuilt in Max as Dummy helpers from their full world matrix."""
    return _helper_info(ob.matrix_world, ob.empty_display_size * 2.0 * unit,  # Blender size is a radius
                        unit, ob.empty_display_type)


def _helper_info(mw, size, unit, display='CUBE'):
    # columns of the 4x4 (X, Y, Z axes and translation) are the rows of a Max Matrix3
    rows = [[mw[r][c] for r in range(3)] for c in range(4)]
    rows[3] = [v * unit for v in rows[3]]
    return {"display": display, "size": size, "matrix": rows}


def identity(block):
    if block.library:
        return bridge.digest([block.library.filepath, block.name_full])
    if not block.get("brix_uid"):
        block["brix_uid"] = uuid.uuid4().hex
    return block["brix_uid"]


def fingerprint(mesh, from_instance=False):
    h = hashlib.sha256()
    for items, attr, shape, dtype in [
            (mesh.vertices, "co", 3, np.float32), (mesh.loops, "vertex_index", 1, np.int32),
            (mesh.polygons, "loop_total", 1, np.int32), (mesh.polygons, "material_index", 1, np.int32),
            (mesh.polygons, "use_smooth", 1, bool), (mesh.edges, "use_edge_sharp", 1, bool),
            (mesh.corner_normals, "vector", 3, np.float32)]:
        buf = np.empty(len(items) * shape, dtype=dtype)
        items.foreach_get(attr, buf)
        if from_instance and attr == "co":
            np.round(buf, 7, out=buf)
            buf[buf == 0] = 0
        h.update(buf)
    for layer in [*mesh.uv_layers, *mesh.color_attributes]:
        uv = isinstance(layer, bpy.types.MeshUVLoopLayer)
        if not from_instance or not uv:
            h.update(layer.name.encode())
        buf = np.empty(len(layer.data) * (2 if uv else 4), dtype=np.float32)
        layer.data.foreach_get("uv" if uv else "color", buf)
        h.update(buf)
    h.update(str(mesh.color_attributes.active_color_index).encode())
    return h.hexdigest()


def export_job(context, settings, target=None, progress=None):
    """Export the scene and write a job file. Returns (job dict, report dict)."""
    start = time.perf_counter()
    log = []
    scope = getattr(settings, "scope", 'VISIBLE')
    keep_explicit = bool(getattr(settings, "keep_explicit_normals", False))
    replace_prev = bool(getattr(settings, "replace_previous", True))
    include_instances = bool(getattr(settings, "include_instances", True))
    collections_as = getattr(settings, "collections_as", 'LAYERS')
    use_layers = collections_as in {'LAYERS', 'BOTH'}
    use_dummies = collections_as in {'DUMMIES', 'BOTH'}
    weighted_mode = getattr(settings, "weighted_normals", 'AUTO')

    sources = collect_objects(context, scope)
    if not sources:
        raise RuntimeError("Nothing to send: no visible mesh, curve, text or empty objects")

    cleanup_old_jobs()
    job_id = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    short = job_id[-6:]
    out_dir = job_dir()
    fbx_path = os.path.join(out_dir, job_id + ".fbx")
    assets = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "BriX", "Assets")
    if settings.storage == 'CUSTOM':
        if not settings.asset_folder:
            raise RuntimeError("Choose a texture folder")
        assets = bpy.path.abspath(settings.asset_folder)
    elif settings.storage == 'PROJECT':
        if not bpy.data.filepath:
            raise RuntimeError("Save the blend file first")
        assets = bpy.path.abspath("//BriX_Assets")
    seen = set()
    for block in [*bpy.data.objects, *bpy.data.materials, *bpy.data.scenes, *bpy.data.meshes]:
        uid = block.get("brix_uid")
        if uid and uid in seen and not block.library:
            block["brix_uid"] = uuid.uuid4().hex
        seen.add(uid)
    source = bridge.digest([bpy.data.filepath or bridge.SESSION, identity(context.scene)])
    for ob in sources:
        identity(ob)
    staging = tempfile.TemporaryDirectory()
    tex_dir = staging.name

    depsgraph = context.evaluated_depsgraph_get()
    src_scene = context.scene
    unit = src_scene.unit_settings.scale_length or 1.0

    temp_scene = bpy.data.scenes.new(TEMP_PREFIX + "Export_" + short)
    temp_coll = bpy.data.collections.new(TEMP_PREFIX + "Export_" + short)
    temp_scene.collection.children.link(temp_coll)
    us_src, us_dst = src_scene.unit_settings, temp_scene.unit_settings
    us_dst.system = us_src.system
    us_dst.scale_length = us_src.scale_length
    us_dst.length_unit = us_src.length_unit

    temp_objs, temp_meshes, temp_mats = [], [], []
    mat_infos = {}
    written_images = {}
    objects_out = []    # meshes, sent through the FBX
    empties_out = []    # rebuilt in Max as Dummy helpers
    parent_of = {}      # sent name -> source parent name, resolved at the end
    used = set()
    counter = {"mat": 0, "obj": 0, "sharp": 0}

    def add_mesh(name, ob_eval, mw, parent, coll, weighted, uid, geometry_instance=False):
        res = build_export_mesh(ob_eval, mw, name, keep_explicit and not weighted, log, depsgraph,
                                geometry_instance)
        if res is None:
            log.append(f"'{name}': no faces, skipped")
            return
        mesh, loc, added = res
        counter["sharp"] += added
        temp_meshes.append(mesh)

        # one unique token material per slot, so IDs can never be merged or reordered
        slots = []
        mi = np.zeros(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("material_index", mi)
        mesh.materials.clear()  # note: this resets material_index, restored below
        for slot in list(ob_eval.material_slots) or [None]:
            counter["mat"] += 1
            token = f"BRIX{short}_M{counter['mat']:05d}"
            tm = bpy.data.materials.new(token)
            temp_mats.append(tm)
            mesh.materials.append(tm)
            real = slot.material if slot is not None else None
            if real is not None and real.name not in mat_infos:
                mat_infos[real.name] = material_info(real, tex_dir, log, written_images, assets, settings.collect)
                mat_infos[real.name]["uid"] = bridge.digest([source, identity(real.original)])
            slots.append({"token": token, "material": real.name if real else None})
        # clamp out-of-range face indices to the last slot (Blender does the same when drawing)
        np.clip(mi, 0, len(slots) - 1, out=mi)
        mesh.polygons.foreach_set("material_index", mi)

        counter["obj"] += 1
        token_name = f"BRIX{short}_O{counter['obj']:05d}"
        tob = bpy.data.objects.new(token_name, mesh)
        tob.matrix_world = Matrix.Translation(loc)
        temp_coll.objects.link(tob)
        temp_objs.append(tob)

        name = _unique_name(name, used)
        parent_of[name] = parent
        objects_out.append({"token": token_name, "name": name, "collection": coll, "slots": slots,
                            "weighted": weighted, "uid": bridge.digest([source, "mesh", uid]),
                            "position": [v * unit for v in loc],
                            "geometry": fingerprint(mesh) if settings.incremental or settings.instances != 'REALIZE' else "",
                            "origin": identity(ob_eval.original.data) if ob_eval.original.data else uid.split("/")[0]})

    try:
        for i, ob in enumerate(sources):
            if progress:
                progress(75 * i / len(sources))
            coll = _collection_name(ob, src_scene)
            parent = ob.parent.name if ob.parent else None
            if ob.type == 'EMPTY':
                info = _empty_info(ob, unit)
                info.update(name=_unique_name(ob.name, used), collection=coll, uid=bridge.digest([source, "empty", identity(ob)]))
                parent_of[info["name"]] = parent
                empties_out.append(info)
            else:
                ob_eval = ob.evaluated_get(depsgraph)
                weighted = _weighted_info(ob, weighted_mode) if ob.type == 'MESH' else None
                add_mesh(ob.name, ob_eval, ob_eval.matrix_world.copy(), parent, coll, weighted, identity(ob))

        if progress:
            progress(75)
        if include_instances:
            instancers = {ob.name: ob for ob in sources}
            for inst in depsgraph.object_instances:
                if not inst.is_instance or inst.parent is None:
                    continue
                owner = instancers.get(inst.parent.original.name)
                iob = inst.object
                if owner is None or iob.type not in GEOMETRY_TYPES:
                    continue
                own_geometry = iob.original == owner
                if own_geometry and (owner.type != 'MESH' or iob.type != 'MESH'):
                    continue  # a curve or text object's own mesh, already sent above
                # instance data is only valid inside this loop, so bake it right away
                coll = _collection_name(owner, src_scene)
                base = f"{owner.name}_instance" if own_geometry else f"{owner.name}_{iob.original.name}"
                weighted = None if own_geometry else _weighted_info(iob.original, weighted_mode)
                add_mesh(base, iob, inst.matrix_world.copy(), owner.name, coll, weighted,
                         identity(iob.original) + "/" + identity(owner) + "/" + str(tuple(inst.persistent_id)), own_geometry)

        for o in objects_out + empties_out:
            p = parent_of.get(o["name"])
            o["parent"] = p if p in parent_of and p != o["name"] else None

        # collections become Max layers (nested like the collections) and/or Dummy helpers
        coll_parent = _collection_parents(src_scene)
        layers = {}
        for o in objects_out + empties_out:
            c = o["collection"]
            while c is not None and c not in layers:
                layers[c] = coll_parent.get(c)
                c = layers[c]
        if use_dummies:
            coll_dummy = {c: _unique_name(c, used) for c in layers}
            for c, dname in coll_dummy.items():
                info = _helper_info(Matrix.Identity(4), unit, unit)
                info.update(name=dname, collection=c, collection_dummy=True, uid=bridge.digest([source, "collection", c]),
                            parent=coll_dummy.get(layers[c]))
                empties_out.append(info)
            for o in objects_out + empties_out:
                if o["parent"] is None and not o.get("collection_dummy") and o["collection"]:
                    o["parent"] = coll_dummy[o["collection"]]
        for o in objects_out + empties_out:
            o["layer"] = o["collection"] if use_layers else None

        job = dict(version=JOB_VERSION, addon_version=ADDON_VERSION, id=job_id, source=source,
                   blend=bpy.data.filepath, keep_explicit_normals=keep_explicit, units=unit,
                   replace_previous=replace_prev, policy=settings.policy, instances=settings.instances,
                   objects=objects_out, empties=empties_out, layers=layers if use_layers else {},
                   materials=mat_infos, log=log)
        keep = bridge.plan(job, target, settings.incremental)
        prototypes = {}
        for ob, entry in zip(temp_objs, objects_out):
            skip = entry["uid"] not in keep
            if not skip and settings.instances != "REALIZE":
                key = bridge.digest([entry["geometry"], entry["weighted"],
                                     [s["material"] for s in entry["slots"]],
                                     entry["origin"] if settings.instances == "PRESERVE" else None])
                if key in prototypes:
                    entry["prototype"] = prototypes[key]
                    skip = True
                else:
                    prototypes[key] = entry["name"]
            if skip:
                temp_coll.objects.unlink(ob)
        if progress:
            progress(90)
        if temp_coll.objects:
            with context.temp_override(scene=temp_scene, view_layer=temp_scene.view_layers[0]):
                result = bpy.ops.export_scene.fbx(
                    filepath=fbx_path,
                    use_selection=False,
                    use_visible=False,
                    use_active_collection=False,
                    collection=temp_coll.name,
                    object_types={'MESH'},
                    use_mesh_modifiers=False,
                    mesh_smooth_type='SMOOTH_GROUP',
                    use_mesh_edges=False,
                    use_tspace=False,
                    use_triangles=False,
                    use_custom_props=False,
                    global_scale=1.0,
                    apply_unit_scale=True,
                    apply_scale_options='FBX_SCALE_UNITS',
                    bake_space_transform=False,
                    axis_forward='Y',   # identity: Blender and Max are both Z-up, right-handed
                    axis_up='Z',
                    path_mode='ABSOLUTE',
                    embed_textures=False,
                    add_leaf_bones=False,
                    bake_anim=False,
                    colors_type='SRGB',
                    prioritize_active_color=True,  # Max uses the first colour attribute: make it the active one
                )
            if "FINISHED" not in result or not os.path.isfile(fbx_path):
                raise RuntimeError("FBX export failed")
        else:
            fbx_path = None
    finally:
        staging.cleanup()
        for o in temp_objs:
            bpy.data.objects.remove(o, do_unlink=True)
        for m in temp_meshes:
            if m.users == 0:
                bpy.data.meshes.remove(m)
        for m in temp_mats:
            if m.users == 0:
                bpy.data.materials.remove(m)
        bpy.data.collections.remove(temp_coll)
        bpy.data.scenes.remove(temp_scene)

    if not objects_out and not empties_out:
        raise RuntimeError("Nothing to send: the selected objects have no faces")

    job.update(fbx=fbx_path, export_seconds=time.perf_counter() - start)
    objects_out, empties_out, mat_infos = job["objects"], job["empties"], job["materials"]
    report = {"objects": len(objects_out), "empties": len(empties_out),
              "materials": len(mat_infos), "sharp_added": counter["sharp"],
              "log": log, "fbx": fbx_path}
    return job, report


def write_job(job, target):
    return bridge.publish(job, target, ".job")
