"""把骨架静止姿势烘焙到当前网格形态键混合对应的体型上：每根骨骼按它邻域（自身、父、子骨骼在带形态键网格上的蒙皮顶点）的加权最小二乘仿射位移场搬到新位置。位移取「当前混合」减「上次烘焙时的混合」（存在骨架数据上，没烘焙过就是参考键），所以可以连续烘焙到不同体型而不叠加。混合按 Blender 相对形态键求值（key.cc 的 BKE_key_evaluate_relative）计算；没有蒙皮的骨骼跟最近的有蒙皮祖先走，没有这样的祖先就跟层级上最近的有蒙皮后代走，没有父骨骼的根骨骼不动。静止姿势在 RNA 上只读，只能在编辑模式里写，而 object.mode_set 只认视图层的活动物体，所以写入时临时把骨架设为唯一选中的活动物体并关掉 X 镜像编辑（否则写一侧会把另一侧不对称的骨骼镜像覆盖），写完全部还原。"""

import bpy
import numpy as np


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


def current_mix(mesh):
    key = mesh.data.shape_keys
    return {block.name: block.value for block in key.key_blocks if block != key.reference_key and not block.mute and block.value != 0.0}


def baked_mix(rig, mesh):
    return {entry.key: entry.value for entry in settings_of(rig).baked if entry.mesh == mesh.name}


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


def mix_offsets(mesh, mix, groups):
    blocks = mesh.data.shape_keys.key_blocks
    result = np.zeros((len(mesh.data.vertices), 3), dtype=np.float64)
    for name, value in mix.items():
        block = blocks.get(name)
        if block is None or block.relative_key == block:
            continue
        delta = (coordinates(block) - coordinates(block.relative_key)) * value
        if block.vertex_group in groups:
            mask = np.zeros(len(mesh.data.vertices), dtype=np.float64)
            indices, values = groups[block.vertex_group]
            mask[indices] = values
            delta *= mask[:, None]
        result += delta
    return result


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
        return ()
    names = [anchor.name]
    if anchor.parent is not None and anchor.parent.name in weighted:
        names.append(anchor.parent.name)
    names.extend(child.name for child in anchor.children if child.name in weighted)
    return tuple(names)


def affine_motion(names, groups, positions, moves):
    indices = np.concatenate([groups[name][0] for name in names])
    values = np.concatenate([groups[name][1] for name in names])
    unique, inverse = np.unique(indices, return_inverse=True)
    normalized = np.bincount(inverse, weights=values)
    normalized /= normalized.sum()
    center = normalized @ positions[unique]
    offsets = positions[unique] - center
    moved = moves[unique]
    mean = normalized @ moved
    gradient = (moved * normalized[:, None]).T @ offsets @ np.linalg.pinv(offsets.T @ (offsets * normalized[:, None]))
    return mean, gradient, center


def placement(rig, meshes):
    positions = []
    moves = []
    groups = {}
    offset = 0
    for mesh in meshes:
        matrix = rig.matrix_world.inverted() @ mesh.matrix_world
        rotation = np.array(matrix.to_3x3(), dtype=np.float64)
        translation = np.array(matrix.translation, dtype=np.float64)
        weights = group_weights(mesh)
        before = mix_offsets(mesh, baked_mix(rig, mesh), weights)
        after = mix_offsets(mesh, current_mix(mesh), weights)
        positions.append((coordinates(mesh.data.shape_keys.reference_key) + before) @ rotation.T + translation)
        moves.append((after - before) @ rotation.T)
        for name, (indices, values) in weights.items():
            groups.setdefault(name, []).append((indices + offset, values))
        offset += len(mesh.data.vertices)
    positions = np.concatenate(positions)
    moves = np.concatenate(moves)
    merged = {name: (np.concatenate([part[0] for part in parts]), np.concatenate([part[1] for part in parts])) for name, parts in groups.items()}
    bones = rig.data.bones
    weighted = {bone.name for bone in bones if bone.use_deform and bone.name in merged}
    motions = {}
    result = {}
    for bone in bones:
        names = neighbourhood(bone, weighted)
        if not names:
            continue
        if names not in motions:
            motions[names] = affine_motion(names, merged, positions, moves)
        mean, gradient, center = motions[names]
        head = np.array(bone.head_local, dtype=np.float64)
        tail = np.array(bone.tail_local, dtype=np.float64)
        result[bone.name] = (head + mean + gradient @ (head - center), tail + mean + gradient @ (tail - center))
    return result


