"""骨骼形态键的全部算子：加行、删行、挪行、换动作、局部化、复制、清零、修复与资源库清单维护；行的读写都走 rows，资源库读写都走 library。"""

import os

import bpy

from . import library
from . import rows
from .settings import BLEND_TYPES

_picker_records = []
_picker_items = []
_library_items = []
_category_items = []


def current_rig(context):
    return rows.rig_of(context.object)


def has_rig(context):
    return current_rig(context) is not None


def has_row(context):
    rig = current_rig(context)
    return rig is not None and rows.active_row(rig) is not None


def has_local_row(context):
    rig = current_rig(context)
    if rig is None:
        return False
    active = rows.active_row(rig)
    return active is not None and not active[1].is_override_data


def stored_path(filepath):
    if bpy.data.is_saved:
        try:
            return bpy.path.relpath(filepath)
        except ValueError:
            return filepath
    return filepath


def library_at(rig, identifier):
    if rig is None or not identifier.isdigit():
        return None
    libraries = rig.shiyume_bone_shape_keys.libraries
    index = int(identifier)
    if index >= len(libraries):
        return None
    return libraries[index]


def used_actions(rig):
    return {track.strips[0].action for _index, _row, track in rows.iter_rows(rig)}


def picker_records(rig, mode):
    used = used_actions(rig) if mode == 'ADD' else set()
    records = []
    ordered = sorted(bpy.data.actions, key=lambda action: (action.library is not None, action.name))
    for action in ordered:
        if action not in used:
            records.append(("file", action))
    for position, entry in enumerate(rig.shiyume_bone_shape_keys.libraries):
        path = library.absolute_path(entry.filepath)
        for name in library.action_names(entry.filepath):
            if library.find_linked_action(path, name) is None:
                records.append(("library", position, name))
    return records


def picker_items(self, context):
    global _picker_records
    global _picker_items
    rig = current_rig(context)
    records = picker_records(rig, self.mode) if rig is not None else []
    items = []
    for index, record in enumerate(records):
        if record[0] == "file":
            action = record[1]
            if action.library is not None:
                items.append((str(index), action.name, "链接的动作：" + action.library.filepath, 'LINKED', index))
            else:
                items.append((str(index), action.name, "内部动作", 'ACTION', index))
        else:
            entry = rig.shiyume_bone_shape_keys.libraries[record[1]]
            items.append((str(index), record[2], "资源库：" + entry.name, 'ASSET_MANAGER', index))
    if not items:
        items.append(('NONE', "(没有可选的动作)", ""))
    _picker_records = records
    _picker_items = items
    return items


class SHIYUME_OT_BoneShapeKeysPick(bpy.types.Operator):
    """从本文件的动作和已登记资源库的动作里搜一个：新增一行，或给当前行换动作；资源库里的动作按名字链接进来"""
    bl_idname = "shiyume.bone_shape_keys_pick"
    bl_label = "Pick Action"
    bl_options = {'REGISTER', 'UNDO'}
    bl_property = "candidate"

    mode: bpy.props.EnumProperty(
        name="Mode",
        items=(('ADD', "Add", "新增一行"), ('SWITCH', "Switch", "给当前行换动作")),
        default='ADD',
        options={'HIDDEN', 'SKIP_SAVE'},
    )
    candidate: bpy.props.EnumProperty(name="Action", items=picker_items)

    @classmethod
    def poll(cls, context):
        return has_rig(context)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        rig = current_rig(context)
        records = picker_records(rig, self.mode)
        if not self.candidate.isdigit() or int(self.candidate) >= len(records):
            return {'CANCELLED'}
        record = records[int(self.candidate)]
        blend_type = 'COMBINE'
        if record[0] == "file":
            action = record[1]
        else:
            entry = rig.shiyume_bone_shape_keys.libraries[record[1]]
            brought = library.bring_actions(entry.filepath, [record[2]], True)
            if not brought:
                self.report({'ERROR'}, "资源库里读不到动作 " + record[2])
                return {'CANCELLED'}
            action = brought[0]
            blend_type = entry.blend_type
        if self.mode == 'ADD':
            row, _track = rows.create_row(rig, action, action.name, blend_type)
            rows.select_row(rig, row)
            return {'FINISHED'}
        active = rows.active_row(rig)
        if active is None:
            self.report({'WARNING'}, "没有选中的行")
            return {'CANCELLED'}
        rows.switch_action(rig, active[0], active[1], action)
        return {'FINISHED'}


