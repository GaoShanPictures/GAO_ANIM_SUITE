# EF - Absolute Copy
# Author: Eric de Fromont
"""Library operators: Store, Store (Multi), Remove, Clear, Select Stored Items."""

import bpy
from bpy.props import IntProperty
from bpy.types import Operator

from . import preset_manager, properties, store
from .helpers_keys import _get_keyed_frames, _frame_range, _run_caches_clear, \
    _store_capture_interp
from .helpers_solve import _is_pose_bone, _matrix_to_flat, _world_matrix
from .operators_common import (
    _KEY,
    _entry_at,
    _get_all_selected,
    _has_selection,
    _redraw,
    _scene_writable,
    _stored_kind_for_mode,
)


def _owner_name(item):
    return item.id_data.name if _is_pose_bone(item) else ""


def _auto_name(items, frames):
    if not items:
        return "Stored (empty)"
    first = items[0].name
    extra = len(items) - 1
    head = first if extra == 0 else f"{first} +{extra}"
    if len(frames) > 1:
        return f"{head} (frames {frames[0]}-{frames[-1]})"
    return f"{head} (frame {frames[0] if frames else '?'})"


def _add_entry(context, kind, new_items, frames):
    s = properties.get_settings(context)
    entry = s.entries.add()
    entry.kind = kind
    store.set_entry_items(entry, new_items)
    entry.name = _auto_name(new_items, frames)
    s.active_index = len(s.entries) - 1
    return entry


# ------------------------------------------------------------------ store

class EF_OT_absolute_copy_store_absolute(Operator):
    bl_idname = f"{_KEY}.store_absolute"
    bl_label = "Store Absolute"
    bl_description = ("Add a library entry with the world-space transform of the selected "
                      "objects or pose bones at the current frame")
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return _scene_writable(context) and _has_selection(context)

    def execute(self, context):
        _run_caches_clear()
        items, _ = _get_all_selected(context)
        if not items:
            self.report({'WARNING'}, "Nothing selected")
            return {'CANCELLED'}
        depsgraph = context.evaluated_depsgraph_get()
        ecache = {}
        frame = context.scene.frame_current

        new_items = []
        for it in items:
            cap = store.new_capture(frame=frame,
                                    m=_matrix_to_flat(_world_matrix(it, depsgraph, ecache)))
            _store_capture_interp(cap, it, frame)
            new_items.append(store.new_item(it.name, [cap], _owner_name(it)))

        entry = _add_entry(context, _stored_kind_for_mode(context), new_items, [frame])
        self.report({'INFO'}, f"Stored '{entry.name}' ({len(items)} item(s))")
        return {'FINISHED'}


class EF_OT_absolute_copy_store_absolute_multi(Operator):
    bl_idname = f"{_KEY}.store_absolute_multi"
    bl_label = "Store Absolute (Multi)"
    bl_description = ("Add a library entry with the world-space transform of the selected "
                      "items at every keyframe in the frame range")
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return _scene_writable(context) and _has_selection(context)

    def execute(self, context):
        _run_caches_clear()
        items, _ = _get_all_selected(context)
        if not items:
            self.report({'WARNING'}, "Nothing selected")
            return {'CANCELLED'}
        scene = context.scene
        opts = properties.snapshot(context)

        if opts.only_selected_keyframes or opts.frame_range == 'SELECTED_KEYS':
            all_frames = set()
            for it in items:
                all_frames.update(_get_keyed_frames(it, selected_only=True))
            if not all_frames:
                self.report({'WARNING'}, "No selected keyframes on the selected items")
                return {'CANCELLED'}
        else:
            start, end = _frame_range(scene, opts, items)
            if end < start:
                self.report({'WARNING'}, f"Invalid frame range: {start} to {end}")
                return {'CANCELLED'}
            all_frames = set()
            for it in items:
                all_frames.update(f for f in _get_keyed_frames(it) if start <= f <= end)
            if not all_frames:
                self.report({'WARNING'}, f"No keyframes from {start} to {end} on the selected items")
                return {'CANCELLED'}

        sorted_frames = sorted(all_frames)

        # Everything is accumulated in plain Python and written to the entry
        # as one JSON string at the end (see store.py): no RNA writes per item
        # or per frame.
        pending = {it.name: [] for it in items}
        orig_frame = scene.frame_current
        try:
            for fr in sorted_frames:
                scene.frame_set(fr)
                dg = context.evaluated_depsgraph_get()
                ecache = {}
                for it in items:
                    cap = store.new_capture(frame=fr,
                                            m=_matrix_to_flat(_world_matrix(it, dg, ecache)))
                    _store_capture_interp(cap, it, fr)
                    pending[it.name].append(cap)
        finally:
            scene.frame_set(orig_frame)

        new_items = [store.new_item(it.name, pending[it.name], _owner_name(it)) for it in items]
        entry = _add_entry(context, _stored_kind_for_mode(context), new_items, sorted_frames)
        self.report({'INFO'},
                    f"Stored '{entry.name}' ({len(items)} item(s) × "
                    f"{len(sorted_frames)} frame(s), {sorted_frames[0]} to {sorted_frames[-1]})")
        return {'FINISHED'}


