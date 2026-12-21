"""Shared filesystem transport and per-session transfer state."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import uuid

PROTOCOL = 4
ROOT = Path(tempfile.gettempdir()) / "BriX"
SESSION = uuid.uuid4().hex
_address = SESSION
_project = None
POLICIES = [("NAME", "Reuse by name"), ("SOURCE", "Reuse by source ID"),
            ("UPDATE", "Rebuild sent materials"), ("NEW", "Always create new")]
_pending = {}
_baselines = {}
_last = None


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(data), encoding="utf8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def cleanup(hours=24):
    if not ROOT.exists():
        return
    for p in ROOT.iterdir():
        if not re.fullmatch(r"(?:listener|blender)_\d+\.alive|\d{8}_\d{6}_[0-9a-f]{6}\.(?:fbx|job|bjob|report)", p.name):
            continue
        try:
            if p.is_file() and time.time() - p.stat().st_mtime > hours * 3600:
                p.unlink()
        except OSError:
            pass


def store_asset(path, root):
    path = Path(path)
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
        key = h.hexdigest()
    dst = Path(root) / key / path.name
    if not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(uuid.uuid4().hex + ".tmp")
        try:
            shutil.copyfile(path, tmp)
            os.replace(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)
    return str(dst)


def heartbeat(path, version, project, **extra):
    global _address, _project
    if _project != project:
        _address = uuid.uuid4().hex
        _project = project
    write(path, dict(version=version, project=project, pid=os.getpid(), session=_address,
                     time=time.time(), protocol=PROTOCOL, **extra))


def accepts(target, launch):
    return bool(target) and target in (_address, launch)


def destinations(prefix):
    result = {}
    for p in ROOT.glob(prefix + "_*.alive"):
        data = read(p)
        if data.get("protocol") != PROTOCOL or time.time() - data.get("time", 0) >= 10:
            continue
        if data.get("session"):
            result[data["session"]] = "%s (%s)" % (os.path.basename(data.get("project", "")) or "Untitled",
                                                    data.get("pid", "?"))
    return result


def destination(prefix, selected):
    live = destinations(prefix)
    if selected and selected != "AUTO":
        if selected not in live:
            raise RuntimeError("Destination offline. Select a running session.")
        return selected
    if len(live) > 1:
        raise RuntimeError("Select a destination before sending.")
    return next(iter(live), None)


def validate(entries):
    for field in ("uid", "name", "token"):
        values = [e[field] for e in entries if field in e]
        if len(values) != len(set(values)):
            raise ValueError("Duplicate " + field + " in transfer")


def plan(job, target, incremental):
    """Keep complete parent trees together when filtering the FBX selection."""
    poll()
    entries = job["objects"] + job.get("helpers", job.get("empties", []))
    validate(entries)
    by_name = {e["name"]: e for e in entries}
    key = (target, job["source"])
    if any((j["target"], j["source"]) == key for j in _pending.values()):
        raise RuntimeError("Wait for the previous transfer to finish")
    baseline = _baselines.get(key, {}) if incremental and job["replace_previous"] else {}
    options = {k: job.get(k) for k in ("layers_as", "keep_explicit_normals",
                                       "policy", "instances", "units")}
    changed = set()
    groups = {}
    stats = {}
    for e in entries:
        item = dict(e)
        item.pop("token", None)
        item.pop("revision", None)
        item["slots"] = [s["material"] for s in e.get("slots", [])]
        item["ids"] = [s.get("id") for s in e.get("slots", [])]
        mats = [job["materials"].get(n) for n in item["slots"]]
        files = {}
        for mat in mats:
            paths = list((mat or {}).get("textures", {}).values())
            paths.extend(c[0] for c in (mat or {}).get("channels", {}).values() if c)
            for path in paths:
                if isinstance(path, str) and path not in stats:
                    try:
                        stats[path] = os.stat(path).st_mtime_ns
                    except OSError:
                        stats[path] = None
                if isinstance(path, str):
                    files[path] = stats[path]
        layer = e.get("layer")
        ancestry = []
        while layer:
            if layer in ancestry:
                raise ValueError("Circular layer hierarchy")
            ancestry.append(layer)
            layer = job.get("layers", {}).get(layer)
        e["revision"] = digest([item, mats, options, files, ancestry])
        root = e
        seen = set()
        while root.get("parent") in by_name:
            if root["uid"] in seen:
                raise ValueError("Circular parent hierarchy")
            seen.add(root["uid"])
            root = by_name[root["parent"]]
        groups.setdefault(root["uid"], []).append(e)
        if baseline.get(e["uid"]) != e["revision"] or job["policy"] == "NEW":
            changed.add(root["uid"])
    keep = {e["uid"] for k in changed for e in groups[k]}
    job["skipped"] = len(entries) - len(keep)
    for field in ("objects", "helpers", "empties"):
        if field in job:
            job[field] = [e for e in job[field] if e["uid"] in keep]
    used = {s["material"] for e in job["objects"] for s in e["slots"]}
    job["materials"] = {k: v for k, v in job["materials"].items() if k in used}
    return keep


def publish(job, target, extension):
    global _last
    job["target"] = target
    job["queued"] = time.time()
    path = ROOT / (job["id"] + extension)
    write(path, job)
    _pending[job["id"]] = job
    _last = job["id"]
    return str(path)


def launch_failed(job, error):
    report(job, "Failed", str(error))
    poll()


def report(job, state, message="", **details):
    if not re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{6}", job["id"]):
        raise ValueError("Invalid transfer ID")
    data = dict(state=state, message=message, id=job["id"], warnings=job.get("log", []),
                skipped=job.get("skipped", 0), export_seconds=job.get("export_seconds"),
                **details)
    try:
        write(ROOT / (job["id"] + ".report"), data)
    except OSError as exc:
        print("[BriX] Could not save report:", exc)


def run(job, function, claimed):
    start = time.perf_counter()
    report(job, "Importing")
    try:
        message = function(job)
    except Exception as exc:
        report(job, "Failed", str(exc))
        folder = ROOT / "Failed" / job["id"]
        folder.mkdir(parents=True, exist_ok=True)
        for path in (Path(claimed), ROOT / (job["id"] + ".fbx"), ROOT / (job["id"] + ".report")):
            if path.is_file():
                shutil.copy2(path, folder / path.name)
        raise
    report(job, "Completed", message, import_seconds=time.perf_counter() - start,
           objects=len(job["objects"]), helpers=len(job.get("helpers", job.get("empties", []))),
           **job.get("metrics", {}))
    return message


def poll():
    for jid, job in list(_pending.items()):
        data = read(ROOT / (jid + ".report"))
        if data.get("state") == "Completed":
            key = (job["target"], job["source"])
            _baselines.setdefault(key, {}).update(
                (e["uid"], e["revision"]) for field in ("objects", "helpers", "empties")
                for e in job.get(field, []))
        elif data.get("state") != "Failed" and time.time() - job["queued"] < 300:
            continue
        else:
            _baselines.pop((job["target"], job["source"]), None)
        del _pending[jid]
    if not _last:
        return ""
    result = read(ROOT / (_last + ".report"))
    state = result.get("state", "Queued")
    if _last not in _pending and state in ("Queued", "Importing"):
        state = "Timed out"
    return state + " " + result.get("message", "")


def open_report():
    path = ROOT / ((_last or "") + ".report")
    if path.exists():
        import subprocess
        subprocess.Popen(["notepad.exe", str(path)])
    else:
        os.startfile(str(ROOT))
