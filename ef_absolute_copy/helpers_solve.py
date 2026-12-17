# EF - Absolute Copy
# Author: Eric de Fromont
"""World-matrix, mirror and solve helpers (no operators, no scene data)."""

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

# Refinement is convergence-driven rather than a fixed number of sweeps.
# The first sweep updates once per hierarchy level (targets at the same
# depth cannot be ancestors of one another); afterwards only the targets
# that did not actually land where they were asked to are re-solved, with
# a single depsgraph evaluation per pass. On a well-behaved batch the
# refinement loop exits immediately and costs nothing beyond the check.
_MAX_REFINE_PASSES = 9
_MATCH_EPS = 1e-5

# ----------------- matrix helpers -----------------

def _is_pose_bone(item):
    return isinstance(item, bpy.types.PoseBone)


def _evaluated_owner(owner, depsgraph, eval_cache=None):
    """owner.evaluated_get(depsgraph), memoised per solve pass. Many pose
    bones share one armature; evaluated_get is not free."""
    if eval_cache is None:
        return owner.evaluated_get(depsgraph)
    ev = eval_cache.get(owner)
    if ev is None:
        ev = owner.evaluated_get(depsgraph)
        eval_cache[owner] = ev
    return ev


def _world_matrix(item, depsgraph=None, eval_cache=None):
    """Read world matrix (evaluated if depsgraph given)."""
    if _is_pose_bone(item):
        arm = item.id_data
        if depsgraph is not None:
            arm_eval = _evaluated_owner(arm, depsgraph, eval_cache)
            return arm_eval.matrix_world @ arm_eval.pose.bones[item.name].matrix
        return arm.matrix_world @ item.matrix
    if depsgraph is not None:
        return _evaluated_owner(item, depsgraph, eval_cache).matrix_world.copy()
    return item.matrix_world.copy()


def _matrix_to_flat(m):
    return [v for row in m for v in row]


def _flat_to_matrix(flat):
    return Matrix((flat[0:4], flat[4:8], flat[8:12], flat[12:16]))


def _channels(opts):
    chans = set()
    if opts.apply_location: chans.add('LOC')
    if opts.apply_rotation: chans.add('ROT')
    if opts.apply_scale:    chans.add('SCALE')
    return chans


def _axis_mask(opts):
    """Returns per-channel axis masks as (loc_xyz, rot_xyz, scale_xyz) bool-tuples."""
    return (
        (opts.loc_x,   opts.loc_y,   opts.loc_z),
        (opts.rot_x,   opts.rot_y,   opts.rot_z),
        (opts.scale_x, opts.scale_y, opts.scale_z),
    )


def _average_matrices(matrices):
    """Average N world matrices: arithmetic mean of location & scale, normalized
    quaternion-sum average of rotation (hemisphere-corrected against the first
    quaternion). Exact for 2 rotations only when they happen to average like a
    slerp midpoint; a practical approximation for 3+, not a true geodesic mean."""
    n = len(matrices)
    loc_sum   = Vector((0.0, 0.0, 0.0))
    scale_sum = Vector((0.0, 0.0, 0.0))
    quats = []
    for m in matrices:
        l, r, s = m.decompose()
        loc_sum += l
        scale_sum += s
        quats.append(r)
    ref = quats[0]
    comps = [0.0, 0.0, 0.0, 0.0]
    for q in quats:
        if q.dot(ref) < 0.0:
            q = Quaternion((-q.w, -q.x, -q.y, -q.z))
        comps[0] += q.w
        comps[1] += q.x
        comps[2] += q.y
        comps[3] += q.z
    q_avg = Quaternion(comps)
    if q_avg.magnitude < 1e-9:
        q_avg = ref.copy()
    else:
        q_avg.normalize()
    return Matrix.LocRotScale(loc_sum / n, q_avg, scale_sum / n)


# ----------------- mirror helpers -----------------

_FLIP_SUFFIXES = [(".L", ".R"), (".l", ".r"), ("_L", "_R"), ("_l", "_r"),
                  ("-L", "-R"), ("-l", "-r")]