# ----------------------------------------------------------- library list

class EF_OT_absolute_copy_remove_stored(Operator):
    bl_idname = f"{_KEY}.remove_stored"
    bl_label = "Remove Stored"
    bl_description = "Remove this entry from the library"
    bl_options = {'REGISTER', 'UNDO'}

    # -1: active entry (e.g. when called from F3 search)
    index: IntProperty(default=-1, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return _scene_writable(context) and len(properties.get_settings(context).entries) > 0

    def invoke(self, context, event):
        # One row: confirm only with the "Confirm Row Removal" preference on.
        # execute() never asks, so scripts and F3 run without a popup.
        if preset_manager.setting("confirm_row_remove", False, context):
            entry, _index = _entry_at(context, self.index)
            return context.window_manager.invoke_confirm(
                self, event, title=self.bl_label,
                message=f"Remove '{entry.name if entry else ''}' from the library?",
                confirm_text="Remove",
            )
        return self.execute(context)

    def execute(self, context):
        s = properties.get_settings(context)
        entry, index = _entry_at(context, self.index)
        if entry is None:
            self.report({'WARNING'}, "No entry to remove")
            return {'CANCELLED'}
        name = entry.name
        s.entries.remove(index)
        active = s.active_index - (1 if index < s.active_index else 0)
        s.active_index = max(0, min(active, len(s.entries) - 1))
        self.report({'INFO'}, f"Removed '{name}'")
        return {'FINISHED'}


class EF_OT_absolute_copy_clear_stored(Operator):
    bl_idname = f"{_KEY}.clear_stored"
    bl_label = "Clear Library"
    bl_description = "Remove every entry from the library"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return _scene_writable(context) and len(properties.get_settings(context).entries) > 0

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event, title=self.bl_label)

    def execute(self, context):
        s = properties.get_settings(context)
        n = len(s.entries)
        if not n:
            self.report({'WARNING'}, "The library is already empty")
            return {'CANCELLED'}
        s.entries.clear()
        s.active_index = 0
        store.cache_clear()
        self.report({'INFO'}, f"Library cleared ({n} entries)")
        return {'FINISHED'}


# ------------------------------------------------------------ row button

def _set_pose_bone_select(pb, state):
    """Pose Mode selection is on PoseBone.select; fall back to Bone.select
    if the attribute is not present."""
    if hasattr(pb, "select"):
        pb.select = state
    else:
        pb.bone.select = state
        pb.bone.select_head = state
        pb.bone.select_tail = state


def _armatures_for_bones(context, items):
    """Armatures to select the stored bones in: the stored owners if they are
    in the view layer and have the bones; otherwise armatures in Pose Mode,
    the active armature, or the one with the most matching bone names."""
    vl = context.view_layer
    names = [it.name for it in items]

    def n_match(ob):
        return sum(1 for n in names if n in ob.pose.bones)

    owners = []
    for it in items:
        ob = vl.objects.get(it.owner) if it.owner else None
        if ob is not None and ob.type == 'ARMATURE' and it.name in ob.pose.bones \
                and ob not in owners:
            owners.append(ob)
    if owners:
        return owners

    if context.mode == 'POSE':
        in_mode = [o for o in (context.objects_in_mode or ())
                   if o.type == 'ARMATURE' and n_match(o)]
        if in_mode:
            return in_mode
    act = vl.objects.active
    if act is not None and act.type == 'ARMATURE' and n_match(act):
        return [act]
    best, best_n = None, 0
    for ob in vl.objects:
        if ob.type != 'ARMATURE' or ob.pose is None:
            continue
        n = n_match(ob)
        if n > best_n:
            best, best_n = ob, n
    return [best] if best is not None else []


