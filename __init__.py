# BriX (Blender to 3ds Max Bridge)
# Author: Tom Berczeller
# Version: 0.3.0

import atexit
import glob
import os
import shutil
import subprocess
import uuid

import bpy
from bpy.props import BoolProperty, EnumProperty, PointerProperty, StringProperty

from . import core, receive
from .max import brix_bridge as bridge

ADDON_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_DIR = os.path.join(ADDON_DIR, "max")
DEFAULT_MAX_EXE = r"C:\Program Files\Autodesk\3ds Max 2027\3dsmax.exe"


def _detect_max_scripts_dir():
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Autodesk", "3dsMax", "2027 - 64bit")
    hits = sorted(glob.glob(os.path.join(base, "*", "scripts")))
    for h in hits:
        if os.path.basename(os.path.dirname(h)).upper() == "ENU":
            return h
    return hits[0] if hits else ""


def _remove_legacy_listener(root):
    """Delete the listener from before the rename, so two listeners never run in one Max."""
    removed = []
    for path in (os.path.join(root, "startup", "bm_bridge_startup.ms"),
                 os.path.join(root, "BMBridge")):
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
            elif os.path.isfile(path):
                os.remove(path)
            else:
                continue
            removed.append(path)
        except OSError:
            pass
    return removed


def prefs(context):
    return context.preferences.addons[__package__].preferences


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

class BRIX_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    max_exe: StringProperty(
        name="3ds Max executable", subtype='FILE_PATH', default=DEFAULT_MAX_EXE,
        description="Path to 3dsmax.exe")
    max_scripts_dir: StringProperty(
        name="Max user scripts folder", subtype='DIR_PATH', default="",
        description="Your 3ds Max 2027 user 'scripts' folder. Leave empty to auto-detect "
                    "(%LOCALAPPDATA%\\Autodesk\\3dsMax\\2027 - 64bit\\ENU\\scripts)")
    receive_from_max: BoolProperty(
        name="Receive from 3ds Max", default=True,
        description="Import what you send from the BriX panel in 3ds Max into this Blender")

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "max_exe")
        col.prop(self, "max_scripts_dir")
        col.prop(self, "receive_from_max")
        detected = self.max_scripts_dir or _detect_max_scripts_dir()
        col.label(text=f"Scripts folder in use: {detected or 'not found'}")
        row = col.row()
        row.scale_y = 1.3
        row.operator("brix.install_listener", icon='IMPORT')


_sessions = {}


def _destinations(self, context):
    live = bridge.destinations("listener")
    for session in _sessions:
        if session not in live:
            _sessions[session] = "Offline"
    for session, label in live.items():
        _sessions[session] = label
    return [("AUTO", "Automatic", "", 0)] + [
        (session, label, "", i) for i, (session, label) in enumerate(_sessions.items(), 1)]


