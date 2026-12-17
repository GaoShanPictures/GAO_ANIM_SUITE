# EF - Extension Template
# Author: Eric de Fromont
"""Shared preset system for EF extensions.

Copy this file unchanged into an extension, then in its AddonPreferences:
  - declare ``presets: PointerProperty(type=preset_manager.PresetSettings)``
  - optionally set ``preset_exclude = {...}``: property names never stored in
    presets, at any nesting level
  - optionally set ``override_exclude = {...}``: property names ignored in the
    per-file config, at any nesting level (settings that allow stored code to
    run, settings whose update callback has side effects)
  - call ``preset_manager.draw(self, layout)`` in the Presets tab
  - call ``preset_manager.register()`` before registering the preferences class,
    and ``preset_manager.unregister()`` after unregistering it.
  - optionally set ``preset_legacy = staticmethod(fn)``: fn(raw_json) returns
    preset data (dict) for files without a "data" key (older formats), or None.
  - read settings with ``preset_manager.config(context)`` (whole dict),
    ``preset_manager.setting(key, default)`` (one top-level value) or
    ``preset_manager.override_section(prefs, section)`` (the raw per-file
    values for the top level, section=None, or for one PointerProperty group)
    or ``preset_manager.view(context)`` (read-only object shaped like the
    preferences, for nested groups and collections): the preferences,
    overridden by the per-file text block "<Name>_Custom_Config.json" if
    present.
  - ``add_extra(key, getter, setter)``: store data that is not a preference
    property in presets (for example the keymap)
  - ``add_after_load(fn)``: fn(prefs) runs after a preset is applied
  - optional "presets" folder next to this file: its .json files are copied
    into the default presets folder the first time it is created.

ID pointers are never serialized. Class and operator names are derived from
the extension id, so several EF extensions can be enabled at the same time
without clashing.
"""

import json
import math
import os
import re
import shutil
import time
import tomllib

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.app.handlers import persistent
from bpy.types import Operator, PropertyGroup

PROP = "presets"  # Name of the PointerProperty on AddonPreferences
EXTRAS_KEY = "__extras__"

