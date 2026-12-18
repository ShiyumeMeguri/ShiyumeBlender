import bpy

from . import fit
from . import panel
from . import settings

classes = panel.classes


def register():
    settings.register()
    for cls in classes:
        bpy.utils.register_class(cls)
    fit.register()


def unregister():
    fit.unregister()
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    settings.unregister()
