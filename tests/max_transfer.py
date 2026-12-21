"""Run with 3dsmaxbatch after the Blender export fixture."""
import sys
from pathlib import Path
from pymxs import runtime as rt

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "max"))
for module in ("brix_send", "brix_max", "brix_bridge"):
    sys.modules.pop(module, None)
import brix_max as mx
import brix_send as sender
import brix_bridge as bridge

folder = root / "release" / "integration"
bridge.ROOT = folder
mx.JOB_DIR = sender.JOB_DIR = str(folder)
rt.execute(mx._MXS)
job = bridge.read(folder / "blend.json")
print(mx.process_job(job))
assert len(rt.objects) == 2
assert len({rt.getHandleByAnim(o.baseObject) for o in rt.objects}) == 1
assert abs(max(o.position.x for o in rt.objects) / rt.units.decodeValue("1m") - 5) < 0.001
before = {n.inode.handle for n in rt.objects}
bad = bridge.read(folder / "blend.json")
bad["objects"][0]["token"] = "missing"
try:
    mx.process_job(bad)
except RuntimeError as e:
    assert "Unexpected" in str(e), e
else:
    raise AssertionError("Expected missing object")
assert before == {n.inode.handle for n in rt.objects}
print(mx.process_job(job))
assert len(rt.objects) == 2
settings = dict(sender.DEFAULTS, incremental=True, instances="AUTO")
out, rep = sender.export_job(settings, "test")
bridge.write(folder / "max.json", out)
bridge.publish(out, "test", ".bjob")
bridge.report(out, "Completed")
assert not sender.export_job(settings, "test")[0]["objects"]
print("MAX PASS")
