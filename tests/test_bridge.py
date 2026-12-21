import copy
import os
from pathlib import Path
import tempfile
import unittest
from max import brix_bridge as b


class TransferTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        old = b.ROOT
        self.addCleanup(setattr, b, "ROOT", old)
        b.ROOT = Path(d.name)
        b._baselines.clear()
        b._pending.clear()
        self.job = dict(id="20261221_120000_abc123", source="project", replace_previous=True,
                        policy="UPDATE", materials={"paint": {"rough": 1}}, objects=[
                            dict(name="A", uid="1", token="a", slots=[dict(material="paint")]),
                            dict(name="B", uid="2", token="b", slots=[], parent="A"),
                            dict(name="C", uid="3", token="c", slots=[])])

    def test_cleanup(self):
        p = b.ROOT / "old_tex" / "wood_bc.png"
        p.parent.mkdir()
        p.write_bytes(b"wood")
        stored = b.store_asset(p, b.ROOT / "assets")
        self.assertEqual(stored, b.store_asset(p, b.ROOT / "assets"))
        f = b.ROOT / (self.job["id"] + ".fbx")
        f.touch()
        for entry in b.ROOT.iterdir():
            os.utime(entry, (1, 1))
        b.cleanup()
        self.assertFalse(f.exists())
        self.assertTrue(p.exists() and Path(stored).exists())

    def test_acknowledgement(self):
        first = copy.deepcopy(self.job)
        b.plan(first, "dest", True)
        b.publish(first, "dest", ".job")
        with self.assertRaises(RuntimeError):
            b.plan(copy.deepcopy(self.job), "dest", True)
        b.report(first, "Completed")
        self.assertFalse(b.plan(copy.deepcopy(self.job), "dest", True))
        self.assertEqual(len(b.plan(copy.deepcopy(self.job), "other", True)), 3)
        self.job["materials"]["paint"]["rough"] = 0
        self.assertEqual(b.plan(self.job, "dest", True), {"1", "2"})

    def test_failed(self):
        path = b.publish(self.job, "dest", ".job")
        with self.assertRaises(ValueError):
            b.run(self.job, lambda job: int("bad"), path)
        self.assertIn("Failed", b.poll())
        self.assertTrue((b.ROOT / "Failed" / self.job["id"] / Path(path).name).exists())

    def test_route(self):
        b.heartbeat(b.ROOT / "listener_1.alive", "test", "A")
        target = b.destination("listener", None)
        self.assertTrue(b.accepts(target, ""))
        b.heartbeat(b.ROOT / "listener_1.alive", "test", "B")
        self.assertFalse(b.accepts(target, ""))
        data = b.read(b.ROOT / "listener_1.alive")
        b.write(b.ROOT / "listener_2.alive", dict(data, session="other"))
        with self.assertRaises(RuntimeError):
            b.destination("listener", None)
        self.assertEqual(b.destination("listener", "other"), "other")
