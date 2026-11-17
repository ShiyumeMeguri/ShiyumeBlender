"""骨骼形态键行的唯一真源：行是骨架物体上 shiyume_bone_shape_keys.rows 里的句柄（行名加它对应的 NLA 轨道名），数据全在那条轨道里——动作、混合方式、槽位读写条带本身。行的值是条带上唯一的关键帧（编辑它 Blender 原生立刻重算姿势；静音或取消静音后要让条带重新指一次槽位，依赖图才会重建动画到骨骼的关系，不然骨骼矩阵不跟着动）：绑 0→1 增量动作（每条曲线恰好两个线性关键帧，帧 0 是静止、帧 1 是满值，线性外推）的行用动画时间当值，姿势按线性外推，所以能像形态键一样把滑块范围拉到负数或大于 1（-10 到 10）；绑其他动作（比如单关键帧姿势）的行用动画影响值当值，只能在 0 到 1。值只经句柄的 value 属性改：它夹在行自己的 slider_min 与 slider_max（默认 0 到 1）里，值为 0 的静态行把轨道静音（静音轨道不求值，零值行每帧零成本、与行数无关），值不为 0 就取消静音，并把只有这一行覆盖的骨骼通道复位。库覆盖文件里从源文件继承来的行是只读的，要改就复制成本地行。"""

MARKER = "BSK "

INFLUENCE_PATH = "influence"
TIME_PATH = "strip_time"
ABSOLUTE_LOW = -10.0
ABSOLUTE_HIGH = 10.0
SLIDER_TOLERANCE = 0.001
SLIDER_SLACK = 1e-6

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


def settings_of(rig):
    return rig.shiyume_bone_shape_keys


def is_row_track(track):
    return len(track.strips) == 1 and track.strips[0].name.startswith(MARKER)


def track_of(rig, row):
    animation_data = rig.animation_data
    if animation_data is None:
        return None
    return animation_data.nla_tracks.get(row.track)


def iter_rows(rig, local_only=False):
    for index, row in enumerate(settings_of(rig).rows):
        track = track_of(rig, row)
        if track is None or not is_row_track(track):
            continue
        if local_only and track.is_override_data:
            continue
        yield index, row, track


def active_row(rig):
    settings = settings_of(rig)
    index = settings.active_index
    if not 0 <= index < len(settings.rows):
        return None
    row = settings.rows[index]
    track = track_of(rig, row)
    if track is None or not is_row_track(track):
        return None
    return row, track


def select_row(rig, row):
    settings = settings_of(rig)
    for index, candidate in enumerate(settings.rows):
        if candidate == row:
            settings.active_index = index
            return


def category_of(action):
    if action is None:
        return ""
    head, separator, _rest = action.name.partition("_")
    if separator:
        return head
    return ""


def is_delta_action(action):
    if action is None:
        return False
    found = False
    for layer in action.layers:
        for action_strip in layer.strips:
            for channelbag in action_strip.channelbags:
                for fcurve in channelbag.fcurves:
                    points = fcurve.keyframe_points
                    if len(points) != 2 or fcurve.extrapolation != 'LINEAR':
                        return False
                    if points[0].co[0] != 0.0 or points[1].co[0] != 1.0 or points[0].interpolation != 'LINEAR':
                        return False
                    found = True
    return found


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


def value_curve(strip):
    path = TIME_PATH if strip.use_animated_time else INFLUENCE_PATH
    for fcurve in strip.fcurves:
        if fcurve.data_path == path:
            return fcurve
    return None


def value_point(strip):
    fcurve = value_curve(strip)
    if fcurve is None or fcurve.mute or len(fcurve.keyframe_points) != 1:
        return None
    return fcurve.keyframe_points[0]


def read_value(track):
    strip = track.strips[0]
    point = value_point(strip)
    if point is not None:
        return point.co[1]
    return strip.strip_time if strip.use_animated_time else strip.influence


def configure_value(strip, time_mode, value):
    if strip.use_animated_influence == time_mode:
        strip.use_animated_influence = not time_mode
    if strip.use_animated_time != time_mode:
        strip.use_animated_time = time_mode
    active_path = TIME_PATH if time_mode else INFLUENCE_PATH
    active = None
    for fcurve in strip.fcurves:
        if fcurve.data_path == active_path:
            active = fcurve
        else:
            fcurve.mute = True
    if active is None:
        return
    active.mute = False
    if len(active.keyframe_points) == 0:
        active.keyframe_points.insert(strip.frame_start, value)
    for point in active.keyframe_points:
        point.interpolation = 'CONSTANT'
    if len(active.keyframe_points) == 1:
        point = active.keyframe_points[0]
        point.co_ui = (point.co[0], value)


