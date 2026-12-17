# EF - Absolute Copy
# Author: Eric de Fromont

import re
from types import SimpleNamespace

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

from . import compact_mode_manager, helpers_frames

# Scene property name, derived from the extension id ("ef_absolute_copy")
KEY = re.sub(r"\W", "_", __package__.rsplit(".", 1)[-1]).lower()

# Linked and overridden IDs: every property can be overridden; collections
# can also be edited (items added) in an override
_OVR = {'LIBRARY_OVERRIDABLE'}
_COLL = {"options": {'LIBRARY_EDITABLE'}, "override": {'LIBRARY_OVERRIDABLE', 'USE_INSERTION'}}


def _prefs(context):
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def writable(id_data):
    """False for linked data that is not overridden (and system overrides)."""
    if id_data is None or id_data.library is not None:
        return False
    ovr = id_data.override_library
    return ovr is None or not ovr.is_system_override


# ------------------------------------------------------------------ entries

class EF_PG_absolute_copy_entry(PropertyGroup):
    """A library entry: one or many items, captured at one or many frames.
    Items and captures are stored in items_json (see store.py)."""
    # "name" is the built-in PropertyGroup name (double-click in the list to rename)
    kind: StringProperty(default="OBJECT", override=_OVR)  # "OBJECT" or "POSE_BONE"
    items_json: StringProperty(default="", override=_OVR)
    summary: StringProperty(default="", override=_OVR)


# ---------------------------------------------------------- scene settings

class EF_PG_absolute_copy_settings(PropertyGroup):
    entries: CollectionProperty(type=EF_PG_absolute_copy_entry, **_COLL)
    active_index: IntProperty(name="Active Entry", default=0, min=0, override=_OVR)

    # Store
    only_selected_keyframes: BoolProperty(
        name="Only Selected Keys",
        description="Store Absolute (Multi) captures only the frames of the selected keyframes",
        default=False,
        override=_OVR,
    )

    # Channels
    apply_location: BoolProperty(
        name="Location", default=True,
        description="Write the location channel on Apply and Bake",
        override=_OVR,
    )
    apply_rotation: BoolProperty(
        name="Rotation", default=True,
        description="Write the rotation channel on Apply and Bake",
        override=_OVR,
    )
    apply_scale: BoolProperty(
        name="Scale", default=False,
        description="Write the scale channel on Apply and Bake",
        override=_OVR,
    )
    loc_x: BoolProperty(name="Location X", default=True,
                        description="Write the X location", override=_OVR)
    loc_y: BoolProperty(name="Location Y", default=True,
                        description="Write the Y location", override=_OVR)
    loc_z: BoolProperty(name="Location Z", default=True,
                        description="Write the Z location", override=_OVR)
    rot_x: BoolProperty(name="Rotation X", default=True,
                        description="Write the X rotation", override=_OVR)
    rot_y: BoolProperty(name="Rotation Y", default=True,
                        description="Write the Y rotation", override=_OVR)
    rot_z: BoolProperty(name="Rotation Z", default=True,
                        description="Write the Z rotation", override=_OVR)
    scale_x: BoolProperty(name="Scale X", default=True,
                          description="Write the X scale", override=_OVR)
    scale_y: BoolProperty(name="Scale Y", default=True,
                          description="Write the Y scale", override=_OVR)
    scale_z: BoolProperty(name="Scale Z", default=True,
                          description="Write the Z scale", override=_OVR)

    # Apply options
    allow_cross_type: BoolProperty(
        name="Cross-Type", default=False,
        description="Allow an object entry on pose bones, and a pose bone entry on objects",
        override=_OVR,
    )
    mirror_paste: BoolProperty(
        name="Mirror", default=False,
        description="Write the mirrored transform, and match each stored name to its "
                    "left/right counterpart (Arm.L to Arm.R)",
        override=_OVR,
    )
    mirror_axis: EnumProperty(
        name="Mirror Axis",
        items=(
            ('LOCAL_X', "Local X (Armature)", "Mirror across the armature's local X axis (pose bones only)"),
            ('LOCAL_Y', "Local Y (Armature)", "Mirror across the armature's local Y axis (pose bones only)"),
            ('LOCAL_Z', "Local Z (Armature)", "Mirror across the armature's local Z axis (pose bones only)"),
            ('WORLD_X', "World X", "Mirror across world X through the world origin"),
            ('WORLD_Y', "World Y", "Mirror across world Y through the world origin"),
            ('WORLD_Z', "World Z", "Mirror across world Z through the world origin"),
        ),
        default='LOCAL_X',
        override=_OVR,
    )
    apply_at_playhead: BoolProperty(
        name="At Playhead", default=False,
        description="Multi-frame entries: start at the current frame instead of the stored first frame",
        override=_OVR,
    )
    apply_frame_count: IntProperty(
        name="Frame Count", default=0, min=0,
        description="Multi-frame entries: use only the first N stored frames (0 uses all of them)",
        override=_OVR,
    )

    # Frame range (Store Absolute (Multi) and Bake)
    frame_range: EnumProperty(
        name="Frame Range",
        description="Frames used by Store Absolute (Multi) and Bake Stored",
        items=helpers_frames.FRAME_RANGE_ITEMS,
        default='SCENE',
        override=_OVR,
    )
    frame_start: IntProperty(name="Start", default=1, override=_OVR)
    frame_end: IntProperty(name="End", default=250, override=_OVR)

    # Bake
    bake_frame_step: IntProperty(
        name="Frame Step", default=1, min=1,
        description="Single-frame entries: bake every Nth frame of the frame range",
        override=_OVR,
    )
    bake_use_existing_keys: BoolProperty(
        name="Only On Existing Keys", default=False,
        description="Single-frame entries: bake only on frames that already have a "
                    "keyframe on the targets (Frame Step is then ignored)",
        override=_OVR,
    )


