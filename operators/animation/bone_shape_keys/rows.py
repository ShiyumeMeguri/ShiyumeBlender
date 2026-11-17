"""骨骼形态键行的唯一真源：一行就是骨架物体上的一条 NLA 轨道，轨道名是行名，轨道里唯一的条带名以 MARKER 打头；行的值就是条带动画影响值曲线上的第一个关键帧（编辑它 Blender 原生立刻重算姿势），动作、混合方式、槽位都读写条带本身，不另存一份；库覆盖文件里从源文件继承来的行是只读的，要改就复制成本地行。"""

MARKER = "BSK "

DEFAULT_CHANNEL_VALUES = {
    "location": (0.0, 0.0, 0.0),
    "rotation_euler": (0.0, 0.0, 0.0),
    "rotation_quaternion": (1.0, 0.0, 0.0, 0.0),
    "rotation_axis_angle": (0.0, 0.0, 1.0, 0.0),
    "scale": (1.0, 1.0, 1.0),
}


def rig_of(obj):
    if obj is None:
        return None
    if obj.type == 'ARMATURE':
        return obj
    return obj.find_armature()


def is_row(track):
    return len(track.strips) == 1 and track.strips[0].name.startswith(MARKER)


def iter_rows(rig, local_only=False):
    animation_data = rig.animation_data
    if animation_data is None:
        return
    for index, track in enumerate(animation_data.nla_tracks):
        if is_row(track) and not (local_only and track.is_override_data):
            yield index, track


def active_row(rig):
    animation_data = rig.animation_data
    if animation_data is None:
        return None
    index = rig.shiyume_bone_shape_keys.active_index
    if not 0 <= index < len(animation_data.nla_tracks):
        return None
    track = animation_data.nla_tracks[index]
    if is_row(track):
        return track
    return None


def select_row(rig, track):
    for index, candidate in enumerate(rig.animation_data.nla_tracks):
        if candidate == track:
            rig.shiyume_bone_shape_keys.active_index = index
            return


def category_of(action):
    if action is None:
        return ""
    head, separator, _rest = action.name.partition("_")
    if separator:
        return head
    return ""


def channel_keys(action, slot):
    keys = set()
    if action is None or slot is None:
        return keys
    for layer in action.layers:
        for action_strip in layer.strips:
            channelbag = action_strip.channelbag(slot)
            if channelbag is None:
                continue
            for fcurve in channelbag.fcurves:
                keys.add((fcurve.data_path, fcurve.array_index))
    return keys


def covered_channel_keys(rig):
    keys = set()
    animation_data = rig.animation_data
    if animation_data is None:
        return keys
    for track in animation_data.nla_tracks:
        if track.mute:
            continue
        for strip in track.strips:
            if not strip.mute:
                keys |= channel_keys(strip.action, strip.action_slot)
    keys |= channel_keys(animation_data.action, animation_data.action_slot)
    return keys


def reset_channels(rig, keys):
    for data_path, index in keys:
        owner_path, _dot, attribute = data_path.rpartition(".")
        defaults = DEFAULT_CHANNEL_VALUES.get(attribute)
        if defaults is None or index >= len(defaults):
            continue
        try:
            owner = rig.path_resolve(owner_path)
        except ValueError:
            continue
        getattr(owner, attribute)[index] = defaults[index]


def chosen_slot(rig, action):
    wanted = "OB" + rig.name
    for slot in action.slots:
        if slot.identifier == wanted:
            return slot
    if len(action.slots) == 1:
        return action.slots[0]
    return None


def assign_slot(rig, strip):
    action = strip.action
    if action is None:
        return
    slot = chosen_slot(rig, action)
    if slot is not None and strip.action_slot != slot:
        strip.action_slot = slot


def influence_curve(strip):
    for fcurve in strip.fcurves:
        if fcurve.data_path == "influence":
            return fcurve
    return None


def value_point(strip):
    fcurve = influence_curve(strip)
    if fcurve is None or fcurve.mute or len(fcurve.keyframe_points) != 1:
        return None
    return fcurve.keyframe_points[0]


def set_value(strip, value):
    point = value_point(strip)
    if point is None:
        fcurve = influence_curve(strip)
        if fcurve is None:
            strip.influence = value
            return
        for key in fcurve.keyframe_points:
            key.co_ui = (key.co[0], value)
        return
    point.co_ui = (point.co[0], value)


def enable_influence(strip):
    if not strip.use_animated_influence:
        strip.use_animated_influence = True
    fcurve = influence_curve(strip)
    if fcurve is None:
        return
    fcurve.mute = False
    for point in fcurve.keyframe_points:
        point.interpolation = 'CONSTANT'


def strip_problem(strip):
    if strip.action is None:
        return "没有动作"
    if strip.action_slot is None:
        return "动作里没有这个骨架的槽位"
    if not strip.use_animated_influence or influence_curve(strip) is None:
        return "动画影响值没开，行的值不生效"
    return ""


def fit_strip_to_action(strip):
    start, end = strip.action.frame_range
    if end <= start:
        end = start + 1.0
    strip.action_frame_end = max(end, strip.action_frame_start + 1.0)
    strip.action_frame_start = start
    strip.action_frame_end = end


