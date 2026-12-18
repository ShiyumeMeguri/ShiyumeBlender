"""骨架静止姿势烘焙的设置真源：挂在骨架数据上，只存上次烘焙时各网格非零形态键的值，下次烘焙按「当前混合减这份混合」搬骨骼。"""

import bpy


class SHIYUME_PG_RestShapeKeyValue(bpy.types.PropertyGroup):
    mesh: bpy.props.StringProperty(name="Mesh")
    key: bpy.props.StringProperty(name="Key")
    value: bpy.props.FloatProperty(name="Value")


class SHIYUME_PG_RestShapeKeys(bpy.types.PropertyGroup):
    baked: bpy.props.CollectionProperty(type=SHIYUME_PG_RestShapeKeyValue)


def register():
    bpy.utils.register_class(SHIYUME_PG_RestShapeKeyValue)
    bpy.utils.register_class(SHIYUME_PG_RestShapeKeys)
    bpy.types.Armature.shiyume_rest_shape_keys = bpy.props.PointerProperty(type=SHIYUME_PG_RestShapeKeys)


def unregister():
    del bpy.types.Armature.shiyume_rest_shape_keys
    bpy.utils.unregister_class(SHIYUME_PG_RestShapeKeys)
    bpy.utils.unregister_class(SHIYUME_PG_RestShapeKeyValue)
