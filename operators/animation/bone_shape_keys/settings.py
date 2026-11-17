"""骨骼形态键的设置真源：挂在骨架物体上，只存界面状态和资源库清单；每一行本身是骨架上的 NLA 轨道，不在这里重复存。"""

import bpy

BLEND_TYPES = (
    ('COMBINE', "Combine", "按通道类型叠加：位置与欧拉相加，四元数与缩放相乘；形态键式的增量姿势用它，多行同时生效互不抢通道"),
    ('REPLACE', "Replace", "按影响值把下层往动作值推过去；整套绝对姿势互相切换用它，后面的行会压住前面的行"),
    ('ADD', "Add", "动作值乘影响值直接加到下层"),
    ('SUBTRACT', "Subtract", "从下层减去动作值乘影响值"),
    ('MULTIPLY', "Multiply", "把下层乘以动作值"),
)


class SHIYUME_PG_BoneShapeKeyLibrary(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Name", default="Library", description="资源库的显示名")
    filepath: bpy.props.StringProperty(name="File", subtype='FILE_PATH', description="只装动作的 .blend；动作名第一个下划线之前是分类，行引用的是这里面的动作")
    blend_type: bpy.props.EnumProperty(name="Blend", items=BLEND_TYPES, default='COMBINE', description="从这个资源库新增的行默认用的混合方式")


class SHIYUME_PG_BoneShapeKeys(bpy.types.PropertyGroup):
    active_index: bpy.props.IntProperty(name="Active Row", default=0, min=0, description="列表里选中的轨道在骨架 NLA 轨道集合里的下标")
    libraries: bpy.props.CollectionProperty(type=SHIYUME_PG_BoneShapeKeyLibrary)


def register():
    bpy.utils.register_class(SHIYUME_PG_BoneShapeKeyLibrary)
    bpy.utils.register_class(SHIYUME_PG_BoneShapeKeys)
    bpy.types.Object.shiyume_bone_shape_keys = bpy.props.PointerProperty(type=SHIYUME_PG_BoneShapeKeys)


def unregister():
    del bpy.types.Object.shiyume_bone_shape_keys
    bpy.utils.unregister_class(SHIYUME_PG_BoneShapeKeys)
    bpy.utils.unregister_class(SHIYUME_PG_BoneShapeKeyLibrary)
