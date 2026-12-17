# EF - Absolute Copy
# Author: Eric de Fromont
"""Apply Stored and Bake Stored: write the active library entry to the selection."""

from types import SimpleNamespace

import bpy
from bpy.props import BoolProperty
from bpy.types import Operator

from . import properties, store
from .helpers_keys import (
    _frame_range,
    _get_keyed_frames,
    _insert_keys,
    _maybe_autokey,
    _run_caches_clear,
)
from .helpers_solve import (
    _axis_mask,
    _channels,
    _hierarchy_sorted,
    _make_rotation_continuous,
    _resolve_matrix_for_target,
    _validate_mirror_targets,
    _write_targets,
)
from .operators_common import (
    _KEY,
    _build_pairs,
    _draw_mapping_dialog,
    _get_all_selected,
    _group_pairs_by_target,
    _has_selection,
    _kind_error,
    _needs_mapping,
    _open_mapping_dialog,
    _split_writable,
    kind_reason,
)


def _poll(cls, context):
    """Greyed out without an active entry or a selection, and while the entry
    holds the other kind of target (pose bones / objects) with Cross-Type off."""
    entry = properties.get_active_item(context)
    if entry is None or not _has_selection(context):
        return False
    reason = kind_reason(context, entry,
                         properties.effective_setting(context, "allow_cross_type"))
    if reason:
        cls.poll_message_set(reason)
        return False
    return True


def _invoke(op, context, confirm_text):
    """Run directly when every stored item finds its target by name,
    otherwise open the mapping dialog first."""
    entry = properties.get_active_item(context)
    opts = properties.snapshot(context)
    err = _kind_error(context, entry, opts)
    if err:
        op.report({'WARNING'}, err)
        return {'CANCELLED'}
    items, _ = _get_all_selected(context)
    items, _skipped = _split_writable(items)
    if items and _needs_mapping(entry, items, opts.mirror_paste):
        return _open_mapping_dialog(op, context, entry, opts.mirror_paste, confirm_text)
    op.use_mapping = False
    return op.execute(context)


def _prepare(op, context, verb):
    """Everything Apply and Bake check before writing, or None (reported)."""
    _run_caches_clear()
    entry = properties.get_active_item(context)
    if entry is None:
        op.report({'WARNING'}, "No active entry")
        return None
    if not entry.items_json:
        op.report({'WARNING'}, f"'{entry.name}' is empty")
        return None
    opts = properties.snapshot(context)
    err = _kind_error(context, entry, opts)
    if err:
        op.report({'WARNING'}, err)
        return None
    channels = _channels(opts)
    if not channels:
        op.report({'WARNING'}, "No channel is on (Location, Rotation, Scale)")
        return None
    items, _ = _get_all_selected(context)
    if not items:
        op.report({'WARNING'}, "Nothing selected")
        return None
    items, skipped = _split_writable(items)
    if not items:
        op.report({'WARNING'}, f"All {skipped} selected target(s) are linked and not "
                               f"overridden: nothing to {verb}")
        return None
    entry_frames = store.entry_frames(entry)
    if not entry_frames:
        op.report({'WARNING'}, f"'{entry.name}' has no captures")
        return None
    pairs = _build_pairs(context, entry, items, op.use_mapping, opts.mirror_paste)
    if not pairs:
        op.report({'WARNING'}, f"No target to {verb} to")
        return None
    groups = _group_pairs_by_target(pairs)
    if opts.mirror_paste:
        err = _validate_mirror_targets(groups.keys(), opts.mirror_axis)
        if err:
            op.report({'WARNING'}, err)
            return None
    # Hierarchy levels are resolved once for the whole run
    order, level_of = _hierarchy_sorted(groups.keys())
    return SimpleNamespace(
        entry=entry, opts=opts, channels=channels, axis_mask=_axis_mask(opts),
        entry_frames=entry_frames, groups=groups, order=order, level_of=level_of,
        skipped=skipped,
    )


def _skipped_note(r):
    """Report suffix naming the linked targets that were skipped."""
    return f" ({r.skipped} linked target(s) skipped)" if r.skipped else ""


def _play_frames(r, scene):
    """(offset, frames) for a multi-frame entry, from At Playhead and Frame Count."""
    offset = (scene.frame_current - r.entry_frames[0]) if r.opts.apply_at_playhead else 0
    frames = r.entry_frames
    if r.opts.apply_frame_count > 0:
        frames = frames[:r.opts.apply_frame_count]
    return offset, frames


def _write_multi_frame(context, r, offset, frames):
    """Solve and key every stored frame, in hierarchy order, re-reading the
    live state on each frame. The caller restores the current frame."""
    scene = context.scene
    data = {t: [{cap.frame: cap for cap in si.captures} for si in r.groups[t]]
            for t in r.order}
    rot_prev = {}
    for orig_fr in frames:
        play_fr = orig_fr + offset
        scene.frame_set(play_fr)
        frame_plan = []
        for target in r.order:
            m, cap = _resolve_matrix_for_target(
                target, [fm.get(orig_fr) for fm in data[target]],
                r.opts.mirror_paste, r.opts.mirror_axis)
            if m is not None:
                frame_plan.append((target, m, cap))
        _write_targets(context, [(t, m) for t, m, _ in frame_plan],
                       r.channels, r.axis_mask, r.level_of)
        for target, _m, _cap in frame_plan:
            _make_rotation_continuous(target, rot_prev)
        for target, _m, cap in frame_plan:
            _insert_keys(target, r.channels, r.axis_mask, frame=play_fr, cap=cap)


def _single_frame_plan(r):
    """[(target, world_matrix, capture)] for a single-frame entry."""
    plan = []
    for target in r.order:
        m, cap = _resolve_matrix_for_target(
            target, [si.captures[0] for si in r.groups[target] if si.captures],
            r.opts.mirror_paste, r.opts.mirror_axis)
        if m is not None:
            plan.append((target, m, cap))
    return plan