_FLIP_WORDS = [("Left", "Right"), ("left", "right"), ("LEFT", "RIGHT")]


def _flip_name(name):
    """Swap common L/R naming conventions (.L/.R, _L/_R, -L/-R, Left/Right).
    Returns the name unchanged if no known pattern matches."""
    for a, b in _FLIP_SUFFIXES:
        if name.endswith(a):
            return name[:-len(a)] + b
        if name.endswith(b):
            return name[:-len(b)] + a
    for a, b in _FLIP_WORDS:
        if a in name:
            return name.replace(a, b, 1)
        if b in name:
            return name.replace(b, a, 1)
    return name


def _resolve_name_for_match(name, mirror_paste):
    return _flip_name(name) if mirror_paste else name


def _validate_mirror_targets(targets, mirror_axis):
    """Returns an error string if mirror_axis can't be applied to all targets,
    else None. LOCAL_* requires every target to be a pose bone (mirrored in
    its owning armature's local space); WORLD_* works for any target."""
    if mirror_axis.startswith('LOCAL'):
        for t in targets:
            if not _is_pose_bone(t):
                return ("Local axis mirror only applies to pose bones; "
                        "choose a World axis to mirror objects")
    return None


def _mirror_world_matrix(target, world_matrix, mirror_axis):
    """Mirror a world matrix across the plane defined by mirror_axis
    ('LOCAL_X'/'LOCAL_Y'/'LOCAL_Z'/'WORLD_X'/'WORLD_Y'/'WORLD_Z').
    LOCAL_* mirrors in the target bone's owning armature's local space
    (pivot = armature origin); WORLD_* mirrors in world space through the
    world origin. Assumes _validate_mirror_targets already passed."""
    axis = mirror_axis.split('_')[1]  # 'X' / 'Y' / 'Z'
    diag = [1.0, 1.0, 1.0, 1.0]
    diag['XYZ'.index(axis)] = -1.0
    F = Matrix.Diagonal(diag)
    if mirror_axis.startswith('LOCAL'):
        arm = target.id_data
        local = arm.matrix_world.inverted() @ world_matrix
        mirrored_local = F @ local @ F
        return arm.matrix_world @ mirrored_local
    return F @ world_matrix @ F


# ----------------- apply / keyframe helpers -----------------

def _parent_of(item):
    """Parent in the *combined* transform hierarchy: a root pose bone's
    parent is its armature object, so mixed object/pose-bone batches order
    correctly (the old code walked the two chains independently)."""
    p = item.parent
    if p is None and _is_pose_bone(item):
        return item.id_data
    return p


def _relative_levels(targets):
    """Group targets into dependency levels, parents-first.

    Writing a batch in arbitrary order is what made multi-bone multi-frame
    Apply explode: each target's local matrix is solved against the state of
    its ancestors at write time, so a later write that moves an ancestor
    silently invalidates every earlier write below it.

    PERF: depth is counted against ANCESTORS THAT ARE THEMSELVES TARGETS,
    not absolute scene depth. Two unrelated bones at absolute depth 2 and 7
    used to produce six extra levels - and _write_targets does one full
    view-layer update per level, per frame. In practice almost every batch
    now collapses to a single level.
    """
    tset = set(targets)
    memo = {}
    for it in targets:
        stack = []
        cur = it
        while cur not in memo:
            p = _parent_of(cur)
            while p is not None and p not in tset:
                p = _parent_of(p)
            if p is None:
                memo[cur] = 0
                break
            stack.append(cur)
            cur = p
        d = memo[cur]
        while stack:
            d += 1
            memo[stack.pop()] = d

    levels = {}
    for it in targets:
        levels.setdefault(memo[it], []).append(it)
    return memo, [levels[d] for d in sorted(levels)]


def _hierarchy_sorted(items):
    """Targets ordered parents-first (flat)."""
    memo, levels = _relative_levels(list(items))
    return [it for lvl in levels for it in lvl], memo


