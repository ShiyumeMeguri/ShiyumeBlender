"""骨骼形态键资源库读取：只列动作名，以及把动作按名字链接或追加进当前文件；动作名第一个下划线之前是分类，没有下划线就没有分类。"""

import os

import bpy

UNCATEGORIZED = "~"

_names_by_path = {}


def absolute_path(filepath):
    return os.path.abspath(bpy.path.abspath(filepath))


def same_path(first, second):
    return os.path.normcase(absolute_path(first)) == os.path.normcase(absolute_path(second))


def action_names(filepath):
    path = absolute_path(filepath)
    if not os.path.isfile(path):
        return ()
    stamp = os.path.getmtime(path)
    cached = _names_by_path.get(path)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    with bpy.data.libraries.load(path, link=True) as (data_from, _data_to):
        names = tuple(sorted(data_from.actions))
    _names_by_path[path] = (stamp, names)
    return names


def category_of_name(name):
    head, separator, _rest = name.partition("_")
    if separator:
        return head
    return UNCATEGORIZED


def category_counts(names):
    counts = {}
    for name in names:
        category = category_of_name(name)
        counts[category] = counts.get(category, 0) + 1
    return counts


def find_linked_action(path, name):
    for action in bpy.data.actions:
        library = action.library
        if library is not None and action.name == name and same_path(library.filepath, path):
            return action
    return None


def find_local_action(name):
    for action in bpy.data.actions:
        if action.library is None and action.name == name:
            return action
    return None


def bring_actions(filepath, names, link):
    path = absolute_path(filepath)
    found = {}
    missing = []
    for name in names:
        existing = find_linked_action(path, name) if link else find_local_action(name)
        if existing is None:
            missing.append(name)
        else:
            found[name] = existing
    if missing:
        with bpy.data.libraries.load(path, link=link, relative=bpy.data.is_saved) as (data_from, data_to):
            data_to.actions = [name for name in missing if name in data_from.actions]
        for action in data_to.actions:
            if action is not None:
                found[action.name] = action
    return [found[name] for name in names if name in found]
