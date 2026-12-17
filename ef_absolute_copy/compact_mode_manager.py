# EF - Extension Template
# Author: Eric de Fromont
"""Shared compact mode system for EF extensions.

Copy this file unchanged into an extension, then:
  - before the AddonPreferences class, create one settings class per owner:
    ``Compact = compact_mode_manager.settings_class(names, visible, labels, ...)``
    names: names of the elements that compact mode can hide (draw order),
    visible: those shown by default when compact mode is on,
    labels: optional {name: label} for elements that are not preference props,
    groups: optional {panel: (child, ...)}; panel and children must be in names.
      In the Compact Mode tab each panel is listed with its children under it.
      Hiding a panel unticks and greys out its children; showing it again
      restores their previous state.
    defaults: optional {element: {setting: prop}}; element must be in names.
      prop is the setting's property definition (e.g. taken from the
      scene PropertyGroup's __annotations__). A "default_<setting>" copy is
      created; the user sets it in the Defaults subtab, and it is returned by
      ``default(owner, setting)``, to be used while the element is hidden.
    sections: optional ((heading, names), ...) to group a long list under
      headings in the Visibility subtab (use with more than 15 elements).
    enabled: starting state of the compact mode switch (default off).
    suffix: makes the class name unique when several owners are created
      (for example one per instance: suffix="_b").
  - on each owner (the AddonPreferences, or a PropertyGroup on it) declare
    ``compact: PointerProperty(type=Compact)`` (add "compact_tab", the subtab
    property of the generated group, to preset_exclude)
  - call ``compact_mode_manager.draw(owner, layout)`` in the Compact Mode tab
  - in a panel that is always shown, call
    ``compact_mode_manager.draw_toggle(owner, layout)`` (e.g. in draw_header)
  - draw only ``compact_mode_manager.visible(owner, names)``, or test one
    element with ``compact_mode_manager.is_visible(owner, name)``
  - call ``compact_mode_manager.register()`` before registering the preferences
    class, and ``compact_mode_manager.unregister()`` after unregistering it.

Compact settings are stored in presets unless "compact" is in preset_exclude.
"""

import re

import bpy
from bpy.props import BoolProperty, EnumProperty
from bpy.types import PropertyGroup

PROP = "compact"  # Name of the PointerProperty on each owner
TAB_PROP = "compact_tab"  # Name of the subtab EnumProperty in the generated group
TABS = (
    ('VISIBILITY', "Visibility", "Choose the elements shown in the N-panel in compact mode"),
    ('DEFAULTS', "Defaults", "Choose the values used by settings whose toggle is hidden"),
)
_SHOW = "show_"
_DEFAULT = "default_"  # User-set value used while the element is hidden
_SAVED = "saved_"  # Child state kept while its panel is hidden
_STATE = "state_"  # Last known panel state (only act on real changes)

_KEY = re.sub(r"\W", "_", __package__.rsplit(".", 1)[-1]).lower()
_DESC = "Show this element in the N-panel when compact mode is on"
_INDENT = 2.0  # Separator factor before children in the Compact Mode tab

_classes = []  # Generated PropertyGroup classes


def _panel_update(panel, children):
    def update(self, context):
        on = getattr(self, _SHOW + panel)
        if on == getattr(self, _STATE + panel):
            return
        setattr(self, _STATE + panel, on)
        for c in children:
            if on:
                setattr(self, _SHOW + c, getattr(self, _SAVED + c))
            else:
                setattr(self, _SAVED + c, getattr(self, _SHOW + c))
                setattr(self, _SHOW + c, False)
    return update


def _default_prop(prop):
    """Copy of a deferred property definition, for a default_ setting."""
    kw = {k: v for k, v in prop.keywords.items() if k not in {"update", "get", "set"}}
    desc = kw.get("description", "")
    kw["description"] = "Used while compact mode hides this setting" + (f" ({desc})" if desc else "")
    return prop.function(**kw)