def library_choices(self, context):
    global _library_items
    rig = current_rig(context)
    items = []
    if rig is not None:
        for index, entry in enumerate(rig.shiyume_bone_shape_keys.libraries):
            items.append((str(index), entry.name, entry.filepath))
    if not items:
        items.append(('NONE', "(没有登记资源库)", ""))
    _library_items = items
    return items


def category_choices(self, context):
    global _category_items
    items = [('ALL', "All", "不按分类过滤")]
    entry = library_at(current_rig(context), self.library)
    if entry is not None:
        counts = library.category_counts(library.action_names(entry.filepath))
        for category in sorted(counts):
            label = "Uncategorized" if category == library.UNCATEGORIZED else category
            items.append((category, "%s (%d)" % (label, counts[category]), ""))
    _category_items = items
    return items


def matching_names(entry, category, text_filter):
    needle = text_filter.lower()
    names = []
    for name in library.action_names(entry.filepath):
        if category != 'ALL' and library.category_of_name(name) != category:
            continue
        if needle and needle not in name.lower():
            continue
        names.append(name)
    return names


class SHIYUME_OT_BoneShapeKeysAddFromLibrary(bpy.types.Operator):
    """按分类成批从资源库加行：动作默认链接进当前文件，也可以追加成内部动作"""
    bl_idname = "shiyume.bone_shape_keys_add_from_library"
    bl_label = "Add From Library"
    bl_options = {'REGISTER', 'UNDO'}

    library: bpy.props.EnumProperty(name="Library", items=library_choices)
    category: bpy.props.EnumProperty(name="Category", items=category_choices)
    text_filter: bpy.props.StringProperty(name="Filter", description="动作名里包含这段文字才加（不分大小写）")
    mode: bpy.props.EnumProperty(
        name="Reference",
        items=(
            ('LINK', "Link", "动作留在资源库里，当前文件只引用它"),
            ('APPEND', "Internal", "把动作复制进当前文件，变成内部动作"),
        ),
        default='LINK',
    )
    blend_type: bpy.props.EnumProperty(
        name="Blend",
        items=(('LIBRARY', "Library Default", "用资源库登记的默认混合方式"),) + BLEND_TYPES,
        default='LIBRARY',
    )

    @classmethod
    def poll(cls, context):
        return has_rig(context)

    def invoke(self, context, event):
        rig = current_rig(context)
        if not rig.shiyume_bone_shape_keys.libraries:
            self.report({'WARNING'}, "先在 Libraries 里登记资源库")
            return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self, width=380)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "library")
        layout.prop(self, "category")
        layout.prop(self, "text_filter")
        layout.prop(self, "mode", expand=True)
        layout.prop(self, "blend_type")
        entry = library_at(current_rig(context), self.library)
        if entry is not None:
            layout.label(text="%d 个动作" % len(matching_names(entry, self.category, self.text_filter)))

    def execute(self, context):
        rig = current_rig(context)
        entry = library_at(rig, self.library)
        if entry is None:
            return {'CANCELLED'}
        names = matching_names(entry, self.category, self.text_filter)
        actions = library.bring_actions(entry.filepath, names, self.mode == 'LINK')
        used = used_actions(rig)
        blend_type = entry.blend_type if self.blend_type == 'LIBRARY' else self.blend_type
        last = None
        count = 0
        for action in actions:
            if action in used:
                continue
            last, _track = rows.create_row(rig, action, action.name, blend_type)
            count += 1
        if last is not None:
            rows.select_row(rig, last)
        self.report({'INFO'}, "新增 %d 行" % count)
        return {'FINISHED'}


class SHIYUME_OT_BoneShapeKeysRowRemove(bpy.types.Operator):
    """删除当前行：拆掉它的轨道，并把只有它覆盖的骨骼通道复位到默认值"""
    bl_idname = "shiyume.bone_shape_keys_row_remove"
    bl_label = "Remove Row"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return has_local_row(context)

    def execute(self, context):
        rig = current_rig(context)
        settings = rig.shiyume_bone_shape_keys
        rows.remove_row(rig, settings.active_index)
        settings.active_index = max(0, min(settings.active_index - 1, len(settings.rows) - 1))
        return {'FINISHED'}


