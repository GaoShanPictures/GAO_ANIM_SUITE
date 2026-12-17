# EF - Absolute Copy
# Author: Eric de Fromont
"""Bulk item storage for library entries (see the design doc, Bulk item storage).

Blender 5.2 can corrupt IDProperty storage and crash (EXCEPTION_ACCESS_VIOLATION
in IDP_AddToGroup) when many keys are inserted into dynamically created groups.
Every PropertyGroup .add() and every property set on it inserts keys, so an
entry never holds per-item or per-frame PropertyGroups. All its items and
captures are written as ONE compact JSON string (items_json), plus one small
JSON string (summary) holding everything the UI shows. A Store click therefore
inserts a small, fixed number of keys, whatever the bone and frame count.

items_json: {"v": 1, "items": [{"name", "owner", "captures": [...]}, ...]}
  name:  object or bone name (the key used for matching)
  owner: armature name of a pose bone (a hint for Select, never for matching)
  captures: one dict per frame, fields at their default value omitted

Draw code reads only the summary, never items_json. Decoded entries are cached
on a (length, hash) fingerprint of the string. They are shared, so they must be
treated as read-only.

Imports nothing from the extension, so any layer may use it.
"""

import json
from types import SimpleNamespace

FORMAT_VERSION = 1

CAPTURE_DEFAULTS = dict(
    frame=0,
    m=[1.0, 0.0, 0.0, 0.0,
       0.0, 1.0, 0.0, 0.0,
       0.0, 0.0, 1.0, 0.0,
       0.0, 0.0, 0.0, 1.0],
    loc_interp="",   loc_easing="",   loc_handle_l="",   loc_handle_r="",
    rot_interp="",   rot_easing="",   rot_handle_l="",   rot_handle_r="",
    scale_interp="", scale_easing="", scale_handle_l="", scale_handle_r="",
)
_CAPTURE_KEYS = tuple(CAPTURE_DEFAULTS.keys())

# Number of item names kept in the summary (the panel lists at most this many)
MAX_SUMMARY_NAMES = 12


# ------------------------------------------------------------------ records

def new_capture(**kwargs):
    d = dict(CAPTURE_DEFAULTS)
    d.update(kwargs)
    return SimpleNamespace(**d)


def new_item(name, captures=None, owner=""):
    return SimpleNamespace(name=name, owner=owner,
                           captures=list(captures) if captures else [])


# ------------------------------------------------------------------ codec

def encode_items(items):
    """list[SimpleNamespace(name, owner, captures)] -> items_json string.
    Capture fields still at their default value are omitted."""
    out = []
    for it in items:
        caps = []
        for c in it.captures:
            d = {}
            for k in _CAPTURE_KEYS:
                v = getattr(c, k, None)
                if v is not None and v != CAPTURE_DEFAULTS[k]:
                    d[k] = v
            caps.append(d)
        rec = {"name": it.name, "captures": caps}
        owner = getattr(it, "owner", "")
        if owner:
            rec["owner"] = owner
        out.append(rec)
    return json.dumps({"v": FORMAT_VERSION, "items": out}, separators=(",", ":"))


def decode_items(items_json):
    """items_json -> list[SimpleNamespace(name, owner, captures)], missing
    capture fields filled with their defaults. [] for an empty, invalid or
    unknown-version string."""
    if not items_json:
        return []
    try:
        raw = json.loads(items_json)
    except (ValueError, TypeError):
        return []
    if not isinstance(raw, dict) or raw.get("v") != FORMAT_VERSION:
        return []
    out = []
    for d in raw.get("items", ()):
        caps = []
        for c in d.get("captures", ()):
            merged = dict(CAPTURE_DEFAULTS)
            merged.update(c)
            caps.append(SimpleNamespace(**merged))
        out.append(SimpleNamespace(name=d.get("name", ""), owner=d.get("owner", ""),
                                   captures=caps))
    return out


# ------------------------------------------------------------------ cache

_CACHE = {}
_CACHE_MAX = 64


def cache_clear():
    _CACHE.clear()


def get_entry_items(entry):
    """Decoded items of an entry (memoised, read-only)."""
    raw = entry.items_json
    if not raw:
        return []
    key = (len(raw), hash(raw))
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    items = decode_items(raw)
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[key] = items
    return items


def cache_size():
    return len(_CACHE)


# ------------------------------------------------------------------ summary

def frames_of(items):
    frames = set()
    for it in items:
        for cap in it.captures:
            frames.add(cap.frame)
    return frames


def entry_frames(entry):
    """Sorted unique frames across all items of an entry."""
    return sorted(frames_of(get_entry_items(entry)))


def encode_summary(items):
    fr = sorted(frames_of(items))
    return json.dumps({
        "ni": len(items),
        "nf": len(fr),
        "f0": fr[0] if fr else 0,
        "f1": fr[-1] if fr else 0,
        "names": [it.name for it in items[:MAX_SUMMARY_NAMES]],
    }, separators=(",", ":"))


def get_entry_summary(entry):
    """dict(ni, nf, f0, f1, names). Reads only the summary string, so it is
    cheap enough for draw code. Never writes."""
    raw = entry.summary
    if raw:
        try:
            d = json.loads(raw)
            if isinstance(d, dict):
                return d
        except (ValueError, TypeError):
            pass
    return {"ni": 0, "nf": 0, "f0": 0, "f1": 0, "names": []}


def set_entry_items(entry, items):
    """Write items and summary: two key insertions, whatever the size."""
    entry.items_json = encode_items(items)
    entry.summary = encode_summary(items)


# -------------------------------------------------------------- register

def register():
    pass


def unregister():
    cache_clear()