def get_settings(context=None):
    scene = (context or bpy.context).scene
    return getattr(scene, KEY, None) if scene else None


def get_active_item(context=None):
    """The active library entry, or None."""
    s = get_settings(context)
    if s is None:
        return None
    i = s.active_index
    return s.entries[i] if 0 <= i < len(s.entries) else None


# Scene setting -> compact mode element(s) that draw its toggle in the N-panel
# (names must match preferences.COMPACT_NAMES). With a tuple, the toggle is
# drawn only while every element is shown; the last one owns the Default.
_COMPACT_ELEMENT = {
    "only_selected_keyframes": ("store_multi", "only_selected_keys"),
    "apply_location": "channel_toggles",
    "apply_rotation": "channel_toggles",
    "apply_scale": "channel_toggles",
    "loc_x": "axis_toggles",
    "loc_y": "axis_toggles",
    "loc_z": "axis_toggles",
    "rot_x": "axis_toggles",
    "rot_y": "axis_toggles",
    "rot_z": "axis_toggles",
    "scale_x": "axis_toggles",
    "scale_y": "axis_toggles",
    "scale_z": "axis_toggles",
    "allow_cross_type": "cross_type",
    "mirror_paste": "mirror",
    "mirror_axis": "mirror",
    "apply_at_playhead": "playhead_count",
    "apply_frame_count": "playhead_count",
    "frame_range": "frame_range",
    "frame_start": "frame_range",
    "frame_end": "frame_range",
    "bake_frame_step": "frame_step",
    "bake_use_existing_keys": "existing_keys",
}

# Settings read by the operators (everything but the library itself)
SETTING_NAMES = tuple(
    n for n in EF_PG_absolute_copy_settings.__annotations__
    if n not in {"entries", "active_index"}
)


def _elements(name):
    e = _COMPACT_ELEMENT.get(name, ())
    return e if isinstance(e, tuple) else (e,)


def compact_defaults():
    """{element: {setting: prop}} for compact_mode_manager.settings_class()."""
    ann = EF_PG_absolute_copy_settings.__annotations__
    out = {}
    for name in _COMPACT_ELEMENT:
        out.setdefault(_elements(name)[-1], {})[name] = ann[name]
    return out


def effective_setting(context, name):
    """Scene setting as used by the operators. While compact mode hides its
    toggle in the N-panel, the user-set default (Compact Mode > Defaults)
    is used instead. None without settings."""
    s = get_settings(context)
    prefs = _prefs(context)
    elements = _elements(name)
    if (prefs is not None and elements
            and not all(compact_mode_manager.is_visible(prefs, e) for e in elements)):
        return compact_mode_manager.default(prefs, name)
    return getattr(s, name) if s is not None else None


def snapshot(context):
    """Effective values of every setting at once (operators, redraw):
    attribute names of the settings, plus "settings" (the group itself).
    None without settings."""
    s = get_settings(context)
    if s is None:
        return None
    values = {"settings": s}
    for p in s.bl_rna.properties:
        name = p.identifier
        if name in {"rna_type", "name"} or p.type == 'COLLECTION':
            continue
        values[name] = getattr(s, name) if p.type == 'POINTER' else effective_setting(context, name)
    return SimpleNamespace(**values)


# -------------------------------------------------------------- register

_classes = (EF_PG_absolute_copy_entry, EF_PG_absolute_copy_settings)


def register():
    for c in _classes:
        bpy.utils.register_class(c)
    setattr(bpy.types.Scene, KEY, PointerProperty(type=EF_PG_absolute_copy_settings, override=_OVR))


def unregister():
    delattr(bpy.types.Scene, KEY)
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
