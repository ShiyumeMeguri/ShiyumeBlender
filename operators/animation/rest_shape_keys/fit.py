"""骨骼静止姿势跟随网格形态键：骨架绑定时（全部形态键处于参考键）记下每根骨骼的头尾；之后网格形态键混合一变，每根骨骼按它邻域（自身、父、子骨骼在带形态键网格上的蒙皮顶点）的加权最小二乘仿射位移场搬到新位置，等价于每个形态键各带一份骨骼增量的线性骨骼形态键。混合按 Blender 相对形态键求值（key.cc 的 BKE_key_evaluate_relative）计算；没有蒙皮的骨骼跟最近的有蒙皮祖先走，没有这样的祖先就跟层级上最近的有蒙皮后代走，没有父骨骼的根骨骼不动。写入时临时关掉骨架的 X 镜像编辑，否则写一侧会把另一侧不对称的骨骼镜像覆盖。静止姿势只能在编辑模式里写，而 object.mode_set 只认视图层的活动物体（不认 temp_override），所以落地放在计时器里，临时把骨架设为唯一选中的活动物体，写完还原，仅在物体模式或该骨架的姿态模式下进行；混合回到参考键时的静止姿势就是绑定姿势，下次离开参考键前与绑定姿势比对，变了才重录并重建绑定，参考键下对骨骼的编辑自动保留。绑定预先展开成一个稀疏线性算子（每个邻域一组仿射核），落位一次分段求和（邻域顶点连续存放，reduceat）求出全部邻域的仿射位移，编辑骨骼整批 foreach 读写；剩下的开销是 Blender 进出编辑模式本身（静止姿势在 RNA 上只读，只能经编辑模式写）。写入时进出编辑模式会重入更新回调把骨架再排进待办，计时器循环到待办清空为止，否则这次排进的骨架永远留在待办里、之后的形态键变化全被跳过。"""

import bpy
import numpy as np

_bindings = {}
_pending = set()


def settings_of(rig):
    return rig.data.shiyume_rest_shape_keys


def shape_meshes(rig):
    meshes = []
    for obj in bpy.data.objects:
        if obj.type != 'MESH':
            continue
        key = obj.data.shape_keys
        if key is None or not key.use_relative:
            continue
        if any(modifier.type == 'ARMATURE' and modifier.object == rig for modifier in obj.modifiers):
            meshes.append(obj)
    meshes.sort(key=lambda obj: obj.name)
    return meshes


def effective_blocks(mesh):
    key = mesh.data.shape_keys
    reference = key.reference_key
    return [block for block in key.key_blocks if block != reference and not block.mute and block.value != 0.0 and block.relative_key != block]


def signature(meshes):
    parts = []
    for mesh in meshes:
        for block in effective_blocks(mesh):
            parts.append("%s|%s|%s|%s|%r" % (mesh.name, block.name, block.relative_key.name, block.vertex_group, block.value))
    return "\n".join(parts)


def coordinates(block):
    values = np.empty(len(block.data) * 3, dtype=np.float32)
    block.data.foreach_get("co", values)
    return values.reshape(-1, 3).astype(np.float64)


def group_weights(mesh):
    names = {group.index: group.name for group in mesh.vertex_groups}
    indices = {}
    weights = {}
    for vertex in mesh.data.vertices:
        for element in vertex.groups:
            if element.weight > 0.0 and element.group in names:
                name = names[element.group]
                indices.setdefault(name, []).append(vertex.index)
                weights.setdefault(name, []).append(element.weight)
    return {name: (np.array(indices[name], dtype=np.int64), np.array(weights[name], dtype=np.float64)) for name in indices}


def group_mask(mesh, name):
    found = group_weights(mesh).get(name)
    if found is None:
        return None
    mask = np.zeros(len(mesh.data.vertices), dtype=np.float64)
    mask[found[0]] = found[1]
    return mask


def mesh_to_rig(rig, mesh):
    matrix = rig.matrix_world.inverted() @ mesh.matrix_world
    return np.array(matrix.to_3x3(), dtype=np.float64), np.array(matrix.translation, dtype=np.float64)


def displacement(rig, mesh):
    result = np.zeros((len(mesh.data.vertices), 3), dtype=np.float64)
    cached = {}
    for block in effective_blocks(mesh):
        for source in (block, block.relative_key):
            if source.name not in cached:
                cached[source.name] = coordinates(source)
        delta = (cached[block.name] - cached[block.relative_key.name]) * block.value
        if block.vertex_group:
            mask = group_mask(mesh, block.vertex_group)
            if mask is not None:
                delta *= mask[:, None]
        result += delta
    rotation, _translation = mesh_to_rig(rig, mesh)
    return result @ rotation.T


def nearest_weighted(bone, weighted):
    ancestor = bone
    while ancestor is not None and ancestor.name not in weighted:
        ancestor = ancestor.parent
    if ancestor is not None or bone.parent is None:
        return ancestor
    frontier = list(bone.children)
    while frontier:
        for candidate in frontier:
            if candidate.name in weighted:
                return candidate
        frontier = [child for candidate in frontier for child in candidate.children]
    return None


