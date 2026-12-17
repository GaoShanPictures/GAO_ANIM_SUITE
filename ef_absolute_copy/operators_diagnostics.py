# EF - Absolute Copy
# Author: Eric de Fromont
"""Diagnostics: troubleshooting operators that print to the system console.

Shown in the N-panel only while the Diagnostics preference is on. Read-only
ones have no UNDO. The ones that write the pose temporarily save it first and
restore it in a finally block, so an error cannot leave it changed.
"""

import math

import bpy
from bpy.types import Operator
from mathutils import Vector

from . import properties, store
from .helpers_keys import _ACTION_CHANNELBAG, _get_keyed_frames, _np, _run_caches_clear
from .helpers_solve import (
    _MAX_REFINE_PASSES,
    _evaluated_owner,
    _hierarchy_sorted,
    _is_pose_bone,
    _masked_world,
    _parent_of,
    _reached,
    _resolve_matrix_for_target,
    _rotation_key,
    _solve_and_write,
    _validate_mirror_targets,
    _world_matrix,
    _write_targets,
    _axis_mask,
    _channels,
)
from .operators_common import (
    _KEY,
    _build_pairs,
    _get_active,
    _get_all_selected,
    _group_pairs_by_target,
)


def _restore(context, saved, orig_frame):
    """Put back the transforms saved before a temporary write, then the frame."""
    for t, m in saved.items():
        if _is_pose_bone(t):
            t.matrix_basis = m
        else:
            t.matrix_world = m
    context.view_layer.update()
    context.scene.frame_set(orig_frame)


def _pick_diagnostic_frame(entry_frames, scene):
    """Prefer the current playhead frame when it's one of the entry's stored
    frames (or the nearest stored one otherwise) over always defaulting to
    the first stored frame, so moving the timeline actually changes what a
    diagnostic tests instead of silently testing frame 1 every time."""
    if not entry_frames:
        return scene.frame_current
    cur = scene.frame_current
    if cur in entry_frames:
        return cur
    return min(entry_frames, key=lambda f: abs(f - cur))


class EF_OT_absolute_copy_diagnostic(Operator):
    bl_idname = f"{_KEY}.diagnostic"
    bl_label = "Diagnostic: Selection and Library"
    bl_description = (
        "Print the selection, the panel settings and the library to the system console"
    )
    bl_options = {'REGISTER'}

    def execute(self, context):
        _run_caches_clear()
        bar = "=" * 70
        print("")
        print(bar)
        print("===      EF - ABSOLUTE COPY  :  DIAGNOSTIC START      ===")
        print(bar)
        print(f"Blender version : {bpy.app.version_string}")
        print(f"numpy fast path : {_np is not None}")
        print(f"anim_utils API  : {_ACTION_CHANNELBAG is not None}")
        print(f"Mode            : {context.mode}")
        active = _get_active(context)
        print(f"Active item     : {active.name if active else None}")
        if context.mode == 'POSE':
            sel = [b.name for b in (context.selected_pose_bones or [])]
        else:
            sel = [o.name for o in (context.selected_objects or [])]
        print(f"Selection       : {sel}")
        print(f"Autokey on      : {context.scene.tool_settings.use_keyframe_insert_auto}")
        print("-" * 70)
        s = properties.get_settings(context)
        props = properties.snapshot(context)
        print("Apply options (as used, compact mode defaults included):")
        print(f"  Cross-Type          : {props.allow_cross_type}")
        print(f"  Mirror              : {props.mirror_paste}  axis={props.mirror_axis}")
        print(f"  Apply At Playhead   : {props.apply_at_playhead}")
        print(f"  Apply Frame Count   : {props.apply_frame_count} (0 = all)")
        print("Frame range and bake options:")
        print(f"  Frame Range         : {props.frame_range}  ({props.frame_start} to {props.frame_end})")
        print(f"  Frame Step          : {props.bake_frame_step}")
        print(f"  Only Existing Keys  : {props.bake_use_existing_keys}")
        print("-" * 70)
        n_entries  = len(s.entries)
        idx        = s.active_index
        print(f"Library: {n_entries} entries, active index = {idx}")
        total_json = 0
        for i, e in enumerate(s.entries):
            e_items = store.get_entry_items(e)
            frames  = sorted(store.frames_of(e_items))
            size    = len(e.items_json)
            total_json += size
            marker = " <-- active" if i == idx else ""
            print(f"  [{i}] '{e.name}'  kind={e.kind}  items={len(e_items)}  "
                  f"frames={len(frames)}  json={size / 1024.0:.1f} KiB  "
                  f"summary={'yes' if e.summary else 'MISSING'}{marker}")
            for it in e_items:
                caps = it.captures
                fr_list = sorted(c.frame for c in caps)
                fr_disp = fr_list[:6] + (["..."] if len(fr_list) > 6 else [])
                print(f"        - {it.name}  ({len(caps)} cap@{fr_disp})")
        print(f"Total stored JSON: {total_json / 1024.0:.1f} KiB")
        if active is not None:
            print("-" * 70)
            print(f"Active world matrix of '{active.name}':")
            print(_world_matrix(active))
            keyed = sorted(_get_keyed_frames(active))
            print(f"Active keyed frames ({len(keyed)}): {keyed[:30]}"
                  + (" ..." if len(keyed) > 30 else ""))
            sel_keys = sorted(_get_keyed_frames(active, selected_only=True))
            print(f"Active selected keys ({len(sel_keys)}): {sel_keys[:30]}"
                  + (" ..." if len(sel_keys) > 30 else ""))
        print("-" * 70)
        print(f"Entry decode cache entries: {store.cache_size()}")
        print(bar)
        print("===      EF - ABSOLUTE COPY  :  DIAGNOSTIC END        ===")
        print(bar)
        print("")
        _run_caches_clear()
        self.report({'INFO'}, "Diagnostic printed to system console")
        return {'FINISHED'}


