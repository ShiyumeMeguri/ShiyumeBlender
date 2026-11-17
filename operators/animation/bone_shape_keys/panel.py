"""骨骼形态键的界面：形态键面板下面追加的子面板（网格物体）和骨架数据页的同款面板，两处共用同一套绘制；列表列行句柄，值是夹在 0 到 1 的属性，直接对应轨道上的条带。"""

import bpy

from . import library
from . import rows

_filter_items = []


def category_filter_items(self, context):
    global _filter_items
    items = [('ALL', "All", "不按分类过滤")]
    rig = rows.rig_of(context.object)
    if rig is not None:
        categories = set()
        for _index, _row, track in rows.iter_rows(rig):
            categories.add(rows.category_of(track.strips[0].action) or library.UNCATEGORIZED)
        for category in sorted(categories):
            label = "Uncategorized" if category == library.UNCATEGORIZED else category
            items.append((category, label, ""))
    _filter_items = items
    return items


class SHIYUME_UL_BoneShapeKeys(bpy.types.UIList):
    filter_category: bpy.props.EnumProperty(name="Category", items=category_filter_items)

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        if self.layout_type == 'GRID':
            layout.alignment = 'CENTER'
            layout.label(text="", icon='ACTION')
            return
        track = rows.track_of(item.id_data, item)
        row = layout.row(align=True)
        if track is None:
            row.alert = True
            row.label(text=item.name + "（轨道丢失）", icon='ERROR')
            return
        strip = track.strips[0]
        action = strip.action
        inherited = track.is_override_data
        row.alert = bool(rows.strip_problem(strip))
        row.enabled = not inherited
        linked = action is not None and action.library is not None
        icon = 'LIBRARY_DATA_OVERRIDE' if inherited else ('LINKED' if linked else 'ACTION')
        row.prop(item, "name", text="", emboss=False, icon=icon)
        value = row.row(align=True)
        value.alert = False
        value.enabled = not inherited and rows.value_point(strip) is not None
        value.scale_x = 1.2
        value.prop(item, "value", text="", slider=True)

    def draw_filter(self, context, layout):
        row = layout.row(align=True)
        row.prop(self, "filter_name", text="")
        row.prop(self, "use_filter_invert", text="", icon='ARROW_LEFTRIGHT')
        row.prop(self, "use_filter_sort_alpha", text="", icon='SORTALPHA')
        layout.prop(self, "filter_category", text="")

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        rig = data.id_data
        if self.filter_name:
            matched = bpy.types.UI_UL_list.filter_items_by_name(self.filter_name, self.bitflag_filter_item, items, "name")
        else:
            matched = [self.bitflag_filter_item] * len(items)
        flags = [0] * len(items)
        for index, item in enumerate(items):
            track = rows.track_of(rig, item)
            action = track.strips[0].action if track is not None and rows.is_row_track(track) else None
            category = rows.category_of(action) or library.UNCATEGORIZED
            if self.filter_category != 'ALL' and category != self.filter_category:
                continue
            visible = bool(matched[index])
            if self.use_filter_invert:
                visible = not visible
            if visible:
                flags[index] = self.bitflag_filter_item
        order = []
        if self.use_filter_sort_alpha:
            order = bpy.types.UI_UL_list.sort_items_by_name(items, "name")
        return flags, order


class SHIYUME_MT_BoneShapeKeysAdd(bpy.types.Menu):
    bl_label = "Add Bone Shape Key"

    def draw(self, context):
        layout = self.layout
        layout.operator("shiyume.bone_shape_keys_pick", text="Action...", icon='ACTION').mode = 'ADD'
        layout.operator("shiyume.bone_shape_keys_add_from_library", text="From Library...", icon='ASSET_MANAGER')


class SHIYUME_MT_BoneShapeKeysSpecials(bpy.types.Menu):
    bl_label = "Bone Shape Key Specials"

    def draw(self, context):
        layout = self.layout
        layout.operator("shiyume.bone_shape_keys_row_duplicate", icon='DUPLICATE')
        layout.separator()
        layout.operator("shiyume.bone_shape_keys_clear_values", icon='X')
        layout.operator("shiyume.bone_shape_keys_repair", icon='TOOL_SETTINGS')


