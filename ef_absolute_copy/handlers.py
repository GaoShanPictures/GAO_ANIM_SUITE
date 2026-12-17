# EF - Absolute Copy
# Author: Eric de Fromont
"""App handlers and the startup timer.

Handlers are @persistent and safe to run twice. register() never calls
bpy.ops: checks that need the full context run in a one-shot timer 0.1 s
after registration. unregister() removes each handler and timer in its own
try block.
"""

import traceback

import bpy
from bpy.app.handlers import persistent

from . import migrate, properties, store


def _fix_active_index(scene):
    """Clamp the active index of one scene (a fix never done in draw code)."""
    s = getattr(scene, properties.KEY, None)
    if s is None or not properties.writable(scene):
        return 0
    last = max(0, len(s.entries) - 1)
    if s.active_index > last:
        s.active_index = last
        return 1
    return 0


def _check_file():
    """Migrate 1.x data, then keep every active index valid."""
    migrate.run(bpy.data)
    for sc in bpy.data.scenes:
        _fix_active_index(sc)


@persistent
def _on_load_post(*_args):
    store.cache_clear()
    _check_file()


def _on_startup():
    """One-shot: runs once the full context is available."""
    _on_startup.done = True
    try:
        _check_file()
    except Exception:
        print(f"{__package__}: startup check failed")
        traceback.print_exc()
    return None  # Do not repeat


_on_startup.done = False

_HANDLERS = (
    (bpy.app.handlers.load_post, _on_load_post),
)


def register():
    for handlers, fn in _HANDLERS:
        if fn not in handlers:
            handlers.append(fn)
    _on_startup.done = False
    bpy.app.timers.register(_on_startup, first_interval=0.1)


def unregister():
    for handlers, fn in _HANDLERS:
        try:
            handlers.remove(fn)
        except ValueError:
            pass
    try:
        if not _on_startup.done and bpy.app.timers.is_registered(_on_startup):
            bpy.app.timers.unregister(_on_startup)
    except ValueError:
        pass
