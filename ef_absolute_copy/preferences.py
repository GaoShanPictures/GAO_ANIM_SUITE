# EF - Absolute Copy
# Author: Eric de Fromont

import bpy
from bpy.props import BoolProperty, EnumProperty, PointerProperty
from bpy.types import AddonPreferences

from . import compact_mode_manager, operators_panel, preset_manager, properties

# Settings tab (up to about 10 settings; past that, SETTINGS_GROUPS).
# A name that is not a property is drawn by SETTINGS_DRAW.
SETTINGS = ("confirm_row_remove", "diagnostics")

# Settings drawn only while another setting has a given value
SETTINGS_SHOWN_IF = {}

# Operator button drawn directly under a setting it is tied to: {setting: operator class}
SETTINGS_BUTTONS = {}

# Settings that are not one property: {setting or pseudo-name: fn(prefs, layout)}
SETTINGS_DRAW = {}

# Fields with a syntax: {setting: fn(prefs) -> error message or ""}
SETTINGS_ERRORS = {}

# Operator buttons shown in the N-panel Operators child panel (none here)
BUTTONS = tuple(b[0] for b in operators_panel.BUTTONS)

# ------------------------------------------------------------ compact mode
#
# Elements of the N-panel that compact mode can hide (draw order). Each child
# panel is a compact group: hiding it hides the whole child panel. A scene
# setting whose toggle is hidden uses the value set in Compact Mode > Defaults
# (see properties.effective_setting).

COMPACT_MAIN = ("panel_buttons", "store_single", "store_multi", "only_selected_keys")
COMPACT_LIBRARY = ("library_buttons", "row_buttons", "entry_details")
COMPACT_APPLY = (
    "mirror",
    "cross_type",
    "playhead_count",
    "channel_toggles",
    "axis_toggles",
    "apply_item",
)
COMPACT_BAKE = ("frame_range", "frame_step", "existing_keys", "bake_button")
COMPACT_GROUPS = {
    "library": COMPACT_LIBRARY,
    "apply": COMPACT_APPLY,
    "bake": COMPACT_BAKE,
}
if BUTTONS:
    COMPACT_GROUPS["operators"] = BUTTONS
# Child panels that hold content (Diagnostics is left out: it never keeps an
# otherwise empty panel visible)
CHILD_PANELS = tuple(COMPACT_GROUPS)
_CHILD_NAMES = tuple(n for g, children in COMPACT_GROUPS.items() for n in (g,) + children)
COMPACT_NAMES = COMPACT_MAIN + _CHILD_NAMES + ("diagnostics",)
COMPACT_LABELS = {
    "panel_buttons": "Refresh / Preferences Buttons",
    "store_single": "Store Absolute Button",
    "store_multi": "Store Absolute (Multi) Button",
    "only_selected_keys": "Only Selected Keys Toggle",
    "library": "Library Panel",
    "library_buttons": "Remove / Clear Buttons",
    "row_buttons": "List Entry Buttons (Select / Remove)",
    "entry_details": "Entry Details",
    "apply": "Apply Panel",
    "mirror": "Mirror",
    "cross_type": "Cross-Type",
    "playhead_count": "At Playhead / Frame Count",
    "channel_toggles": "Channels",
    "axis_toggles": "Axis Toggles",
    "apply_item": "Apply Stored Button",
    "bake": "Bake Panel",
    "frame_range": "Frame Range",
    "frame_step": "Frame Step",
    "existing_keys": "Only On Existing Keys",
    "bake_button": "Bake Stored Button",
    "operators": "Operators Panel",
    "diagnostics": "Diagnostics Panel (with the Diagnostics preference on)",
    **{name: cls.bl_label for name, cls, _icon in operators_panel.BUTTONS},
}

# More than 15 elements: headings in the Visibility subtab, in panel order
COMPACT_SECTIONS = (
    ("Main Panel", COMPACT_MAIN),
    ("Child Panels", _CHILD_NAMES),
    ("Troubleshooting", ("diagnostics",)),
)

# Visible by default when compact mode is on
CompactSettings = compact_mode_manager.settings_class(
    COMPACT_NAMES,
    visible=(
        "panel_buttons",
        "store_single",
        "store_multi",
        "only_selected_keys",
        "library",
        "library_buttons",
        "row_buttons",
        "apply",
        "mirror",
        "cross_type",
        "playhead_count",
        "apply_item",
        "bake",
        "bake_button",
        "diagnostics",
    ),
    labels=COMPACT_LABELS,
    groups=COMPACT_GROUPS,
    defaults=properties.compact_defaults(),
    sections=COMPACT_SECTIONS,
)


def get_prefs(context=None):
    addon = (context or bpy.context).preferences.addons.get(__package__)
    return addon.preferences if addon else None


class EF_AbsoluteCopyPreferences(AddonPreferences):
    bl_idname = __package__

    # Props never stored in presets, at any nesting level (preset_manager.PROP
    # is always excluded). compact_tab is the Compact Mode subtab.
    preset_exclude = {"active_tab", "compact_tab"}

    # Props ignored in the per-file config, at any nesting level
    override_exclude = set()

    active_tab: EnumProperty(
        items=(
            ('PRESETS', "Presets", ""),
            ('COMPACT', "Compact Mode", ""),
            ('SETTINGS', "Settings", ""),
        ),
        default='PRESETS',
    )

    # Name must match preset_manager.PROP
    presets: PointerProperty(type=preset_manager.PresetSettings)

    # Name must match compact_mode_manager.PROP
    compact: PointerProperty(type=CompactSettings)

    # Standard settings
    confirm_row_remove: BoolProperty(
        name="Confirm Row Removal",
        description="Ask before the X button of a list row removes that entry",
        default=False,
    )
    diagnostics: BoolProperty(
        name="Diagnostics",
        description="Show the Diagnostics panel of the N-panel (troubleshooting tools "
                    "that print to the system console)",
        default=False,
    )

    def draw(self, context):
        layout = self.layout
        layout.row().prop(self, "active_tab", expand=True)
        layout.separator()

        if self.active_tab == 'PRESETS':
            preset_manager.draw(self, layout)
        elif self.active_tab == 'COMPACT':
            compact_mode_manager.draw(self, layout)
        else:
            col = layout.column()
            col.use_property_split = True
            col.use_property_decorate = False
            self._draw_names(col, SETTINGS)

    def _draw_names(self, col, names):
        for p in names:
            cond = SETTINGS_SHOWN_IF.get(p)
            if cond is not None and getattr(self, cond[0]) != cond[1]:
                continue
            fn = SETTINGS_DRAW.get(p)
            if fn is not None:
                fn(self, col)
            elif p in self.bl_rna.properties:
                col.prop(self, p)
            msg = SETTINGS_ERRORS[p](self) if p in SETTINGS_ERRORS else ""
            if msg:
                sub = col.row()
                sub.alert = True
                sub.label(text=msg, icon='ERROR')
            cls = SETTINGS_BUTTONS.get(p)
            if cls is not None:
                col.operator(cls.bl_idname)


_classes = (EF_AbsoluteCopyPreferences,)


def register():
    for c in _classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
