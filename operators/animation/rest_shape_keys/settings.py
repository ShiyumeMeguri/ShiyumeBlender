"""骨骼静止姿势跟随形态键的设置真源：挂在骨架数据上，存绑定时（全部形态键处于参考键）每根骨骼的头尾，以及上次落地的形态键混合签名。"""

import bpy


class SHIYUME_PG_RestShapeKeyBone(bpy.types.PropertyGroup):
    head: bpy.props.FloatVectorProperty(name="Head", size=3, subtype='XYZ')
    tail: bpy.props.FloatVectorProperty(name="Tail", size=3, subtype='XYZ')


class SHIYUME_PG_RestShapeKeys(bpy.types.PropertyGroup):
    bound: bpy.props.BoolProperty(name="Bound", default=False)
    bones: bpy.props.CollectionProperty(type=SHIYUME_PG_RestShapeKeyBone)
    applied: bpy.props.StringProperty(name="Applied Mix", options={'HIDDEN'})
    applied_reference: bpy.props.BoolProperty(name="Applied Reference", default=True, options={'HIDDEN'})
    serial: bpy.props.IntProperty(name="Bind Serial", default=0, options={'HIDDEN'})


def register():
    bpy.utils.register_class(SHIYUME_PG_RestShapeKeyBone)
    bpy.utils.register_class(SHIYUME_PG_RestShapeKeys)
    bpy.types.Armature.shiyume_rest_shape_keys = bpy.props.PointerProperty(type=SHIYUME_PG_RestShapeKeys)


def unregister():
    del bpy.types.Armature.shiyume_rest_shape_keys
    bpy.utils.unregister_class(SHIYUME_PG_RestShapeKeys)
    bpy.utils.unregister_class(SHIYUME_PG_RestShapeKeyBone)
