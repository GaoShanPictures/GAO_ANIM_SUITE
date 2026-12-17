# EF - Absolute Copy
# Author: Eric de Fromont
"""F-curve, keyframe and frame-range helpers (no operators, no scene data)."""

import re

import bpy

from . import helpers_frames
from .helpers_solve import _is_pose_bone

try:
    import numpy as _np
except ImportError:                                    # pragma: no cover
    _np = None

try:
    from bpy_extras import anim_utils as _anim_utils
except ImportError:                                    # pragma: no cover
    _anim_utils = None

_ACTION_CHANNELBAG = (getattr(_anim_utils, "action_get_channelbag_for_slot", None)
                      if _anim_utils is not None else None)


# --- interpolation capture / restoration (slotted-actions API) ---

def _rotation_data_path(item):
    mode = item.rotation_mode
    if mode == 'QUATERNION':
        return "rotation_quaternion"
    if mode == 'AXIS_ANGLE':
        return "rotation_axis_angle"
    return "rotation_euler"


def _group_data_path(item, group):
    if group == 'LOC':
        return "location"
    if group == 'SCALE':
        return "scale"
    return _rotation_data_path(item)  # 'ROT'


def _get_channelbag(owner):
    if _ACTION_CHANNELBAG is None:
        return None
    anim = owner.animation_data
    if anim is None or anim.action is None:
        return None
    slot = getattr(anim, "action_slot", None)
    if slot is None:
        return None
    return _ACTION_CHANNELBAG(anim.action, slot)


# F-curve lookups happen several times per target per frame. Scanning the
# whole channelbag each time is O(all fcurves on the rig) and dominates the
# cost of a long bake on a dense rig, so the channelbag is indexed by
# data_path once and reused. The index is rebuilt whenever the fcurve count
# changes (keyframe_insert can create new curves) and cleared at the start
# of every operator run, since RNA pointers held across runs can be
# invalidated by undo or a file load.
#
# NOTE: keyed by owner.as_pointer(), not owner.name - an object and an
# armature (or two datablocks in different libraries) can share a name and
# used to collide in this cache, silently returning the wrong curves.
_FCU_CACHE = {}

# {owner_ptr: {escaped_bone_name_or_None: (all_frames, selected_frames)}}
_KEYFRAME_MAP_CACHE = {}

# {item: 'pose.bones["Name"].'} - avoids rebuilding the same f-string ~6x
# per item per frame, and escapes the bone name properly.
_PREFIX_CACHE = {}


def _run_caches_clear():
    _FCU_CACHE.clear()
    _KEYFRAME_MAP_CACHE.clear()
    _PREFIX_CACHE.clear()


def _item_path_prefix(item):
    prefix = _PREFIX_CACHE.get(item)
    if prefix is None:
        if _is_pose_bone(item):
            prefix = 'pose.bones["%s"].' % bpy.utils.escape_identifier(item.name)
        else:
            prefix = ""
        _PREFIX_CACHE[item] = prefix
    return prefix


def _fcurves_by_path(owner):
    """{data_path: [fcurve, ...]} for owner's active slot, cached."""
    cb = _get_channelbag(owner)
    if cb is None:
        return {}
    key    = owner.as_pointer()
    count  = len(cb.fcurves)
    cached = _FCU_CACHE.get(key)
    if cached is None or cached[0] != count:
        table = {}
        for fcu in cb.fcurves:
            table.setdefault(fcu.data_path, []).append(fcu)
        cached = (count, table)
        _FCU_CACHE[key] = cached
    return cached[1]


def _fcurves_for_group(item, group):
    """Return the list of fcurves backing `item`'s channel `group`
    ('LOC'/'ROT'/'SCALE'), bone-filtered when item is a pose bone."""
    owner = item.id_data if _is_pose_bone(item) else item
    return _fcurves_by_path(owner).get(
        _item_path_prefix(item) + _group_data_path(item, group), [])


def _keyframe_at_frame(fcu, frame, eps=1e-4):
    """Keyframe point at `frame`, or None. Binary search - keyframe_points
    are kept sorted by frame, and a linear scan here is O(keys) inside a
    loop that already runs once per frame."""
    kps = fcu.keyframe_points
    lo, hi = 0, len(kps) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        x = kps[mid].co[0]
        if abs(x - frame) < eps:
            return kps[mid]
        if x < frame:
            lo = mid + 1
        else:
            hi = mid - 1
    return None