def _local_basis_for_world(context, item, target_world, depsgraph, eval_cache=None):
    """The matrix_basis a pose bone needs so its evaluated (post-constraint)
    world matrix becomes target_world, compensating for the constraint stack
    using its CURRENT evaluated state.

    Always returns a true local basis, including for unconstrained bones
    (their correction is identity). Writing matrix_basis rather than
    PoseBone.matrix matters: .matrix is a pose-space setter resolved against
    the parent's pose_mat at write time, so it silently depends on write
    order; matrix_basis does not.

    Exact for constraints whose effect is affine in the bone's own
    pre-constraint transform (Child Of, Copy Location/Rotation/Scale,
    Transform, Armature, Track To / Damped Track / Locked Track). For IK /
    Spline IK and clamping constraints (Limit Location/Rotation/Scale, Limit
    Distance at its boundary) one call is only an approximation, which is
    what the repeated sweeps in _write_targets converge away.
    """
    arm      = item.id_data
    arm_eval = _evaluated_owner(arm, depsgraph, eval_cache)
    mat_eval = arm_eval.matrix_world @ arm_eval.pose.bones[item.name].matrix

    mat_orig = arm.convert_space(pose_bone=item, matrix=item.matrix_basis,
                                 from_space='LOCAL', to_space='WORLD')

    correction = mat_eval @ mat_orig.inverted_safe()
    want       = correction.inverted_safe() @ target_world

    return arm.convert_space(pose_bone=item, matrix=want,
                             from_space='WORLD', to_space='LOCAL')


def _masked_world(context, item, target_world, channels, axis_mask,
                  depsgraph, eval_cache=None):
    """target_world reduced to the enabled channels/axes, the disabled ones
    keeping the item's current evaluated value."""
    full_axes = (axis_mask is None
                 or (all(axis_mask[0]) and all(axis_mask[1]) and all(axis_mask[2])))
    if full_axes and {'LOC', 'ROT', 'SCALE'} <= channels:
        return target_world

    current_world = _world_matrix(item, depsgraph, eval_cache)
    t_loc, t_rot, t_scale = target_world.decompose()
    c_loc, c_rot, c_scale = current_world.decompose()

    if 'LOC' in channels:
        if axis_mask:
            lx, ly, lz = axis_mask[0]
            out_loc = Vector((t_loc.x if lx else c_loc.x,
                              t_loc.y if ly else c_loc.y,
                              t_loc.z if lz else c_loc.z))
        else:
            out_loc = t_loc
    else:
        out_loc = c_loc

    if 'ROT' in channels:
        if axis_mask:
            rx, ry, rz = axis_mask[1]
            te = t_rot.to_euler()
            ce = c_rot.to_euler()
            out_rot = Euler((te.x if rx else ce.x,
                             te.y if ry else ce.y,
                             te.z if rz else ce.z)).to_quaternion()
        else:
            out_rot = t_rot
    else:
        out_rot = c_rot

    if 'SCALE' in channels:
        if axis_mask:
            sx, sy, sz = axis_mask[2]
            out_scale = Vector((t_scale.x if sx else c_scale.x,
                                t_scale.y if sy else c_scale.y,
                                t_scale.z if sz else c_scale.z))
        else:
            out_scale = t_scale
    else:
        out_scale = c_scale

    return Matrix.LocRotScale(out_loc, out_rot, out_scale)


def _rotation_key(item):
    return (getattr(item.id_data, "name", ""), item.name)


def _reached(item, asked_world, depsgraph, eval_cache=None, eps=_MATCH_EPS):
    """True when item's evaluated world matrix matches what it was last
    asked for. Compared against the masked world actually written, not the
    raw stored matrix, so channel/axis filtering doesn't look like error."""
    actual = _world_matrix(item, depsgraph, eval_cache)
    for ra, rb in zip(actual, asked_world):
        for a, b in zip(ra, rb):
            if abs(a - b) > eps:
                return False
    return True


def _solve_and_write(context, item, target_world, channels, axis_mask,
                     depsgraph, eval_cache):
    """Solve item onto target_world and write it. Returns the masked world
    matrix that was actually requested."""
    world = _masked_world(context, item, target_world, channels, axis_mask,
                          depsgraph, eval_cache)
    if _is_pose_bone(item):
        item.matrix_basis = _local_basis_for_world(context, item, world,
                                                   depsgraph, eval_cache)
    else:
        item.matrix_world = world
    return world


