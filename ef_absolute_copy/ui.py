# EF - Absolute Copy
# Author: Eric de Fromont
"""N-panel: a main panel and its child panels (capture library layout).

Order: capture (main panel), keep (Library), configure and apply (Apply),
frame loops (Bake), tools (Operators, only with tool buttons), Diagnostics
last. Each child panel is a compact group: hiding the group hides the whole
child panel.

Draw code reads only each entry's summary (store.get_entry_summary), never
items_json, and never writes data.
"""

import bpy
from bpy.types import Panel, UIList

from . import compact_mode_manager, preset_manager, properties, store
from . import operators_apply as ops_apply
from . import operators_diagnostics as ops_diag
from . import operators_items as ops_items
from . import operators_panel as ops_panel
from .operators_common import kind_reason
from .preferences import BUTTONS, CHILD_PANELS, COMPACT_NAMES, get_prefs

PANEL_CATEGORY = "Absolute Copy"
PANEL_LABEL = "Absolute Copy"

# One N-panel per editor where the work happens: (prefix, space type)
_EDITORS = (
    ("VIEW3D", 'VIEW_3D'),
)

_CHANNELS = (("apply_location", "loc"), ("apply_rotation", "rot"), ("apply_scale", "scale"))
_BAKE_SETTINGS = ("frame_range", "frame_step", "existing_keys")


def _kind_icon(kind):
    return 'POSE_HLT' if kind == 'POSE_BONE' else 'OBJECT_DATA'


def _unusable(context, entry):
    """Why the entry cannot be applied in the current mode, else None."""
    return kind_reason(context, entry,
                       properties.effective_setting(context, "allow_cross_type"))


class EF_UL_absolute_copy_entries(UIList):
    """Library list. Double-click a name to rename."""
    # Derived from the extension id
    bl_idname = f"{properties.KEY.upper()}_UL_entries"

    def draw_item(self, context, layout, data, item, icon,
                  active_data, active_propname, index):
        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            reason = _unusable(context, item)
            row = layout.row(align=True)
            # An unusable row is greyed; its buttons stay usable
            sub = row.row(align=True)
            sub.active = reason is None
            sub.prop(item, "name", text="", emboss=False, icon=_kind_icon(item.kind))
            info = store.get_entry_summary(item)
            n_items, n_frames = info.get("ni", 0), info.get("nf", 0)
            sub.label(text=f"{n_items} × {n_frames}" if n_frames > 1 else str(n_items))
            # Status slot, always drawn so rows stay aligned
            row.label(text="", icon='BLANK1' if reason is None else 'ERROR')
            # Row buttons: each acts on its own row (index)
            if compact_mode_manager.is_visible(get_prefs(context), "row_buttons"):
                op = row.operator(ops_items.EF_OT_absolute_copy_select_stored.bl_idname,
                                  text="", icon='RESTRICT_SELECT_OFF')
                op.index = index
                # Per-row "X": last, in its own unaligned sub-row so it stands out raised
                x = row.row()
                op = x.operator(ops_items.EF_OT_absolute_copy_remove_stored.bl_idname,
                                text="", icon='X', emboss=True)
                op.index = index
        elif self.layout_type == 'GRID':
            layout.alignment = 'CENTER'
            layout.label(text="", icon=_kind_icon(item.kind))


# ------------------------------------------------------------------ helpers

def _shown(context):
    """Compact elements to draw (Diagnostics only with its preference on)."""
    shown = set(compact_mode_manager.visible(get_prefs(context), COMPACT_NAMES))
    if not preset_manager.setting("diagnostics", False, context):
        shown.discard("diagnostics")
    return shown


def _ready(context):
    return get_prefs(context) is not None and properties.get_settings(context) is not None


def _child_shown(name, context, shown):
    """True when the child panel "name" has something to draw."""
    if name not in shown:
        return False
    if name == "apply":
        return properties.get_active_item(context) is not None
    if name == "bake":
        # Frame settings stay visible without an active entry: Store
        # Absolute (Multi) uses them too
        return (any(n in shown for n in _BAKE_SETTINGS)
                or ("bake_button" in shown and properties.get_active_item(context) is not None))
    if name == "operators":
        return any(n in shown for n in BUTTONS)
    return True


# ---------------------------------------------------------------- base class

class _Base:
    bl_region_type = 'UI'
    bl_category = PANEL_CATEGORY