_PKG = __package__
_KEY = re.sub(r"\W", "_", _PKG.rsplit(".", 1)[-1]).lower()
_SKIP = {"rna_type", "bl_idname"}
_NONE = "__NONE__"
_EXT = ".json"
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = (  # Windows device names
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

_items = None   # Cached enum items (must stay referenced)
_cache = {}     # path -> (mtime_ns, data)

_override = None        # Parsed per-file config (dict), None if absent/invalid
_override_read = False  # False: text block must be (re)read
_sections = {}          # section -> filtered override dict (cache)

_extras = {}      # key -> (getter(), setter(value))
_after_load = []  # fn(prefs) run after a preset is applied


# ------------------------------------------------------------------ helpers

def _prefs(context=None):
    addon = (context or bpy.context).preferences.addons.get(_PKG)
    return addon.preferences if addon else None


def _ps(context=None):
    return getattr(_prefs(context), PROP)


def _exclude(prefs):
    return _SKIP | {PROP} | set(getattr(prefs, "preset_exclude", ()))


def default_folder():
    return bpy.utils.extension_path_user(_PKG, path="presets", create=True)


def preset_folder(ps):
    if not ps.folder:
        return default_folder()
    return os.path.normpath(os.path.expanduser(bpy.path.abspath(ps.folder)))


def preset_path(ps, name):
    return os.path.join(preset_folder(ps), name + _EXT)


def clean_name(name):
    name = _INVALID.sub("_", name).strip().strip(".")
    return "_" + name if name.upper() in _RESERVED else name


def _seed_default_folder():
    """First run: create the default folder and copy the bundled presets."""
    if os.path.isdir(bpy.utils.extension_path_user(_PKG, path="presets", create=False)):
        return
    folder = default_folder()
    bundled = os.path.join(os.path.dirname(__file__), "presets")
    try:
        names = [f for f in os.listdir(bundled) if f.lower().endswith(_EXT)]
    except OSError:
        return
    for f in names:
        try:
            shutil.copy2(os.path.join(bundled, f), os.path.join(folder, f))
        except OSError as e:
            print(f"{_PKG}: cannot copy bundled preset '{f}' ({e})")


def _config_name():
    """'EF - Preset Mockup' -> 'Preset_Mockup_Custom_Config.json'."""
    try:
        path = os.path.join(os.path.dirname(__file__), "blender_manifest.toml")
        with open(path, "rb") as f:
            name = tomllib.load(f).get("name", "")
    except (OSError, tomllib.TOMLDecodeError):
        name = ""
    name = re.sub(r"^EF\s*-\s*", "", str(name), flags=re.IGNORECASE)
    name = re.sub(r"\s+", "_", clean_name(name)) or _KEY
    return name + "_Custom_Config.json"


CONFIG_NAME = _config_name()  # Per-file config text block


def _select(ps, name):
    try:
        ps.preset = name
    except TypeError:
        pass


def add_extra(key, getter, setter):
    _extras[key] = (getter, setter)


def add_after_load(fn):
    if fn not in _after_load:
        _after_load.append(fn)


# ------------------------------------------------------------ serialization

def _to_py(v):
    if v is None or isinstance(v, (str, bool, int, float)):
        return v
    try:
        return [_to_py(x) for x in v]
    except TypeError:
        return str(v)


def _serialize(owner, exclude=_SKIP):
    out = {}
    for p in owner.bl_rna.properties:
        k = p.identifier
        if k in exclude or k in _SKIP:
            continue
        if p.type == 'POINTER':
            v = getattr(owner, k)
            if isinstance(v, PropertyGroup) and not isinstance(v, bpy.types.ID):
                out[k] = _serialize(v, exclude)
        elif p.type == 'COLLECTION':
            out[k] = [_serialize(i, exclude) for i in getattr(owner, k)]
        elif not p.is_readonly:
            v = getattr(owner, k)
            if p.type == 'ENUM' and p.is_enum_flag:
                v = sorted(v)
            out[k] = _to_py(v)
    return out


def _apply(owner, data, exclude=_SKIP):
    props = owner.bl_rna.properties
    for k, v in data.items():
        if k in exclude or k in _SKIP:
            continue
        p = props.get(k)
        if p is None:
            continue
        try:
            if p.type == 'POINTER':
                sub = getattr(owner, k)
                if isinstance(sub, PropertyGroup) and isinstance(v, dict):
                    _apply(sub, v, exclude)
            elif p.type == 'COLLECTION':
                coll = getattr(owner, k)
                coll.clear()
                for d in v:
                    if isinstance(d, dict):
                        _apply(coll.add(), d, exclude)
            elif not p.is_readonly:
                if p.type == 'ENUM' and p.is_enum_flag:
                    v = set(v)
                setattr(owner, k, v)
        except (TypeError, ValueError, AttributeError) as e:
            print(f"{_PKG}: preset value '{k}' skipped ({e})")


def _matches(stored, current):
    if isinstance(stored, dict) and isinstance(current, dict):
        return all(k not in current or _matches(v, current[k]) for k, v in stored.items())
    if isinstance(stored, list) and isinstance(current, list):
        return len(stored) == len(current) and all(map(_matches, stored, current))
    if isinstance(stored, float) or isinstance(current, float):
        try:
            return math.isclose(stored, current, rel_tol=1e-6, abs_tol=1e-6)
        except TypeError:
            return False
    return stored == current


def config_data(prefs):
    """Preference values only (what the per-file config stores)."""
    return _serialize(prefs, _exclude(prefs))


def serialize(prefs):
    """Preference values plus extras (what a preset file stores)."""
    data = config_data(prefs)
    if _extras:
        extras = {}
        for key, (getter, _setter) in _extras.items():
            try:
                extras[key] = _to_py(getter())
            except Exception as e:
                print(f"{_PKG}: preset extra '{key}' not saved ({e})")
        data[EXTRAS_KEY] = extras
    return data


def _apply_all(prefs, data):
    _apply(prefs, data, _exclude(prefs))
    extras = data.get(EXTRAS_KEY)
    if isinstance(extras, dict):
        for key, value in extras.items():
            entry = _extras.get(key)
            if entry is None:
                continue
            try:
                entry[1](value)
            except Exception as e:
                print(f"{_PKG}: preset extra '{key}' skipped ({e})")
    for fn in _after_load:
        try:
            fn(prefs)
        except Exception as e:
            print(f"{_PKG}: preset after-load callback failed ({e})")


# --------------------------------------------------------------- file i/o

def _read(path):
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        _cache.pop(path, None)
        return None
    cached = _cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        # utf-8-sig: accept a BOM (Windows Notepad)
        with open(path, encoding="utf-8-sig") as f:
            j = json.load(f)
        data = j.get("data") if isinstance(j, dict) else None
        if data is None and isinstance(j, dict):
            legacy = getattr(_prefs(), "preset_legacy", None)
            data = legacy(j) if legacy else None
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        data = None
    _cache[path] = (mtime, data)
    return data


def load_preset(prefs, name):
    ps = getattr(prefs, PROP)
    data = _read(preset_path(ps, name))
    if data is None:
        return False, f'Cannot read preset "{name}"'
    _apply_all(prefs, data)
    ps.loaded = name
    _dirty_cache['t'] = 0.0
    bpy.context.preferences.is_dirty = True
    return True, f'Loaded preset "{name}"'


def save_preset(prefs, name):
    ps = getattr(prefs, PROP)
    path = preset_path(ps, name)
    data = serialize(prefs)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"addon": _KEY, "version": 1, "data": data}, f, indent=2)
        _cache[path] = (os.stat(path).st_mtime_ns, data)
    except OSError as e:
        return False, f"Cannot save preset: {e}"
    ps.loaded = name
    _dirty_cache['t'] = 0.0
    refresh(ps)
    _select(ps, name)
    bpy.context.preferences.is_dirty = True
    return True, f'Saved preset "{name}"'