# ------------------------------------------------------------------ apply

class EF_OT_absolute_copy_apply_stored(Operator):
    bl_idname = f"{_KEY}.apply_stored"
    bl_label = "Apply Stored"
    bl_description = ("Write the active entry to the selected objects or pose bones, "
                      "matched by name (a dialog maps the names that do not match)")
    bl_options = {'REGISTER', 'UNDO'}

    use_mapping: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return _poll(cls, context)

    def invoke(self, context, event):
        return _invoke(self, context, "Apply")

    def draw(self, context):
        entry = properties.get_active_item(context)
        if entry is not None:
            _draw_mapping_dialog(context, self.layout, entry)

    def execute(self, context):
        r = _prepare(self, context, "apply")
        if r is None:
            return {'CANCELLED'}
        scene = context.scene
        n_targets = len(r.order)

        if len(r.entry_frames) == 1:
            plan = _single_frame_plan(r)
            _write_targets(context, [(t, m) for t, m, _ in plan],
                           r.channels, r.axis_mask, r.level_of)
            rot_prev = {}
            for target, _m, _cap in plan:
                _make_rotation_continuous(target, rot_prev)
            # Single-frame write: keys only with Auto Keying on
            frame_now = scene.frame_current
            for target, _m, cap in plan:
                _maybe_autokey(context, target, r.channels, r.axis_mask,
                               frame=frame_now, cap=cap)
            self.report({'INFO'},
                        f"Applied '{r.entry.name}' to {n_targets} item(s)" + _skipped_note(r))
            return {'FINISHED'}

        offset, frames = _play_frames(r, scene)
        if not frames:
            self.report({'WARNING'}, "Frame Count leaves no frame to apply")
            return {'CANCELLED'}
        orig = scene.frame_current
        try:
            _write_multi_frame(context, r, offset, frames)
        finally:
            scene.frame_set(orig)
        self.report({'INFO'},
                    f"Applied '{r.entry.name}' to {n_targets} item(s) × "
                    f"{len(frames)} frame(s), {frames[0] + offset} to {frames[-1] + offset}"
                    + _skipped_note(r))
        return {'FINISHED'}


# ------------------------------------------------------------------- bake

class EF_OT_absolute_copy_bake_stored(Operator):
    bl_idname = f"{_KEY}.bake_stored"
    bl_label = "Bake Stored"
    bl_description = ("Key the active entry on the selected items: a single-frame entry "
                      "is held across the frame range, a multi-frame entry is keyed at "
                      "its stored frames")
    bl_options = {'REGISTER', 'UNDO'}

    use_mapping: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return _poll(cls, context)

    def invoke(self, context, event):
        return _invoke(self, context, "Bake")

    def draw(self, context):
        entry = properties.get_active_item(context)
        if entry is not None:
            _draw_mapping_dialog(context, self.layout, entry)

    def execute(self, context):
        r = _prepare(self, context, "bake")
        if r is None:
            return {'CANCELLED'}
        scene = context.scene
        n_targets = len(r.order)

        if len(r.entry_frames) > 1:
            offset, frames = _play_frames(r, scene)
            if not frames:
                self.report({'WARNING'}, "Frame Count leaves no frame to bake")
                return {'CANCELLED'}
            orig = scene.frame_current
            try:
                _write_multi_frame(context, r, offset, frames)
            finally:
                scene.frame_set(orig)
            self.report({'INFO'},
                        f"Baked '{r.entry.name}' to {n_targets} item(s) × "
                        f"{len(frames)} frame(s), {frames[0] + offset} to {frames[-1] + offset}"
                    + _skipped_note(r))
            return {'FINISHED'}

        # Single-frame entry: hold the stored pose across the frame range
        start, end = _frame_range(scene, r.opts, r.order)
        if start is None:
            self.report({'WARNING'}, "No selected keyframes on the targets")
            return {'CANCELLED'}
        if end < start:
            self.report({'WARNING'}, f"Invalid frame range: {start} to {end}")
            return {'CANCELLED'}
        if r.opts.bake_use_existing_keys:
            fr_set = set()
            for target in r.order:
                fr_set.update(f for f in _get_keyed_frames(target) if start <= f <= end)
            frame_list = sorted(fr_set)
            if not frame_list:
                self.report({'WARNING'}, f"No existing keyframes from {start} to {end} on the targets")
                return {'CANCELLED'}
        else:
            frame_list = list(range(start, end + 1, max(1, r.opts.bake_frame_step)))

        # The held pose is constant: matrices are resolved once, only the
        # solve is redone on each frame.
        plan = _single_frame_plan(r)
        write_plan = [(t, m) for t, m, _ in plan]
        orig = scene.frame_current
        rot_prev = {}
        try:
            for fr in frame_list:
                scene.frame_set(fr)
                _write_targets(context, write_plan, r.channels, r.axis_mask, r.level_of)
                for target, _m, _cap in plan:
                    _make_rotation_continuous(target, rot_prev)
                for target, _m, cap in plan:
                    _insert_keys(target, r.channels, r.axis_mask, frame=fr, cap=cap)
        finally:
            scene.frame_set(orig)
        self.report({'INFO'},
                    f"Baked '{r.entry.name}' to {n_targets} item(s) × "
                    f"{len(frame_list)} frame(s), {frame_list[0]} to {frame_list[-1]}"
                    + _skipped_note(r))
        return {'FINISHED'}


# -------------------------------------------------------------- register

_classes = (
    EF_OT_absolute_copy_apply_stored,
    EF_OT_absolute_copy_bake_stored,
)


def register():
    for c in _classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