def _capture_group_interp(item, frame):
    """Returns {'LOC': info_or_None, 'ROT': ..., 'SCALE': ...} where info is a
    dict of interpolation/easing/handle types read from an existing keyframe
    of that group at `frame` on `item` (source, at Store time), or None if no
    such keyframe exists."""
    result = {}
    for group in ('LOC', 'ROT', 'SCALE'):
        found = None
        for fcu in _fcurves_for_group(item, group):
            kp = _keyframe_at_frame(fcu, frame)
            if kp is not None:
                found = kp
                break
        if found is not None:
            result[group] = {
                'interpolation':     found.interpolation,
                'easing':            found.easing,
                'handle_left_type':  found.handle_left_type,
                'handle_right_type': found.handle_right_type,
            }
        else:
            result[group] = None
    return result


def _store_capture_interp(cap, item, frame):
    """Populate cap's *_interp/_easing/_handle_l/_handle_r fields from item's
    existing keyframes at `frame` (called at Store time, source item)."""
    interp = _capture_group_interp(item, frame)
    for group, prefix in (('LOC', 'loc'), ('ROT', 'rot'), ('SCALE', 'scale')):
        info = interp.get(group)
        if info:
            setattr(cap, f"{prefix}_interp",   info['interpolation'] or "")
            setattr(cap, f"{prefix}_easing",   info['easing'] or "")
            setattr(cap, f"{prefix}_handle_l", info['handle_left_type'] or "")
            setattr(cap, f"{prefix}_handle_r", info['handle_right_type'] or "")


def _cap_has_interp(cap):
    """True if this capture carries any interpolation info worth restoring."""
    return bool(getattr(cap, "loc_interp", "")
                or getattr(cap, "rot_interp", "")
                or getattr(cap, "scale_interp", ""))


def _existing_frames_per_group(item, frame, channels):
    """{group: set(array_index)} of components that ALREADY have a keyframe
    at `frame` on `item` (target), read BEFORE inserting new keys."""
    existing = {}
    for group in channels:
        idxset = set()
        for fcu in _fcurves_for_group(item, group):
            if _keyframe_at_frame(fcu, frame) is not None:
                idxset.add(fcu.array_index)
        existing[group] = idxset
    return existing


def _apply_captured_interp(item, frame, channels, cap, pre_existing):
    """After keyframe_insert, set interpolation/easing/handle-type on newly
    created keyframe points (per channel group) to match `cap`'s captured
    values. Keyframes that already existed at `frame` before this call
    (per pre_existing) are left untouched."""
    for group, prefix in (('LOC', 'loc'), ('ROT', 'rot'), ('SCALE', 'scale')):
        if group not in channels:
            continue
        interp = getattr(cap, f"{prefix}_interp", "")
        if not interp:
            continue  # nothing captured at store time; keep Blender's default
        easing = getattr(cap, f"{prefix}_easing", "")
        hl     = getattr(cap, f"{prefix}_handle_l", "")
        hr     = getattr(cap, f"{prefix}_handle_r", "")
        already = pre_existing.get(group, ())
        for fcu in _fcurves_for_group(item, group):
            if fcu.array_index in already:
                continue
            kp = _keyframe_at_frame(fcu, frame)
            if kp is None:
                continue
            kp.interpolation = interp
            if easing:
                kp.easing = easing
            if hl:
                kp.handle_left_type = hl
            if hr:
                kp.handle_right_type = hr


def _insert_keys(item, channels, axis_mask=None, frame=None, cap=None):
    """Insert keyframes for `channels` (optionally axis-masked). If `cap` and
    `frame` are given, newly-created keyframes get their interpolation/easing/
    handle-type set to match cap's captured values (pre-existing keyframes at
    that frame are never modified).

    PERF: the pre-existing-keyframe scan (a binary search over every fcurve
    of every channel group) is skipped entirely when the capture holds no
    interpolation data at all, which is the common case for sources that
    were not keyed - it used to run unconditionally on every target on every
    baked frame."""
    rot_mode = item.rotation_mode
    restore  = cap is not None and frame is not None and _cap_has_interp(cap)
    pre_existing = _existing_frames_per_group(item, frame, channels) if restore else {}

    if 'LOC' in channels:
        if axis_mask and not all(axis_mask[0]):
            for i, on in enumerate(axis_mask[0]):
                if on:
                    item.keyframe_insert("location", index=i)
        else:
            item.keyframe_insert("location")
    if 'ROT' in channels:
        if rot_mode == 'QUATERNION':
            # can't meaningfully key individual quat components, key all
            item.keyframe_insert("rotation_quaternion")
        elif rot_mode == 'AXIS_ANGLE':
            item.keyframe_insert("rotation_axis_angle")
        elif axis_mask and not all(axis_mask[1]):
            for i, on in enumerate(axis_mask[1]):
                if on:
                    item.keyframe_insert("rotation_euler", index=i)
        else:
            item.keyframe_insert("rotation_euler")
    if 'SCALE' in channels:
        if axis_mask and not all(axis_mask[2]):
            for i, on in enumerate(axis_mask[2]):
                if on:
                    item.keyframe_insert("scale", index=i)
        else:
            item.keyframe_insert("scale")

    if restore:
        _apply_captured_interp(item, frame, channels, cap, pre_existing)