_dirty_cache = {'t': 0.0, 'name': None, 'value': False}
_DIRTY_INTERVAL = 0.25   # seconds


def is_dirty(prefs):
    """True if the preferences differ from the loaded preset. Drawn on
    every Preferences redraw (each mouse move), and serialize() walks
    every preference, so the answer is reused for _DIRTY_INTERVAL
    seconds (P1)."""
    ps = getattr(prefs, PROP)
    if not ps.loaded:
        return False
    now = time.monotonic()
    c = _dirty_cache
    if c['name'] == ps.loaded and now - c['t'] < _DIRTY_INTERVAL:
        return c['value']
    stored = _read(preset_path(ps, ps.loaded))
    value = stored is None or not _matches(stored, serialize(prefs))
    c.update(t=now, name=ps.loaded, value=value)
    return value


# -------------------------------------------------------- per-file config

def _config_text():
    return bpy.data.texts.get(CONFIG_NAME)


def read_override():
    """(Re)read the per-file config text block."""
    global _override, _override_read
    _override, _override_read = None, True
    _sections.clear()
    txt = _config_text()
    if txt is None:
        return True, "No per-file config in this file"
    try:
        data = json.loads(txt.as_string())
    except ValueError as e:
        return False, f'"{CONFIG_NAME}": invalid JSON ({e})'
    if not isinstance(data, dict):
        return False, f'"{CONFIG_NAME}": must be a JSON object'
    _override = data
    return True, f'Read "{CONFIG_NAME}" ({len(data)} section(s) overridden)'