class EF_OT_absolute_copy_select_stored(Operator):
    bl_idname = f"{_KEY}.select_stored"
    bl_label = "Select Stored Items"
    bl_description = ("Select the objects or pose bones stored in this entry and make it "
                      "the active entry (switches to Pose Mode for bones)")
    bl_options = {'REGISTER', 'UNDO'}

    # -1: active entry (e.g. when called from F3 search)
    index: IntProperty(default=-1, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return _scene_writable(context) and len(properties.get_settings(context).entries) > 0

    def execute(self, context):
        entry, index = _entry_at(context, self.index)
        if entry is None:
            self.report({'WARNING'}, "No entry to select")
            return {'CANCELLED'}
        properties.get_settings(context).active_index = index
        items = store.get_entry_items(entry)
        if not items:
            self.report({'WARNING'}, f"'{entry.name}' is empty")
            return {'CANCELLED'}
        if entry.kind == 'POSE_BONE':
            return self._select_bones(context, entry, items)
        return self._select_objects(context, entry, items)

    def _select_objects(self, context, entry, items):
        vl = context.view_layer
        found = [vl.objects[it.name] for it in items if it.name in vl.objects]
        if not found:
            self.report({'WARNING'}, f"No object of '{entry.name}' in the view layer")
            return {'CANCELLED'}
        try:
            if context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
        except RuntimeError as e:
            self.report({'ERROR'}, f"Could not switch to Object Mode: {e}")
            return {'CANCELLED'}
        for ob in vl.objects:
            ob.select_set(False)
        for ob in found:
            ob.select_set(True)
        vl.objects.active = found[0]
        _redraw(context)
        missing = len(items) - len(found)
        msg = f"Selected {len(found)} object(s) of '{entry.name}'"
        self.report({'WARNING'} if missing else {'INFO'},
                    msg + (f" ({missing} missing)" if missing else ""))
        return {'FINISHED'}

    def _select_bones(self, context, entry, items):
        arms = _armatures_for_bones(context, items)
        if not arms:
            self.report({'WARNING'}, "No armature in the view layer has these bones")
            return {'CANCELLED'}
        names = [it.name for it in items]

        in_pose = (context.mode == 'POSE'
                   and all(a in (context.objects_in_mode or ()) for a in arms))
        others = []
        if in_pose:
            others = [o for o in (context.objects_in_mode or ())
                      if o.type == 'ARMATURE' and o not in arms]
        else:
            vl = context.view_layer
            try:
                if context.mode != 'OBJECT':
                    bpy.ops.object.mode_set(mode='OBJECT')
                for o in context.selected_objects:
                    o.select_set(False)
                for a in arms:
                    a.select_set(True)
                vl.objects.active = arms[0]
                bpy.ops.object.mode_set(mode='POSE')
            except RuntimeError as e:
                self.report({'ERROR'}, f"Could not switch to Pose Mode: {e}")
                return {'CANCELLED'}

        for o in others:
            for pb in o.pose.bones:
                _set_pose_bone_select(pb, False)
            o.update_tag()

        name_set = set(names)
        found = set()
        active_pb = None
        for a in arms:
            for pb in a.pose.bones:
                sel = pb.name in name_set
                _set_pose_bone_select(pb, sel)
                if sel:
                    found.add(pb.name)
                    if active_pb is None and pb.name == names[0]:
                        active_pb = pb
        if active_pb is None:
            for a in arms:
                for n in names:
                    if n in a.pose.bones:
                        active_pb = a.pose.bones[n]
                        break
                if active_pb is not None:
                    break
        if active_pb is not None:
            active_pb.id_data.data.bones.active = active_pb.bone

        for a in arms:
            a.update_tag()
        _redraw(context)

        missing = len(name_set - found)
        msg = f"Selected {len(found)} bone(s) of '{entry.name}'"
        self.report({'WARNING'} if missing else {'INFO'},
                    msg + (f" ({missing} not found)" if missing else ""))
        return {'FINISHED'}


# -------------------------------------------------------------- register

_classes = (
    EF_OT_absolute_copy_store_absolute,
    EF_OT_absolute_copy_store_absolute_multi,
    EF_OT_absolute_copy_remove_stored,
    EF_OT_absolute_copy_clear_stored,
    EF_OT_absolute_copy_select_stored,
)


def register():
    for c in _classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
