"""骨骼形态键的界面：形态键面板下面追加的子面板（网格物体）和骨架数据页的同款面板，两处共用同一套绘制；列表直接列骨架的 NLA 轨道，滑块直接是条带影响值。"""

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
        for _index, track in rows.iter_rows(rig):
            categories.add(rows.category_of(track.strips[0].action) or library.UNCATEGORIZED)
        for category in sorted(categories):
            label = "Uncategorized" if category == library.UNCATEGORIZED else category
            items.append((category, label, ""))
    _filter_items = items
    return items


class SHIYUME_UL_BoneShapeKeys(bpy.types.UIList):
    filter_category: bpy.props.EnumProperty(name="Category", items=category_filter_items)

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        strip = item.strips[0]
        action = strip.action
        if self.layout_type == 'GRID':
            layout.alignment = 'CENTER'
            layout.label(text="", icon='ACTION')
            return
        row = layout.row(align=True)
        row.alert = bool(rows.strip_problem(strip))
        row.enabled = not item.is_override_data
        linked = action is not None and action.library is not None
        icon = 'LIBRARY_DATA_OVERRIDE' if item.is_override_data else ('LINKED' if linked else 'ACTION')
        row.prop(item, "name", text="", emboss=False, icon=icon)
        value = row.row(align=True)
        value.alert = False
        value.scale_x = 0.8
        point = rows.value_point(strip)
        if point is not None:
            value.prop(point, "co_ui", index=1, text="", emboss=False)
        else:
            value.enabled = False
            value.prop(strip, "influence", text="", emboss=False)

    def draw_filter(self, context, layout):
        row = layout.row(align=True)
        row.prop(self, "filter_name", text="")
        row.prop(self, "use_filter_invert", text="", icon='ARROW_LEFTRIGHT')
        row.prop(self, "use_filter_sort_alpha", text="", icon='SORTALPHA')
        layout.prop(self, "filter_category", text="")

    def filter_items(self, context, data, propname):
        tracks = getattr(data, propname)
        if self.filter_name:
            matched = bpy.types.UI_UL_list.filter_items_by_name(self.filter_name, self.bitflag_filter_item, tracks, "name")
        else:
            matched = [self.bitflag_filter_item] * len(tracks)
        flags = [0] * len(tracks)
        for index, track in enumerate(tracks):
            if not rows.is_row(track):
                continue
            category = rows.category_of(track.strips[0].action) or library.UNCATEGORIZED
            if self.filter_category != 'ALL' and category != self.filter_category:
                continue
            visible = bool(matched[index])
            if self.use_filter_invert:
                visible = not visible
            if visible:
                flags[index] = self.bitflag_filter_item
        order = []
        if self.use_filter_sort_alpha:
            order = bpy.types.UI_UL_list.sort_items_by_name(tracks, "name")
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


def draw_details(layout, rig, track):
    strip = track.strips[0]
    action = strip.action
    box = layout.box()
    column = box.column(align=True)
    if track.is_override_data:
        column.label(text="继承自库文件，只读；复制成本地行再调", icon='LIBRARY_DATA_OVERRIDE')
        column.operator("shiyume.bone_shape_keys_row_duplicate", icon='DUPLICATE')
        column = column.column(align=True)
        column.enabled = False
    row = column.row(align=True)
    switch = row.operator("shiyume.bone_shape_keys_pick", text=action.name if action is not None else "(no action)", icon='ACTION')
    switch.mode = 'SWITCH'
    if action is not None and action.library is not None:
        row.operator("shiyume.bone_shape_keys_row_localize", text="", icon='LIBRARY_DATA_DIRECT')
        column.label(text=action.library.filepath, icon='LINKED')
    point = rows.value_point(strip)
    if point is not None:
        column.prop(point, "co_ui", index=1, text="Value")
    else:
        column.prop(strip, "influence", text="Value (animated)")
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


def draw_rows(layout, rig):
    animation_data = rig.animation_data
    if animation_data is None:
        layout.operator("shiyume.bone_shape_keys_pick", text="Add Action...", icon='ADD').mode = 'ADD'
        draw_libraries(layout, rig)
        return
    settings = rig.shiyume_bone_shape_keys
    row = layout.row()
    row.template_list("SHIYUME_UL_BoneShapeKeys", "", animation_data, "nla_tracks", settings, "active_index", rows=5)
    column = row.column(align=True)
    column.menu("SHIYUME_MT_BoneShapeKeysAdd", icon='ADD', text="")
    column.operator("shiyume.bone_shape_keys_row_remove", icon='REMOVE', text="")
    column.separator()
    column.operator("shiyume.bone_shape_keys_row_move", icon='TRIA_UP', text="").direction = 'UP'
    column.operator("shiyume.bone_shape_keys_row_move", icon='TRIA_DOWN', text="").direction = 'DOWN'
    column.separator()
    column.menu("SHIYUME_MT_BoneShapeKeysSpecials", icon='DOWNARROW_HLT', text="")
    track = rows.active_row(rig)
    if track is not None:
        draw_details(layout, rig, track)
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