class BRIX_Settings(bpy.types.PropertyGroup):
    destination: EnumProperty(name="Destination", items=_destinations, options={'SKIP_SAVE'})
    policy: EnumProperty(name="Materials", items=[(k, v, "") for k, v in bridge.POLICIES])
    incremental: BoolProperty(name="Send changes only")
    instances: EnumProperty(name="Instances", items=[
        ("REALIZE", "Realize all", ""), ("PRESERVE", "Preserve compatible instances", ""),
        ("AUTO", "Share identical meshes", "")])
    storage: EnumProperty(name="Texture storage", items=[
        ("CACHE", "Persistent cache", ""), ("PROJECT", "Project folder", ""), ("CUSTOM", "Custom folder", "")])
    asset_folder: StringProperty(name="Folder", subtype="DIR_PATH")
    collect: BoolProperty(name="Collect external textures")
    scope: EnumProperty(
        name="Send",
        items=[('VISIBLE', "Visible Objects", "All visible meshes, curves, text and empties in the view layer"),
               ('SELECTED', "Selected Objects", "Only visible, selected meshes, curves, text and empties")],
        default='VISIBLE')
    include_instances: BoolProperty(
        name="Include instances",
        description="Send collection instances and Geometry Nodes instances as real objects, "
                    "parented to the object that instances them",
        default=True)
    collections_as: EnumProperty(
        name="Collections",
        description="What Blender collections become in 3ds Max",
        items=[('LAYERS', "Layers", "Each collection becomes a Max layer, nested like the collections"),
               ('DUMMIES', "Dummies", "Each collection becomes a Dummy helper at the origin, with its "
                                      "objects and child collections parented to it"),
               ('BOTH', "Layers and Dummies", "Layers plus Dummy helpers"),
               ('NONE', "Nothing", "Objects go to the current layer, no hierarchy added")],
        default='LAYERS')
    weighted_normals: EnumProperty(
        name="Weighted normals",
        description="Add a 3ds Max Weighted Normals modifier, so the normals stay weighted "
                    "while you edit the mesh in Max",
        items=[('AUTO', "From Modifier", "Objects with a Weighted Normal modifier get a matching "
                                         "Max modifier"),
               ('ALL', "All Meshes", "Every mesh gets a Max Weighted Normals modifier"),
               ('OFF', "Off", "No Max modifier. Weighted normals come in as smoothing groups, or "
                              "as explicit normals when Keep custom normals is on")],
        default='AUTO')
    new_instance: BoolProperty(
        name="Open in new 3ds Max",
        description="Launch a fresh 3ds Max and import there, instead of merging into the "
                    "running one. Used automatically when no running Max is found",
        default=False)
    keep_explicit_normals: BoolProperty(
        name="Keep custom normals (explicit)",
        description="Also bring custom split normals (weighted normals etc.) into Max as "
                    "explicit normals. They look exact, but are lost if you edit topology in Max. "
                    "Off: shading comes from smoothing groups only",
        default=False)
    replace_previous: BoolProperty(
        name="Replace previous sends",
        description="Replace matching BriX IDs after import succeeds",
        default=True)


# --------------------------------------------------------------------------- #
# Operators
# --------------------------------------------------------------------------- #

def launch_max(context, token):
    exe = bpy.path.abspath(prefs(context).max_exe)
    if not os.path.isfile(exe):
        raise RuntimeError(f"3ds Max not found at '{exe}'. Set the path in the add-on preferences")
    boot = os.path.join(MAX_DIR, "brix_boot.ms")
    env = dict(os.environ)
    env["BRIX_TOKEN"] = token
    env["BRIX_DIR"] = MAX_DIR
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([exe, "-U", "MAXScript", boot], env=env, close_fds=True,
                     creationflags=flags, cwd=os.path.dirname(exe))


class BRIX_OT_send(bpy.types.Operator):
    bl_idname = "brix.send_to_max"
    bl_label = "Send to 3ds Max"
    bl_description = "Bake and export the objects, then merge them into 3ds Max with materials rebuilt"
    bl_options = {'REGISTER'}

    def execute(self, context):
        s = context.scene.brix
        if context.mode != 'OBJECT':
            self.report({'ERROR'}, "Switch to Object Mode first")
            return {'CANCELLED'}
        try:
            target = None if s.new_instance else bridge.destination("listener", s.destination)
        except RuntimeError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        use_new = not target
        if use_new and not os.path.isfile(bpy.path.abspath(prefs(context).max_exe)):
            self.report({'ERROR'}, "No running 3ds Max listener and 3dsmax.exe not found. "
                                   "Set the path in the add-on preferences")
            return {'CANCELLED'}
        wm = context.window_manager
        wm.progress_begin(0, 100)
        try:
            job, rep = core.export_job(context, s, target, wm.progress_update)
        except Exception as e:
            self.report({'ERROR'}, f"BriX export failed: {e}")
            return {'CANCELLED'}

        finally:
            wm.progress_end()
        if not job["objects"] and not job["empties"]:
            self.report({'INFO'}, "No changes to send")
            return {'FINISHED'}
        for line in rep["log"]:
            print("[BriX]", line)

        try:
            if use_new:
                token = uuid.uuid4().hex
                job_file = core.write_job(job, token)
                try:
                    launch_max(context, token)
                except Exception as exc:
                    bridge.launch_failed(job, exc)
                    os.remove(job_file)
                    raise
                where = "a new 3ds Max" if s.new_instance else "a new 3ds Max (no running Max listener found)"
            else:
                core.write_job(job, target)
                where = "the running 3ds Max"
        except Exception as e:
            self.report({'ERROR'}, f"BriX: {e}")
            return {'CANCELLED'}

        warn = f", {len(rep['log'])} note(s) in console" if rep["log"] else ""
        empties = f", {rep['empties']} empties" if rep["empties"] else ""
        self.report({'INFO'}, f"BriX: sent {rep['objects']} objects{empties}, "
                              f"{rep['materials']} materials to {where}{warn}")
        return {'FINISHED'}