class _Main(_Base):
    bl_label = PANEL_LABEL

    @classmethod
    def poll(cls, context):
        return _ready(context)

    def draw_header(self, context):
        compact_mode_manager.draw_toggle(get_prefs(context), self.layout)

    def draw(self, context):
        layout = self.layout
        settings = properties.get_settings(context)
        shown = _shown(context)

        if "panel_buttons" in shown:
            row = layout.row(align=True)
            row.alignment = 'RIGHT'
            row.operator(ops_panel.EF_OT_absolute_copy_refresh.bl_idname,
                         text="", icon='FILE_REFRESH')
            row.operator(ops_panel.EF_OT_absolute_copy_open_prefs.bl_idname,
                         text="", icon='PREFERENCES')

        # Capture rows: one ADD button per capture mode
        if shown & {"store_single", "store_multi"}:
            col = layout.column(align=True)
            if "store_single" in shown:
                col.operator(ops_items.EF_OT_absolute_copy_store_absolute.bl_idname, icon='ADD')
            if "store_multi" in shown:
                row = col.row(align=True)
                row.operator(ops_items.EF_OT_absolute_copy_store_absolute_multi.bl_idname,
                             icon='ADD')
                if "only_selected_keys" in shown:
                    row.prop(settings, "only_selected_keyframes", text="",
                             icon='KEYFRAME', toggle=True)

        if not any(_child_shown(n, context, shown) for n in CHILD_PANELS):
            compact_mode_manager.draw_hidden_info(layout)


class _Child(_Base):
    """Child panel drawn only while its compact group is shown."""
    element = ""

    @classmethod
    def poll(cls, context):
        return _ready(context) and _child_shown(cls.element, context, _shown(context))


class _Library(_Child):
    bl_label = "Library"
    element = "library"

    def draw(self, context):
        layout = self.layout
        settings = properties.get_settings(context)
        shown = _shown(context)

        layout.label(text=f"Library ({len(settings.entries)}):")
        row = layout.row()
        row.template_list(EF_UL_absolute_copy_entries.bl_idname, "",
                          settings, "entries", settings, "active_index", rows=4)
        if "library_buttons" in shown:
            side = row.column(align=True)
            side.operator(ops_items.EF_OT_absolute_copy_remove_stored.bl_idname,
                          text="", icon='REMOVE')
            side.operator(ops_items.EF_OT_absolute_copy_clear_stored.bl_idname,
                          text="", icon='TRASH')
        if not settings.entries:
            layout.label(text="Empty")

        entry = properties.get_active_item(context)
        if entry is not None and "entry_details" in shown:
            self._draw_details(layout, entry)

    @staticmethod
    def _draw_details(layout, entry):
        # Collapsible section (open state stored per region by Blender)
        header, body = layout.panel(f"{properties.KEY}_entry_details", default_closed=False)
        header.label(text="Entry Details")
        if body is None:
            return
        info = store.get_entry_summary(entry)
        n_items, n_frames = info.get("ni", 0), info.get("nf", 0)
        if n_frames > 1:
            frames = f"Frames: {info.get('f0', 0)} to {info.get('f1', 0)} ({n_frames})"
        elif n_frames == 1:
            frames = f"Frame: {info.get('f0', 0)}"
        else:
            frames = "Frames: none"
        kind = "Pose Bones" if entry.kind == 'POSE_BONE' else "Objects"
        col = body.column(align=True)
        col.label(text=f"{kind}: {n_items}", icon=_kind_icon(entry.kind))
        col.label(text=frames, icon='MOD_TIME')
        item_icon = 'BONE_DATA' if entry.kind == 'POSE_BONE' else 'OBJECT_DATA'
        names = info.get("names", [])
        for n in names:
            col.label(text=n, icon=item_icon)
        more = n_items - len(names)
        if more > 0:
            col.label(text=f"... and {more} more", icon='BLANK1')