def mode_matches(strip):
    if strip.action is None:
        return True
    time_mode = is_delta_action(strip.action)
    if strip.use_animated_time != time_mode or strip.use_animated_influence == time_mode:
        return False
    return value_curve(strip) is not None


def absolute_range(strip):
    if strip.use_animated_time:
        return ABSOLUTE_LOW, ABSOLUTE_HIGH
    return 0.0, 1.0


def value_range(row, strip):
    absolute_low, absolute_high = absolute_range(strip)
    return max(row.slider_min, absolute_low), min(row.slider_max, absolute_high)


def refresh_relations(strip):
    if strip.action_slot is not None:
        strip.action_slot = strip.action_slot
    elif strip.action is not None:
        strip.action = strip.action


def apply_value(rig, track, value):
    strip = track.strips[0]
    point = value_point(strip)
    if point is None or track.is_override_data:
        return False
    low, high = absolute_range(strip)
    value = min(max(value, low), high)
    if value != 0.0:
        if track.mute:
            track.mute = False
            refresh_relations(strip)
        point.co_ui = (point.co[0], value)
        return True
    if track.mute and point.co[1] == 0.0:
        return True
    previous = channel_keys(strip.action, strip.action_slot)
    point.co_ui = (point.co[0], 0.0)
    track.mute = True
    refresh_relations(strip)
    reset_channels(rig, previous - covered_channel_keys(rig))
    return True


def get_row_value(row):
    track = track_of(row.id_data, row)
    if track is None:
        return 0.0
    return read_value(track)


def set_row_value(row, value):
    rig = row.id_data
    track = track_of(rig, row)
    if track is None:
        return
    low, high = value_range(row, track.strips[0])
    apply_value(rig, track, min(max(value, low), high))


def clamp_row(row):
    set_row_value(row, get_row_value(row))


def slider_min_changed(row, _context):
    limit = row.slider_max - SLIDER_TOLERANCE
    if row.slider_min > limit + SLIDER_SLACK:
        row.slider_min = limit
    clamp_row(row)


def slider_max_changed(row, _context):
    limit = row.slider_min + SLIDER_TOLERANCE
    if row.slider_max < limit - SLIDER_SLACK:
        row.slider_max = limit
    clamp_row(row)


def set_slider_range(row, low, high):
    if low >= row.slider_max - SLIDER_TOLERANCE:
        row.slider_max = high
        row.slider_min = low
    else:
        row.slider_min = low
        row.slider_max = high


def unique_label(rig, label, ignore=None):
    taken = set()
    if rig.animation_data is not None:
        taken = {track.name for track in rig.animation_data.nla_tracks if track != ignore}
    candidate = label
    number = 0
    while candidate in taken:
        number += 1
        candidate = "%s.%03d" % (label, number)
    return candidate


def rename_row(row, _context):
    rig = row.id_data
    track = track_of(rig, row)
    if track is None or track.name == row.name:
        return
    track.name = unique_label(rig, row.name, ignore=track)
    track.strips[0].name = MARKER + track.name
    row.track = track.name
    if row.name != track.name:
        row.name = track.name


def strip_problem(strip):
    if strip.action is None:
        return "没有动作"
    if strip.action_slot is None:
        return "动作里没有这个骨架的槽位"
    if not mode_matches(strip):
        return "值的求值方式和动作类型不符，行的值不生效"
    return ""


def fit_strip_to_action(strip):
    start, end = strip.action.frame_range
    if end <= start:
        end = start + 1.0
    strip.action_frame_end = max(end, strip.action_frame_start + 1.0)
    strip.action_frame_start = start
    strip.action_frame_end = end


def create_row(rig, action, label, blend_type, value=0.0, low=0.0, high=1.0):
    if rig.animation_data is None:
        rig.animation_data_create()
    name = unique_label(rig, label)
    track = rig.animation_data.nla_tracks.new()
    track.name = name
    try:
        strip = track.strips.new(MARKER + track.name, int(action.frame_range[0]), action)
    except RuntimeError:
        rig.animation_data.nla_tracks.remove(track)
        raise
    strip.extrapolation = 'HOLD'
    strip.blend_type = blend_type
    assign_slot(rig, strip)
    time_mode = is_delta_action(action)
    absolute_low, absolute_high = (ABSOLUTE_LOW, ABSOLUTE_HIGH) if time_mode else (0.0, 1.0)
    value = min(max(value, max(low, absolute_low)), min(high, absolute_high))
    configure_value(strip, time_mode, value)
    track.mute = value == 0.0
    row = settings_of(rig).rows.add()
    row.track = track.name
    row.name = track.name
    set_slider_range(row, low, high)
    return row, track