def neighbourhood(bone, weighted):
    anchor = nearest_weighted(bone, weighted)
    if anchor is None:
        return []
    names = [anchor.name]
    if anchor.parent is not None and anchor.parent.name in weighted:
        names.append(anchor.parent.name)
    names.extend(child.name for child in anchor.children if child.name in weighted)
    return names


def affine_frame(names, groups, positions):
    indices = np.concatenate([groups[name][0] for name in names])
    values = np.concatenate([groups[name][1] for name in names])
    unique, inverse = np.unique(indices, return_inverse=True)
    summed = np.bincount(inverse, weights=values)
    normalized = summed / summed.sum()
    center = normalized @ positions[unique]
    offsets = positions[unique] - center
    projected = offsets @ np.linalg.pinv(offsets.T @ (offsets * normalized[:, None]))
    kernel = np.concatenate([normalized[:, None], projected * normalized[:, None]], axis=1)
    return unique, kernel, center


def stored_rest(settings):
    count = len(settings.bones)
    heads = np.empty(count * 3, dtype=np.float32)
    tails = np.empty(count * 3, dtype=np.float32)
    settings.bones.foreach_get("head", heads)
    settings.bones.foreach_get("tail", tails)
    return heads.reshape(-1, 3), tails.reshape(-1, 3)


def current_rest(rig):
    bones = rig.data.bones
    heads = np.empty(len(bones) * 3, dtype=np.float32)
    tails = np.empty(len(bones) * 3, dtype=np.float32)
    bones.foreach_get("head_local", heads)
    bones.foreach_get("tail_local", tails)
    return [bone.name for bone in bones], heads.reshape(-1, 3), tails.reshape(-1, 3)


def build_binding(rig, meshes):
    positions = []
    groups = {}
    offset = 0
    for mesh in meshes:
        rotation, translation = mesh_to_rig(rig, mesh)
        positions.append(coordinates(mesh.data.shape_keys.reference_key) @ rotation.T + translation)
        for name, (indices, values) in group_weights(mesh).items():
            groups.setdefault(name, []).append((indices + offset, values))
        offset += len(mesh.data.vertices)
    positions = np.concatenate(positions) if positions else np.zeros((0, 3))
    merged = {name: (np.concatenate([part[0] for part in parts]), np.concatenate([part[1] for part in parts])) for name, parts in groups.items()}
    bones = rig.data.bones
    weighted = {bone.name for bone in bones if bone.use_deform and bone.name in merged}
    settings = settings_of(rig)
    names = [entry.name for entry in settings.bones]
    frame_ids = {}
    frame_of = np.full(len(names), -1, dtype=np.int64)
    vertex_parts = []
    kernel_parts = []
    starts = []
    centers = []
    filled = 0
    for position, name in enumerate(names):
        bone = bones.get(name)
        if bone is None:
            continue
        group_names = tuple(neighbourhood(bone, weighted))
        if not group_names:
            continue
        if group_names not in frame_ids:
            unique, kernel, center = affine_frame(group_names, merged, positions)
            frame_ids[group_names] = len(centers)
            vertex_parts.append(unique)
            kernel_parts.append(kernel)
            starts.append(filled)
            filled += len(unique)
            centers.append(center)
        frame_of[position] = frame_ids[group_names]
    heads, tails = stored_rest(settings)
    empty = not centers
    return {
        "names": names,
        "index": {name: position for position, name in enumerate(names)},
        "heads": heads.astype(np.float64),
        "tails": tails.astype(np.float64),
        "frame_of": frame_of,
        "centers": np.zeros((0, 3)) if empty else np.array(centers),
        "vertex": np.zeros(0, dtype=np.int64) if empty else np.concatenate(vertex_parts),
        "kernel": np.zeros((0, 4)) if empty else np.concatenate(kernel_parts),
        "starts": np.array(starts, dtype=np.int64),
    }


def binding_of(rig, meshes):
    identity = (settings_of(rig).serial, tuple((mesh.name, len(mesh.data.vertices), len(mesh.vertex_groups)) for mesh in meshes))
    pointer = rig.data.as_pointer()
    cached = _bindings.get(pointer)
    if cached is None or cached[0] != identity:
        cached = (identity, build_binding(rig, meshes))
        _bindings[pointer] = cached
    return cached[1]


def targets(rig, meshes):
    binding = binding_of(rig, meshes)
    heads = binding["heads"].copy()
    tails = binding["tails"].copy()
    frame_count = len(binding["centers"])
    if frame_count == 0:
        return binding, heads, tails
    displacements = np.concatenate([displacement(rig, mesh) for mesh in meshes])
    moved = displacements[binding["vertex"]]
    product = (moved[:, :, None] * binding["kernel"][:, None, :]).reshape(len(moved), 12)
    affine = np.add.reduceat(product, binding["starts"], axis=0).reshape(frame_count, 3, 4)
    bound = binding["frame_of"] >= 0
    frames = binding["frame_of"][bound]
    for points in (heads, tails):
        local = points[bound] - binding["centers"][frames]
        points[bound] += affine[frames, :, 0] + np.einsum("bij,bj->bi", affine[frames, :, 1:], local)
    return binding, heads, tails


