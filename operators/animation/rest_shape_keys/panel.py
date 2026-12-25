"""骨架数据页骨骼收藏下的 Shape Keys 子面板：烘焙按钮，以及每个被这副骨架变形、带形态键的网格各自的形态键列表；列表、增删挪与属性直接操作网格自己的形态键（操作经 context_pointer_set 指向该网格，属性复用 Blender 网格页的 draw_shape_key_properties）；调好混合点烘焙，骨架静止姿势就落到这个体型上。"""

from types import SimpleNamespace

import bpy
from bl_ui.properties_data_mesh import draw_shape_key_properties

from . import fit


def current_rig(context):
    obj = context.object
    if obj is None or obj.type != 'ARMATURE':
        return None
    return obj


class SHIYUME_OT_RestShapeKeysBake(bpy.types.Operator):
    """把骨架静止姿势烘焙到当前形态键混合对应的体型上，之后骨骼就默认是这个体型"""
    bl_idname = "shiyume.rest_shape_keys_bake"
    bl_label = "Bake"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        rig = current_rig(context)
        return rig is not None and fit.can_prepare_rest(rig)

    def execute(self, context):
        problem = fit.bake(current_rig(context))
        if problem:
            self.report({'ERROR'}, problem)
            return {'CANCELLED'}
        return {'FINISHED'}


class SHIYUME_UL_RestShapeKeys(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        split = layout.split(factor=0.66, align=False)
        split.prop(item, "name", text="", emboss=False, icon='SHAPEKEY_DATA')
        row = split.row(align=True)
        row.emboss = 'NONE_OR_STATUS'
        if index == 0 or not data.use_relative:
            row.label(text="")
        else:
            row.prop(item, "value", text="")
        row.prop(item, "mute", text="", emboss=False)


def draw_mesh(layout, mesh):
    header, body = layout.panel("shiyume_rest_shape_keys_" + mesh.name)
    header.label(text=mesh.name, icon='MESH_DATA')
    if body is None:
        return
    body.context_pointer_set("object", mesh)
    key = mesh.data.shape_keys
    row = body.row()
    row.template_list("SHIYUME_UL_RestShapeKeys", mesh.name, key, "key_blocks", mesh, "active_shape_key_index", rows=5)
    column = row.column(align=True)
    column.operator("object.shape_key_add", icon='ADD', text="").from_mix = False
    column.operator("object.shape_key_remove", icon='REMOVE', text="").all = False
    column.separator()
    column.menu("MESH_MT_shape_key_context_menu", icon='DOWNARROW_HLT', text="")
    if mesh.active_shape_key is None:
        return
    column.separator()
    column.operator("object.shape_key_move", icon='TRIA_UP', text="").type = 'UP'
    column.operator("object.shape_key_move", icon='TRIA_DOWN', text="").type = 'DOWN'
    line = body.row(align=True)
    line.alignment = 'RIGHT'
    line.prop(mesh, "show_only_shape_key", text="")
    line.prop(mesh, "use_shape_key_edit_mode", text="")
    line.operator("object.shape_key_clear", icon='X', text="")
    draw_shape_key_properties(SimpleNamespace(object=mesh), body)


class SHIYUME_PT_RestShapeKeys(bpy.types.Panel):
    bl_label = "Shape Keys"
    bl_idname = "SHIYUME_PT_RestShapeKeys"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "data"
    bl_parent_id = "DATA_PT_bone_collections"

    @classmethod
    def poll(cls, context):
        return current_rig(context) is not None

    def draw(self, context):
        layout = self.layout
        rig = current_rig(context)
        layout.operator("shiyume.rest_shape_keys_bake", icon='ARMATURE_DATA')
        if not fit.can_prepare_rest(rig):
            layout.label(text="骨架物体或来源不可用", icon='LIBRARY_DATA_DIRECT')
        elif fit.needs_private_rest(rig):
            layout.label(text="Bake 会复制独立骨架，不推送共享源", icon='INFO')
        meshes = fit.shape_meshes(rig)
        if not meshes:
            layout.label(text="没有被这副骨架变形且带相对形态键的网格", icon='INFO')
        for mesh in meshes:
            draw_mesh(layout, mesh)


classes = (
    SHIYUME_OT_RestShapeKeysBake,
    SHIYUME_UL_RestShapeKeys,
    SHIYUME_PT_RestShapeKeys,
)
