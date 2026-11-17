"""骨骼形态键的设置真源：挂在骨架物体上，只存行句柄、界面状态和资源库清单；行的数据都在骨架的 NLA 轨道里，句柄只记行名和轨道名。"""

import bpy

from . import rows

OVERRIDABLE = {'LIBRARY_OVERRIDABLE'}
OVERRIDABLE_INSERTION = {'LIBRARY_OVERRIDABLE', 'USE_INSERTION'}

BLEND_TYPES = (
    ('COMBINE', "Combine", "按通道类型叠加：位置与欧拉相加，四元数与缩放相乘；形态键式的增量姿势用它，多行同时生效互不抢通道"),
    ('REPLACE', "Replace", "按影响值把下层往动作值推过去；整套绝对姿势互相切换用它，后面的行会压住前面的行"),
    ('ADD', "Add", "动作值乘影响值直接加到下层"),
    ('SUBTRACT', "Subtract", "从下层减去动作值乘影响值"),
    ('MULTIPLY', "Multiply", "把下层乘以动作值"),
)


class SHIYUME_PG_BoneShapeKeyLibrary(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Name", default="Library", description="资源库的显示名", override=OVERRIDABLE)
    filepath: bpy.props.StringProperty(name="File", subtype='FILE_PATH', description="只装动作的 .blend；动作名第一个下划线之前是分类，行引用的是这里面的动作", override=OVERRIDABLE)
    blend_type: bpy.props.EnumProperty(name="Blend", items=BLEND_TYPES, default='COMBINE', description="从这个资源库新增的行默认用的混合方式", override=OVERRIDABLE)


class SHIYUME_PG_BoneShapeKeyRow(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Name", description="行名，也是它的 NLA 轨道名", update=rows.rename_row, override=OVERRIDABLE)
    track: bpy.props.StringProperty(name="Track", options={'HIDDEN'}, description="这一行对应的 NLA 轨道名", override=OVERRIDABLE)
    value: bpy.props.FloatProperty(
        name="Value",
        min=-10.0,
        max=10.0,
        soft_min=0.0,
        soft_max=1.0,
        options=set(),
        get=rows.get_row_value,
        set=rows.set_row_value,
        description="行的权重，夹在这一行自己的 Min 与 Max 之间（默认 0 到 1）；0 时轨道静音（不求值、零成本），不为 0 取消静音",
    )
    slider_min: bpy.props.FloatProperty(
        name="Min",
        default=0.0,
        min=-10.0,
        max=10.0,
        update=rows.slider_min_changed,
        description="滑块下限；只有绑 0→1 增量动作（帧 0 静止、帧 1 满值、线性外推）的行能小于 0，其他动作固定在 0 以上",
        override=OVERRIDABLE,
    )
    slider_max: bpy.props.FloatProperty(
        name="Max",
        default=1.0,
        min=-10.0,
        max=10.0,
        update=rows.slider_max_changed,
        description="滑块上限；只有绑 0→1 增量动作的行能大于 1，其他动作固定在 1 以下",
        override=OVERRIDABLE,
    )


class SHIYUME_PG_BoneShapeKeys(bpy.types.PropertyGroup):
    rows: bpy.props.CollectionProperty(type=SHIYUME_PG_BoneShapeKeyRow, override=OVERRIDABLE_INSERTION)
    active_index: bpy.props.IntProperty(name="Active Row", default=0, min=0, description="列表里选中的行", override=OVERRIDABLE)
    libraries: bpy.props.CollectionProperty(type=SHIYUME_PG_BoneShapeKeyLibrary, override=OVERRIDABLE_INSERTION)


def register():
    bpy.utils.register_class(SHIYUME_PG_BoneShapeKeyLibrary)
    bpy.utils.register_class(SHIYUME_PG_BoneShapeKeyRow)
    bpy.utils.register_class(SHIYUME_PG_BoneShapeKeys)
    bpy.types.Object.shiyume_bone_shape_keys = bpy.props.PointerProperty(type=SHIYUME_PG_BoneShapeKeys, override=OVERRIDABLE)


def unregister():
    del bpy.types.Object.shiyume_bone_shape_keys
    bpy.utils.unregister_class(SHIYUME_PG_BoneShapeKeys)
    bpy.utils.unregister_class(SHIYUME_PG_BoneShapeKeyRow)
    bpy.utils.unregister_class(SHIYUME_PG_BoneShapeKeyLibrary)
