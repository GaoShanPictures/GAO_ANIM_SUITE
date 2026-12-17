# EF - Absolute Copy
# Author: Eric de Fromont
"""Helpers shared by the operators_ modules. Imports none of them."""

from . import properties, store
from .helpers_solve import _resolve_name_for_match

# Operator id prefix derived from the extension id ("ef_absolute_copy")
_KEY = properties.KEY

# WindowManager property holding the mapping dialog rows (registered in session.py)
MAPPING_PROP = f"{_KEY}_mapping"

SKIP = "__SKIP__"


def _prefs(context):
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def _entry_at(context, index):
    """Library entry at index, -1 meaning the active entry. Returns (entry, index)."""
    s = properties.get_settings(context)
    if s is None:
        return None, -1
    i = s.active_index if index < 0 else index
    return (s.entries[i], i) if 0 <= i < len(s.entries) else (None, -1)


def _scene_writable(context):
    """The scene's library can be written (not linked, or overridden)."""
    return properties.writable(context.scene) and properties.get_settings(context) is not None


def _redraw(context):
    for area in context.screen.areas if context.screen else ():
        if area.type == 'VIEW_3D':
            area.tag_redraw()


# ----------------------------------------------------------- selection

def _get_active(context):
    if context.mode == 'POSE':
        return context.active_pose_bone
    return context.active_object


def _get_all_selected(context):
    if context.mode == 'POSE':
        items = list(context.selected_pose_bones or [])
        active = context.active_pose_bone
    else:
        items = list(context.selected_objects or [])
        active = context.active_object
    if active is not None and active not in items:
        items.append(active)
    return items, active


def _stored_kind_for_mode(context):
    return "POSE_BONE" if context.mode == 'POSE' else "OBJECT"


def kind_reason(context, entry, cross_type):
    """Why the entry cannot be used on the current kind of target, else None.
    Cheap (reads entry.kind only): used by poll and draw code."""
    if entry.kind == _stored_kind_for_mode(context) or cross_type:
        return None
    if entry.kind == 'POSE_BONE':
        return "Holds pose bones: switch to Pose Mode, or turn on Cross-Type"
    return "Holds objects: leave Pose Mode, or turn on Cross-Type"


def _kind_error(context, entry, opts):
    """Message when the entry cannot be used on the current kind of target, else None."""
    reason = kind_reason(context, entry, opts.allow_cross_type)
    return f"'{entry.name}': {reason}" if reason else None


def _target_id(item):
    """The ID written when an object or a pose bone is changed."""
    return item.id_data


def _split_writable(items):
    """(writable items, number of skipped items): linked targets that are not
    overridden cannot be written, so Apply and Bake skip them."""
    ok = [it for it in items if properties.writable(_target_id(it))]
    return ok, len(items) - len(ok)


def _has_selection(context):
    if context.mode == 'POSE':
        return bool(context.selected_pose_bones)
    return bool(context.selected_objects)


# ------------------------------------------------------- target mapping
#
# The dialog's enum items are kept in a module variable: Blender does not
# keep a reference to the list returned by a dynamic items callback.

_targets = [(SKIP, "(skip)", "Do not apply this stored item")]


def mapping_targets():
    return _targets


def _set_mapping_targets(names):
    global _targets
    new = [(SKIP, "(skip)", "Do not apply this stored item")]
    seen = set()
    for n in names:
        s = str(n)
        if s not in seen:
            seen.add(s)
            new.append((s, s, s))
    _targets = new


def _mapping_rows(context):
    return getattr(context.window_manager, MAPPING_PROP)


def _needs_mapping(entry, items, mirror_paste):
    """True when the entry has several items and one of them has no target by name."""
    entry_items = store.get_entry_items(entry)
    if len(entry_items) <= 1:
        return False
    names = {i.name for i in items}
    return not all(_resolve_name_for_match(it.name, mirror_paste) in names
                   for it in entry_items)


def _open_mapping_dialog(operator, context, entry, mirror_paste, confirm_text):
    """Fill the mapping rows (session state) and open the dialog."""
    items, _ = _get_all_selected(context)
    items, _skipped = _split_writable(items)
    sel_names = [i.name for i in items]
    sel_lookup = set(sel_names)
    _set_mapping_targets(sel_names)
    rows = _mapping_rows(context)
    rows.clear()
    for it in store.get_entry_items(entry):
        row = rows.add()
        row.stored_name = it.name
        guess = _resolve_name_for_match(it.name, mirror_paste)
        try:
            row.target = guess if guess in sel_lookup else SKIP
        except (TypeError, ValueError):
            row.target = SKIP
    operator.use_mapping = True
    return context.window_manager.invoke_props_dialog(
        operator, width=420, title=operator.bl_label, confirm_text=confirm_text,
    )


def _draw_mapping_dialog(context, layout, entry):
    kind_icon = 'BONE_DATA' if entry.kind == 'POSE_BONE' else 'OBJECT_DATA'
    head = layout.row()
    head.label(text="Stored Item")
    head.label(text="Target")
    col = layout.column(align=True)
    for row in _mapping_rows(context):
        r = col.row(align=True)
        r.label(text=row.stored_name, icon=kind_icon)
        r.label(text="", icon='FORWARD')
        r.prop(row, "target", text="")


def _resolve_stored_mapping(context, entry, selected_items, use_mapping, mirror_paste=False):
    """{stored_item_name: target_item}, from the dialog rows or by name."""
    by_name = {i.name: i for i in selected_items}
    mapping = {}
    if use_mapping:
        for row in _mapping_rows(context):
            if row.target and row.target != SKIP and row.target in by_name:
                mapping[row.stored_name] = by_name[row.target]
        return mapping
    for it in store.get_entry_items(entry):
        target = by_name.get(_resolve_name_for_match(it.name, mirror_paste))
        if target is not None:
            mapping[it.name] = target
    return mapping


def _build_pairs(context, entry, items, use_mapping, mirror_paste):
    """Flat list of (stored_item, target_item) pairs. A single stored item
    always goes to every target; otherwise pairs come from the name-based or
    dialog mapping. Several pairs can share one target (averaged later)."""
    entry_items = store.get_entry_items(entry)
    if len(entry_items) == 1:
        return [(entry_items[0], t) for t in items]
    mapping = _resolve_stored_mapping(context, entry, items, use_mapping, mirror_paste)
    return [(it, mapping[it.name]) for it in entry_items if it.name in mapping]


def _group_pairs_by_target(pairs):
    """[(stored_item, target), ...] -> {target: [stored_item, ...]}"""
    groups = {}
    for stored_it, target in pairs:
        groups.setdefault(target, []).append(stored_it)
    return groups