def _override_exclude(prefs):
    return _exclude(prefs) | set(getattr(prefs, "override_exclude", ()))


def _strip(data, excl):
    """Copy of a per-file config dict without excluded names, at any level."""
    out = {}
    for k, v in data.items():
        if k in excl:
            continue
        out[k] = _strip(v, excl) if isinstance(v, dict) else v
    return out


def _merge(base, over):
    for k, v in over.items():
        if k not in base:
            continue
        if isinstance(base[k], dict) and isinstance(v, dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def _ensure_override():
    if not _override_read:
        ok, msg = read_override()
        if not ok:
            print(f"{_PKG}: {msg}")


def has_override():
    _ensure_override()
    return _override is not None


def config(context=None):
    """Effective config: add-on preferences overridden by this file's text block."""
    prefs = _prefs(context)
    if prefs is None:
        return {}
    _ensure_override()
    data = config_data(prefs)
    return _merge(data, _strip(_override, _override_exclude(prefs))) if _override else data


def setting(key, default=None, context=None):
    """One top-level value of the effective config (cheaper than config())."""
    prefs = _prefs(context)
    if prefs is None:
        return default
    _ensure_override()
    if _override and key in _override and key not in _override_exclude(prefs):
        return _override[key]
    return getattr(prefs, key, default)


def override_section(prefs, section=None):
    """Per-file override values for the top level of the preferences
    (section=None) or for one PointerProperty on it (e.g. "iter_b"),
    without excluded names. None when nothing is overridden. Cached until
    the text block is re-read, so it is cheap enough for draw code."""
    if prefs is None:
        return None
    _ensure_override()
    if not _override:
        return None
    if section in _sections:
        return _sections[section]
    src = _override if section is None else _override.get(section)
    out = None
    if isinstance(src, dict):
        out = _strip(src, _override_exclude(prefs)) or None
    _sections[section] = out
    return out


# ------------------------------------------------------- effective view

_SCALAR = {"BOOLEAN": bool, "INT": int, "FLOAT": (int, float), "STRING": str}


def _rna_default(prop):
    if prop.type == 'POINTER':
        return _View({}, None, prop.fixed_type)
    if prop.type == 'COLLECTION':
        return []
    if prop.type == 'ENUM' and prop.is_enum_flag:
        return set(prop.default_flag)
    if getattr(prop, "array_length", 0) > 0:
        return tuple(prop.default_array)
    return prop.default


def _view_value(prop, value, owner_value):
    """Per-file value as reading the property would give it (invalid: the
    property's default)."""
    t = prop.type
    if t == 'POINTER':
        return _View(value if isinstance(value, dict) else {}, owner_value, prop.fixed_type)
    if t == 'COLLECTION':
        if not isinstance(value, list):
            return _rna_default(prop) if owner_value is None else owner_value
        return [_View(v, None, prop.fixed_type) for v in value if isinstance(v, dict)]
    if value is None:
        return _rna_default(prop)
    if getattr(prop, "array_length", 0) > 0:
        ok = isinstance(value, list) and len(value) == prop.array_length
        return tuple(value) if ok else _rna_default(prop)
    if t == 'ENUM':
        if prop.is_enum_flag:
            return set(value) if isinstance(value, list) else _rna_default(prop)
        return value if value in prop.enum_items.keys() else _rna_default(prop)
    typ = _SCALAR.get(t)
    if typ is not None and (not isinstance(value, typ) or (t != 'BOOLEAN' and isinstance(value, bool))):
        return _rna_default(prop)
    return value


class _View:
    """Read-only attribute access to per-file values (dict), shaped like the
    RNA struct they override: nested dicts are views, lists of dicts lists of
    views (a collection in the per-file config replaces the whole collection).
    Names missing from the data fall back to owner (the real struct), else
    to the property's default."""
    __slots__ = ("_data", "_owner", "_rna")

    def __init__(self, data, owner=None, rna=None):
        self._data = data
        self._owner = owner
        self._rna = rna

    def __getattr__(self, name):
        prop = self._rna.properties.get(name) if self._rna is not None else None
        if prop is not None and name in self._data:
            owner_value = getattr(self._owner, name, None) if self._owner is not None else None
            return _view_value(prop, self._data[name], owner_value)
        if self._owner is not None:
            return getattr(self._owner, name)
        if prop is not None:
            return _rna_default(prop)
        raise AttributeError(name)


def view(context=None):
    """Effective preferences to READ, shaped like the preferences: attribute
    access (``view().root_dirs[0].path``), per-file values first, invalid
    per-file values read as the property's default. Without a per-file
    config: the preferences themselves. None when the preferences can't be
    reached. Write settings through the preferences, never through a view.
    Cheap enough for draw code (the per-file data is cached)."""
    prefs = _prefs(context)
    if prefs is None:
        return None
    data = override_section(prefs)
    return prefs if data is None else _View(data, prefs, prefs.bl_rna)


@persistent
def _on_load_post(*_args):
    global _override, _override_read
    _override, _override_read = None, False
    _sections.clear()


# ------------------------------------------------------------ preset list

def _scan(ps):
    global _items
    folder = preset_folder(ps)
    try:
        names = sorted(
            (os.path.splitext(f)[0] for f in os.listdir(folder)
             if f.lower().endswith(_EXT) and os.path.isfile(os.path.join(folder, f))),
            key=str.lower,
        )
    except OSError:
        names = []
    _items = [(n, n, f"Preset: {n}", i) for i, n in enumerate(names)] \
        or [(_NONE, "No presets found", "", 0)]


def _preset_items(self, context):
    if _items is None:
        _scan(self)
    return _items


def refresh(ps):
    current = ps.preset
    _scan(ps)
    ids = {i[0] for i in _items}
    _select(ps, current if current in ids else _items[0][0])


def _on_folder_update(self, context):
    refresh(self)


# --------------------------------------------------------------- settings

class PresetSettings(PropertyGroup):
    # Plain string (no DIR_PATH subtype) so Blender doesn't add its own browse button
    folder: StringProperty(
        name="Presets Folder",
        description="Folder containing the preset files (.json)",
        update=_on_folder_update,
    )
    preset: EnumProperty(
        name="Preset",
        description="Preset to load",
        items=_preset_items,
    )
    load_on_startup: BoolProperty(
        name="Load Preset On Startup",
        description="Load the last loaded preset when Blender starts",
        default=False,
    )
    loaded: StringProperty(name="Loaded Preset")
    new_name: StringProperty(
        name="New Preset Name",
        description="Name of the new preset",
    )


# Unique RNA name per extension
PresetSettings.__name__ = PresetSettings.__qualname__ = f"{_KEY.upper()}_PG_presets"


# -------------------------------------------------------------- operators

class _Browse(Operator):
    bl_idname = f"{_KEY}.preset_browse"
    bl_label = "Browse Presets Folder"
    bl_description = "Browse for the presets folder.\nShift+Click: open the folder in the file explorer"
    bl_options = {'INTERNAL'}

    directory: StringProperty(subtype='DIR_PATH')
    filter_folder: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event):
        folder = preset_folder(_ps(context))
        if event.shift:
            try:
                os.makedirs(folder, exist_ok=True)
                bpy.ops.wm.path_open(filepath=folder)
            except (OSError, RuntimeError) as e:
                self.report({'ERROR'}, str(e))
                return {'CANCELLED'}
            return {'FINISHED'}
        self.directory = os.path.join(folder, "")
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        _ps(context).folder = os.path.normpath(self.directory)
        context.preferences.is_dirty = True
        return {'FINISHED'}


