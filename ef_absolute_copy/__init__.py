# EF - Absolute Copy
# Author: Eric de Fromont

from . import (
    compact_mode_manager,
    handlers,
    helpers_keys,
    operators_apply,
    operators_diagnostics,
    operators_items,
    operators_panel,
    preferences,
    preset_manager,
    properties,
    session,
    store,
    ui,
)

# Registration order (unregistered in reverse): managers, preferences,
# properties, the layers below operators, operators, then the layers above
# operators, ui last
_modules = (
    preset_manager,
    compact_mode_manager,
    preferences,
    properties,
    store,
    helpers_keys,
    operators_items,
    operators_apply,
    operators_panel,
    operators_diagnostics,
    session,
    handlers,
    ui,
)


def register():
    for m in _modules:
        m.register()


def unregister():
    for m in reversed(_modules):
        m.unregister()