class _Apply(_Child):
    bl_label = "Apply"
    element = "apply"

    def draw(self, context):
        layout = self.layout
        settings = properties.get_settings(context)
        shown = _shown(context)
        entry = properties.get_active_item(context)
        n_frames = store.get_entry_summary(entry).get("nf", 0)

        def eff(name):
            return properties.effective_setting(context, name)

        # Options (used by Apply and Bake): icon toggles in one aligned row
        if shown & {"mirror", "cross_type"}:
            col = layout.column(align=True)
            col.label(text="Options:")
            row = col.row(align=True)
            if "mirror" in shown:
                row.prop(settings, "mirror_paste", toggle=True, icon='MOD_MIRROR')
            if "cross_type" in shown:
                row.prop(settings, "allow_cross_type", toggle=True)
            if "mirror" in shown:
                sub = col.row(align=True)
                sub.active = eff("mirror_paste")
                sub.prop(settings, "mirror_axis", text="")

        # Multi-frame entries only
        if "playhead_count" in shown and n_frames > 1:
            row = layout.row(align=True)
            row.prop(settings, "apply_at_playhead", toggle=True)
            row.prop(settings, "apply_frame_count")

        # Channels, each with its X / Y / Z row under it (greyed while it is off)
        if shown & {"channel_toggles", "axis_toggles"}:
            col = layout.column(align=True)
            col.label(text="Channels:")
            grid = col.row()
            for channel, prefix in _CHANNELS:
                c = grid.column(align=True)
                if "channel_toggles" in shown:
                    c.prop(settings, channel, toggle=True)
                if "axis_toggles" in shown:
                    r = c.row(align=True)
                    r.active = eff(channel)
                    for axis in "xyz":
                        r.prop(settings, f"{prefix}_{axis}", text=axis.upper(), toggle=True)

        # Why the active entry cannot be applied, above the apply row
        reason = _unusable(context, entry)
        if reason:
            box = layout.box()
            col = box.column(align=True)
            col.alert = True
            col.label(text=f"'{entry.name}' unavailable", icon='ERROR')
            col.label(text=reason, icon='BLANK1')

        if "apply_item" in shown:
            layout.operator(ops_apply.EF_OT_absolute_copy_apply_stored.bl_idname,
                            icon='CHECKMARK')


class _Bake(_Child):
    """Bake settings first, Bake Stored last."""
    bl_label = "Bake"
    element = "bake"

    def draw(self, context):
        layout = self.layout
        settings = properties.get_settings(context)
        shown = _shown(context)

        col = layout.column(align=True)
        if "frame_range" in shown:
            col.prop(settings, "frame_range")
            if properties.effective_setting(context, "frame_range") == 'CUSTOM':
                row = col.row(align=True)
                row.prop(settings, "frame_start")
                row.prop(settings, "frame_end")
        if "frame_step" in shown:
            sub = col.row(align=True)
            sub.active = not properties.effective_setting(context, "bake_use_existing_keys")
            sub.prop(settings, "bake_frame_step")
        if "existing_keys" in shown:
            col.prop(settings, "bake_use_existing_keys")
        if "bake_button" in shown and properties.get_active_item(context) is not None:
            if shown & set(_BAKE_SETTINGS):
                layout.separator()
            layout.operator(ops_apply.EF_OT_absolute_copy_bake_stored.bl_idname, icon='REC')


class _Operators(_Child):
    bl_label = "Operators"
    element = "operators"

    def draw(self, context):
        shown = _shown(context)
        col = self.layout.column(align=True)
        for name, cls, icon in ops_panel.BUTTONS:
            if name in shown:
                col.operator(cls.bl_idname, icon=icon)


class _Diagnostics(_Child):
    bl_label = "Diagnostics"
    bl_options = {'DEFAULT_CLOSED'}
    element = "diagnostics"

    def draw_header(self, context):
        self.layout.label(text="", icon='CONSOLE')

    def draw(self, context):
        col = self.layout.column(align=True)
        for cls, text in ops_diag.PANEL_BUTTONS:
            col.operator(cls.bl_idname, text=text, icon='CONSOLE')


# Child panels in draw order (Diagnostics last)
_CHILDREN = (("library", _Library), ("apply", _Apply), ("bake", _Bake),
             ("operators", _Operators), ("diagnostics", _Diagnostics))


def _make_panels(prefix, space):
    """Main panel and child panels for one editor."""
    main_id = f"{prefix}_PT_{properties.KEY}"
    main = type(main_id, (_Main, Panel), {"bl_idname": main_id, "bl_space_type": space})
    out = [main]
    for suffix, base in _CHILDREN:
        if suffix == "operators" and not BUTTONS:
            continue  # No tool buttons: no Operators child panel
        idname = f"{main_id}_{suffix}"
        out.append(type(idname, (base, Panel), {
            "bl_idname": idname, "bl_space_type": space, "bl_parent_id": main_id,
        }))
    return out


# -------------------------------------------------------------- register

_classes = (EF_UL_absolute_copy_entries,) + tuple(
    cls for prefix, space in _EDITORS for cls in _make_panels(prefix, space)
)


def register():
    for c in _classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