class _Load(Operator):
    bl_idname = f"{_KEY}.preset_load"
    bl_label = "Load Preset"
    bl_description = "Load the selected preset"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return _ps(context).preset not in {_NONE, ""}

    def execute(self, context):
        ok, msg = load_preset(_prefs(context), _ps(context).preset)
        self.report({'INFO'} if ok else {'ERROR'}, msg)
        return {'FINISHED'} if ok else {'CANCELLED'}


class _Refresh(Operator):
    bl_idname = f"{_KEY}.preset_refresh"
    bl_label = "Refresh Presets"
    bl_description = "Rescan the presets folder"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        _cache.clear()
        refresh(_ps(context))
        return {'FINISHED'}


class _Save(Operator):
    bl_idname = f"{_KEY}.preset_save"
    bl_label = "Save Preset Changes"
    bl_description = "Overwrite the loaded preset with the current preferences"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return bool(_ps(context).loaded)

    def execute(self, context):
        ok, msg = save_preset(_prefs(context), _ps(context).loaded)
        self.report({'INFO'} if ok else {'ERROR'}, msg)
        return {'FINISHED'} if ok else {'CANCELLED'}


class _SaveAs(Operator):
    bl_idname = f"{_KEY}.preset_save_as"
    bl_label = "Save As New Preset"
    bl_description = "Save the current preferences as a new preset"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return bool(clean_name(_ps(context).new_name))

    def invoke(self, context, event):
        ps = _ps(context)
        name = clean_name(ps.new_name)
        if os.path.exists(preset_path(ps, name)):
            return context.window_manager.invoke_confirm(
                self, event,
                title="Overwrite Preset",
                message=f'Preset "{name}" already exists. Overwrite it?',
                confirm_text="Overwrite",
                icon='WARNING',
            )
        return self.execute(context)

    def execute(self, context):
        ps = _ps(context)
        ok, msg = save_preset(_prefs(context), clean_name(ps.new_name))
        if ok:
            ps.new_name = ""
        self.report({'INFO'} if ok else {'ERROR'}, msg)
        return {'FINISHED'} if ok else {'CANCELLED'}