def remove_row(rig, index):
    settings = settings_of(rig)
    row = settings.rows[index]
    track = track_of(rig, row)
    if track is not None:
        strip = track.strips[0]
        previous = set() if track.mute else channel_keys(strip.action, strip.action_slot)
        rig.animation_data.nla_tracks.remove(track)
        reset_channels(rig, previous - covered_channel_keys(rig))
    settings.rows.remove(index)


def align_mode(rig, row, track):
    strip = track.strips[0]
    if mode_matches(strip):
        return False
    point = value_point(strip)
    value = point.co[1] if point is not None else 0.0
    time_mode = is_delta_action(strip.action)
    low, high = (ABSOLUTE_LOW, ABSOLUTE_HIGH) if time_mode else (0.0, 1.0)
    configure_value(strip, time_mode, min(max(value, max(row.slider_min, low)), min(row.slider_max, high)))
    return True


def switch_action(rig, row, track, action):
    strip = track.strips[0]
    previous = set() if track.mute else channel_keys(strip.action, strip.action_slot)
    strip.action = action
    assign_slot(rig, strip)
    fit_strip_to_action(strip)
    align_mode(rig, row, track)
    reset_channels(rig, previous - covered_channel_keys(rig))
    clamp_row(row)


def localize_action(track):
    strip = track.strips[0]
    action = strip.action
    if action is None or action.library is None:
        return None
    return action.make_local()


def clear_values(rig):
    for _index, row, _track in iter_rows(rig, local_only=True):
        set_row_value(row, 0.0)


def repair_rows(rig):
    repaired = 0
    settings = settings_of(rig)
    animation_data = rig.animation_data
    if animation_data is None:
        return 0
    if rig.override_library is None:
        for index in reversed(range(len(settings.rows))):
            if track_of(rig, settings.rows[index]) is None:
                settings.rows.remove(index)
                repaired += 1
    handled = {row.track for row in settings.rows}
    for track in animation_data.nla_tracks:
        if is_row_track(track) and not track.is_override_data and track.name not in handled:
            row = settings.rows.add()
            row.track = track.name
            row.name = track.name
            repaired += 1
    for _index, row, track in iter_rows(rig, local_only=True):
        strip = track.strips[0]
        if strip.action is not None and strip.action_slot is None:
            assign_slot(rig, strip)
            repaired += 1
        if align_mode(rig, row, track):
            repaired += 1
        point = value_point(strip)
        if point is not None and track.mute != (point.co[1] == 0.0):
            apply_value(rig, track, point.co[1])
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
        "animated_time": strip.use_animated_time,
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
    strip.use_animated_influence = data["animated_influence"]
    strip.use_animated_time = data["animated_time"]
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
    if not strip.use_animated_influence and not strip.use_animated_time:
        strip.influence = data["influence"]
    return track


def duplicate_row(rig, row, track):
    strip = track.strips[0]
    point = value_point(strip)
    value = point.co[1] if point is not None else read_value(track)
    copy_row, copy = create_row(rig, strip.action, track.name, strip.blend_type, value, row.slider_min, row.slider_max)
    copy_strip = copy.strips[0]
    copy_strip.extrapolation = strip.extrapolation
    if strip.action_slot is not None and copy_strip.action_slot != strip.action_slot:
        copy_strip.action_slot = strip.action_slot
    return copy_row, copy


def reorder_rows(rig, index, direction):
    local = list(iter_rows(rig, local_only=True))
    position = next((place for place, item in enumerate(local) if item[0] == index), None)
    if position is None:
        return None
    target = position - 1 if direction == 'UP' else position + 1
    if not 0 <= target < len(local):
        return None
    snapshots = [snapshot_row(item[2]) for item in local]
    snapshots[position], snapshots[target] = snapshots[target], snapshots[position]
    for item in local:
        rig.animation_data.nla_tracks.remove(item[2])
    for data in snapshots:
        restore_row(rig, data)
    destination = local[target][0]
    settings_of(rig).rows.move(index, destination)
    return destination