def _maybe_autokey(context, item, channels, axis_mask=None, frame=None, cap=None):
    if context.scene.tool_settings.use_keyframe_insert_auto:
        _insert_keys(item, channels, axis_mask, frame=frame, cap=cap)


def _selected_key_frames(item):
    """Frames of the selected keyframes of one object or pose bone."""
    return _get_keyed_frames(item, selected_only=True)


def _frame_range(scene, opts, items):
    """(start, end) of the Frame Range setting (helpers_frames), reading the
    selected keyframes of objects and pose bones. (None, None) when Selected
    Keys finds no selected keyframe on any of the items."""
    return helpers_frames.frame_range(scene, opts.frame_range, opts.frame_start,
                                      opts.frame_end, items, key_frames=_selected_key_frames)


# --- keyframe frame-set gathering -------------------------------------
#
# PERF: _get_keyed_frames / _get_selected_keyed_frames were two near-identical
# functions that each walked EVERY fcurve of the owner and EVERY keyframe
# point of those curves, in Python, once per item. Storing 100 bones from a
# rig with a few thousand curves meant a few hundred thousand redundant
# per-keyframe RNA reads. Now the owner is scanned exactly once per operator
# run, bucketed by bone name, with keyframe co/select pulled in bulk via
# foreach_get.

_BONE_PATH_RE = re.compile(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]')


def _collect_fcurve_frames(fcu, all_set, sel_set):
    kps = fcu.keyframe_points
    n = len(kps)
    if n == 0:
        return
    if _np is not None:
        try:
            co = _np.empty(n * 2, dtype=_np.float32)
            kps.foreach_get("co", co)
            fr = _np.rint(co[0::2]).astype(_np.int32)
            sel = _np.empty(n, dtype=bool)
            kps.foreach_get("select_control_point", sel)
            all_set.update(fr.tolist())
            sel_set.update(fr[sel].tolist())
            return
        except (TypeError, ValueError, RuntimeError):
            pass
    for kp in kps:
        f = int(round(kp.co[0]))
        all_set.add(f)
        if kp.select_control_point:
            sel_set.add(f)


def _owner_keyframe_map(owner):
    """{escaped_bone_name_or_None: (all_frames, selected_frames)}, cached
    for the duration of one operator run."""
    key = owner.as_pointer()
    table = _KEYFRAME_MAP_CACHE.get(key)
    if table is not None:
        return table
    table = {}
    cb = _get_channelbag(owner)
    if cb is not None:
        for fcu in cb.fcurves:
            m = _BONE_PATH_RE.match(fcu.data_path)
            bname = m.group(1) if m else None
            slot = table.get(bname)
            if slot is None:
                slot = (set(), set())
                table[bname] = slot
            _collect_fcurve_frames(fcu, slot[0], slot[1])
    _KEYFRAME_MAP_CACHE[key] = table
    return table


def _get_keyed_frames(item, selected_only=False):
    """Set of integer frames where item is keyed (Blender 5.0 slotted-actions
    API). With selected_only, only keyframes whose control point is selected."""
    if _is_pose_bone(item):
        owner = item.id_data
        bkey  = bpy.utils.escape_identifier(item.name)
    else:
        owner = item
        bkey  = None

    table = _owner_keyframe_map(owner)
    if bkey is None:
        # Objects match every curve of the owner (unchanged behaviour).
        out = set()
        for all_f, sel_f in table.values():
            out |= (sel_f if selected_only else all_f)
        return out
    slot = table.get(bkey)
    if slot is None:
        return set()
    return set(slot[1] if selected_only else slot[0])




# -------------------------------------------------------------- register

def register():
    pass


def unregister():
    _run_caches_clear()