def draw_details(layout, rig, row, track):
    strip = track.strips[0]
    action = strip.action
    box = layout.box()
    column = box.column(align=True)
    if track.is_override_data:
        column.label(text="继承自库文件，只读；复制成本地行再调", icon='LIBRARY_DATA_OVERRIDE')
        column.operator("shiyume.bone_shape_keys_row_duplicate", icon='DUPLICATE')
        column = column.column(align=True)
        column.enabled = False
    if rows.value_point(strip) is not None:
        column.prop(row, "value", text="Value", slider=True)
    else:
        column.label(text="值带动画（多个关键帧），在 NLA 编辑器里改", icon='DECORATE_ANIMATE')
    limits = column.row(align=True)
    limits.enabled = strip.use_animated_time
    limits.prop(row, "slider_min", text="Min")
    limits.prop(row, "slider_max", text="Max")
    if not strip.use_animated_time:
        column.label(text="这个动作不是 0→1 增量动作，范围固定 0 到 1", icon='INFO')
    line = column.row(align=True)
    switch = line.operator("shiyume.bone_shape_keys_pick", text=action.name if action is not None else "(no action)", icon='ACTION')
    switch.mode = 'SWITCH'
    if action is not None and action.library is not None:
        line.operator("shiyume.bone_shape_keys_row_localize", text="", icon='LIBRARY_DATA_DIRECT')
        column.label(text=action.library.filepath, icon='LINKED')
    if action is not None and len(action.slots) > 1:
        column.template_search(strip, "action_slot", strip, "action_suitable_slots")
    column.prop(strip, "blend_type", text="Blend")
    column.prop(strip, "extrapolation", text="Extrapolation")
    problem = rows.strip_problem(strip)
    if problem:
        column.label(text=problem, icon='ERROR')


def draw_libraries(layout, rig):
    header, body = layout.panel("shiyume_bone_shape_keys_libraries", default_closed=True)
    header.label(text="Libraries")
    if body is None:
        return
    settings = rig.shiyume_bone_shape_keys
    for index, entry in enumerate(settings.libraries):
        box = body.box()
        row = box.row(align=True)
        row.prop(entry, "name", text="")
        add = row.operator("shiyume.bone_shape_keys_add_from_library", text="", icon='IMPORT')
        add.library = str(index)
        row.operator("shiyume.bone_shape_keys_library_remove", text="", icon='X').index = index
        box.prop(entry, "filepath", text="")
        box.prop(entry, "blend_type", text="Blend")
    body.operator("shiyume.bone_shape_keys_library_add", icon='ADD')


def unmanaged_count(rig):
    animation_data = rig.animation_data
    if animation_data is None:
        return 0
    handled = {row.track for row in rig.shiyume_bone_shape_keys.rows}
    return sum(1 for track in animation_data.nla_tracks if rows.is_row_track(track) and track.name not in handled)


def draw_rows(layout, rig):
    settings = rig.shiyume_bone_shape_keys
    line = layout.row()
    line.template_list("SHIYUME_UL_BoneShapeKeys", "", settings, "rows", settings, "active_index", rows=5)
    column = line.column(align=True)
    column.menu("SHIYUME_MT_BoneShapeKeysAdd", icon='ADD', text="")
    column.operator("shiyume.bone_shape_keys_row_remove", icon='REMOVE', text="")
    column.separator()
    column.operator("shiyume.bone_shape_keys_row_move", icon='TRIA_UP', text="").direction = 'UP'
    column.operator("shiyume.bone_shape_keys_row_move", icon='TRIA_DOWN', text="").direction = 'DOWN'
    column.separator()
    column.menu("SHIYUME_MT_BoneShapeKeysSpecials", icon='DOWNARROW_HLT', text="")
    unmanaged = unmanaged_count(rig)
    if unmanaged:
        layout.operator("shiyume.bone_shape_keys_repair", text="%d 条带标记的轨道没有行，点此认领" % unmanaged, icon='ERROR')
    active = rows.active_row(rig)
    if active is not None:
        draw_details(layout, rig, active[0], active[1])
    draw_libraries(layout, rig)


class SHIYUME_PT_BoneShapeKeys(bpy.types.Panel):
    bl_label = "Bone Shape Keys"
    bl_idname = "SHIYUME_PT_BoneShapeKeys"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "data"
    bl_parent_id = "DATA_PT_shape_keys"

    @classmethod
    def poll(cls, context):
        obj = context.object
        return obj is not None and obj.type == 'MESH' and rows.rig_of(obj) is not None

    def draw(self, context):
        draw_rows(self.layout, rows.rig_of(context.object))


class SHIYUME_PT_BoneShapeKeysArmature(bpy.types.Panel):
    bl_label = "Bone Shape Keys"
    bl_idname = "SHIYUME_PT_BoneShapeKeysArmature"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "data"

    @classmethod
    def poll(cls, context):
        obj = context.object
        return obj is not None and obj.type == 'ARMATURE'

    def draw(self, context):
        draw_rows(self.layout, context.object)


classes = (
    SHIYUME_UL_BoneShapeKeys,
    SHIYUME_MT_BoneShapeKeysAdd,
    SHIYUME_MT_BoneShapeKeysSpecials,
    SHIYUME_PT_BoneShapeKeys,
    SHIYUME_PT_BoneShapeKeysArmature,
)
