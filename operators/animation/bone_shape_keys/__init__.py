import bpy

from . import operators
from . import panel
from . import settings

classes = operators.classes + panel.classes


def register():
    settings.register()
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    settings.unregister()