class _StoreConfig(Operator):
    bl_idname = f"{_KEY}.config_store"
    bl_label = "Store Config in This File"
    bl_description = (
        f"Write the current configuration into this .blend as the text block '{CONFIG_NAME}', "
        "which overrides the add-on preferences while this file is open"
    )
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        if _config_text() is not None:
            return context.window_manager.invoke_confirm(
                self, event,
                title="Overwrite Config",
                message=f'Text block "{CONFIG_NAME}" already exists. Overwrite it?',
                confirm_text="Overwrite",
                icon='WARNING',
            )
        return self.execute(context)

    def execute(self, context):
        txt = _config_text() or bpy.data.texts.new(CONFIG_NAME)
        prefs = _prefs(context)
        data = _strip(config_data(prefs), _override_exclude(prefs))
        txt.from_string(json.dumps(data, indent=2) + "\n")
        read_override()
        self.report({'INFO'}, f'Stored config in text block "{CONFIG_NAME}"')
        return {'FINISHED'}


class _ReadConfig(Operator):
    bl_idname = f"{_KEY}.config_read"
    bl_label = "Re-read Config"
    bl_description = f"Re-read '{CONFIG_NAME}' now (after editing it in the Text Editor)"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return _config_text() is not None or _override is not None

    def execute(self, context):
        ok, msg = read_override()
        self.report({'INFO'} if ok else {'ERROR'}, msg)
        return {'FINISHED'} if ok else {'CANCELLED'}


class _DeleteConfig(Operator):
    bl_idname = f"{_KEY}.config_delete"
    bl_label = "Delete Config"
    bl_description = f"Delete the text block '{CONFIG_NAME}' from this .blend (the add-on preferences apply again)"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return _config_text() is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event,
            title="Delete Config",
            message=f'Delete text block "{CONFIG_NAME}"?',
            confirm_text="Delete",
            icon='WARNING',
        )

    def execute(self, context):
        global _override, _override_read
        bpy.data.texts.remove(_config_text())
        _override, _override_read = None, True
        _sections.clear()
        self.report({'INFO'}, f'Deleted text block "{CONFIG_NAME}"')
        return {'FINISHED'}


