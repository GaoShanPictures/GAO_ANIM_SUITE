# EF - Absolute Copy
# Author: Eric de Fromont
"""WindowManager state that must not travel with the file: the rows of the
Apply / Bake mapping dialog. Reset when Blender restarts."""

import bpy
from bpy.props import CollectionProperty, EnumProperty, StringProperty
from bpy.types import PropertyGroup

from .operators_common import MAPPING_PROP, mapping_targets


def _target_items(self, context):
    return mapping_targets()


class EF_PG_absolute_copy_mapping_row(PropertyGroup):
    """One dialog row: stored item -> selected target."""
    stored_name: StringProperty()
    target: EnumProperty(name="Target", items=_target_items)


_classes = (EF_PG_absolute_copy_mapping_row,)


def register():
    for c in _classes:
        bpy.utils.register_class(c)
    setattr(bpy.types.WindowManager, MAPPING_PROP,
            CollectionProperty(type=EF_PG_absolute_copy_mapping_row))


def unregister():
    delattr(bpy.types.WindowManager, MAPPING_PROP)
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