class SHIYUME_OT_BoneShapeKeysRowMove(bpy.types.Operator):
    """把当前行在行与行之间挪一位；Replace 行靠后的压住靠前的，所以顺序有意义"""
    bl_idname = "shiyume.bone_shape_keys_row_move"
    bl_label = "Move Row"
    bl_options = {'REGISTER', 'UNDO'}

    direction: bpy.props.EnumProperty(items=(('UP', "Up", ""), ('DOWN', "Down", "")), options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return has_local_row(context)

    def execute(self, context):
        rig = current_rig(context)
        settings = rig.shiyume_bone_shape_keys
        destination = rows.reorder_rows(rig, settings.active_index, self.direction)
        if destination is None:
            return {'CANCELLED'}
        settings.active_index = destination
        return {'FINISHED'}


class SHIYUME_OT_BoneShapeKeysRowDuplicate(bpy.types.Operator):
    """复制当前行成一条本地行；库覆盖文件里继承来的行只读，要调值就复制成本地行再调"""
    bl_idname = "shiyume.bone_shape_keys_row_duplicate"
    bl_label = "Duplicate Row"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return has_row(context)

    def execute(self, context):
        rig = current_rig(context)
        active = rows.active_row(rig)
        row, _track = rows.duplicate_row(rig, active[0], active[1])
        rows.select_row(rig, row)
        return {'FINISHED'}


class SHIYUME_OT_BoneShapeKeysRowLocalize(bpy.types.Operator):
    """把当前行链接的动作变成当前文件里的内部动作"""
    bl_idname = "shiyume.bone_shape_keys_row_localize"
    bl_label = "Make Action Local"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        rig = current_rig(context)
        if rig is None:
            return False
        active = rows.active_row(rig)
        if active is None or active[1].is_override_data:
            return False
        action = active[1].strips[0].action
        return action is not None and action.library is not None

    def execute(self, context):
        rig = current_rig(context)
        local = rows.localize_action(rows.active_row(rig)[1])
        if local is None:
            return {'CANCELLED'}
        return {'FINISHED'}


class SHIYUME_OT_BoneShapeKeysClearValues(bpy.types.Operator):
    """把全部本地行的值清零（同时静音轨道）"""
    bl_idname = "shiyume.bone_shape_keys_clear_values"
    bl_label = "Clear Values"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return has_rig(context)

    def execute(self, context):
        rows.clear_values(current_rig(context))
        return {'FINISHED'}


class SHIYUME_OT_BoneShapeKeysRepair(bpy.types.Operator):
    """让行句柄与 NLA 轨道对上：删掉丢了轨道的句柄、认领带标记的轨道、补槽位、重开动画影响值，并把静音状态和值对齐（零值静音、非零取消静音）"""
    bl_idname = "shiyume.bone_shape_keys_repair"
    bl_label = "Repair Rows"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return has_rig(context)

    def execute(self, context):
        count = rows.repair_rows(current_rig(context))
        self.report({'INFO'}, "修复 %d 处" % count)
        return {'FINISHED'}


class SHIYUME_OT_BoneShapeKeysLibraryAdd(bpy.types.Operator):
    """登记一个只装动作的 .blend 当资源库"""
    bl_idname = "shiyume.bone_shape_keys_library_add"
    bl_label = "Add Library"
    bl_options = {'REGISTER', 'UNDO'}

    filepath: bpy.props.StringProperty(subtype='FILE_PATH')
    filter_glob: bpy.props.StringProperty(default="*.blend", options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return has_rig(context)

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if not os.path.isfile(self.filepath):
            self.report({'ERROR'}, "文件不存在")
            return {'CANCELLED'}
        entry = current_rig(context).shiyume_bone_shape_keys.libraries.add()
        entry.name = os.path.splitext(os.path.basename(self.filepath))[0]
        entry.filepath = stored_path(self.filepath)
        return {'FINISHED'}


class SHIYUME_OT_BoneShapeKeysLibraryRemove(bpy.types.Operator):
    """取消登记这个资源库；已经链接进来的动作和行不动"""
    bl_idname = "shiyume.bone_shape_keys_library_remove"
    bl_label = "Remove Library"
    bl_options = {'REGISTER', 'UNDO'}

    index: bpy.props.IntProperty(options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return has_rig(context)

    def execute(self, context):
        libraries = current_rig(context).shiyume_bone_shape_keys.libraries
        if not 0 <= self.index < len(libraries):
            return {'CANCELLED'}
        libraries.remove(self.index)
        return {'FINISHED'}


classes = (
    SHIYUME_OT_BoneShapeKeysPick,
    SHIYUME_OT_BoneShapeKeysAddFromLibrary,
    SHIYUME_OT_BoneShapeKeysRowRemove,
    SHIYUME_OT_BoneShapeKeysRowMove,
    SHIYUME_OT_BoneShapeKeysRowDuplicate,
    SHIYUME_OT_BoneShapeKeysRowLocalize,
    SHIYUME_OT_BoneShapeKeysClearValues,
    SHIYUME_OT_BoneShapeKeysRepair,
    SHIYUME_OT_BoneShapeKeysLibraryAdd,
    SHIYUME_OT_BoneShapeKeysLibraryRemove,
)