def capture(rig):
    settings = settings_of(rig)
    names, heads, tails = current_rest(rig)
    if [entry.name for entry in settings.bones] == names:
        stored_heads, stored_tails = stored_rest(settings)
        if np.array_equal(stored_heads, heads) and np.array_equal(stored_tails, tails):
            return
    settings.bones.clear()
    for name in names:
        settings.bones.add().name = name
    settings.bones.foreach_set("head", heads.ravel())
    settings.bones.foreach_set("tail", tails.ravel())
    settings.serial += 1


def is_editable(rig):
    return rig.data.library is None and rig.override_library is None and rig.library is None


def can_write(rig):
    if not is_editable(rig) or rig.mode not in {'OBJECT', 'POSE'}:
        return False
    context = bpy.context
    view_layer = context.view_layer
    if rig.name not in view_layer.objects or not rig.visible_get():
        return False
    return context.mode == 'OBJECT' or (context.mode == 'POSE' and view_layer.objects.active == rig)


def write_rest(rig, binding, heads, tails):
    view_layer = bpy.context.view_layer
    previous_active = view_layer.objects.active
    previous_selection = [obj for obj in view_layer.objects if obj.select_get()]
    previous_mode = rig.mode
    for obj in previous_selection:
        obj.select_set(False)
    rig.select_set(True)
    view_layer.objects.active = rig
    mirror = rig.data.use_mirror_x
    rig.data.use_mirror_x = False
    bpy.ops.object.mode_set(mode='EDIT')
    edit_bones = rig.data.edit_bones
    count = len(edit_bones)
    edit_heads = np.empty(count * 3, dtype=np.float32)
    edit_tails = np.empty(count * 3, dtype=np.float32)
    edit_bones.foreach_get("head", edit_heads)
    edit_bones.foreach_get("tail", edit_tails)
    edit_heads = edit_heads.reshape(-1, 3)
    edit_tails = edit_tails.reshape(-1, 3)
    index = binding["index"]
    source = np.array([index.get(bone.name, -1) for bone in edit_bones], dtype=np.int64)
    known = source >= 0
    edit_heads[known] = heads[source[known]]
    edit_tails[known] = tails[source[known]]
    position_of = {bone.name: position for position, bone in enumerate(edit_bones)}
    for position, bone in enumerate(edit_bones):
        if bone.use_connect and bone.parent is not None:
            edit_heads[position] = edit_tails[position_of[bone.parent.name]]
    edit_bones.foreach_set("head", edit_heads.ravel())
    edit_bones.foreach_set("tail", edit_tails.ravel())
    bpy.ops.object.mode_set(mode=previous_mode)
    rig.data.use_mirror_x = mirror
    rig.select_set(False)
    for obj in previous_selection:
        obj.select_set(True)
    view_layer.objects.active = previous_active


def refresh(rig):
    settings = settings_of(rig)
    if not settings.bound:
        return True
    meshes = shape_meshes(rig)
    current = signature(meshes)
    if current == settings.applied:
        return True
    if not can_write(rig):
        return False
    if settings.applied_reference:
        capture(rig)
    write_rest(rig, *targets(rig, meshes))
    settings.applied = current
    settings.applied_reference = current == ""
    return True


def bind(rig):
    meshes = shape_meshes(rig)
    if signature(meshes) != "":
        return "形态键混合不在参考键上：把参考键以外的形态键全部归零或静音再绑定"
    capture(rig)
    settings = settings_of(rig)
    settings.bound = True
    settings.applied = ""
    settings.applied_reference = True
    return ""


def unbind(rig):
    settings = settings_of(rig)
    if settings.applied != "":
        if not can_write(rig):
            return "骨架现在不能进编辑模式（只在物体或姿态模式下解绑）"
        binding = binding_of(rig, shape_meshes(rig))
        write_rest(rig, binding, binding["heads"], binding["tails"])
    settings.bound = False
    settings.bones.clear()
    settings.applied = ""
    settings.applied_reference = True
    _bindings.pop(rig.data.as_pointer(), None)
    return ""


def run_pending():
    while _pending:
        rig = bpy.data.objects.get(_pending.pop())
        if rig is not None and rig.type == 'ARMATURE':
            refresh(rig)
    return None


@bpy.app.handlers.persistent
def on_update(scene, _depsgraph=None):
    for obj in scene.objects:
        if obj.type != 'ARMATURE':
            continue
        settings = settings_of(obj)
        if not settings.bound or signature(shape_meshes(obj)) == settings.applied:
            continue
        _pending.add(obj.name)
        if not bpy.app.timers.is_registered(run_pending):
            bpy.app.timers.register(run_pending, first_interval=0.0)


def register():
    bpy.app.handlers.depsgraph_update_post.append(on_update)
    bpy.app.handlers.frame_change_post.append(on_update)


def unregister():
    for handlers in (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.frame_change_post):
        if on_update in handlers:
            handlers.remove(on_update)
    if bpy.app.timers.is_registered(run_pending):
        bpy.app.timers.unregister(run_pending)
    _pending.clear()
    _bindings.clear()