def is_editable(rig):
    return (rig is not None and rig.library is None and rig.override_library is None
            and rig.data.library is None and rig.data.override_library is None)


def can_prepare_rest(rig):
    # The object must be local. Its rest Armature may be linked/RuriLinkSync
    # override, but Bake creates a private copy instead of changing the source.
    if rig is None or rig.type != 'ARMATURE' or rig.library is not None or rig.override_library is not None:
        return False
    data = rig.data
    override = data.override_library
    ref = override.reference if override else data
    return bool(ref is not None and not ref.is_missing and not data.is_missing and len(data.bones))


def has_sync_binding(rig):
    return ('shiyume_bound_source' in rig.keys() or 'shiyume_bound_name' in rig.keys()
            or 'shiyume_source_file' in rig.data.keys() or 'shiyume_source_name' in rig.data.keys())


def needs_private_rest(rig):
    return not is_editable(rig) or has_sync_binding(rig) or rig.data.users > 1


def private_rest(rig):
    if not needs_private_rest(rig):
        return False
    # Blender copies an override's override state too. Localize the COPY,
    # not the original; changing mode on the plain copy otherwise fails.
    original = rig.data
    local = original.copy()
    if local.library is not None or local.override_library is not None:
        local = local.make_local()
    if local.library is not None or local.override_library is not None or len(local.bones) != len(original.bones):
        raise RuntimeError("无法复制出独立本地骨架，原骨架未改动")
    # Character-specific rest fitting must never become a pending shared-data
    # push. Keep body/cloth links untouched and forget only this rig's identity.
    for key in ('shiyume_source_file', 'shiyume_source_name'):
        if key in local.keys():
            del local[key]
    mode = rig.mode
    if mode == 'POSE':
        bpy.ops.object.mode_set(mode='OBJECT')
    try:
        rig.data = local
        local.name = rig.name
        for key in ('shiyume_bound_source', 'shiyume_bound_name'):
            if key in rig.keys():
                del rig[key]
    finally:
        if mode == 'POSE' and rig.mode != mode:
            bpy.ops.object.mode_set(mode=mode)
    return True


def can_write(rig):
    if not can_prepare_rest(rig) or rig.mode not in {'OBJECT', 'POSE'}:
        return False
    context = bpy.context
    view_layer = context.view_layer
    if rig.name not in view_layer.objects or not rig.visible_get():
        return False
    return context.mode == 'OBJECT' or (context.mode == 'POSE' and view_layer.objects.active == rig)


def write_rest(rig, targets):
    view_layer = bpy.context.view_layer
    previous_active = view_layer.objects.active
    previous_selection = [obj for obj in view_layer.objects if obj.select_get()]
    previous_mode = rig.mode
    mirror = rig.data.use_mirror_x
    try:
        for obj in previous_selection:
            obj.select_set(False)
        rig.select_set(True)
        view_layer.objects.active = rig
        rig.data.use_mirror_x = False
        result = bpy.ops.object.mode_set(mode='EDIT')
        if 'FINISHED' not in result or rig.mode != 'EDIT':
            raise RuntimeError("骨架无法进入 Edit Mode")
        edit_bones = rig.data.edit_bones
        for name, (head, tail) in targets.items():
            bone = edit_bones.get(name)
            if bone is not None:
                bone.head = head
                bone.tail = tail
        for bone in edit_bones:
            if bone.use_connect and bone.parent is not None:
                bone.head = bone.parent.tail
    finally:
        if rig.mode != previous_mode:
            bpy.ops.object.mode_set(mode=previous_mode)
        rig.data.use_mirror_x = mirror
        if previous_mode == 'OBJECT':
            rig.select_set(False)
            for obj in previous_selection:
                obj.select_set(True)
            view_layer.objects.active = previous_active

def bake(rig):
    if not can_write(rig):
        return "骨架现在不能进编辑模式：在物体模式或该骨架的姿态模式下烘焙，骨架要可见且是本地数据"
    meshes = shape_meshes(rig)
    if not meshes:
        return "没有被这副骨架变形且带相对形态键的网格"
    # Compute before copying, so validation errors leave the original intact.
    try:
        targets = placement(rig, meshes)
        private_rest(rig)
        write_rest(rig, targets)
    except RuntimeError as error:
        return str(error)
    baked = settings_of(rig).baked
    baked.clear()
    for mesh in meshes:
        for name, value in current_mix(mesh).items():
            entry = baked.add()
            entry.mesh = mesh.name
            entry.key = name
            entry.value = value
    return ""
