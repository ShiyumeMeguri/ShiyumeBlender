"""骨架数据页骨骼收藏下的 Shape Keys 子面板：绑定与解绑，以及每个被这副骨架变形、带形态键的网格各自的形态键列表；列表、增删挪与属性直接操作网格自己的形态键（操作经 context_pointer_set 指向该网格，属性复用 Blender 网格页的 draw_shape_key_properties），骨骼随混合自动落位。"""

from types import SimpleNamespace

import bpy
from bl_ui.properties_data_mesh import draw_shape_key_properties

from . import fit


def current_rig(context):
    obj = context.object
    if obj is None or obj.type != 'ARMATURE':
        return None
    return obj


class SHIYUME_OT_RestShapeKeysBind(bpy.types.Operator):
    """把当前静止姿势记成参考键下的绑定姿势；之后网格形态键一变，骨骼自动搬到对应体型的位置"""
    bl_idname = "shiyume.rest_shape_keys_bind"
    bl_label = "Bind"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        rig = current_rig(context)
        return rig is not None and fit.is_editable(rig) and not fit.settings_of(rig).bound

    def execute(self, context):
        problem = fit.bind(current_rig(context))
        if problem:
            self.report({'ERROR'}, problem)
            return {'CANCELLED'}
        return {'FINISHED'}


class SHIYUME_OT_RestShapeKeysUnbind(bpy.types.Operator):
    """解除绑定，静止姿势留在当前形态键混合对应的体型上（拿来给别的角色当骨架），不回到绑定姿势"""
    bl_idname = "shiyume.rest_shape_keys_unbind"
    bl_label = "Unbind"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        rig = current_rig(context)
        return rig is not None and fit.settings_of(rig).bound

    def execute(self, context):
        problem = fit.unbind(current_rig(context))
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
        settings = fit.settings_of(rig)
        row = layout.row(align=True)
        if settings.bound:
            row.operator("shiyume.rest_shape_keys_unbind", icon='UNLINKED')
            if fit.signature(fit.shape_meshes(rig)) != settings.applied:
                layout.label(text="骨骼还没跟上当前混合（回到物体或姿态模式后自动落位）", icon='ERROR')
        else:
            row.operator("shiyume.rest_shape_keys_bind", icon='LINKED')
        if not fit.is_editable(rig):
            layout.label(text="链接或库覆盖的骨架不能改静止姿势", icon='LIBRARY_DATA_DIRECT')
        meshes = fit.shape_meshes(rig)
        if not meshes:
            layout.label(text="没有被这副骨架变形且带相对形态键的网格", icon='INFO')
        for mesh in meshes:
            draw_mesh(layout, mesh)


classes = (
    SHIYUME_OT_RestShapeKeysBind,
    SHIYUME_OT_RestShapeKeysUnbind,
    SHIYUME_UL_RestShapeKeys,
    SHIYUME_PT_RestShapeKeys,
)
