"""Run in factory-startup Blender, then Max batch, then Blender with -- receive."""
import sys
import json
from pathlib import Path
import bpy

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent))
import BriX
from BriX import core, receive
from BriX.max import brix_bridge as bridge

folder = root / "release" / "integration"
folder.mkdir(parents=True, exist_ok=True)
bridge.ROOT = folder
core.job_dir = lambda: str(folder)
BriX.register()
ctx = bpy.context
if "receive" in sys.argv:
    job = bridge.read(folder / "max.json")
    print(receive.process_job(ctx, job))
    originals = {o for o in ctx.scene.objects if o.get(receive.TAG)}
    assert len(originals) == 2
    assert len({o.data for o in originals}) == 1
    bad = json.loads(json.dumps(job))
    bad["objects"][0]["token"] = "missing"
    before = set(ctx.scene.objects)
    try:
        receive.process_job(ctx, bad)
    except RuntimeError as e:
        assert "Incomplete" in str(e), e
    else:
        raise AssertionError("Expected missing object")
    assert before == set(ctx.scene.objects)
    print(receive.process_job(ctx, job))
    assert len([o for o in ctx.scene.objects if o.get(receive.TAG)]) == 2
else:
    img = bpy.data.images.new("Paint_bc", 8, 8)
    img.pixels[0] = 1
    img.update()
    path = core._image_path(img, str(folder), [], {})
    assert path and Path(path).exists()
    color = receive._image(path, False)
    assert color.pixels[0] > 0.99
    data = receive._image(path, True)
    assert color != data and color.colorspace_settings.name == "sRGB"
    assert data.colorspace_settings.name == "Non-Color"
    color.pixels[1] = 1
    color.update()
    painted = core._image_path(color, str(folder), [], {})
    assert painted != path and receive._image(painted, False).pixels[1] > 0.99
    s = ctx.scene.brix
    s.instances = "AUTO"
    s.incremental = True
    ob = bpy.data.objects["Cube"]
    ob.data.materials.clear()
    mat = bpy.data.materials.new("Test")
    mat.use_nodes = True
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = img
    s.storage = "CUSTOM"
    s.asset_folder = str(folder / "assets")
    ob.data.materials.append(mat)
    other = ob.copy()
    ctx.collection.objects.link(other)
    other.location.x = 5
    ctx.view_layer.update()
    job, rep = core.export_job(ctx, s, "test")
    print(rep)
    assert Path(job["materials"]["Test"]["textures"]["bc"]).is_file()
    assert len(job["objects"]) == 2 and "prototype" in job["objects"][1]
    bridge.write(folder / "blend.json", job)
    bridge.publish(job, "test", ".job")
    bridge.report(job, "Completed")
    job, rep = core.export_job(ctx, s, "test")
    assert not job["objects"], job
    other.location.x += 1
    ctx.view_layer.update()
    job, rep = core.export_job(ctx, s, "test")
    assert len(job["objects"]) == 1
    mat.node_tree.nodes.get("Principled BSDF").inputs["Roughness"].default_value = 0.2
    job, rep = core.export_job(ctx, s, "test")
    assert len(job["objects"]) == 2
BriX.unregister()
print("BLENDER PASS")
