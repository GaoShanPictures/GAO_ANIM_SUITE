# EF - Absolute Copy
# Author: Eric de Fromont
"""Frame-range helpers (no operators, no scene data).

The standard Frame Range setting: Scene / Preview / Custom / Selected Keys.
"""

from bpy_extras import anim_utils

FRAME_RANGE_ITEMS = (
    ('SCENE', "Scene", "Use the scene frame range"),
    ('PREVIEW', "Preview", "Use the preview frame range"),
    ('CUSTOM', "Custom", "Use the Start and End frames"),
    ('SELECTED_KEYS', "Selected Keys",
     "Use the first and last frame with a selected keyframe on the items"),
)


def selected_key_frames(ob):
    """Frames of the selected keyframes in the object's active action slot."""
    ad = ob.animation_data
    if ad is None or ad.action is None or ad.action_slot is None:
        return set()
    cb = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
    if cb is None:
        return set()
    return {round(k.co.x) for fc in cb.fcurves for k in fc.keyframe_points
            if k.select_control_point}


def frame_range(scene, mode, start, end, items=(), key_frames=selected_key_frames):
    """(first, last) frame for a Frame Range value, or (None, None) when
    Selected Keys finds no selected keyframe on the items.

    key_frames(item) returns the frames of the item's selected keyframes. The
    default reads objects; an extension working on other items (pose bones)
    passes its own function."""
    if mode == 'PREVIEW':
        return scene.frame_preview_start, scene.frame_preview_end
    if mode == 'CUSTOM':
        return start, end
    if mode == 'SELECTED_KEYS':
        frames = set()
        for it in items:
            frames |= set(key_frames(it))
        return (min(frames), max(frames)) if frames else (None, None)
    return scene.frame_start, scene.frame_end