def unique_label(rig, label):
    taken = {track.name for track in rig.animation_data.nla_tracks}
    candidate = label
    number = 0
    while candidate in taken:
        number += 1
        candidate = "%s.%03d" % (label, number)
    return candidate


def create_row(rig, action, label, blend_type, influence=0.0):
    if rig.animation_data is None:
        rig.animation_data_create()
    track = rig.animation_data.nla_tracks.new()
    track.name = unique_label(rig, label)
    try:
        strip = track.strips.new(MARKER + track.name, int(action.frame_range[0]), action)
    except RuntimeError:
        rig.animation_data.nla_tracks.remove(track)
        raise
    strip.extrapolation = 'HOLD'
    strip.blend_type = blend_type
    assign_slot(rig, strip)
    enable_influence(strip)
    set_value(strip, influence)
    return track


def remove_row(rig, track):
    strip = track.strips[0]
    previous = channel_keys(strip.action, strip.action_slot)
    rig.animation_data.nla_tracks.remove(track)
    reset_channels(rig, previous - covered_channel_keys(rig))


def switch_action(rig, track, action):
    strip = track.strips[0]
    previous = channel_keys(strip.action, strip.action_slot)
    strip.action = action
    assign_slot(rig, strip)
    fit_strip_to_action(strip)
    reset_channels(rig, previous - covered_channel_keys(rig))


def localize_action(track):
    strip = track.strips[0]
    action = strip.action
    if action is None or action.library is None:
        return None
    return action.make_local()


def clear_values(rig):
    for _index, track in iter_rows(rig, local_only=True):
        set_value(track.strips[0], 0.0)


def repair_rows(rig):
    repaired = 0
    for _index, track in iter_rows(rig, local_only=True):
        strip = track.strips[0]
        if strip_problem(strip):
            assign_slot(rig, strip)
            enable_influence(strip)
            repaired += 1
    return repaired


def snapshot_row(track):
    strip = track.strips[0]
    slot = strip.action_slot
    curves = []
    for fcurve in strip.fcurves:
        points = [(point.co[0], point.co[1], point.interpolation) for point in fcurve.keyframe_points]
        curves.append((fcurve.data_path, fcurve.mute, points))
    return {
        "label": track.name,
        "strip_name": strip.name,
        "action": strip.action,
        "slot": slot.identifier if slot is not None else "",
        "blend_type": strip.blend_type,
        "extrapolation": strip.extrapolation,
        "influence": strip.influence,
        "animated_influence": strip.use_animated_influence,
        "frame_start": strip.frame_start,
        "action_start": strip.action_frame_start,
        "action_end": strip.action_frame_end,
        "mute": track.mute,
        "curves": curves,
    }


def restore_row(rig, data):
    action = data["action"]
    track = rig.animation_data.nla_tracks.new()
    track.name = data["label"]
    track.mute = data["mute"]
    strip = track.strips.new(data["strip_name"], int(data["frame_start"]), action)
    strip.extrapolation = data["extrapolation"]
    strip.blend_type = data["blend_type"]
    for slot in action.slots:
        if slot.identifier == data["slot"]:
            strip.action_slot = slot
    strip.action_frame_end = max(data["action_end"], strip.action_frame_start + 1.0)
    strip.action_frame_start = data["action_start"]
    strip.action_frame_end = data["action_end"]
    if data["animated_influence"]:
        strip.use_animated_influence = True
        for fcurve in strip.fcurves:
            saved = next((item for item in data["curves"] if item[0] == fcurve.data_path), None)
            if saved is None:
                continue
            fcurve.mute = saved[1]
            fcurve.keyframe_points.clear()
            fcurve.keyframe_points.add(len(saved[2]))
            for point, (frame, value, interpolation) in zip(fcurve.keyframe_points, saved[2]):
                point.co = (frame, value)
                point.interpolation = interpolation
            fcurve.update()
    if influence_curve(strip) is None:
        strip.influence = data["influence"]
    return track


def duplicate_row(rig, track):
    strip = track.strips[0]
    point = value_point(strip)
    value = point.co[1] if point is not None else strip.influence
    copy = create_row(rig, strip.action, track.name, strip.blend_type, value)
    copy_strip = copy.strips[0]
    copy_strip.extrapolation = strip.extrapolation
    if strip.action_slot is not None and copy_strip.action_slot != strip.action_slot:
        copy_strip.action_slot = strip.action_slot
    return copy


def reorder_rows(rig, track, direction):
    ordered = [row_track for _index, row_track in iter_rows(rig, local_only=True)]
    position = ordered.index(track)
    target = position - 1 if direction == 'UP' else position + 1
    if not 0 <= target < len(ordered):
        return None
    snapshots = [snapshot_row(row_track) for row_track in ordered]
    snapshots[position], snapshots[target] = snapshots[target], snapshots[position]
    moved_label = snapshots[target]["label"]
    for row_track in ordered:
        rig.animation_data.nla_tracks.remove(row_track)
    restored = [restore_row(rig, data) for data in snapshots]
    for row_track in restored:
        if row_track.name == moved_label:
            return row_track
    return None