def _write_targets(context, plan, channels, axis_mask=None, level_of=None,
                   max_passes=_MAX_REFINE_PASSES):
    """Move every target in `plan` (a list of (item, target_world) pairs)
    onto its target world matrix.

    First sweep: targets are written level by level, all targets of a level
    solved against ONE depsgraph snapshot, with a single view-layer update
    per level. Targets sharing a level cannot be ancestors of one another,
    so batching them is safe for parenting; a constraint link between two
    same-level targets is picked up by the refinement loop below.

    PERF: the previous version called context.evaluated_depsgraph_get()
    inside the per-item solve, which forces a full depsgraph re-evaluation
    after every single write - O(targets x frames) scene evaluations on a
    bake. Snapshotting per level makes it O(levels x frames), and the
    refinement pass likewise does one update per pass instead of one per
    pending item.

    Then, repeatedly: check which targets are not where they were asked to
    be (because an ancestor moved after they were written, or because the
    constraint compensation is only affine-approximate) and re-solve just
    those. Converged batches skip this entirely.
    """
    if not plan:
        return 0

    if level_of is None:
        level_of, _ = _relative_levels([i for i, _ in plan])

    buckets = {}
    for item, target_world in plan:
        buckets.setdefault(level_of.get(item, 0), []).append((item, target_world))

    asked = {}
    for d in sorted(buckets):
        dg    = context.evaluated_depsgraph_get()
        ecache = {}
        for item, target_world in buckets[d]:
            asked[_rotation_key(item)] = _solve_and_write(
                context, item, target_world, channels, axis_mask, dg, ecache)
        context.view_layer.update()

    passes_used = 1
    for _ in range(max(0, max_passes - 1)):
        dg     = context.evaluated_depsgraph_get()
        ecache = {}
        pending = [(item, tw) for item, tw in plan
                   if not _reached(item, asked[_rotation_key(item)], dg, ecache)]
        if not pending:
            break
        passes_used += 1
        ecache = {}
        for item, target_world in pending:
            asked[_rotation_key(item)] = _solve_and_write(
                context, item, target_world, channels, axis_mask, dg, ecache)
        context.view_layer.update()

    return passes_used


def _make_rotation_continuous(item, prev_map):
    """Keep the rotation representation continuous with the previous frame.

    matrix_basis decomposes to a rotation without any memory of the frame
    before it, so a bone can pick an equivalent-but-distant euler triple (or
    a flipped quaternion) from one stored frame to the next. Each key is
    still correct on its own frame, but the F-curve between them swings
    wildly. This picks the representation nearest the previous frame's,
    which does not change the pose at all.
    """
    key  = _rotation_key(item)
    mode = item.rotation_mode
    if mode == 'QUATERNION':
        q    = item.rotation_quaternion
        prev = prev_map.get(key)
        if prev is not None and q.dot(prev) < 0.0:
            item.rotation_quaternion = Quaternion((-q.w, -q.x, -q.y, -q.z))
        prev_map[key] = item.rotation_quaternion.copy()
    elif mode == 'AXIS_ANGLE':
        pass  # no meaningful compatible-representation fixup
    else:
        prev = prev_map.get(key)
        if prev is not None:
            e = item.rotation_euler
            item.rotation_euler = e.to_matrix().to_euler(mode, prev)
        prev_map[key] = item.rotation_euler.copy()

def _resolve_matrix_for_target(target, captures_list, mirror_paste, mirror_axis,
                               frame=None):
    """Pick / average the stored world matrices contributing to `target`.
    Returns (matrix, representative_capture) or (None, None)."""
    caps = []
    for c in captures_list:
        if c is not None:
            caps.append(c)
    if not caps:
        return None, None
    if len(caps) == 1:
        m = _flat_to_matrix(caps[0].m)
    else:
        m = _average_matrices([_flat_to_matrix(c.m) for c in caps])
    if mirror_paste:
        m = _mirror_world_matrix(target, m, mirror_axis)
    return m, caps[0]