def settings_class(names, visible=(), labels=None, groups=None, defaults=None,
                   sections=None, enabled=False, suffix=""):
    """Create a compact settings PropertyGroup for the given element names."""
    labels = dict(labels or {})
    groups = {p: tuple(c) for p, c in (groups or {}).items()}
    parent = {c: p for p, cs in groups.items() for c in cs}
    defaults = {e: dict(d) for e, d in (defaults or {}).items()}
    sections = tuple((t, tuple(s)) for t, s in (sections or ()))
    for e in list(defaults) + list(groups) + list(parent) + [n for _t, s in sections for n in s]:
        if e not in names:
            raise ValueError(f"{__package__}: compact element '{e}' not in names")

    ann = {
        "enabled": BoolProperty(
            name="Compact Mode",
            description="Only show the selected elements in the N-panel",
            default=enabled,
        ),
        TAB_PROP: EnumProperty(items=TABS, default='VISIBILITY'),
    }
    for n in names:
        kw = {"update": _panel_update(n, groups[n])} if n in groups else {}
        ann[_SHOW + n] = BoolProperty(
            name=labels.get(n, n), description=_DESC, default=n in visible, **kw,
        )
    # After the show_ props: presets apply them last, so they stay consistent
    for p in groups:
        ann[_STATE + p] = BoolProperty(default=p in visible, options={'HIDDEN'})
    for c in parent:
        ann[_SAVED + c] = BoolProperty(default=c in visible, options={'HIDDEN'})
    for d in defaults.values():
        for setting, prop in d.items():
            ann[_DEFAULT + setting] = _default_prop(prop)

    name = f"{_KEY.upper()}_PG_compact{suffix}"
    cls = type(name, (PropertyGroup,), {
        "__annotations__": ann,
        "names": tuple(names),
        "labels": labels,
        "groups": groups,
        "parent": parent,
        "defaults": {e: tuple(d) for e, d in defaults.items()},
        "sections": sections,
    })
    _classes[:] = [c for c in _classes if c.__name__ != name] + [cls]
    return cls


# ------------------------------------------------------------------ helpers

def _cs(owner):
    return getattr(owner, PROP)


def is_compact(owner):
    return _cs(owner).enabled


def _shown(cs, n):
    if not getattr(cs, _SHOW + n, True):
        return False
    p = cs.parent.get(n)
    return p is None or _shown(cs, p)


def visible(owner, names):
    """Names to draw: all of them, or only the selected ones in compact mode."""
    cs = _cs(owner)
    if not cs.enabled:
        return tuple(names)
    return tuple(n for n in names if _shown(cs, n))


def is_visible(owner, name):
    """True unless compact mode is on and this element (or its panel) is hidden."""
    cs = _cs(owner)
    return not cs.enabled or _shown(cs, name)


def default(owner, setting):
    """User-set value of a setting, to use while its element is hidden."""
    return getattr(_cs(owner), _DEFAULT + setting)


def _label(owner, name):
    cs = _cs(owner)
    label = cs.labels.get(name)
    if label:
        return label
    p = owner.bl_rna.properties.get(name)
    if p and p.name:
        return p.name
    p = cs.bl_rna.properties.get(_SHOW + name)
    return p.name if p and p.name else name


# -------------------------------------------------------------------- ui

def draw_toggle(owner, layout):
    cs = _cs(owner)
    icon = 'FULLSCREEN_ENTER' if cs.enabled else 'FULLSCREEN_EXIT'
    layout.prop(cs, "enabled", text="", icon=icon, emboss=False)


def draw(owner, layout, title=None):
    cs = _cs(owner)
    col = layout.column()
    if title:
        col.label(text=title)
    col.prop(cs, "enabled")
    col.separator()
    col.row().prop(cs, TAB_PROP, expand=True)
    col.separator()
    if getattr(cs, TAB_PROP) == 'DEFAULTS':
        _draw_defaults(owner, cs, col.column())
    else:
        _draw_visibility(owner, cs, col.column())


def _draw_element(owner, cs, col, n):
    if n in cs.parent:
        return  # Drawn under its panel
    if n not in cs.groups:
        col.prop(cs, _SHOW + n, text=_label(owner, n))
        return
    box = col.box().column(align=True)
    box.prop(cs, _SHOW + n, text=_label(owner, n))
    sub = box.column(align=True)
    sub.enabled = getattr(cs, _SHOW + n)
    for c in cs.groups[n]:
        row = sub.row(align=True)
        row.separator(factor=_INDENT)
        row.prop(cs, _SHOW + c, text=_label(owner, c))


def _draw_visibility(owner, cs, col):
    col.label(text="Visible in N-panel when compact mode is on:")
    sections = cs.sections or (("", cs.names),)
    for i, (heading, names) in enumerate(sections):
        if i:
            col.separator(factor=0.5)
        if heading:
            col.label(text=heading)
        sub = col.column(align=True)
        for n in names:
            _draw_element(owner, cs, sub, n)


def _draw_defaults(owner, cs, col):
    if not cs.defaults:
        col.label(text="No settings to configure", icon='INFO')
        return
    col.label(text="Values used while the element is hidden in compact mode:")
    for n in cs.names:
        settings = cs.defaults.get(n)
        if not settings:
            continue
        box = col.box().column(align=True)
        box.label(text=_label(owner, n))
        sub = box.column(align=True)
        sub.use_property_split = True
        sub.use_property_decorate = False
        sub.active = not _shown(cs, n)  # Greyed out: element shown, default not used
        for s in settings:
            sub.prop(cs, _DEFAULT + s)


def draw_hidden_info(layout):
    layout.label(text="All elements hidden (compact mode)", icon='INFO')


# -------------------------------------------------------------- register

def register():
    if not _classes:
        raise RuntimeError(f"{__package__}: compact_mode_manager.settings_class() not called")
    for c in _classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(_classes):
        if c.is_registered:
            bpy.utils.unregister_class(c)
