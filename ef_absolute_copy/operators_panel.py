# EF - Absolute Copy
# Author: Eric de Fromont
"""Panel buttons: act on the extension itself, not on scene data."""

import bpy
from bpy.types import Operator

from . import preset_manager, store
from .operators_common import _KEY, _redraw


class EF_OT_absolute_copy_refresh(Operator):
    bl_idname = f"{_KEY}.refresh"
    bl_label = "Refresh"
    bl_description = "Re-read this file's per-file config and redraw the N-panel"
    bl_options = {'REGISTER'}

    def execute(self, context):
        ok, msg = preset_manager.read_override()
        store.cache_clear()
        _redraw(context)
        self.report({'INFO'} if ok else {'WARNING'}, msg)
        return {'FINISHED'}


class EF_OT_absolute_copy_open_prefs(Operator):
    bl_idname = f"{_KEY}.open_prefs"
    bl_label = "Preferences"
    bl_description = "Open the extension preferences"
    bl_options = {'REGISTER'}

    def execute(self, context):
        bpy.ops.preferences.addon_show(module=__package__)
        return {'FINISHED'}


# Operators child panel: (compact mode element name, operator class, icon) per
# tool button. Absolute Copy has no tool buttons, so no Operators child panel.
BUTTONS = ()


_classes = (
    EF_OT_absolute_copy_refresh,
    EF_OT_absolute_copy_open_prefs,
)


def register():
    for c in _classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