def _shear_metric(mat):
    """~0 for a pure rotation*scale 3x3 (no shear); grows as the axes stop being
    orthogonal, which is what a scale/rotation chain silently loses when it has to
    be squeezed back into location+quaternion+scale-only matrix_basis."""
    m3 = mat.to_3x3()
    cols = []
    for i in range(3):
        c = m3.col[i]
        cols.append(c.normalized() if c.length > 1e-9 else Vector((0.0, 0.0, 0.0)))
    return max(abs(cols[0].dot(cols[1])), abs(cols[0].dot(cols[2])), abs(cols[1].dot(cols[2])))


class EF_OT_absolute_copy_diagnostic_mirror_order(Operator):
    bl_idname = f"{_KEY}.diagnostic_mirror_order"
    bl_label = "Diagnostic: Mirror and Apply Order"
    bl_description = (
        "Print the stored-to-target pairs, the apply order and the mirrored target "
        "matrices to the system console, without writing anything"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return properties.get_active_item(context) is not None

    def execute(self, context):
        entry = properties.get_active_item(context)
        props = properties.snapshot(context)
        bar = "=" * 70
        print("")
        print(bar)
        print("===  EF ABSOLUTE COPY : MIRROR / APPLY-ORDER DIAGNOSTIC  ===")
        print(bar)
        print(f"Entry           : '{entry.name}'  kind={entry.kind}")
        print(f"Mirror          : {props.mirror_paste}  axis={props.mirror_axis}")

        items, _ = _get_all_selected(context)
        if not items:
            print("No selection - select the target item(s) first.")
            print(bar)
            print("")
            self.report({'WARNING'}, "Nothing selected")
            return {'CANCELLED'}
        print(f"Selection ({len(items)}): {[i.name for i in items]}")

        entry_items = store.get_entry_items(entry)
        pairs = _build_pairs(context, entry, items, False, props.mirror_paste)
        matched_stored = {si.name for si, _ in pairs}
        print("Pairs resolved by name (stored -> target):")
        if pairs:
            for si, t in pairs:
                print(f"  {si.name:<24} ->  {t.name}")
        else:
            print("  (none)")
        unmatched = [it.name for it in entry_items if it.name not in matched_stored]
        if unmatched:
            print(f"Unmatched stored items (no target in selection - check L/R naming): "
                  f"{unmatched}")

        if not pairs:
            print(bar)
            print("")
            self.report({'WARNING'}, "No pairs resolved - see console")
            return {'CANCELLED'}

        groups = _group_pairs_by_target(pairs)

        if props.mirror_paste:
            err = _validate_mirror_targets(groups.keys(), props.mirror_axis)
            print(f"Mirror axis validation : {'OK' if not err else 'FAILED - ' + err}")

        order, level_of = _hierarchy_sorted(groups.keys())
        print("Target hierarchy (parent-in-batch = nearest ancestor that is ALSO a target "
              "this run; real-parent = actual rig parent, may be outside the batch):")
        for t in order:
            p = _parent_of(t)
            while p is not None and p not in groups:
                p = _parent_of(p)
            pname = getattr(p, "name", None) if p is not None else None
            real_parent = getattr(_parent_of(t), "name", None)
            bone = getattr(t, "bone", None) if _is_pose_bone(t) else None
            connect = getattr(bone, "use_connect", None)
            cons = getattr(t, "constraints", [])
            if cons:
                parts = []
                for c in cons:
                    tgt_obj = getattr(c, "target", None)
                    sub     = getattr(c, "subtarget", "") if tgt_obj is not None else ""
                    tgt_txt = f"->{sub or getattr(tgt_obj, 'name', '')}" if tgt_obj is not None else ""
                    infl    = getattr(c, "influence", 1.0)
                    parts.append(f"{c.type}{tgt_txt} (infl={infl:.2f}, mute={c.mute})")
                cinfo = ", ".join(parts)
            else:
                cinfo = "(none)"
            print(f"  level {level_of[t]}  {t.name:<24} "
                  f"parent-in-batch={pname}  real-parent={real_parent}  "
                  f"use_connect={connect}")
            print(f"                          constraints: {cinfo}")
        print(f"Apply/write order (parents first): {[t.name for t in order]}")

        entry_frames = store.entry_frames(entry)
        preview_frame = entry_frames[0] if entry_frames else None
        print(f"Preview at stored frame {preview_frame} "
              f"(dry run only - current scene frame and animation are untouched):")
        for target in order:
            caps = [si.captures[0] for si in groups[target] if si.captures]
            m, _cap = _resolve_matrix_for_target(
                target, caps, props.mirror_paste, props.mirror_axis)
            if m is None:
                print(f"  {target.name}: no capture resolved for this target")
                continue
            cur = _world_matrix(target)
            cl, cr, cs = cur.decompose()
            tl, tr, ts = m.decompose()
            ce = tuple(round(math.degrees(v), 2) for v in cr.to_euler())
            te = tuple(round(math.degrees(v), 2) for v in tr.to_euler())
            print(f"  {target.name}:")
            print(f"     current  world  loc={tuple(round(v, 4) for v in cl)}  "
                  f"rot(deg)={ce}  scale={tuple(round(v, 4) for v in cs)}  "
                  f"shear={_shear_metric(cur):.4f}")
            print(f"     computed target loc={tuple(round(v, 4) for v in tl)}  "
                  f"rot(deg)={te}  scale={tuple(round(v, 4) for v in ts)}  "
                  f"shear={_shear_metric(m):.4f}")
        print(bar)
        print("")
        self.report({'INFO'}, "Mirror/order diagnostic printed to system console")
        return {'FINISHED'}


def _matrix_delta(asked, actual):
    """(location_error_in_units, rotation_error_in_degrees) between two world matrices."""
    a_loc, a_rot, _ = asked.decompose()
    b_loc, b_rot, _ = actual.decompose()
    loc_err = (a_loc - b_loc).length
    dot = max(-1.0, min(1.0, abs(a_rot.dot(b_rot))))
    rot_err_deg = math.degrees(2.0 * math.acos(dot))
    return loc_err, rot_err_deg


class EF_OT_absolute_copy_diagnostic_sync_check(Operator):
    bl_idname = f"{_KEY}.diagnostic_sync_check"
    bl_label = "Diagnostic: Pose Sync Check"
    bl_description = (
        "Run the Apply solve level by level and print where the original and evaluated "
        "pose matrices differ (the pose is restored afterward)"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return properties.get_active_item(context) is not None

    def execute(self, context):
        _run_caches_clear()
        scene = context.scene
        entry = properties.get_active_item(context)
        props = properties.snapshot(context)

        items, _ = _get_all_selected(context)
        if not items:
            self.report({'WARNING'}, "Nothing selected")
            return {'CANCELLED'}

        pairs = _build_pairs(context, entry, items, False, props.mirror_paste)
        if not pairs:
            self.report({'WARNING'}, "No pairs resolved")
            return {'CANCELLED'}
        groups = _group_pairs_by_target(pairs)

        if props.mirror_paste:
            err = _validate_mirror_targets(groups.keys(), props.mirror_axis)
            if err:
                self.report({'WARNING'}, err)
                return {'CANCELLED'}

        order, level_of = _hierarchy_sorted(groups.keys())
        channels  = _channels(props)
        if not channels:
            self.report({'WARNING'}, "No channel is on (Location, Rotation, Scale)")
            return {'CANCELLED'}
        axis_mask = _axis_mask(props)

        entry_frames = store.entry_frames(entry)
        frame = _pick_diagnostic_frame(entry_frames, scene)

        saved = {}
        for t in order:
            saved[t] = (t.matrix_basis.copy() if _is_pose_bone(t)
                       else t.matrix_world.copy())

        orig_frame = scene.frame_current
        try:
            scene.frame_set(frame)

            plan_by_target = {}
            for target in order:
                caps = [si.captures[0] for si in groups[target] if si.captures]
                m, _cap = _resolve_matrix_for_target(
                    target, caps, props.mirror_paste, props.mirror_axis)
                if m is not None:
                    plan_by_target[target] = m

            buckets = {}
            for t, m in plan_by_target.items():
                buckets.setdefault(level_of.get(t, 0), []).append((t, m))

            bar = "=" * 70
            print("")
            print(bar)
            print("===  EF ABSOLUTE COPY : ORIGINAL / EVALUATED POSE SYNC CHECK  ===")
            print(bar)
            print(f"Frame checked: {frame}   (stored frames available: {entry_frames})")

            written_bones = []  # pose bones written so far, for the sync check
            n_mismatch = 0
            for d in sorted(buckets):
                dg = context.evaluated_depsgraph_get()
                ecache = {}
                for item, target_world in buckets[d]:
                    _solve_and_write(context, item, target_world, channels, axis_mask, dg, ecache)
                    if _is_pose_bone(item):
                        written_bones.append(item)
                context.view_layer.update()

                dg2 = context.evaluated_depsgraph_get()
                print(f"-- after level {d} write + view_layer.update() --")
                for item in written_bones:
                    arm = item.id_data
                    orig_m = arm.pose.bones[item.name].matrix
                    arm_eval = arm.evaluated_get(dg2)
                    eval_m = arm_eval.pose.bones[item.name].matrix
                    loc_err, rot_err = _matrix_delta(eval_m, orig_m)
                    same = loc_err < 1e-5 and rot_err < 1e-3
                    if not same:
                        n_mismatch += 1
                    print(f"   {'OK  ' if same else 'DESYNC'}  {item.name:<20} "
                          f"loc_diff={loc_err:.6f}  rot_diff={rot_err:.4f}deg")
        finally:
            _restore(context, saved, orig_frame)

        print(f"{n_mismatch} original/evaluated mismatch(es) found across all levels.")
        if n_mismatch:
            print("A DESYNC means arm.pose.bones[x].matrix (used by arm.convert_space for "
                  "any bone parented to x in a later level) does not match what the "
                  "depsgraph actually evaluated - a pose-sync issue independent of any "
                  "constraint or missing-from-batch parent.")
        print(bar)
        print("")
        self.report({'INFO'}, f"{n_mismatch} sync mismatch(es) - see console "
                              f"(pose restored, nothing kept)")
        return {'FINISHED'}


def _existing_fcurves_for_bone(obj, bone_name):
    """List (channel, array_index, action_or_track_name) for any existing F-curve
    that already animates this pose bone's location/rotation/scale, from the
    active action or any NLA track. Purely informational, no writes."""
    found = []
    ad = getattr(obj, "animation_data", None)
    if ad is None:
        return found
    prefix = f'pose.bones["{bone_name}"].'

    def _scan(action, label):
        if action is None:
            return
        for layer in getattr(action, "layers", []):
            for strip in layer.strips:
                for cb in getattr(strip, "channelbags", []):
                    for fc in cb.fcurves:
                        if fc.data_path.startswith(prefix):
                            chan = fc.data_path[len(prefix):]
                            found.append((chan, fc.array_index, label))

    _scan(ad.action, f"active action '{ad.action.name}'" if ad.action else "active action")
    for track in ad.nla_tracks:
        for strip in track.strips:
            act = getattr(strip, "action", None)
            if act is not None:
                _scan(act, f"NLA '{track.name}/{strip.name}'")
    return found


class EF_OT_absolute_copy_diagnostic_fcurve_check(Operator):
    bl_idname = f"{_KEY}.diagnostic_fcurve_check"
    bl_label = "Diagnostic: Keyframe Check"
    bl_description = (
        "Print the existing F-curves that animate the location, rotation or scale of each "
        "target"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return properties.get_active_item(context) is not None

    def execute(self, context):
        entry = properties.get_active_item(context)
        props = properties.snapshot(context)

        items, _ = _get_all_selected(context)
        if not items:
            self.report({'WARNING'}, "Nothing selected")
            return {'CANCELLED'}

        pairs = _build_pairs(context, entry, items, False, props.mirror_paste)
        if not pairs:
            self.report({'WARNING'}, "No pairs resolved")
            return {'CANCELLED'}
        groups = _group_pairs_by_target(pairs)
        order, _level_of = _hierarchy_sorted(groups.keys())

        bar = "=" * 70
        print("")
        print(bar)
        print("===  EF ABSOLUTE COPY : EXISTING KEYFRAMES ON TARGETS  ===")
        print(bar)
        n_animated = 0
        for t in order:
            if not _is_pose_bone(t):
                print(f"  {t.name}: (not a pose bone, skipped)")
                continue
            obj = t.id_data
            fcs = _existing_fcurves_for_bone(obj, t.name)
            if fcs:
                n_animated += 1
                print(f"  ANIMATED  {t.name}:")
                for chan, idx2, label in fcs:
                    print(f"      {chan}[{idx2}]  <-  {label}")
            else:
                print(f"  clean     {t.name}: no existing F-curve on its own transform")
        print(f"{n_animated} of {len(order)} target(s) already have their own keyframe "
              f"animation on location/rotation/scale.")
        if n_animated:
            print("Any 'ANIMATED' bone above will have Apply's write overwritten by its "
                  "own existing curve on the next evaluation, producing exactly the kind "
                  "of wrong-pose-on-specific-bones symptom you're seeing.")
        print(bar)
        print("")
        self.report({'INFO'}, f"{n_animated} target(s) already keyframed - see console")
        return {'FINISHED'}


class EF_OT_absolute_copy_diagnostic_roundtrip_check(Operator):
    bl_idname = f"{_KEY}.diagnostic_roundtrip_check"
    bl_label = "Diagnostic: Round-Trip Check"
    bl_description = (
        "Check that convert_space converts the world matrix of each selected bone to "
        "local and back without error"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        items, _ = _get_all_selected(context)
        if not items:
            self.report({'WARNING'}, "Nothing selected")
            return {'CANCELLED'}

        dg = context.evaluated_depsgraph_get()
        bar = "=" * 70
        print("")
        print(bar)
        print("===  EF ABSOLUTE COPY : convert_space ROUND-TRIP CHECK (read-only)  ===")
        print(bar)
        n_fail = 0
        for item in items:
            if not _is_pose_bone(item):
                print(f"  {item.name}: (not a pose bone, skipped)")
                continue
            arm = item.id_data
            cur_world = _world_matrix(item, dg)

            local = arm.convert_space(pose_bone=item, matrix=cur_world,
                                      from_space='WORLD', to_space='LOCAL')
            back_world = arm.convert_space(pose_bone=item, matrix=local,
                                           from_space='LOCAL', to_space='WORLD')

            rt_loc_err, rt_rot_err = _matrix_delta(cur_world, back_world)
            roundtrip_ok = rt_loc_err < 1e-4 and rt_rot_err < 1e-2

            basis_loc_err, basis_rot_err = _matrix_delta(local, item.matrix_basis)
            basis_ok = basis_loc_err < 1e-4 and basis_rot_err < 1e-2

            ok = roundtrip_ok and basis_ok
            if not ok:
                n_fail += 1
            print(f"  {'OK  ' if ok else 'FAIL'}  {item.name}:")
            print(f"      round-trip world->local->world  "
                  f"loc_diff={rt_loc_err:.6f}  rot_diff={rt_rot_err:.4f}deg")
            print(f"      convert_space(local) vs actual matrix_basis  "
                  f"loc_diff={basis_loc_err:.6f}  rot_diff={basis_rot_err:.4f}deg")
        print(f"{n_fail} of {len(items)} bone(s) failed the round-trip.")
        if n_fail:
            print("A FAIL here means Object.convert_space() itself does not invert "
                  "correctly for that bone in this Blender build - independent of the "
                  "mirror math, write order, constraints, or anything else this addon does.")
        print(bar)
        print("")
        self.report({'INFO'}, f"{n_fail} of {len(items)} round-trip failure(s) - see console")
        return {'FINISHED'}


def _local_basis_for_world_debug(context, item, target_world, depsgraph, eval_cache=None):
    """Exact copy of _local_basis_for_world, but returns every intermediate matrix
    plus an immediate (same-call, no extra update) round-trip check of 'want',
    so a real solve step can be inspected instead of guessed at."""
    arm      = item.id_data
    arm_eval = _evaluated_owner(arm, depsgraph, eval_cache)
    mat_eval = arm_eval.matrix_world @ arm_eval.pose.bones[item.name].matrix

    mat_orig = arm.convert_space(pose_bone=item, matrix=item.matrix_basis,
                                 from_space='LOCAL', to_space='WORLD')

    correction = mat_eval @ mat_orig.inverted_safe()
    want       = correction.inverted_safe() @ target_world

    local = arm.convert_space(pose_bone=item, matrix=want,
                              from_space='WORLD', to_space='LOCAL')

    # Immediate self-check: does converting 'local' straight back give 'want'?
    want_back = arm.convert_space(pose_bone=item, matrix=local,
                                  from_space='LOCAL', to_space='WORLD')
    rt_loc_err, rt_rot_err = _matrix_delta(want, want_back)

    return local, {
        "mat_eval": mat_eval, "mat_orig": mat_orig, "correction": correction,
        "want": want, "want_back": want_back,
        "rt_loc_err": rt_loc_err, "rt_rot_err": rt_rot_err,
    }


class EF_OT_absolute_copy_diagnostic_solve_trace(Operator):
    bl_idname = f"{_KEY}.diagnostic_solve_trace"
    bl_label = "Diagnostic: Solve Trace"
    bl_description = (
        "Run the Apply solve and print every intermediate matrix of each target (the pose "
        "is restored afterward)"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return properties.get_active_item(context) is not None

    def execute(self, context):
        _run_caches_clear()
        scene = context.scene
        entry = properties.get_active_item(context)
        props = properties.snapshot(context)

        items, _ = _get_all_selected(context)
        if not items:
            self.report({'WARNING'}, "Nothing selected")
            return {'CANCELLED'}

        pairs = _build_pairs(context, entry, items, False, props.mirror_paste)
        if not pairs:
            self.report({'WARNING'}, "No pairs resolved")
            return {'CANCELLED'}
        groups = _group_pairs_by_target(pairs)

        if props.mirror_paste:
            err = _validate_mirror_targets(groups.keys(), props.mirror_axis)
            if err:
                self.report({'WARNING'}, err)
                return {'CANCELLED'}

        order, level_of = _hierarchy_sorted(groups.keys())
        channels  = _channels(props)
        if not channels:
            self.report({'WARNING'}, "No channel is on (Location, Rotation, Scale)")
            return {'CANCELLED'}
        axis_mask = _axis_mask(props)

        entry_frames = store.entry_frames(entry)
        frame = _pick_diagnostic_frame(entry_frames, scene)

        saved = {}
        for t in order:
            saved[t] = (t.matrix_basis.copy() if _is_pose_bone(t)
                       else t.matrix_world.copy())

        orig_frame = scene.frame_current
        try:
            scene.frame_set(frame)

            plan_by_target = {}
            for target in order:
                caps = [si.captures[0] for si in groups[target] if si.captures]
                m, _cap = _resolve_matrix_for_target(
                    target, caps, props.mirror_paste, props.mirror_axis)
                if m is not None:
                    plan_by_target[target] = m

            buckets = {}
            for t, m in plan_by_target.items():
                buckets.setdefault(level_of.get(t, 0), []).append((t, m))

            bar = "=" * 70
            print("")
            print(bar)
            print("===  EF ABSOLUTE COPY : SOLVE TRACE (temporary, auto-restored)  ===")
            print(bar)
            print(f"Frame checked: {frame}   (stored frames available: {entry_frames})")

            for d in sorted(buckets):
                dg = context.evaluated_depsgraph_get()
                ecache = {}
                print(f"-- level {d} --")
                for item, target_world in buckets[d]:
                    if not _is_pose_bone(item):
                        continue
                    masked = _masked_world(context, item, target_world, channels, axis_mask,
                                           dg, ecache)
                    local, dbg = _local_basis_for_world_debug(context, item, masked, dg, ecache)
                    item.matrix_basis = local

                    el, er, _ = dbg["mat_eval"].decompose()
                    ol, orr, _ = dbg["mat_orig"].decompose()
                    wl, wr, _ = dbg["want"].decompose()
                    print(f"   {item.name}:")
                    print(f"      mat_eval  loc={tuple(round(v,4) for v in el)}  "
                          f"rot={tuple(round(math.degrees(v),2) for v in er.to_euler())}")
                    print(f"      mat_orig  loc={tuple(round(v,4) for v in ol)}  "
                          f"rot={tuple(round(math.degrees(v),2) for v in orr.to_euler())}")
                    print(f"      want      loc={tuple(round(v,4) for v in wl)}  "
                          f"rot={tuple(round(math.degrees(v),2) for v in wr.to_euler())}")
                    same_call_ok = dbg["rt_loc_err"] < 1e-4 and dbg["rt_rot_err"] < 1e-2
                    print(f"      immediate want->local->want round-trip (same call): "
                          f"{'OK' if same_call_ok else 'FAIL'}  "
                          f"loc_diff={dbg['rt_loc_err']:.6f}  rot_diff={dbg['rt_rot_err']:.4f}deg")
                context.view_layer.update()
        finally:
            _restore(context, saved, orig_frame)

        print(bar)
        print("")
        self.report({'INFO'}, "Solve trace printed to console (pose restored, nothing kept)")
        return {'FINISHED'}


class EF_OT_absolute_copy_diagnostic_pass_profile(Operator):
    bl_idname = f"{_KEY}.diagnostic_pass_profile"
    bl_label = "Diagnostic: Pass Profile"
    bl_description = (
        "Run the Apply solve and print the targets still pending after each refinement "
        "pass (the pose is restored afterward)"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return properties.get_active_item(context) is not None

    def execute(self, context):
        _run_caches_clear()
        scene = context.scene
        entry = properties.get_active_item(context)
        props = properties.snapshot(context)

        items, _ = _get_all_selected(context)
        if not items:
            self.report({'WARNING'}, "Nothing selected")
            return {'CANCELLED'}

        pairs = _build_pairs(context, entry, items, False, props.mirror_paste)
        if not pairs:
            self.report({'WARNING'}, "No pairs resolved")
            return {'CANCELLED'}
        groups = _group_pairs_by_target(pairs)

        if props.mirror_paste:
            err = _validate_mirror_targets(groups.keys(), props.mirror_axis)
            if err:
                self.report({'WARNING'}, err)
                return {'CANCELLED'}

        order, level_of = _hierarchy_sorted(groups.keys())
        channels  = _channels(props)
        if not channels:
            self.report({'WARNING'}, "No channel is on (Location, Rotation, Scale)")
            return {'CANCELLED'}
        axis_mask = _axis_mask(props)

        entry_frames = store.entry_frames(entry)
        frame = _pick_diagnostic_frame(entry_frames, scene)

        saved = {}
        for t in order:
            saved[t] = (t.matrix_basis.copy() if _is_pose_bone(t)
                       else t.matrix_world.copy())

        orig_frame = scene.frame_current
        try:
            scene.frame_set(frame)

            plan = []
            for target in order:
                caps = [si.captures[0] for si in groups[target] if si.captures]
                m, _cap = _resolve_matrix_for_target(
                    target, caps, props.mirror_paste, props.mirror_axis)
                if m is not None:
                    plan.append((target, m))

            buckets = {}
            for item, target_world in plan:
                buckets.setdefault(level_of.get(item, 0), []).append((item, target_world))

            bar = "=" * 70
            print("")
            print(bar)
            print("===  EF ABSOLUTE COPY : REFINEMENT PASS PROFILE  ===")
            print(bar)
            print(f"Frame checked: {frame}   ceiling: {_MAX_REFINE_PASSES}   "
                  f"(stored frames available: {entry_frames})")

            asked = {}
            for d in sorted(buckets):
                dg     = context.evaluated_depsgraph_get()
                ecache = {}
                for item, target_world in buckets[d]:
                    asked[_rotation_key(item)] = _solve_and_write(
                        context, item, target_world, channels, axis_mask, dg, ecache)
                context.view_layer.update()

            prev_names = None
            for pass_no in range(2, _MAX_REFINE_PASSES + 1):
                dg     = context.evaluated_depsgraph_get()
                ecache = {}
                pending = [(item, tw) for item, tw in plan
                          if not _reached(item, asked[_rotation_key(item)], dg, ecache)]
                names = sorted(item.name for item, _tw in pending)
                print(f"  pass {pass_no}: {len(pending)} pending -> {names}")
                if not pending:
                    print(f"  fully converged after pass {pass_no - 1}")
                    break
                if names == prev_names:
                    print(f"  pending set unchanged since previous pass - this is the "
                          f"permanently-stuck residual; passes beyond {pass_no} are wasted "
                          f"for this frame")
                    break
                prev_names = names
                ecache = {}
                for item, target_world in pending:
                    asked[_rotation_key(item)] = _solve_and_write(
                        context, item, target_world, channels, axis_mask, dg, ecache)
                context.view_layer.update()
        finally:
            _restore(context, saved, orig_frame)

        print(bar)
        print("")
        self.report({'INFO'}, "Pass profile printed to console (pose restored, nothing kept)")
        return {'FINISHED'}


class EF_OT_absolute_copy_diagnostic_apply_check(Operator):
    bl_idname = f"{_KEY}.diagnostic_apply_check"
    bl_label = "Diagnostic: Verify Convergence"
    bl_description = (
        "Run the Apply solve once and print whether each target reached its stored matrix "
        "(the pose is restored afterward)"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return properties.get_active_item(context) is not None

    def execute(self, context):
        _run_caches_clear()
        scene = context.scene
        entry = properties.get_active_item(context)
        props = properties.snapshot(context)

        items, _ = _get_all_selected(context)
        if not items:
            self.report({'WARNING'}, "Nothing selected")
            return {'CANCELLED'}

        pairs = _build_pairs(context, entry, items, False, props.mirror_paste)
        if not pairs:
            self.report({'WARNING'}, "No pairs resolved - run Mirror and Apply Order first")
            return {'CANCELLED'}
        groups = _group_pairs_by_target(pairs)

        if props.mirror_paste:
            err = _validate_mirror_targets(groups.keys(), props.mirror_axis)
            if err:
                self.report({'WARNING'}, err)
                return {'CANCELLED'}

        order, level_of = _hierarchy_sorted(groups.keys())
        channels  = _channels(props)
        if not channels:
            self.report({'WARNING'}, "No channel is on (Location, Rotation, Scale)")
            return {'CANCELLED'}
        axis_mask = _axis_mask(props)

        entry_frames = store.entry_frames(entry)
        frame = _pick_diagnostic_frame(entry_frames, scene)

        # Save every target's current transform so it can be restored exactly,
        # regardless of what the temporary write below does to it.
        saved = {}
        for t in order:
            saved[t] = (t.matrix_basis.copy() if _is_pose_bone(t)
                       else t.matrix_world.copy())

        orig_frame = scene.frame_current
        try:
            scene.frame_set(frame)

            plan = []
            for target in order:
                caps = [si.captures[0] for si in groups[target] if si.captures]
                m, _cap = _resolve_matrix_for_target(
                    target, caps, props.mirror_paste, props.mirror_axis)
                if m is None:
                    continue
                plan.append((target, m))

            passes_used = _write_targets(context, plan, channels, axis_mask, level_of)
            dg = context.evaluated_depsgraph_get()

            bar = "=" * 70
            print("")
            print(bar)
            print("===  EF ABSOLUTE COPY : CONVERGENCE CHECK (temporary, auto-restored)  ===")
            print(bar)
            print(f"Frame checked: {frame}   (stored frames available: {entry_frames})")
            print(f"Refinement passes actually used: {passes_used} "
                  f"(ceiling is {_MAX_REFINE_PASSES})")
            n_fail = 0
            for target, asked in plan:
                ok = _reached(target, asked, dg)
                actual = _world_matrix(target, dg)
                loc_err, rot_err = _matrix_delta(asked, actual)
                bone = getattr(target, "bone", None) if _is_pose_bone(target) else None
                connect = getattr(bone, "use_connect", None)
                print(f"  {'PASS' if ok else 'FAIL'}  {target.name:<20} "
                      f"loc_err={loc_err:.5f}  rot_err={rot_err:.3f}deg  use_connect={connect}")
                print(f"          asked_shear={_shear_metric(asked):.4f}  "
                      f"actual_shear={_shear_metric(actual):.4f}")
                if not ok:
                    n_fail += 1
        finally:
            _restore(context, saved, orig_frame)

        print(f"{n_fail} of {len(plan)} target(s) did NOT reach the asked matrix "
              f"after {_MAX_REFINE_PASSES} solve passes.")
        if n_fail:
            print("If use_connect=True for a FAILing bone: its head position is locked to "
                  "its parent's tail by the bone connection itself (not a constraint) - "
                  "location can never be set independently, so loc_err there is expected "
                  "and harmless AS LONG AS rot_err is small. A real problem is a FAILing "
                  "bone with use_connect=False, or any bone with a large rot_err - check "
                  "its constraints (see the Mirror and Apply Order output) for one that "
                  "overrides rotation/location (Copy Rotation, Stretch To, IK, Child Of at "
                  "influence 1.0, etc.), which matrix_basis cannot compensate for.")
        print(bar)
        print("")
        self.report({'INFO'}, f"{n_fail} of {len(plan)} target(s) failed to converge - "
                              f"see console (pose restored, nothing kept)")
        return {'FINISHED'}


# Diagnostics section of the N-panel: (operator class, button text)
PANEL_BUTTONS = (
    (EF_OT_absolute_copy_diagnostic, "Selection and Library"),
    (EF_OT_absolute_copy_diagnostic_mirror_order, "Mirror and Apply Order"),
    (EF_OT_absolute_copy_diagnostic_sync_check, "Pose Sync Check"),
    (EF_OT_absolute_copy_diagnostic_fcurve_check, "Keyframe Check"),
    (EF_OT_absolute_copy_diagnostic_roundtrip_check, "Round-Trip Check"),
    (EF_OT_absolute_copy_diagnostic_solve_trace, "Solve Trace"),
    (EF_OT_absolute_copy_diagnostic_pass_profile, "Pass Profile"),
    (EF_OT_absolute_copy_diagnostic_apply_check, "Verify Convergence"),
)

_classes = tuple(cls for cls, _text in PANEL_BUTTONS)


def register():
    for c in _classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
