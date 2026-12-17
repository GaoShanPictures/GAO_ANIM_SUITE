# EF - Absolute Copy
# Author: Eric de Fromont
"""Conversion of data written by Absolute Copy 1.x (see Data migration).

1.x stored its data in four Scene properties (ef_ac_props, ef_ac_stored_entries,
ef_ac_stored_index, ef_ac_stored_mapping) and items_json as a bare JSON list.
These are now one root group, Scene.<KEY>, and versioned items_json (store.py).
The old properties are no longer registered, so their values are read as raw
ID properties, copied, then removed. Safe to run twice: a scene without the
old keys is left alone.

Remove this module once no supported file can contain the 1.x format.
"""

import json

from . import properties, store

_OLD_PROPS = "ef_ac_props"
_OLD_ENTRIES = "ef_ac_stored_entries"
_OLD_INDEX = "ef_ac_stored_index"
_OLD_MAPPING = "ef_ac_stored_mapping"
_OLD_KEYS = (_OLD_PROPS, _OLD_ENTRIES, _OLD_INDEX, _OLD_MAPPING)

# 1.x setting name -> current name (enum items kept in the same order, so the
# stored enum index stays valid)
_RENAMED = {
    "bake_range_mode": "frame_range",
    "bake_start": "frame_start",
    "bake_end": "frame_end",
}


def _legacy_items(items_json):
    """1.x items_json (a bare list) -> decoded items."""
    try:
        raw = json.loads(items_json) if items_json else []
    except (ValueError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    return store.decode_items(json.dumps({"v": store.FORMAT_VERSION, "items": raw}))


def migrate_scene(scene):
    """Move one scene's 1.x data into Scene.<KEY>. Returns the number of
    entries moved, or -1 when the scene has no 1.x data."""
    present = [k for k in _OLD_KEYS if k in scene.keys()]
    if not present:
        return -1
    s = getattr(scene, properties.KEY)

    old = scene.get(_OLD_PROPS)
    if old is not None and hasattr(old, "keys"):
        for k in old.keys():
            new = _RENAMED.get(k, k)
            if new in properties.SETTING_NAMES:
                try:
                    s[new] = old[k]
                except (TypeError, ValueError) as e:
                    print(f"{__package__}: setting '{k}' not migrated ({e})")

    moved = 0
    for e in scene.get(_OLD_ENTRIES) or ():
        items = _legacy_items(e.get("items_json", ""))
        entry = s.entries.add()
        entry.kind = str(e.get("kind", "OBJECT"))
        store.set_entry_items(entry, items)
        entry.name = str(e.get("name", "Stored"))
        moved += 1

    index = scene.get(_OLD_INDEX, 0)
    s.active_index = max(0, min(int(index), len(s.entries) - 1))

    for k in present:
        del scene[k]
    return moved


def run(data):
    """Migrate every scene of bpy.data. Prints what was done."""
    for scene in data.scenes:
        if scene.library is not None:
            continue  # Linked scenes are read-only
        n = migrate_scene(scene)
        if n >= 0:
            print(f"{__package__}: moved {n} library entries of scene "
                  f"'{scene.name}' from the 1.x format")