class BRIX_OT_install_listener(bpy.types.Operator):
    bl_idname = "brix.install_listener"
    bl_label = "Install 3ds Max Listener"
    bl_description = ("Copy the BriX listener and panel into your 3ds Max 2027 user scripts, so "
                      "Max picks up sends from Blender and can send back. Restart Max afterwards")

    def execute(self, context):
        root = bpy.path.abspath(prefs(context).max_scripts_dir) or _detect_max_scripts_dir()
        if not root or not os.path.isdir(root):
            self.report({'ERROR'}, "Max user scripts folder not found. Set it in the preferences")
            return {'CANCELLED'}
        try:
            dst = os.path.join(root, "BriX")
            os.makedirs(dst, exist_ok=True)
            for f in ("brix_max.py", "brix_send.py", "brix_bridge.py"):
                shutil.copy2(os.path.join(MAX_DIR, f), dst)
            startup = os.path.join(root, "startup")
            os.makedirs(startup, exist_ok=True)
            shutil.copy2(os.path.join(MAX_DIR, "brix_startup.ms"), startup)
        except OSError as e:
            self.report({'ERROR'}, f"Install failed: {e}")
            return {'CANCELLED'}
        removed = _remove_legacy_listener(root)
        if removed:
            print("[BriX] removed old listener files:", ", ".join(removed))
        self.report({'INFO'}, f"Listener installed in {root}. Restart 3ds Max to activate it")
        return {'FINISHED'}


# --------------------------------------------------------------------------- #
# UI
# --------------------------------------------------------------------------- #

class BRIX_PT_panel(bpy.types.Panel):
    bl_label = "BriX"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "BriX"

    def draw(self, context):
        s = context.scene.brix
        col = self.layout.column()
        col.prop(s, "scope", text="")
        col.prop(s, "new_instance")
        col.prop(s, "keep_explicit_normals")
        col.prop(s, "replace_previous")
        if not s.new_instance:
            col.prop(s, "destination")
        col.prop(s, "policy")
        if s.replace_previous:
            col.prop(s, "incremental")
        col.prop(s, "instances")
        col.prop(s, "storage")
        if s.storage == "CUSTOM":
            col.prop(s, "asset_folder")
        col.prop(s, "collect")
        if bridge._last:
            col.label(text=bridge.poll())
            col.operator("brix.report")
        col.prop(s, "include_instances")
        col.prop(s, "collections_as")
        col.prop(s, "weighted_normals")
        col.separator()
        row = col.row()
        row.scale_y = 1.6
        row.operator("brix.send_to_max", icon='EXPORT')
        version = core.running_listener()
        if version is None:
            col.label(text="Max listener: not detected", icon='INFO')
        elif version == core.ADDON_VERSION:
            col.label(text=f"Max listener: running (v{version})", icon='CHECKMARK')
        else:
            col.label(text=f"Max listener v{version} is outdated", icon='ERROR')
            col.label(text="Reinstall it in the add-on preferences and restart Max")
        if prefs(context).receive_from_max:
            col.label(text="Receiving from 3ds Max", icon='IMPORT')
        else:
            col.label(text="Receiving from 3ds Max: off", icon='CANCEL')
        if receive._state["last"]:
            col.label(text=receive._state["last"])


class BRIX_OT_report(bpy.types.Operator):
    bl_idname = "brix.report"
    bl_label = "View transfer report"

    def execute(self, context):
        bridge.open_report()
        return {'FINISHED'}


classes = (BRIX_OT_report, BRIX_Preferences, BRIX_Settings, BRIX_OT_send, BRIX_OT_install_listener, BRIX_PT_panel)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.brix = PointerProperty(type=BRIX_Settings)
    receive.register()
    atexit.register(receive.remove_heartbeat)


def unregister():
    atexit.unregister(receive.remove_heartbeat)
    receive.unregister()
    del bpy.types.Scene.brix
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