# -------------------------------------------------------------------- ui

LINE_SPACING = 0.6  # Separator factor between lines


def draw(prefs, layout):
    ps = getattr(prefs, PROP)
    col = layout.column()

    # Line 1
    col.label(text="Presets:", icon='PRESET')
    col.separator(factor=LINE_SPACING)

    # Line 2 (Blender appends ":" to string field labels)
    row = col.row(align=True)
    row.prop(ps, "folder", text="Presets Folder")
    row.operator(_Browse.bl_idname, text="", icon='FILEBROWSER')
    col.separator(factor=LINE_SPACING)

    # Line 3
    row = col.row(align=True)
    row.prop(ps, "preset", text="")
    row.operator(_Load.bl_idname, text="Load Preset")
    row.operator(_Refresh.bl_idname, text="", icon='FILE_REFRESH')
    col.separator(factor=LINE_SPACING)

    # Line 4
    row = col.row()
    if ps.loaded:
        row.prop(ps, "load_on_startup", text=f"Load '{ps.loaded}' On Startup")
    else:
        row.enabled = False
        row.prop(ps, "load_on_startup", text="Load A Preset on Startup (None Currently Loaded)")
    col.separator(factor=LINE_SPACING)

    # Line 5
    row = col.row()
    if not ps.loaded:
        row.label(text="Loaded: None")
    elif is_dirty(prefs):
        sub = row.row()
        sub.alert = True
        sub.label(text=f"Loaded: {ps.loaded}* (unsaved changes)", icon='ERROR')
        row.operator(_Save.bl_idname, text=f"Save changes to {ps.loaded}")
    else:
        row.label(text=f"Loaded: {ps.loaded}")
    col.separator(factor=LINE_SPACING)

    # Line 6
    row = col.row(align=True)
    row.prop(ps, "new_name", text="")
    row.operator(_SaveAs.bl_idname, text="Save As New Preset")
    col.separator(factor=LINE_SPACING)

    # Line 7
    col.label(text="This file (per-file override)", icon='FILE_BLEND')
    col.separator(factor=LINE_SPACING)

    # Line 8
    row = col.row(align=True)
    row.operator(_StoreConfig.bl_idname, text="Store Config in This File")
    row.operator(_ReadConfig.bl_idname, text="", icon='FILE_REFRESH')
    row.operator(_DeleteConfig.bl_idname, text="", icon='TRASH')


# -------------------------------------------------------------- register

def _on_startup():
    prefs = _prefs()
    if prefs is None:
        return None
    ps = getattr(prefs, PROP)
    _seed_default_folder()
    if not ps.folder:
        ps.folder = default_folder()  # Triggers refresh
    else:
        refresh(ps)
    if ps.load_on_startup and ps.loaded:
        ok, msg = load_preset(prefs, ps.loaded)
        if ok:
            _select(ps, ps.loaded)
        else:
            print(f"{_PKG}: {msg}")
    return None


_classes = (
    PresetSettings, _Browse, _Load, _Refresh, _Save, _SaveAs,
    _StoreConfig, _ReadConfig, _DeleteConfig,
)


def register():
    for c in _classes:
        bpy.utils.register_class(c)
    bpy.app.timers.register(_on_startup, first_interval=0.1, persistent=True)
    bpy.app.handlers.load_post.append(_on_load_post)


def unregister():
    global _items, _override, _override_read
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    if bpy.app.timers.is_registered(_on_startup):
        bpy.app.timers.unregister(_on_startup)
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
    _items = None
    _cache.clear()
    _sections.clear()
    _extras.clear()
    _after_load.clear()
    _override, _override_read = None, False
