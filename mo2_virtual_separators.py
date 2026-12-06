"""MO2 2.5.x tool. Copy this file into the plugins folder next to ModOrganizer.exe."""

from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, field
import copy
import csv
import json
import logging
import re
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import mobase
from PyQt6 import QtCore, QtGui, QtWidgets


PLUGIN = "Virtual Separators and Aliases"
TITLE = "虚拟分隔符与别名"
LAYOUT_FILE = "virtual-separators.json"
FOLD_FILE = "virtual-separators-view.ini"
PALETTE_KEY = "separatorPalette"
SEND_NAVIGATION_KEY = "sendNavigation"
SEND_NAVIGATION = {"stay": "保持当前位置", "mod": "定位到发送的 Mod", "separator": "定位到目标分隔符"}
LEVEL_HUES = (214, 162, 38, 279, 12, 190)
RAINBOW_COLORS = ("#b94e57", "#bd713b", "#ab923a", "#46855e", "#35898d", "#526fa8", "#875d9d")
RAINBOW_MODES = {"horizontal": "横向 · 同级顺序", "vertical": "纵向 · 嵌套深度", "both": "横纵同时"}
Qt = QtCore.Qt
W = QtWidgets
INDEX_ROLE = int(Qt.ItemDataRole.UserRole) + 1
LOG = logging.getLogger(PLUGIN)
ALIAS_KEY = QtCore.QKeyCombination(Qt.KeyboardModifier.ShiftModifier, Qt.Key.Key_F2)


class Section:
    def __init__(self, title="", uid="", children=None, source="", color=""):
        self.title = title
        self.uid = uid
        self.children = [] if children is None else list(children)
        self.source, self.color = source, color


def key_for(node):
    return "g:" + node.uid if isinstance(node, Section) else "m:" + node


def leaves(node):
    if isinstance(node, str):
        yield node
    else:
        for child in node.children:
            yield from leaves(child)


def locate(root, key):
    for i, child in enumerate(root.children):
        if key_for(child) == key:
            return root, i, child
        if isinstance(child, Section):
            result = locate(child, key)
            if result is not None:
                return result
    return None


def span(root, keys):
    """Resolve a contiguous selection of siblings in priority order."""
    if not keys:
        raise ValueError("请先选择一个条目。")
    found = locate(root, keys[0])
    if found is None:
        raise ValueError("列表已变化，请重新选择。")
    parent, wanted = found[0], set(keys)
    positions = [i for i, node in enumerate(parent.children) if key_for(node) in wanted]
    start, end = positions[0], positions[-1] + 1
    if len(positions) != len(wanted) or end - start != len(positions):
        raise ValueError("请选择同一层级中连续的条目。")
    return parent, start, end


def insert_section(root, keys, title, as_child, is_physical):
    if as_child:
        if len(keys) != 1:
            raise ValueError("请选择一个虚拟分隔符。")
        found = locate(root, keys[0])
        if not found or not isinstance(found[2], Section):
            raise ValueError("请选择一个虚拟分隔符。")
        child = Section(title, uuid4().hex)
        found[2].children.append(child)
        return key_for(child)
    if keys:
        parent, start, end = span(root, keys)
        if len(keys) == 1:
            end = start
    else:
        parent, start = root, len(root.children)
        end = start
    # Inserting at a single row opens a section up to the next section marker.
    if end == start:
        while end < len(parent.children):
            child = parent.children[end]
            if isinstance(child, Section) or is_physical(child):
                break
            end += 1
    group = Section(title, uuid4().hex, parent.children[start:end])
    parent.children[start:end] = [group]
    return key_for(group)


def import_native_sections(root, separators, descending=False):
    """Import consecutive native ranges without splitting existing virtual subtrees."""
    imported = 0
    def visit(parent):
        nonlocal imported
        items = []
        destination = items
        new_groups = []
        contains_marker = False
        for node in reversed(parent.children) if descending else parent.children:
            if isinstance(node, Section):
                if visit(node):
                    contains_marker = True
                    destination = items
            elif node == parent.source:
                contains_marker = True
                destination = items
            elif node in separators:
                contains_marker = True
                title, color = separators[node]
                section = Section(title, uuid4().hex, source=node, color=color)
                items.append(section)
                new_groups.append(section)
                destination = section.children
                imported += 1
            destination.append(node)
        if descending:
            items.reverse()
            for section in new_groups:
                section.children.reverse()
        parent.children = items
        return contains_marker
    visit(root)
    return imported


def inside_position(section, first):
    position = 0 if first else len(section.children)
    if section.source and len(section.children) > 1:
        if first and section.children[0] == section.source:
            position += 1
        elif not first and section.children[-1] == section.source:
            position -= 1
    return position


def move_in_tree(root, keys, target_key, where):
    parent, start, end = span(root, keys)
    block = parent.children[start:end]
    if target_key is None:
        dest, position = root, 0 if where == "root_start" else len(root.children)
    else:
        target = locate(root, target_key)
        if target is None:
            raise ValueError("目标条目已变化。")
        dest, position, node = target
        if where in ("inside", "inside_first"):
            if not isinstance(node, Section):
                raise ValueError("只有虚拟分隔符可以容纳子项。")
            dest, position = node, inside_position(node, where == "inside_first")
        elif where == "after":
            position += 1
    for child in block:
        if isinstance(child, Section) and (child is dest or locate(child, key_for(dest))):
            raise ValueError("分隔符不能放进自己或自己的子分隔符。")
    if dest is parent:
        if start <= position <= end:
            return []
        if position > end:
            position -= len(block)
    del parent.children[start:end]
    dest.children[position:position] = block
    return [name for child in block for name in leaves(child)]


def separator_choices(root, native, descending):
    """Map destination keys to display paths and virtual headings to reveal."""
    choices = {}
    def visit(parent, path, ancestors):
        titles = Counter(n.title for n in parent.children if isinstance(n, Section))
        seen = Counter()
        for node in reversed(parent.children) if descending else parent.children:
            if isinstance(node, Section):
                seen[node.title] += 1
                label = node.title
                total = titles[label]
                if total > 1:
                    ordinal = total + 1 - seen[label] if descending else seen[label]
                    label += f" [{ordinal}/{total}]"
                branch = (*path, label)
                reveal = (*ancestors, node.uid)
                choices[key_for(node)] = (" › ".join(branch), reveal)
                visit(node, branch, reveal)
            elif node in native and node != parent.source:
                label = native[node] + "（原版）"
                choices[key_for(node)] = (" › ".join((*path, label)), ancestors)
    visit(root, (), ())
    return choices


def choose_send_target(parent, choices, keys):
    dialog = W.QDialog(parent)
    dialog.setWindowTitle("发送到分隔符")
    dialog.resize(400, 450)
    layout = W.QVBoxLayout(dialog)
    edit = W.QLineEdit()
    edit.setObjectName("filterEdit")
    edit.setPlaceholderText("筛选分隔符名称或路径")
    layout.addWidget(edit)
    rows = W.QListWidget()
    rows.setObjectName("choiceList")
    layout.addWidget(rows)
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok | W.QDialogButtonBox.StandardButton.Cancel)
    layout.addWidget(buttons)
    ok = buttons.button(W.QDialogButtonBox.StandardButton.Ok)
    role = Qt.ItemDataRole.UserRole
    def populate(text):
        needle = text.strip().casefold()
        rows.clear()
        for key, (label, _) in choices.items():
            if key not in keys and needle in label.casefold():
                W.QListWidgetItem(label, rows).setData(role, key)
        if rows.count() == 1:
            rows.setCurrentRow(0)
        elif not rows.count():
            empty = W.QListWidgetItem("没有匹配的分隔符" if needle else "没有可用的目标分隔符", rows)
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
        ok.setEnabled(bool(rows.selectedItems()))

    rows.itemSelectionChanged.connect(lambda: ok.setEnabled(bool(rows.selectedItems())))
    rows.itemDoubleClicked.connect(lambda item, column=0: dialog.accept() if item.data(role) else None)
    edit.textChanged.connect(populate)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    populate("")
    try:
        if dialog.exec() == W.QDialog.DialogCode.Accepted and rows.selectedItems():
            return rows.selectedItems()[0].data(role)
        return None
    finally:
        dialog.deleteLater()


def send_members(root, keys, target_key, native, descending):
    """Gather selected mods in priority order and append them at the visual end."""
    target = locate(root, target_key)
    if not target or target_key in keys:
        raise ValueError("请选择另一个分隔符。")
    parent, _, node = target
    if isinstance(node, str) and node not in native:
        raise ValueError("目标分隔符已变化。")
    if not keys or any(not key.startswith("m:") for key in keys):
        raise ValueError("请先选择要发送的模组。")
    wanted = {key[2:] for key in keys}
    moving, parents = [], set()
    def collect(group):
        for child in group.children:
            if isinstance(child, Section):
                collect(child)
            elif child in wanted:
                if child == group.source:
                    raise ValueError("请通过虚拟标题移动已导入的分隔符。")
                moving.append(child)
                parents.add(group)
    collect(root)
    if len(moving) != len(wanted):
        raise ValueError("所选模组已变化，请重新选择。")
    for group in parents:
        group.children = [c for c in group.children if c not in wanted]
    if isinstance(node, Section):
        parent, cut = node, inside_position(node, descending)
    else:
        # Preserve existing virtual subtrees at the next physical boundary.
        visual = parent.children[::-1] if descending else parent.children
        cut = visual.index(node) + 1
        while cut < len(visual) and not any(name in native for name in leaves(visual[cut])):
            cut += 1
        if descending:
            cut = len(visual) - cut
    parent.children[cut:cut] = moving
    return moving


def encode_layout(root):
    version = 2
    def pack(node):
        nonlocal version
        if isinstance(node, str):
            return node
        data = {"id": node.uid, "name": node.title, "children": [pack(c) for c in node.children]}
        if node.source and node.source in node.children:
            data["source_separator"] = node.source
        if node.color:
            data["color"] = node.color
        if "source_separator" in data or node.color:
            version = 3
        return data
    children = [pack(c) for c in root.children]
    data = {"version": version, "children": children}
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def read_tree(raw):
    data = json.loads(raw.decode("utf-8-sig"))
    groups, members = set(), set()

    def group(uid, name):
        if not isinstance(uid, str) or not uid or uid in groups or not isinstance(name, str) or not name.strip():
            raise ValueError("分隔符 ID 或名称无效。")
        groups.add(uid)
        return Section(name, uid)

    def mod(name):
        if not isinstance(name, str) or not name or name in members:
            raise ValueError("分组文件里有无效或重复的模组。")
        members.add(name)
        return name

    def unpack(nodes):
        if not isinstance(nodes, list):
            raise ValueError("分组文件缺少子项列表。")
        result = []
        for node in nodes:
            if isinstance(node, dict):
                child = group(node.get("id"), node.get("name"))
                child.children = unpack(node.get("children"))
                child.source = node.get("source_separator", "")
                child.color = node.get("color", "")
                if not isinstance(child.source, str) or (child.source and child.source not in child.children):
                    raise ValueError("原版分隔符来源与组成员不一致。")
                if not isinstance(child.color, str) or (child.color and not QtGui.QColor(child.color).isValid()):
                    raise ValueError("分隔符背景色无效。")
                result.append(child)
            else:
                result.append(mod(node))
        return result

    if isinstance(data, dict) and data.get("version") in (2, 3):
        return Section(children=unpack(data.get("children")))
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("分组文件版本无法识别。")
    order, marks = data.get("order"), data.get("markers")
    if not isinstance(order, list) or not isinstance(marks, list):
        raise ValueError("旧分组文件不完整。")
    order = [mod(n) for n in order]
    root = Section()
    stack, cursor = [root], 0
    for mark in marks:
        if (not isinstance(mark, list) or len(mark) not in (3, 4) or type(mark[0]) is not int
                or not cursor <= mark[0] <= len(order)):
            raise ValueError("旧分组边界无效。")
        gap, kind, uid = mark[:3]
        stack[-1].children.extend(order[cursor:gap])
        cursor = gap
        if len(mark) == 4 and kind == "+":
            child = group(uid, mark[3])
            stack[-1].children.append(child)
            stack.append(child)
        elif len(mark) == 3 and kind == "-" and len(stack) > 1 and stack[-1].uid == uid:
            stack.pop()
        else:
            raise ValueError("旧分组的起止标记不匹配。")
    if len(stack) != 1:
        raise ValueError("旧分组缺少结束标记。")
    root.children.extend(order[cursor:])
    return root


def reconcile(root, live, moved=()):
    """Preserve membership where contiguous. Use stationary neighbours at ambiguous cuts."""
    old = list(leaves(root))
    if old == live:
        return root
    ranks = {name: rank for rank, name in enumerate(live)}
    if len(ranks) != len(live):
        raise ValueError("MO2 返回了重复的内部名称。")
    old_set = set(old)
    renames = {}
    if len(live) == len(old):
        # An in-place MO2 rename keeps its slot, when all remaining anchors agree.
        if [n for n in old if n in ranks] == [n for n in live if n in old_set]:
            renames = {a: b for a, b in zip(old, live) if a not in ranks and b not in old_set}
    parents = {}

    def prune(parent):
        retained = []
        for child in parent.children:
            if isinstance(child, Section):
                prune(child)
            else:
                child = renames.get(child, child)
                if child not in ranks:
                    continue
                parents[child] = parent.uid
            retained.append(child)
        parent.children = retained

    prune(root)
    # Whole groups (including a group moved externally as one block) retain their identity.
    def sort_children(parent):
        occupied = []
        for i, child in enumerate(parent.children):
            rank = sort_children(child) if isinstance(child, Section) else ranks[child]
            if rank is not None:
                occupied.append((i, rank, child))
        for dest, item in zip(occupied, sorted(occupied, key=lambda entry: entry[1])):
            parent.children[dest[0]] = item[2]
        return min((entry[1] for entry in occupied), default=None)

    trial = copy.deepcopy(root)
    sort_children(trial)
    surviving = [n for n in live if n in parents]
    if list(leaves(trial)) == surviving:
        root = trial
        stable = set(surviving)
    else:
        # Longest increasing subsequence of the old mod names in the new order.
        # An explicit move notification breaks ties between equally good subsequences.
        moved = set(moved)
        ends, names, previous = [], [], {}
        for name in leaves(root):
            if name in moved:
                continue
            rank = ranks[name]
            pos = bisect_left(ends, rank)
            previous[name] = names[pos - 1] if pos else None
            if pos == len(ends):
                ends.append(rank)
                names.append(name)
            else:
                ends[pos], names[pos] = rank, name
        stable = set()
        name = names[-1] if names else None
        while name is not None:
            stable.add(name)
            name = previous[name]

    # Cuts at the same flat priority may be inside either adjacent group, an
    # empty group or their common parent. Record their actual tree order.
    gaps = [[] for _ in range(len(stable) + 1)]
    cursor = 0

    def collect(parent, depth):
        nonlocal cursor
        parent.children = [n for n in parent.children if isinstance(n, Section) or n in stable]
        for i, child in enumerate(parent.children):
            gaps[cursor].append((depth, parent.uid, i))
            if isinstance(child, Section):
                collect(child, depth + 1)
            else:
                cursor += 1
        gaps[cursor].append((depth, parent.uid, len(parent.children)))

    collect(root, 0)
    extras = {}
    gap_id, minimum = 0, 0
    for name in live:
        if name in stable:
            gap_id += 1
            minimum = 0
            continue
        cuts = gaps[gap_id]
        preferred = parents.get(name)
        slot = next((i for i in range(minimum, len(cuts)) if cuts[i][1] == preferred), None)
        if slot is None:
            slot = min(range(minimum, len(cuts)), key=lambda i: cuts[i][0])
        minimum = slot
        _, uid, index = cuts[slot]
        extras.setdefault((uid, index), []).append(name)

    def fill(parent):
        result = []
        for i, child in enumerate(parent.children):
            result.extend(extras.get((parent.uid, i), ()))
            if isinstance(child, Section):
                fill(child)
            result.append(child)
        result.extend(extras.get((parent.uid, len(parent.children)), ()))
        parent.children = result
        if parent.source:
            source = renames.get(parent.source, parent.source)
            parent.source = source if source in result else ""

    fill(root)
    if list(leaves(root)) != live:
        raise RuntimeError("无法对齐 MO2 的真实顺序。")
    return root


def decode_layout(raw, live, moved=()):
    return Section(children=live) if raw is None else reconcile(read_tree(raw), live, moved)


def read_optional(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def ordered_names(mods):
    return list(mods.allModsByProfilePriority())


def apply_block(mods, before, after, moving, undo):
    """Move only the selected block. MO2 may return True for a clamped/no-op move."""
    if before == after:
        return
    if not moving or len(set(moving)) != len(moving):
        raise ValueError("所选模组区间无效。")
    selected = set(moving)
    target, count = after.index(moving[0]), len(moving)
    if ([n for n in before if n in selected] != moving or after[target:target+count] != moving
            or [n for n in before if n not in selected] != after[:target] + after[target+count:]):
        raise ValueError("模组顺序已变化，请刷新后重试。")
    work = list(before)
    # Scattered selections may approach the destination from both sides.
    ranks = {name: i for i, name in enumerate(before)}
    indices = [i for i in reversed(range(count)) if ranks[moving[i]] < target + i]
    indices.extend(i for i, name in enumerate(moving) if ranks[name] > target + i)
    for offset in indices:
        name = moving[offset]
        pos = target + offset
        if work[pos] == name:
            continue
        old_priority = mods.priority(name)
        # Use the actual priority of the occupant, not its row number.
        wanted = mods.priority(work[pos])
        undo.append((name, old_priority))
        ok = mods.setPriority(name, wanted)
        if not ok or mods.priority(name) != wanted:
            raise RuntimeError("MO2 未能将“%s”移到优先级 %s。" % (name, wanted))
        work.remove(name)
        work.insert(pos, name)
    if ordered_names(mods) != after:
        raise RuntimeError("MO2 返回的最终顺序与目标顺序不一致。")


def commit_layout(path, expected, before, root, moving, mods, active_path, uninstall=None):
    """Stage metadata, verify MO2 moves, then atomically publish the new outline."""
    after = list(leaves(root))
    payload = encode_layout(root)
    lock = QtCore.QLockFile(str(path) + ".lock")
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise RuntimeError("另一个窗口正在保存此配置档的分隔符，请稍后重试。")
    staged = None
    undo = []
    try:
        if active_path() != path or read_optional(path) != expected or ordered_names(mods) != before:
            raise RuntimeError("配置档或列表已变化，请按刷新后的顺序重试。")
        staged = QtCore.QSaveFile(str(path))
        staged.setDirectWriteFallback(False)
        if not staged.open(QtCore.QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(staged.errorString())
        if staged.write(payload) != len(payload):
            raise OSError(staged.errorString())
        if uninstall is None:
            apply_block(mods, before, after, moving, undo)
        else:
            uninstall()
            if ordered_names(mods) != after:
                raise RuntimeError("卸载后的实际列表与预期不同，正在按 MO2 的实际状态刷新分组。")
        if active_path() != path or read_optional(path) != expected:
            raise RuntimeError("操作期间配置档或布局已变化。")
        if not staged.commit():
            raise OSError(staged.errorString())
    except Exception as error:
        if staged is not None and staged.isOpen():
            staged.cancelWriting()
        if undo:
            if active_path() != path:
                raise RuntimeError("原配置档的优先级可能已部分变更，请切回核对。") from error
            try:
                for name, old_priority in reversed(undo):
                    if mods.priority(name) != old_priority:
                        mods.setPriority(name, old_priority)
                if ordered_names(mods) != before:
                    raise RuntimeError("order mismatch")
            except Exception as recovery:
                LOG.exception("Could not restore the previous MO2 order")
                raise RuntimeError("MO2 未能完整恢复原顺序，请在原生列表核对。原错误：" + str(error)) from recovery
        raise
    finally:
        lock.unlock()
    return payload


def shown_name(alias, original):
    return f"{alias}({original})" if alias else original


@dataclass
class NativeRow:
    before: list = field(default_factory=list)
    after: list = field(default_factory=list)
    body: bool = True
    depth: int = 0


def mix_colors(base, tint, fraction):
    return QtGui.QColor(*(round(a + (b - a) * fraction)
                          for a, b in zip(base.getRgb()[:3], tint.getRgb()[:3])))


def luminance(color):
    rgb = [v / 255 for v in color.getRgb()[:3]]
    return sum(w * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
               for w, v in zip((0.2126, 0.7152, 0.0722), rgb))


def readable_text(background, preferred):
    bg, fg = luminance(background), luminance(preferred)
    if max(bg + .05, fg + .05) >= 4.5 * min(bg + .05, fg + .05):
        return preferred
    return QtGui.QColor("black" if bg > .179 else "white")


def style_context_menu(menu):
    if menu.property("mo2vsHoverStyled"):
        return
    menu.ensurePolished()
    palette = menu.palette()
    base, accent = palette.window().color(), palette.highlight().color()
    low, high = sorted((luminance(base), luminance(accent)))
    if high + .05 < 2 * (low + .05):
        accent = mix_colors(base, readable_text(base, palette.windowText().color()), .5)
    ink = readable_text(accent, palette.highlightedText().color())
    menu.setProperty("mo2vsHoverStyled", True)
    menu.setMouseTracking(True)
    menu.setStyleSheet(menu.styleSheet() + "\nQMenu::item:enabled:selected {"
                       f"background: {accent.name()}; color: {ink.name()};" + "}")


def level_background(palette, depth, custom=""):
    if custom:
        tint = QtGui.QColor(custom)
        return mix_colors(palette.base().color(), tint, tint.alphaF())
    tint = QtGui.QColor.fromHsv(LEVEL_HUES[depth % len(LEVEL_HUES)], 132, 173)
    return mix_colors(palette.button().color(), tint, .38)


def color_hex(color):
    if not color.isValid():
        return ""
    return color.name(QtGui.QColor.NameFormat.HexArgb) if color.alpha() < 255 else color.name()


def pick_level_color(parent, depth, initial):
    color = W.QColorDialog.getColor(initial, parent, f"第 {depth + 1} 级底色",
                                    W.QColorDialog.ColorDialogOption.ShowAlphaChannel)
    return color_hex(color)


@dataclass(frozen=True)
class Rainbow:
    enabled: bool = False
    mode: str = "both"
    colors: tuple = RAINBOW_COLORS

    def tint(self, depth, sibling, diagonal):
        if self.mode == "horizontal":
            index = sibling
        elif self.mode == "vertical":
            index = depth
        else:
            index = diagonal
        return self.colors[index % len(self.colors)]

    def background(self, palette, position, selected=False, hovered=False, ancestor=False, marks=()):
        bg = level_background(palette, position[0], self.tint(*position))
        for mark in marks:
            bg = mix_colors(bg, mark, .30 / len(marks))
        if selected:
            strength = .37
        elif hovered:
            strength = .23
        elif ancestor:
            strength = .15
        else:
            return bg
        contrast = QtGui.QColor("white" if bg.lightnessF() < .55 else "black")
        return mix_colors(bg, contrast, strength)


def palette_text(colors, highlight=None):
    levels = {str(depth + 1): colors[depth] for depth in sorted(colors)}
    doc = {"format": "mo2vs.palette", "version": 1, "levels": levels}
    if highlight is not None:
        doc.update(version=2, highlight={"enabled": highlight.enabled, "mode": highlight.mode,
                                        "colors": list(highlight.colors)})
    return json.dumps(doc, indent=2) + "\n"


def read_palette(text):
    def unique(pairs):
        values = {}
        for key, value in pairs:
            if key in values:
                raise ValueError(f"配色文件含有重复的键：{key}")
            values[key] = value
        return values
    data = json.loads(text, object_pairs_hook=unique)
    if (not isinstance(data, dict) or data.get("format") != "mo2vs.palette"
            or type(data.get("version")) is not int or data["version"] not in (1, 2)
            or not isinstance(data.get("levels"), dict)):
        raise ValueError("请选择版本为 1 或 2 的 MO2 虚拟分隔符配色方案。")
    def valid_color(color):
        return isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", color)
    colors = {}
    for level, color in data["levels"].items():
        if not re.fullmatch(r"[1-9][0-9]{0,9}", level) or int(level) > 2147483647:
            raise ValueError("层级编号必须是从 1 开始的正整数。")
        if not valid_color(color):
            raise ValueError(f"第 {level} 级底色应为 #RRGGBB 或 #AARRGGBB。")
        colors[int(level) - 1] = color.lower()
    if data["version"] == 1:
        return colors, None
    entry = data.get("highlight")
    if (not isinstance(entry, dict) or type(entry.get("enabled")) is not bool
            or not isinstance(entry.get("mode"), str) or entry["mode"] not in RAINBOW_MODES):
        raise ValueError("高亮开关或横纵排列方式无效。")
    stops = entry.get("colors")
    if not isinstance(stops, list) or not stops or not all(valid_color(c) for c in stops):
        raise ValueError("彩虹色序至少应包含一种颜色，格式为 #RRGGBB 或 #AARRGGBB。")
    return colors, Rainbow(entry["enabled"], entry["mode"], tuple(c.lower() for c in stops))


class RainbowPanel(W.QWidget):
    def __init__(self, plugin, value, base_color):
        super().__init__()
        self.plugin = plugin
        self.base_color = base_color
        layout = W.QVBoxLayout(self)
        self.enabled = W.QCheckBox("启用分隔符彩虹高亮")
        layout.addWidget(self.enabled)
        self.mode = W.QComboBox()
        for key, label in RAINBOW_MODES.items():
            self.mode.addItem(label, key)
        form = W.QFormLayout()
        form.addRow("排列方式", self.mode)
        layout.addLayout(form)
        hint = W.QLabel("开启后使用下方色序，关闭后恢复层级底色。同级只计分隔符，色序循环使用。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        middle = W.QHBoxLayout()
        self.stops = W.QListWidget()
        self.stops.setAccessibleName("彩虹色序")
        middle.addWidget(self.stops, 1)
        buttons = W.QVBoxLayout()
        self.commands = []
        for label, fn in (("添加颜色…", self.add_color), ("修改颜色…", self.edit_color),
                          ("移除颜色", self.remove_color), ("上移", lambda: self.move_color(-1)),
                          ("下移", lambda: self.move_color(1))):
            button = W.QPushButton(label)
            button.clicked.connect(fn)
            buttons.addWidget(button)
            self.commands.append(button)
        buttons.addStretch()
        middle.addLayout(buttons)
        layout.addLayout(middle, 1)
        layout.addWidget(W.QLabel("分隔符预览"))
        self.preview = W.QTreeWidget()
        self.preview.setHeaderHidden(True)
        self.preview.setSelectionMode(W.QAbstractItemView.SelectionMode.NoSelection)
        self.preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.preview.setItemsExpandable(False)
        self.preview.setMinimumHeight(self.fontMetrics().height() * 6 + 18)
        layout.addWidget(self.preview, 1)
        self.stops.itemDoubleClicked.connect(lambda *_: self.edit_color())
        self.stops.currentRowChanged.connect(self.update_buttons)
        self.enabled.toggled.connect(self.refresh_preview)
        self.mode.currentIndexChanged.connect(self.refresh_preview)
        self.set_value(value)

    def value(self):
        return Rainbow(self.enabled.isChecked(), self.mode.currentData(), tuple(self.colors))

    def set_value(self, value):
        self.colors = list(value.colors)
        self.enabled.setChecked(value.enabled)
        self.mode.setCurrentIndex(self.mode.findData(value.mode))
        self.populate(0)

    def populate(self, selected):
        self.stops.clear()
        for i, code in enumerate(self.colors, 1):
            swatch = QtGui.QPixmap(28, 16)
            swatch.fill(QtGui.QColor(code))
            self.stops.addItem(W.QListWidgetItem(QtGui.QIcon(swatch), f"{i}    {code}"))
        self.stops.setCurrentRow(selected)
        self.update_buttons()
        self.refresh_preview()

    def update_buttons(self, *args):
        row, count = self.stops.currentRow(), len(self.colors)
        for button, enabled in zip(self.commands, (True, row >= 0, count > 1 and row >= 0,
                                                   row > 0, 0 <= row < count - 1)):
            button.setEnabled(enabled)

    def choose_color(self, index):
        color = W.QColorDialog.getColor(QtGui.QColor(self.colors[index]), self, "选择彩虹高亮色",
                                        W.QColorDialog.ColorDialogOption.ShowAlphaChannel)
        return color_hex(color)

    def add_color(self):
        row = self.stops.currentRow()
        color = self.choose_color(row)
        if color:
            self.colors.insert(row + 1, color)
            self.populate(row + 1)

    def edit_color(self):
        row = self.stops.currentRow()
        if row >= 0:
            color = self.choose_color(row)
            if color:
                self.colors[row] = color
                self.populate(row)

    def remove_color(self):
        row = self.stops.currentRow()
        if row >= 0 and len(self.colors) > 1:
            self.colors.pop(row)
            self.populate(min(row, len(self.colors) - 1))

    def move_color(self, step):
        row = self.stops.currentRow()
        dest = row + step
        if row >= 0 and 0 <= dest < len(self.colors):
            self.colors.insert(dest, self.colors.pop(row))
            self.populate(dest)

    def refresh_preview(self, *args):
        self.preview.clear()
        scheme = self.value()
        palette = self.plugin.ui.view.palette() if self.plugin.ui else self.palette()
        root = self.preview.invisibleRootItem()
        def item(parent, name, depth, sibling, diagonal):
            node = W.QTreeWidgetItem(parent, [name])
            color = (scheme.background(palette, (depth, sibling, diagonal))
                     if scheme.enabled else self.base_color(depth))
            node.setBackground(0, color)
            node.setForeground(0, readable_text(color, palette.text().color()))
            return node
        first = item(root, "一级 A", 0, 0, 0)
        child = item(first, "二级 A.1", 1, 0, 1)
        item(child, "三级 A.1.1", 2, 0, 2)
        item(first, "二级 A.2", 1, 1, 2)
        item(root, "一级 B", 0, 1, 1)
        self.preview.expandAll()


class PaletteDialog(W.QDialog):
    def __init__(self, plugin):
        super().__init__(plugin.main)
        self.plugin = plugin
        self.original = plugin.palette_snapshot()
        self.original_highlight = plugin.highlight
        self.colors = self.original.copy()
        self.depths = set(range(len(LEVEL_HUES)))
        if plugin.ui:
            self.depths.update(depth for _, depth in plugin.ui.groups.values())
        self.setWindowTitle("分隔符设置")
        self.resize(540, 540)
        outer = W.QVBoxLayout(self)
        scope = W.QLabel("设置适用于此 MO2 实例的所有配置档。点击「确定」应用修改。")
        scope.setWordWrap(True)
        outer.addWidget(scope)
        self.tabs = W.QTabWidget()
        outer.addWidget(self.tabs)
        levels_page = W.QWidget()
        layout = W.QVBoxLayout(levels_page)
        self.tabs.addTab(levels_page, "层级底色")
        self.rows = W.QTreeWidget()
        self.rows.setHeaderLabels(["层级", "底色"])
        self.rows.setRootIsDecorated(False)
        self.rows.setAlternatingRowColors(True)
        self.rows.header().setSectionResizeMode(0, W.QHeaderView.ResizeMode.Stretch)
        self.rows.setAccessibleName("分隔符层级配色")
        layout.addWidget(self.rows)
        edit = W.QHBoxLayout()
        self.edit_button = W.QPushButton("修改底色…")
        self.reset_button = W.QPushButton("恢复本级默认")
        extra = W.QPushButton("添加层级…")
        for button in (self.edit_button, self.reset_button, extra):
            edit.addWidget(button)
        layout.addLayout(edit)
        self.preview = W.QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(42)
        layout.addWidget(self.preview)
        self.rainbow = RainbowPanel(plugin, plugin.highlight, self.swatch)
        self.tabs.addTab(self.rainbow, "彩虹高亮")
        behavior = W.QWidget()
        form = W.QFormLayout(behavior)
        self.send_navigation = W.QComboBox()
        for key, label in SEND_NAVIGATION.items():
            self.send_navigation.addItem(label, key)
        self.send_navigation.setCurrentIndex(self.send_navigation.findData(plugin.send_navigation()))
        form.addRow("发送到分隔符后", self.send_navigation)
        self.tabs.addTab(behavior, "发送行为")
        footer = W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok | W.QDialogButtonBox.StandardButton.Cancel)
        self.import_button = footer.addButton("导入方案…", W.QDialogButtonBox.ButtonRole.ActionRole)
        self.export_button = footer.addButton("导出方案…", W.QDialogButtonBox.ButtonRole.ActionRole)
        outer.addWidget(footer)
        self.edit_button.clicked.connect(self.edit_color)
        self.rows.itemDoubleClicked.connect(lambda *_: self.edit_color())
        self.reset_button.clicked.connect(self.reset_color)
        extra.clicked.connect(self.add_level)
        self.rows.currentItemChanged.connect(self.show_preview)
        self.import_button.clicked.connect(self.import_file)
        self.export_button.clicked.connect(self.export_file)
        footer.accepted.connect(self.accept)
        footer.rejected.connect(self.reject)
        ok = footer.button(W.QDialogButtonBox.StandardButton.Ok)
        ok.setText("确定")
        ok.setDefault(True)
        footer.button(W.QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.populate(0)

    def current_depth(self):
        item = self.rows.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else 0

    def swatch(self, depth):
        palette = self.plugin.ui.view.palette() if self.plugin.ui else self.palette()
        return level_background(palette, depth, self.colors.get(depth, ""))

    def populate(self, selected):
        self.rows.clear()
        for depth in sorted(self.depths | self.colors.keys()):
            item = W.QTreeWidgetItem([f"第 {depth + 1} 级", self.colors.get(depth, "默认")])
            item.setData(0, Qt.ItemDataRole.UserRole, depth)
            swatch = QtGui.QPixmap(28, 16)
            swatch.fill(self.swatch(depth))
            item.setIcon(1, QtGui.QIcon(swatch))
            self.rows.addTopLevelItem(item)
            if depth == selected:
                self.rows.setCurrentItem(item)
        if self.rows.currentItem() is None:
            self.rows.setCurrentItem(self.rows.topLevelItem(0))
        self.show_preview()
        self.rainbow.refresh_preview()

    def show_preview(self, *args):
        depth = self.current_depth()
        bg = self.swatch(depth)
        fg = readable_text(bg, self.palette().buttonText().color())
        self.preview.setStyleSheet(f"background-color: {bg.name()}; color: {fg.name()}; font-weight: bold;")
        self.preview.setText(f"第 {depth + 1} 级分隔符预览")
        self.reset_button.setEnabled(depth in self.colors)

    def edit_color(self):
        depth = self.current_depth()
        initial = QtGui.QColor(self.colors[depth]) if depth in self.colors else self.swatch(depth)
        value = pick_level_color(self, depth, initial)
        if value:
            self.colors[depth] = value
            self.populate(depth)

    def reset_color(self):
        depth = self.current_depth()
        self.colors.pop(depth, None)
        self.populate(depth)

    def add_level(self):
        highest = max(self.depths | self.colors.keys())
        level, ok = W.QInputDialog.getInt(self, "添加层级", "层级编号", min(highest + 2, 2147483647), 1, 2147483647)
        if ok:
            self.depths.add(level - 1)
            self.populate(level - 1)

    def import_file(self):
        name, _ = W.QFileDialog.getOpenFileName(self, "导入分隔符配色方案", "", "JSON 配色方案 (*.json)")
        if name:
            try:
                colors, highlight = read_palette(Path(name).read_text(encoding="utf-8-sig"))
            except (OSError, ValueError, RecursionError) as error:
                W.QMessageBox.warning(self, "导入失败", str(error))
                return
            depth = self.current_depth()
            self.colors = colors
            if highlight is not None:
                self.rainbow.set_value(highlight)
            self.populate(depth)

    def export_file(self):
        name, _ = W.QFileDialog.getSaveFileName(self, "导出分隔符配色方案", "mo2vs-palette.json", "JSON 配色方案 (*.json)")
        if name:
            out = QtCore.QSaveFile(name)
            out.setDirectWriteFallback(False)
            data = palette_text(self.colors, self.rainbow.value()).encode("utf-8")
            if not out.open(QtCore.QIODevice.OpenModeFlag.WriteOnly) or out.write(data) != len(data) or not out.commit():
                message = out.errorString()
                if out.isOpen():
                    out.cancelWriting()
                W.QMessageBox.warning(self, "导出失败", message)

    def accept(self):
        try:
            highlight = self.rainbow.value()
            if self.colors != self.original or highlight != self.original_highlight:
                self.plugin.save_palette(self.colors, highlight)
            mode = self.send_navigation.currentData()
            if mode != self.plugin.send_navigation():
                self.plugin.organizer.setPersistent(PLUGIN, SEND_NAVIGATION_KEY, mode, True)
        except Exception as error:
            W.QMessageBox.warning(self, "保存设置失败", str(error))
            return
        super().accept()


class AliasStyle(W.QProxyStyle):
    """Replace just the label after the MO2 delegate has prepared its colours and flags."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.label = ""
        self.capturing = False
        self.marker = QtGui.QColor()
        self.native_tint = None

    def drawControl(self, control, option, painter, widget=None):
        if self.capturing:
            if control == W.QStyle.ControlElement.CE_ItemViewItem:
                brush = option.backgroundBrush
                if brush.style() != Qt.BrushStyle.NoBrush:
                    self.marker = brush.color()
            return
        if control == W.QStyle.ControlElement.CE_ItemViewItem and (self.label or self.native_tint is not None):
            option = W.QStyleOptionViewItem(option)
            if self.label:
                option.text = self.label
            if self.native_tint is not None:
                bg = self.native_tint
                native = option.backgroundBrush.color()
                base = option.index.data(Qt.ItemDataRole.BackgroundRole)
                if isinstance(base, QtGui.QBrush):
                    base = base.color()
                if option.backgroundBrush.style() != Qt.BrushStyle.NoBrush and native.isValid() and native != base:
                    bg = mix_colors(bg, native, .30)
                option.state &= ~(W.QStyle.StateFlag.State_Selected | W.QStyle.StateFlag.State_MouseOver)
                option.backgroundBrush = QtGui.QBrush(bg)
                option.palette.setColor(QtGui.QPalette.ColorRole.Text, readable_text(bg, option.palette.text().color()))
        self.owner.view.style().drawControl(control, option, painter, self.owner.view)


class RowDelegate(W.QStyledItemDelegate):
    def __init__(self, owner, original):
        super().__init__(owner.view)
        self.owner, self.original = owner, original
        self.use_original_editor_event = True
        # Native closeEditor/commitData connections are replaced by setItemDelegateForColumn.
        self.forward_signals = original is not owner.view.itemDelegate()
        if self.forward_signals:
            original.commitData.connect(self.commitData)
            original.closeEditor.connect(self.closeEditor)
            original.sizeHintChanged.connect(self.sizeHintChanged)

    def body_option(self, option, idx, layout):
        opt = W.QStyleOptionViewItem(option)
        if layout:
            left = self.owner.step * layout.depth if idx.column() == 0 else 0
            opt.rect.adjust(left, len(layout.before) * self.owner.unit,
                            0, -len(layout.after) * self.owner.unit)
        return opt

    def paint(self, painter, option, idx):
        name = self.owner.name(idx)
        layout = self.owner.rows.get(name)
        if layout and not layout.body:
            return
        opt = self.body_option(option, idx, layout)
        label = self.owner.plugin.alias(name) if idx.column() == 0 and name else ""
        scheme = self.owner.plugin.highlight
        key = "m:" + name if name else ""
        position = self.owner.color_positions.get(key) if self.owner.active and scheme.enabled else None
        if position is not None:
            self.owner.alias_style.native_tint = scheme.background(
                opt.palette, position, bool(opt.state & W.QStyle.StateFlag.State_Selected),
                bool(opt.state & W.QStyle.StateFlag.State_MouseOver), key in self.owner.selected_parents)
        if label or position is not None:
            opt.widget = self.owner.style_widget
        if label:
            self.owner.alias_style.label = shown_name(label, name)
        try:
            self.original.paint(painter, opt, idx)
        finally:
            if label:
                self.owner.alias_style.label = ""
            if position is not None:
                self.owner.alias_style.native_tint = None

    def sizeHint(self, option, idx):
        size = QtCore.QSize(self.original.sizeHint(option, idx))
        name = self.owner.name(idx)
        layout = self.owner.rows.get(name)
        if layout:
            size.setHeight((max(1, size.height()) if layout.body else 0) +
                           self.owner.unit * (len(layout.before) + len(layout.after)))
            if idx.column() == 0:
                size.setWidth(size.width() + layout.depth * self.owner.step)
        if idx.column() == 0 and name:
            alias = self.owner.plugin.alias(name)
            if alias:
                size.setWidth(size.width() + option.fontMetrics.horizontalAdvance(alias + "()"))
        return size

    def editorEvent(self, event, model, option, idx):
        layout = self.owner.rows.get(self.owner.name(idx))
        if layout and not layout.body:
            return False
        opt = self.body_option(option, idx, layout)
        if self.use_original_editor_event:
            try:
                return self.original.editorEvent(event, model, opt, idx)
            except RuntimeError as error:
                if "no access to protected" not in str(error):
                    raise
                # SIP disallows direct calls to protected editorEvent on C++-owned
                # delegates. MO2 2.5.2 uses Qt's standard checkbox handling.
                self.use_original_editor_event = False
        return super().editorEvent(event, model, opt, idx)

    def helpEvent(self, event, view, option, idx):
        return self.original.helpEvent(event, view, self.body_option(option, idx, self.owner.rows.get(self.owner.name(idx))), idx)

    def createEditor(self, parent, option, idx):
        return self.original.createEditor(parent, option, idx)

    def setEditorData(self, editor, idx):
        self.original.setEditorData(editor, idx)

    def setModelData(self, editor, model, idx):
        self.original.setModelData(editor, model, idx)

    def destroyEditor(self, editor, idx):
        self.original.destroyEditor(editor, idx)

    def updateEditorGeometry(self, editor, option, idx):
        self.original.updateEditorGeometry(editor, self.body_option(option, idx, self.owner.rows.get(self.owner.name(idx))), idx)

    def detach(self):
        if self.forward_signals:
            self.original.commitData.disconnect(self.commitData)
            self.original.closeEditor.disconnect(self.closeEditor)
            self.original.sizeHintChanged.disconnect(self.sizeHintChanged)


class BandOverlay(W.QWidget):
    """Transparent paint surface in the existing viewport; real rows keep their QModelIndex."""
    def __init__(self, owner):
        super().__init__(owner.view.viewport())
        self.owner = owner
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(self.parentWidget().rect())
        self.show()

    def paintEvent(self, event):
        owner = self.owner
        if not owner.active:
            return
        painter = QtGui.QPainter(self)
        palette = owner.view.palette()
        for key in owner.headers_in_view(event.rect()):
            rect = owner.rect(key)
            if not rect.intersects(event.rect()):
                continue
            group, depth = owner.groups[key]
            selected = key == owner.group_selection
            drop_inside = owner.drop_target and owner.drop_target[:2] == (key, "inside")
            scheme = owner.plugin.highlight
            marks = owner.group_marks.get(key, ())
            if scheme.enabled:
                bg = scheme.background(palette, owner.color_positions[key], selected, key == owner.hover_group,
                                       key in owner.selected_parents, marks)
            else:
                bg = owner.background(group, depth)
            if drop_inside:
                bg = palette.highlight().color()
            painter.fillRect(rect, bg)
            color = readable_text(bg, palette.highlightedText().color() if selected else palette.buttonText().color())
            if selected or drop_inside:
                painter.fillRect(rect.left(), rect.top(), 3, rect.height(), color)
            for i, mark in enumerate(marks):
                painter.fillRect(rect.right() - 4 * i - 3, rect.top(), 4, rect.height(), QtGui.QColor(mark.name()))
            painter.setPen(color)
            arrow = owner.arrow_rect(depth, rect)
            icon = W.QStyleOption()
            icon.initFrom(owner.view)
            icon.rect = arrow.adjusted(3, 3, -3, -3)
            icon.palette.setColor(QtGui.QPalette.ColorRole.ButtonText, color)
            icon.palette.setColor(QtGui.QPalette.ColorRole.WindowText, color)
            direction = (W.QStyle.PrimitiveElement.PE_IndicatorArrowRight if group.uid in owner.closed
                         else W.QStyle.PrimitiveElement.PE_IndicatorArrowDown)
            owner.view.style().drawPrimitive(direction, icon, painter, owner.view)
            text_rect = QtCore.QRect(rect)
            text_rect.setLeft(arrow.right() + 4)
            font = owner.view.font()
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             painter.fontMetrics().elidedText(group.title, Qt.TextElideMode.ElideRight, max(0, text_rect.width())))
        if owner.drop_target and owner.drop_target[1] != "inside":
            _, _, y, depth = owner.drop_target
            painter.setPen(QtGui.QPen(palette.highlight().color(), 2))
            left = max(0, owner.name_x() + depth * owner.step)
            painter.drawLine(left, y, self.width(), y)
            painter.drawEllipse(QtCore.QPoint(left + 2, y), 2, 2)


def filter_segments(text):
    return [part for part in re.split(r"\|\||OR|[|;]", text) if part]


def alias_queries(text, names, alias_for):
    """Let MO2 evaluate the AND terms that were not supplied by an alias."""
    segments = [[(w, w.casefold()) for w in s.split(" ") if w] for s in filter_segments(text)]
    queries = {}
    for name in names:
        alias = alias_for(name)
        if alias:
            original, label = name.casefold(), shown_name(alias, name).casefold()
            for words in segments:
                remaining = [word for word, folded in words if folded in original or folded not in label]
                if len(remaining) < len(words):
                    queries.setdefault(" ".join(remaining), set()).add(name)
    return queries


def matching_csv(text, priorities, remove_priority):
    """Keep MO2's formatting and multiline fields in a visible-only export."""
    lines = text.splitlines(keepends=True)
    reader = csv.reader(lines)
    output, start = [], 0
    for number, fields in enumerate(reader):
        record = "".join(lines[start:reader.line_num])
        start = reader.line_num
        if not fields:
            continue
        if number == 0 and fields[0] != "#Mod_Priority":
            raise ValueError("无法识别 MO2 的导出优先级列。")
        if number == 0 or int(fields[0]) in priorities:
            output.append(record.partition(",")[2] if remove_priority else record)
    return "".join(output)


class AliasSearch(QtCore.QObject):
    """Extend the host's text query while letting MO2 evaluate its other columns and criteria."""
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.edit = owner.plugin.main.findChild(W.QLineEdit, "modFilterEdit")
        self.proxy = owner.view.model()
        self.update_native = getattr(self.proxy, "updateFilter", None)
        self.allowed = None
        self.csv_preview = None
        self.expanded = self.busy = False
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.sync)
        if self.edit is not None and self.update_native is not None:
            owner.listen(self.edit.textChanged, self.queue)
            owner.listen(self.proxy.filterInvalidated, self.queue)
            base = self.proxy
            while isinstance(base, QtCore.QAbstractProxyModel) and base.sourceModel() is not None:
                base = base.sourceModel()
            for signal in (base.dataChanged, base.modelReset, base.rowsRemoved, base.rowsInserted):
                owner.listen(signal, self.queue)
            owner.listen(owner.view.header().sectionResized, self.column_changed)
            self.queue()

    def column_changed(self, column, old_size, new_size):
        if bool(old_size) != bool(new_size):
            self.queue()

    def queue(self, *args):
        if (not self.busy and self.update_native is not None and self.edit is not None
                and (self.edit.text() or self.expanded)):
            self.timer.start(0)

    def names(self, ids):
        result = set()
        def visit(parent):
            for row in range(self.proxy.rowCount(parent)):
                idx = self.proxy.index(row, 0, parent)
                number = idx.data(INDEX_ROLE)
                if isinstance(number, int) and 0 <= number < len(ids):
                    result.add(ids[number])
                if self.proxy.hasChildren(idx):
                    visit(idx)
        visit(QtCore.QModelIndex())
        return result

    def sync(self):
        plugin = self.owner.plugin
        if self.busy or not plugin.enabled or self.edit is None or self.update_native is None:
            return
        text = self.edit.text()
        self.busy = True
        try:
            previous = self.expanded
            self.expanded, self.allowed = False, None
            if previous:
                self.update_native(text)
            if not text.strip() or self.owner.view.isColumnHidden(0):
                return
            ids = list(plugin.mods.allMods())
            queries = alias_queries(text, ids, plugin.alias)
            if not queries:
                return
            native = self.names(ids)
            hits = set()
            for remaining, candidates in queries.items():
                self.update_native(remaining or " ")
                hits.update(candidates.intersection(self.names(ids)))
            extra = hits - native
            if not extra:
                self.update_native(text)
                return
            # MO2's OR branches are substring searches. Restrict any collateral
            # name/notes matches to the exact union of native and alias results.
            alternatives = [" ".join(filter_segments(n)).strip() or " " for n in sorted(extra)]
            self.update_native(";".join([text, *alternatives]))
            wanted = native | hits
            result = self.names(ids)
            if not wanted.issubset(result):
                self.update_native(" ")
                result = self.names(ids)
            if result - wanted:
                self.allowed = wanted
                self.correct_count()
            self.expanded = True
        except Exception as error:
            self.allowed, self.expanded = None, False
            self.update_native(text)
            plugin.report(error)
        finally:
            self.busy = False
            plugin.schedule()

    def hidden_rows(self):
        hidden = set()
        if self.allowed is None:
            return hidden
        def keep(idx):
            children = [keep(self.proxy.index(i, 0, idx)) for i in range(self.proxy.rowCount(idx))]
            show = self.owner.name(idx) in self.allowed or any(children)
            if not show:
                ref = QtCore.QPersistentModelIndex(idx)
                if ref in self.owner.own_hidden or not self.owner.view.isRowHidden(idx.row(), idx.parent()):
                    hidden.add(ref)
            return show
        for row in range(self.proxy.rowCount()):
            keep(self.proxy.index(row, 0))
        return hidden

    def correct_count(self):
        counter = self.owner.plugin.main.findChild(W.QLCDNumber, "activeModsCounter")
        if counter is not None:
            plugin = self.owner.plugin
            regular = [n for n in self.allowed if plugin.regular(plugin.mods.getMod(n))]
            enabled = sum(bool(plugin.mods.state(n) & mobase.ModState.ACTIVE) for n in regular)
            counter.display(enabled)
            counter.setToolTip(f"本次筛选匹配 {len(regular)} 个普通 Mod，其中 {enabled} 个已启用。")

    def restrict_selection(self, selected):
        if self.allowed is not None and not self.busy:
            selection = self.owner.view.selectionModel()
            for span in selected:
                for row in range(span.top(), span.bottom() + 1):
                    idx = self.proxy.index(row, 0, span.parent())
                    name = self.owner.name(idx)
                    if name and name not in self.allowed:
                        selection.select(idx, QtCore.QItemSelectionModel.SelectionFlag.Deselect |
                                         QtCore.QItemSelectionModel.SelectionFlag.Rows)

    def bulk_actions(self, menu):
        # MO2 enumerates its proxy rather than checking QTreeView's hidden rows.
        # Only replace the two bulk actions when a substring collision needs a mask.
        if self.allowed is None or menu.metaObject().className() != "ModListGlobalContextMenu":
            return
        for enabled, label in ((True, "Enable all matching mods"), (False, "Disable all matching mods")):
            text = QtCore.QCoreApplication.translate("ModListGlobalContextMenu", label)
            original = next((a for a in menu.actions() if a.text() == text), None)
            if original is None or not original.isVisible():
                continue
            action = QtGui.QAction(text, menu)
            action.triggered.connect(lambda checked=False, enable=enabled: self.set_matching_active(enable))
            menu.insertAction(original, action)
            original.setVisible(False)

    def set_matching_active(self, enabled):
        plugin = self.owner.plugin
        try:
            plugin.require_current()
            if self.allowed is None:
                return
            names = [n for n in plugin.order if n in self.allowed and plugin.regular(plugin.mods.getMod(n))
                     and bool(plugin.mods.state(n) & mobase.ModState.ACTIVE) != enabled]
            path, text = plugin.path, self.edit.text()
            verb = "启用" if enabled else "停用"
            if names and W.QMessageBox.question(plugin.main, "确认", f"{verb}筛选匹配的 {len(names)} 个 Mod？",
                                                W.QMessageBox.StandardButton.Yes | W.QMessageBox.StandardButton.No,
                                                W.QMessageBox.StandardButton.No) == W.QMessageBox.StandardButton.Yes:
                if self.timer.isActive():
                    self.timer.stop()
                    self.sync()
                plugin.require_current()
                if plugin.path != path or self.edit.text() != text or not set(names).issubset(self.allowed or set()):
                    raise RuntimeError("配置档或筛选结果已变化，请重试。")
                plugin.mods.setActive(names, enabled)
        except Exception as error:
            plugin.report(error)

    def export_dialog(self, dialog):
        if self.csv_preview is not None and dialog.metaObject().className() == "SaveTextAsDialog":
            priorities, extra = self.csv_preview
            self.csv_preview = None
            editor = dialog.findChild(W.QTextEdit, "textEdit")
            if editor is not None:
                try:
                    filtered = matching_csv(editor.toPlainText(), priorities, extra)
                except (ValueError, csv.Error):
                    editor.clear()
                    raise
                editor.setPlainText(filtered)
            return
        if self.allowed is None:
            return
        def tr(text):
            return QtCore.QCoreApplication.translate("ModListViewActions", text)
        if dialog.windowTitle() != tr("Export to csv"):
            return
        visible = next((w for w in dialog.findChildren(W.QRadioButton)
                        if w.text() == tr("All currently visible mods in the mod list")), None)
        priority = next((w for w in dialog.findChildren(W.QCheckBox) if w.text() == tr("Mod_Priority")), None)
        if visible and priority:
            # MO2 builds the CSV after this dialog returns and presents the text in
            # a second dialog before saving/copying. Priority identifies rows even
            # if the user omitted the name and priority columns.
            def accepted():
                if visible.isChecked() and self.allowed is not None:
                    self.csv_preview = ({self.owner.plugin.mods.priority(n) for n in self.allowed},
                                        not priority.isChecked())
                    priority.setChecked(True)
                    QtCore.QTimer.singleShot(0, self.clear_csv_preview)
            dialog.accepted.connect(accepted)

    def clear_csv_preview(self):
        self.csv_preview = None

    def dispose(self):
        self.timer.stop()
        if self.expanded:
            self.update_native(self.edit.text())


class NativeList(QtCore.QObject):
    def __init__(self, plugin, view):
        super().__init__(view)
        self.plugin, self.view = plugin, view
        self.rows, self.locations, self.indexes, self.groups, self.paths = {}, {}, {}, {}, {}
        self.ids, self.free_headers = [], []
        self.free_offset, self.context_keys = 0, None
        self.pending_send = None
        self.own_hidden = set()
        self.group_selection = None
        self.hover_group = None
        self.group_marks, self.selected_parents = {}, set()
        self.opened_sources, self.source_keys = set(), {}
        self.color_positions = {}
        self.viewport_tracking = view.viewport().hasMouseTracking()
        view.viewport().setMouseTracking(True)
        self.active = self.desc = self.swallow_release = self.sending_release = False
        self.press = self.press_keys = self.drag_keys = self.drop_target = None
        self.closed = set()
        self.fold_file = self.fold_settings = None
        self.search_text, self.search_closed = "", set()
        self.search_opened, self.native_search_choices = set(), set()
        self.unit = max(20, view.fontMetrics().height() + 6)
        self.step = max(16, view.indentation())
        self.prio_column = view.model().columnCount() - 2   # MO2 2.5.2: Priority immediately precedes Notes.
        self.combo = plugin.main.findChild(W.QComboBox, "groupCombo")
        self.filter_button = plugin.main.findChild(W.QPushButton, "clearFiltersButton")
        self.normal_uniform = view.uniformRowHeights()
        self.normal_scroll = view.verticalScrollMode()
        self.style_widget = W.QWidget()
        self.alias_style = AliasStyle(self)
        self.alias_style.setParent(self.style_widget)
        self.style_widget.setStyle(self.alias_style)
        self.saved, self.delegates = [], []
        for column in range(view.model().columnCount()):
            original = view.itemDelegateForColumn(column)
            self.saved.append(original)
            wrapper = RowDelegate(self, original or view.itemDelegate())
            view.setItemDelegateForColumn(column, wrapper)
            self.delegates.append(wrapper)
        self.overlay = BandOverlay(self)
        self.auto_scroll = QtCore.QTimer(self)
        self.auto_scroll.setInterval(55)
        self.auto_scroll.timeout.connect(self.scroll_drag)
        self.mark_timer = QtCore.QTimer(self)
        self.mark_timer.setSingleShot(True)
        self.mark_timer.setInterval(85)  # MO2 updates conflict markers on a 50 ms timer.
        self.mark_timer.timeout.connect(self.refresh_marks)
        self.signals = []
        self.search = AliasSearch(self)
        model = view.model()
        while model is not None:
            self.listen(model.modelAboutToBeReset, self.model_resetting)
            for sig in (model.modelReset, model.layoutChanged, model.dataChanged, model.rowsInserted,
                        model.rowsRemoved, model.rowsMoved):
                self.listen(sig, plugin.schedule)
            model = model.sourceModel() if isinstance(model, QtCore.QAbstractProxyModel) else None
        self.listen(view.header().sortIndicatorChanged, plugin.schedule)
        self.listen(view.header().sortIndicatorChanged, self.cancel_send_navigation)
        if self.search.edit is not None:
            self.listen(self.search.edit.textChanged, self.cancel_send_navigation)
        self.listen(view.selectionModel().selectionChanged, self.native_selection_changed)
        self.esp_view = plugin.main.findChild(W.QTreeView, "espList")
        if self.esp_view and self.esp_view.selectionModel():
            self.listen(self.esp_view.selectionModel().selectionChanged, self.schedule_marks)
        self.listen(view.expanded, self.native_fold_changed)
        self.listen(view.collapsed, self.native_fold_changed)
        if self.combo:
            self.listen(self.combo.currentIndexChanged, plugin.schedule)
            self.listen(self.combo.currentIndexChanged, self.cancel_send_navigation)
        self.listen(view.horizontalScrollBar().valueChanged, self.update_overlay)
        self.listen(view.verticalScrollBar().valueChanged, self.update_overlay)
        self.listen(view.verticalScrollBar().actionTriggered, self.cancel_send_navigation)
        view.installEventFilter(self)
        view.viewport().installEventFilter(self)
        self.menu_hook = MenuHook(self)
        W.QApplication.instance().installEventFilter(self.menu_hook)

    def listen(self, signal, fn):
        signal.connect(fn)
        self.signals.append((signal, fn))

    def name(self, idx):
        if not idx.isValid():
            return None
        idx_num = idx.data(INDEX_ROLE)
        return self.ids[idx_num] if isinstance(idx_num, int) and 0 <= idx_num < len(self.ids) else None

    def name_x(self):
        return self.view.header().sectionViewportPosition(0)

    def background(self, group, depth):
        return level_background(self.view.palette(), depth, self.plugin.level_color(depth) or group.color)

    def schedule_marks(self, *args):
        if self.active and self.groups:
            self.mark_timer.start()

    def update_selected_parents(self):
        self.selected_parents = set()
        for idx in self.view.selectionModel().selectedRows(0):
            self.selected_parents.update(self.paths.get("m:" + str(self.name(idx)), ()))
            parent = idx.parent()
            while parent.isValid():
                self.selected_parents.add("m:" + str(self.name(parent)))
                parent = parent.parent()
        if self.group_selection:
            self.selected_parents.update(self.paths.get(self.group_selection, ()))

    def refresh_marks(self):
        # The 2.5.2 view computes conflict and plugin-origin colours inside its C++
        # delegate. Read that delegate's style option even for folded virtual rows.
        marks = {}
        if self.active and (self.view.selectionModel().hasSelection() or
                            (self.esp_view and self.esp_view.selectionModel().hasSelection())):
            option = W.QStyleOptionViewItem()
            option.initFrom(self.view)
            option.widget = self.style_widget
            option.rect = QtCore.QRect(0, 0, 100, self.unit)
            picture = QtGui.QPicture()
            painter = QtGui.QPainter(picture)
            self.alias_style.capturing = True
            try:
                for name, ref in self.indexes.items():
                    parents = self.paths.get("m:" + name, ())
                    if not parents or not ref.isValid() or name.endswith("_separator"):
                        continue
                    self.alias_style.marker = QtGui.QColor()
                    self.delegates[0].original.paint(painter, option, QtCore.QModelIndex(ref))
                    marker = self.alias_style.marker
                    if marker.isValid() and marker.alpha():
                        for key in parents:
                            colors = marks.setdefault(key, [])
                            if marker not in colors:
                                colors.append(marker)
            finally:
                self.alias_style.capturing = False
                painter.end()
        if marks != self.group_marks:
            self.group_marks = marks
            self.overlay.update()

    def arrow_rect(self, depth, rect):
        side = min(18, self.unit)
        return QtCore.QRect(self.name_x() + self.step * depth + 2, rect.center().y() - side // 2, side, side)

    def update_overlay(self, *args):
        self.overlay.setGeometry(self.view.viewport().rect())
        if args and not self.drag_keys:
            self.sync_hover()
        self.overlay.update()

    def sync_hover(self):
        viewport = self.view.viewport()
        if self.active and self.groups and viewport.underMouse():
            screen = QtGui.QCursor.pos()
            pos = QtCore.QPointF(viewport.mapFromGlobal(screen))
            event = QtGui.QHoverEvent(QtCore.QEvent.Type.HoverMove, pos, QtCore.QPointF(screen), pos)
            W.QApplication.sendEvent(viewport, event)
        else:
            self.update_hover()

    def update_hover(self, point=None):
        key = self.hit(point) if point is not None else None
        hovered = key if key in self.groups else None
        if hovered != self.hover_group:
            self.hover_group = hovered
            self.overlay.update()
        if hovered is not None:
            # The band shares a QModelIndex with its anchor mod. Clear Qt's row
            # and branch hover without sending a widget Leave or changing selection.
            viewport = self.view.viewport()
            leave = QtGui.QHoverEvent(QtCore.QEvent.Type.HoverLeave, QtCore.QPointF(-1, -1),
                                      QtCore.QPointF(viewport.mapToGlobal(point)), QtCore.QPointF(point))
            W.QApplication.sendEvent(viewport, leave)
        return hovered is not None

    def set_hidden(self, wanted):
        for refs, hide in ((self.own_hidden - wanted, False), (wanted - self.own_hidden, True)):
            for ref in refs:
                if ref.isValid():
                    self.view.setRowHidden(ref.row(), ref.parent(), hide)
        self.own_hidden = wanted

    def model_resetting(self, *args):
        self.active = False
        self.ids = []
        self.group_marks.clear()
        self.selected_parents.clear()
        self.hover_group = None
        self.context_keys = None
        self.cancel()

    def native_fold_changed(self, idx):
        if self.search_text and not self.search.busy and not self.plugin.busy:
            parts = []
            while idx.isValid():
                parts.append((self.name(idx), str(idx.data())))
                idx = idx.parent()
            path = tuple(reversed(parts))
            self.native_search_choices.add(path)
            self.search_opened.discard(path)
        self.plugin.schedule()

    def expose_search_paths(self, searching, masked):
        if not searching and not self.search_opened:
            return
        view, model = self.view, self.view.model()
        # Automatic expansion during a search must not change MO2's own saved folds.
        with QtCore.QSignalBlocker(view):
            def visit(parent, path):
                for row in range(model.rowCount(parent)):
                    idx = model.index(row, 0, parent)
                    if not model.hasChildren(idx):
                        continue
                    name = self.name(idx)
                    key = path + ((name, str(idx.data())),)
                    if searching:
                        if (name not in self.source_keys and key not in self.native_search_choices
                                and QtCore.QPersistentModelIndex(idx) not in masked
                                and not view.isExpanded(idx)):
                            self.search_opened.add(key)
                            view.setExpanded(idx, True)
                    elif key in self.search_opened:
                        view.setExpanded(idx, False)
                    visit(idx, key)
            visit(QtCore.QModelIndex(), ())
        if not searching:
            self.search_opened.clear()

    def rebuild(self):
        view = self.view
        self.ids = list(self.plugin.mods.allMods())
        self.active = self.plugin.valid and (not self.combo or self.combo.currentIndex() == 0) and (
            view.header().sortIndicatorSection() == self.prio_column)
        self.desc = view.header().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        if self.plugin.valid and self.fold_file != self.plugin.path:
            self.fold_file = self.plugin.path
            self.search_closed.clear()
            self.search_opened.clear()
            self.native_search_choices.clear()
            self.fold_settings = QtCore.QSettings(str(self.fold_file.with_name(FOLD_FILE)),
                                                  QtCore.QSettings.Format.IniFormat)
        self.closed = set()
        text = self.search.edit.text().strip() if self.search.edit is not None else ""
        if text != self.search_text:
            self.search_text = text
            self.search_closed.clear()
            self.native_search_choices.clear()
        masked = self.search.hidden_rows()
        self.rows, self.locations, self.indexes, self.groups, self.paths = {}, {}, {}, {}, {}
        self.free_headers = []
        self.source_keys = {}
        self.color_positions = {}
        def index_groups(group, depth, first):
            sibling = 0
            for child in group.children:
                key = key_for(child)
                diagonal = first + sibling
                if isinstance(child, Section):
                    folded = (child.uid in self.search_closed if self.search_text else
                              self.fold_settings and self.fold_settings.contains(self.fold_key(child.uid)))
                    if folded:
                        self.closed.add(child.uid)
                    if child.source and child.source in child.children:
                        mod = self.plugin.mods.getMod(child.source)
                        if mod is not None and mod.isSeparator():
                            self.source_keys[child.source] = key
                    index_groups(child, depth + 1, diagonal + 1)
                elif child != group.source and child.endswith("_separator"):
                    mod = self.plugin.mods.getMod(child)
                    if mod is None or not mod.isSeparator():
                        continue
                else:
                    continue
                self.color_positions[key] = (depth, sibling, diagonal)
                sibling += 1
        if self.active:
            index_groups(self.plugin.root, 0, 0)
        self.expose_search_paths(bool(text), masked)
        if self.search.allowed is not None:
            self.search.restrict_selection(view.selectionModel().selection())
        for ref in list(self.opened_sources):
            if not ref.isValid() or self.name(QtCore.QModelIndex(ref)) not in self.source_keys:
                if ref.isValid():
                    view.setExpanded(QtCore.QModelIndex(ref), False)
                self.opened_sources.discard(ref)
        if not self.active or not any(isinstance(c, Section) for c in self.plugin.root.children):
            self.group_selection = None
            self.group_marks.clear()
            self.selected_parents.clear()
            self.hover_group = None
            self.set_hidden(masked)
            view.setUniformRowHeights(self.normal_uniform)
            if view.verticalScrollMode() != self.normal_scroll:
                view.setVerticalScrollMode(self.normal_scroll)
            view.doItemsLayout()
            self.update_overlay()
            return
        view.setUniformRowHeights(False)
        if view.verticalScrollMode() != W.QAbstractItemView.ScrollMode.ScrollPerPixel:
            view.setVerticalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)
        model = view.model()

        def scan(parent):
            for i in range(model.rowCount(parent)):
                idx = model.index(i, 0, parent)
                if not idx.isValid():
                    continue
                ref = QtCore.QPersistentModelIndex(idx)
                if ref in masked or (view.isRowHidden(i, parent) and ref not in self.own_hidden):
                    continue
                name = self.name(idx)
                if name is not None:
                    self.indexes[name] = ref
                if name in self.source_keys and model.hasChildren(idx) and not view.isExpanded(idx):
                    self.opened_sources.add(ref)
                    view.setExpanded(idx, True)
                if view.isExpanded(idx) and model.hasChildren(idx):
                    scan(idx)

        scan(QtCore.QModelIndex())
        filtering = bool(text) or (self.filter_button is not None and not self.filter_button.isHidden())
        visible = set()

        def qualifies(group):
            children = [qualifies(c) if isinstance(c, Section) else c in self.indexes for c in group.children]
            show = any(children) or (not children and not filtering)
            if show:
                visible.add(group.uid)
            return show

        qualifies(self.plugin.root)
        pending, last = [], None

        def place(name, chain, body):
            nonlocal pending, last
            row = NativeRow(pending, [], body, len(chain))
            self.rows[name], pending, last = row, [], name
            if name not in self.source_keys:
                self.locations["m:" + name] = (name, "body", 0)
            for i, heading in enumerate(row.before):
                self.locations[heading] = (name, "before", i)

        def walk(parent, chain, show):
            nonlocal pending, last
            children = reversed(parent.children) if self.desc else parent.children
            for node in children:
                key = key_for(node)
                self.paths[key] = chain
                if isinstance(node, Section):
                    self.groups[key] = (node, len(chain))
                    if show and node.uid in visible:
                        pending.append(key)
                    walk(node, chain + (key,), show and node.uid not in self.closed)
                elif node in self.indexes and node not in self.rows:
                    place(node, chain, show and node not in self.source_keys)

        walk(self.plugin.root, (), True)
        if pending:
            if last is None and self.indexes:
                last = next(iter(self.indexes))
                row = self.rows.setdefault(last, NativeRow())
                row.before.extend(pending)
                part = "before"
            elif last is not None:
                self.rows[last].after.extend(pending)
                part = "after"
            else:
                part = "free"
                self.free_headers = pending
            for i, heading in enumerate(pending):
                self.locations[heading] = (last, part, i)
        hidden = masked
        for name, row in self.rows.items():
            if not (row.body or row.before or row.after):
                ref = self.indexes[name]
                # Hiding a real MO2 parent also hides children outside this virtual group.
                if not model.hasChildren(QtCore.QModelIndex(ref)):
                    hidden.add(ref)
        self.free_offset = min(self.free_offset, max(0, len(self.free_headers) * self.unit - view.viewport().height()))
        self.set_hidden(hidden)
        if self.group_selection not in self.locations:
            self.group_selection = None
        view.doItemsLayout()
        self.update_selected_parents()
        self.sync_hover()
        self.schedule_marks()
        self.update_overlay()

    def rect(self, key):
        loc = self.locations.get(key)
        if not loc:
            return QtCore.QRect()
        name, part, offset = loc
        width = self.view.viewport().width()
        if part == "free":
            return QtCore.QRect(0, offset * self.unit - self.free_offset, width, self.unit)
        ref = self.indexes.get(name)
        if not ref or not ref.isValid():
            return QtCore.QRect()
        geometry = self.view.visualRect(QtCore.QModelIndex(ref))
        if geometry.isEmpty():
            return QtCore.QRect()
        row = self.rows[name]
        top = geometry.top()
        if part == "body":
            return QtCore.QRect(0, top + self.unit * len(row.before), width,
                                max(0, geometry.height() - self.unit * (len(row.before) + len(row.after))) if row.body else 0)
        if part == "after":
            top += geometry.height() - self.unit * len(row.after)
        return QtCore.QRect(0, top + self.unit * offset, width, self.unit)

    def row_at(self, y):
        # Use the area of a visible column, including when the pointer is over indentation.
        header = self.view.header()
        x = max(0, min(self.view.viewport().width() // 2, header.length() - header.offset() - 1))
        return self.view.indexAt(QtCore.QPoint(x, y))

    def send_origin(self, moving):
        # Keep a stationary visible row at its pixel offset even if a moved row above it disappears.
        bar = self.view.verticalScrollBar()
        y = 0
        while y < self.view.viewport().height():
            key = self.hit(QtCore.QPoint(0, y))
            if key in self.locations:
                rect = self.rect(key)
            else:
                idx = self.row_at(y)
                name = self.name(idx)
                if not idx.isValid():
                    break
                key = key_for(name) if name in self.plugin.members else None
                rect = self.view.visualRect(idx)
            if key and key not in moving:
                return key, rect.top(), bar.value()
            y = max(y + 1, rect.bottom() + 1)
        return None, 0, bar.value()

    def send_row(self, key, expand=False):
        """Resolve a fresh view index and the exact band/body after a model reset."""
        missing = QtCore.QModelIndex(), QtCore.QRect()
        if key in self.locations:
            ref = self.indexes.get(self.locations[key][0])
            return (QtCore.QModelIndex(ref) if ref else QtCore.QModelIndex()), self.rect(key)
        if not key.startswith("m:") or key[2:] not in self.ids:
            return missing
        model = self.view.model()
        hits = model.match(model.index(0, 0), INDEX_ROLE, self.ids.index(key[2:]), 1,
                           Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive)
        if not hits:
            return missing
        idx = hits[0]
        ancestors = []
        node = idx
        while node.isValid():
            if self.view.isRowHidden(node.row(), node.parent()):
                return missing
            node = node.parent()
            if node.isValid() and not self.view.isExpanded(node):
                ancestors.append(node)
        if ancestors:
            if not expand:
                return missing
            for ancestor in reversed(ancestors):
                self.view.expand(ancestor)
            self.rebuild()
        if self.groups:
            return idx, self.rect(key)
        return idx, self.view.visualRect(idx)

    def select_send_destination(self, key, idx, remaining):
        if key.startswith("g:"):
            self.choose_group(key)
            return
        rows = QtCore.QItemSelection(idx, idx)
        for other in remaining:
            member, rect = self.send_row(other)
            if member.isValid() and not rect.isEmpty():
                rows.select(member, member)
        selection = self.view.selectionModel()
        flags = QtCore.QItemSelectionModel.SelectionFlag
        self.group_selection = None
        selection.select(rows, flags.ClearAndSelect | flags.Rows)
        selection.setCurrentIndex(idx, flags.NoUpdate)

    def cancel_send_navigation(self, *args):
        self.pending_send = None

    def after_send(self, origin, destinations):
        plugin, path, layout = self.plugin, self.plugin.path, self.plugin.raw
        ticket = self.pending_send = object()

        def position():
            if self.pending_send is not ticket or plugin.ui is not self or not plugin.valid:
                return
            self.pending_send = None
            try:
                if plugin.current_path() != path:
                    return
                plugin.refresh()
                if not plugin.valid or plugin.raw != layout:
                    return
                bar = self.view.verticalScrollBar()
                for i, key in enumerate(destinations):
                    idx, rect = self.send_row(key, expand=True)
                    if not rect.isEmpty():
                        self.select_send_destination(key, idx, destinations[i + 1:])
                        idx, rect = self.send_row(key)
                        self.position_send_row(idx, rect, (self.view.viewport().height() - rect.height()) // 2)
                        return
                key, top, previous = origin
                if key:
                    idx, rect = self.send_row(key)
                    if not rect.isEmpty():
                        self.position_send_row(idx, rect, top)
                        return
                bar.setValue(previous)
            except (RuntimeError, ValueError) as error:
                plugin.report(error)

        # MO2 can rebuild the priority proxy asynchronously. Never retain an index across refresh(True).
        plugin.organizer.onNextRefresh(lambda: QtCore.QTimer.singleShot(0, position), True)

    def position_send_row(self, idx, rect, top):
        bar = self.view.verticalScrollBar()
        if self.free_headers:
            limit = max(0, len(self.free_headers) * self.unit - self.view.viewport().height())
            self.free_offset = max(0, min(limit, self.free_offset + rect.top() - top))
            self.overlay.update()
        elif self.view.verticalScrollMode() == W.QAbstractItemView.ScrollMode.ScrollPerPixel:
            bar.setValue(bar.value() + rect.top() - top)
        elif idx.isValid():
            self.view.scrollTo(idx, W.QAbstractItemView.ScrollHint.PositionAtTop)
            bar.setValue(bar.value() + (self.view.visualRect(idx).top() - top) // max(1, rect.height()))

    def headers_in_view(self, area):
        if self.free_headers:
            return self.free_headers[max(0, (area.top() + self.free_offset) // self.unit):
                                     (area.bottom() + self.free_offset) // self.unit + 1]
        idx = self.row_at(max(0, area.top()))
        result = []
        while idx.isValid():
            idx = idx.siblingAtColumn(0)
            if self.view.visualRect(idx).top() > area.bottom():
                break
            row = self.rows.get(self.name(idx))
            if row:
                result.extend(row.before)
                result.extend(row.after)
            idx = self.view.indexBelow(idx)
        return result

    def hit(self, point):
        if not self.active:
            return None
        if self.free_headers:
            i = (point.y() + self.free_offset) // self.unit
            return self.free_headers[i] if 0 <= i < len(self.free_headers) else None
        name = self.name(self.row_at(point.y()))
        row = self.rows.get(name)
        if row is None:
            return None
        for key in row.before + row.after:
            if self.rect(key).contains(point):
                return key
        return "m:" + name if row.body and name in self.plugin.members else None

    def dispose(self):
        self.cancel()
        self.active = False
        self.mark_timer.stop()
        self.view.viewport().setMouseTracking(self.viewport_tracking)
        self.view.removeEventFilter(self)
        self.view.viewport().removeEventFilter(self)
        W.QApplication.instance().removeEventFilter(self.menu_hook)
        for signal, fn in self.signals:
            signal.disconnect(fn)
        self.search.dispose()
        self.expose_search_paths(False, set())
        self.set_hidden(set())
        for ref in self.opened_sources:
            if ref.isValid():
                self.view.setExpanded(QtCore.QModelIndex(ref), False)
        for i, wrapper in enumerate(self.delegates):
            wrapper.detach()
            if self.view.itemDelegateForColumn(i) is wrapper:
                self.view.setItemDelegateForColumn(i, self.saved[i])
            wrapper.deleteLater()
        self.overlay.hide()
        self.overlay.deleteLater()
        self.style_widget.deleteLater()
        self.view.setUniformRowHeights(self.normal_uniform)
        self.view.setVerticalScrollMode(self.normal_scroll)
        self.view.doItemsLayout()
        self.deleteLater()

    def selected(self):
        if self.group_selection:
            return [self.group_selection]
        names = (self.name(idx) for idx in self.view.selectionModel().selectedRows(0))
        return [self.source_keys.get(name, "m:" + name) for name in names if name in self.plugin.members]

    def can_alias(self, keys):
        return (self.plugin.valid and len(keys) == 1 and keys[0].startswith("m:")
                and keys[0][2:] in self.plugin.members
                and self.plugin.regular(self.plugin.mods.getMod(keys[0][2:])))

    def native_selection_changed(self, selected, deselected):
        self.search.restrict_selection(selected)
        if self.group_selection and not selected.isEmpty():
            self.group_selection = None
        self.update_selected_parents()
        self.overlay.update()
        self.schedule_marks()

    def choose_group(self, key):
        self.view.selectionModel().clear()
        self.group_selection = key
        self.update_selected_parents()
        self.view.setFocus()
        self.overlay.update()

    @staticmethod
    def fold_key(uid):
        return "collapsed/" + uid.encode("utf-8").hex()

    def write_folds(self, updates):
        if not updates:
            return
        if self.fold_settings is None or self.fold_file != self.plugin.current_path():
            raise RuntimeError("配置档已切换，请重新选择分隔符。")
        for uid, closed in updates.items():
            key = self.fold_key(uid)
            if closed:
                self.fold_settings.setValue(key, True)
            else:
                self.fold_settings.remove(key)
        self.fold_settings.sync()
        if self.fold_settings.status() != QtCore.QSettings.Status.NoError:
            raise OSError("无法保存当前配置档的折叠状态。")
        if self.search_text:
            self.search_closed.difference_update(uid for uid, closed in updates.items() if not closed)
            self.search_closed.update(uid for uid, closed in updates.items() if closed)

    def reveal_groups(self, uids):
        self.write_folds({uid: False for uid in uids if uid in self.closed
                          or self.fold_settings.contains(self.fold_key(uid))})

    def toggle(self, key):
        self.plugin.require_current()
        self.write_folds({key[2:]: key[2:] not in self.closed})
        self.rebuild()

    def fold_branch(self, key, closed):
        self.plugin.require_current()
        self.write_folds({group.uid: closed for item, (group, _) in self.groups.items()
                          if item == key or key in self.paths[item]})
        self.rebuild()

    def sibling_group_ids(self, key):
        path = self.paths.get(key)
        if not path or key not in self.groups:
            return set()
        parent = self.groups[path[-1]][0]
        return {child.uid for child in parent.children if isinstance(child, Section)}

    def fold_many(self, command, target=None, native=True):
        self.plugin.require_current()
        if not self.active:
            return False
        if command in ("collapse_level", "expand_level"):
            siblings = self.sibling_group_ids(target)
            if not siblings:
                return False
            self.write_folds(dict.fromkeys(siblings, command == "collapse_level"))
            self.rebuild()
            return True
        native_branch = set()
        if command == "others" and target not in self.groups:
            ref = self.indexes.get(target[2:]) if target and target.startswith("m:") else None
            if ref is not None and ref.isValid():
                idx = QtCore.QModelIndex(ref)
                model = self.view.model()
                for i in range(model.rowCount(idx)):
                    name = self.name(model.index(i, 0, idx))
                    native_branch.update(self.paths.get("m:" + str(name), ()))
            path = self.paths.get(target, ())
            target = path[-1] if path else None
        selected = self.selected()
        previous_key = selected[0] if len(selected) == 1 else None
        previous_path = self.paths.get(previous_key, ())
        ancestors = self.paths.get(target, ())
        native_branch.difference_update(ancestors)
        native_branch.discard(target)
        updates = {}
        for key, (group, _) in self.groups.items():
            if command == "others" and (target in self.paths[key] or key in native_branch):
                continue  # Keep the target subtree's individual fold choices.
            closed = command == "collapse" or (command == "others" and key != target and key not in ancestors)
            updates[group.uid] = closed
        self.write_folds(updates)
        if native:
            if command == "expand":
                self.view.expandAll()
            elif command == "collapse":
                self.view.collapseAll()
            elif target is not None:
                # A native separator can host a virtual heading or one of its members.
                keep = set()
                for key in (target, *ancestors):
                    if key in self.locations:
                        keep.add(self.locations[key][0])
                keep.update(leaves(self.groups[target][0]))
                model = self.view.model()
                for row in range(model.rowCount()):
                    idx = model.index(row, 0)
                    if not model.hasChildren(idx):
                        continue
                    needed = self.name(idx) in keep or any(
                        self.name(model.index(i, 0, idx)) in keep for i in range(model.rowCount(idx)))
                    self.view.setExpanded(idx, needed)
        self.rebuild()
        if previous_key and self.rect(previous_key).height() <= 0:
            visible = next((key for key in reversed(previous_path) if key in self.locations), None)
            if visible:
                self.choose_group(visible)
        return True

    def tail(self, key):
        while key in self.groups and key[2:] not in self.closed:
            group = self.groups[key][0]
            children = group.children if self.desc else reversed(group.children)
            last = next((key_for(n) for n in children if key_for(n) in self.locations
                         and self.rect(key_for(n)).height() > 0), None)
            if last is None:
                break
            key = last
        return key

    def target(self, point):
        if not self.view.viewport().rect().contains(point):
            return None
        key = self.hit(point)
        if key is None:
            idx = self.row_at(point.y())
            if idx.isValid():
                name = self.name(idx)
                mod = self.plugin.mods.getMod(name) if name else None
                if not mod or not mod.isOverwrite():
                    return None
                where = "root_end"
                y = self.view.visualRect(idx).bottom() if self.desc else self.view.visualRect(idx).top()
            else:
                where = "root_start" if self.desc else "root_end"
                y = point.y()
            return None, where, y, 0
        rect = self.rect(key)
        ancestors = self.paths[key]
        depth = len(ancestors)
        margin = max(3, rect.height() // 4)
        middle = rect.top() + margin <= point.y() <= rect.bottom() - margin
        if key in self.groups and middle:
            dest, where, y = key, "inside", rect.center().y()
        else:
            lower = point.y() > rect.center().y()
            if middle and self.drag_keys and self.drag_keys[0] in self.groups:
                # Crossing a mod's centre puts the whole group on its far side.
                # The row edges still allow an explicit above/below drop.
                lower = self.rect(self.drag_keys[0]).top() < rect.top()
            dest = key
            desired = max(0, (point.x() - self.name_x()) // self.step)
            while depth > desired:
                parent = ancestors[depth - 1]
                children = self.groups[parent][0].children
                siblings = [key_for(n) for n in children if key_for(n) in self.locations]
                if self.desc:
                    siblings.reverse()
                if not siblings or dest != (siblings[-1] if lower else siblings[0]):
                    break
                dest = parent
                depth -= 1
            y = self.rect(self.tail(dest)).bottom() if lower else self.rect(dest).top()
            where = "after" if lower != self.desc else "before"
        for source in self.drag_keys or ():
            if source == dest or source in self.paths.get(dest, ()):
                return None
        return dest, where, y, depth

    def scroll_drag(self):
        if self.drag_keys is None:
            return
        pt = self.view.viewport().mapFromGlobal(QtGui.QCursor.pos())
        h = self.view.viewport().height()
        if 0 <= pt.y() < 19 or h - 19 < pt.y() < h:
            bar = self.view.verticalScrollBar()
            bar.setValue(bar.value() + (-1 if pt.y() < 19 else 1) * max(1, bar.singleStep()))
            self.drop_target = self.target(pt)
            self.overlay.update()

    def cancel(self):
        self.press = self.press_keys = self.drop_target = self.drag_keys = None
        self.auto_scroll.stop()
        self.overlay.update()

    def end_native_press(self):
        # The original view got the real-row press for native selection. End it
        # outside any index so it cannot start an editor or toggle a checkbox.
        self.sending_release = True
        try:
            pos = QtCore.QPointF(-10, -10)
            ev = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseButtonRelease, pos, pos,
                                   Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                                   Qt.KeyboardModifier.NoModifier)
            W.QApplication.sendEvent(self.view.viewport(), ev)
        finally:
            self.sending_release = False

    def eventFilter(self, watched, event):
        try:
            return self.handle(watched, event)
        except Exception as error:
            self.cancel()
            self.plugin.report(error)
            return False

    def handle(self, watched, event):
        kind = event.type()
        E = QtCore.QEvent.Type
        if self.pending_send is not None and kind in (E.MouseButtonPress, E.Wheel, E.KeyPress, E.ContextMenu):
            self.cancel_send_navigation()
        if watched is self.view.viewport():
            if kind in (E.MouseMove, E.HoverEnter, E.HoverMove):
                on_header = self.update_hover(event.position().toPoint())
                if on_header and (kind != E.MouseMove or event.buttons() == Qt.MouseButton.NoButton):
                    return True
            elif kind == E.Leave:
                self.update_hover()
        if kind == E.Resize and watched is self.view.viewport():
            self.update_overlay()
            return False
        if self.sending_release:
            return False
        if (watched is self.view and kind in (E.ShortcutOverride, E.KeyPress)
                and event.keyCombination() == ALIAS_KEY
                and self.view.hasFocus()):
            # Consume the chord even on non-mod rows so it cannot start native F2 editing.
            event.accept()
            if kind == E.KeyPress and not event.isAutoRepeat():
                keys = self.selected()
                if self.can_alias(keys):
                    self.plugin.action("name", keys)
            return True
        if kind == E.ContextMenu:
            point = self.view.viewport().mapFromGlobal(event.globalPos())
            key = self.hit(point)
            if key is None and (not self.active or not self.groups):
                name = self.name(self.view.indexAt(point))
                key = "m:" + name if name in self.plugin.members else None
            selected = self.selected()
            self.context_keys = selected if event.reason() == QtGui.QContextMenuEvent.Reason.Keyboard or key in selected else ([key] if key else [])
        if not self.active:
            return False
        if kind in (E.Hide, E.WindowDeactivate) and self.press:
            self.cancel()
        if watched is self.view.viewport() and kind == E.Wheel and self.free_headers:
            limit = max(0, len(self.free_headers) * self.unit - self.view.viewport().height())
            self.free_offset = min(limit, max(0, self.free_offset - event.angleDelta().y() // 120 * self.unit * 3))
            self.overlay.update()
            return True
        if watched is self.view.viewport() and kind == E.ToolTip and self.hit(event.pos()) in self.groups:
            return True
        if watched is self.view.viewport() and kind in (E.DragMove, E.Drop) and self.hit(event.position().toPoint()) in self.groups:
            event.ignore()
            return True
        if kind == E.KeyPress and watched is self.view:
            key = event.key()
            if key == Qt.Key.Key_Escape and (self.press or self.drag_keys):
                self.end_native_press()
                self.cancel()
                return True
            if self.group_selection:
                if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and event.modifiers() == Qt.KeyboardModifier.ShiftModifier:
                    self.fold_branch(self.group_selection, key == Qt.Key.Key_Left)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space, Qt.Key.Key_Left, Qt.Key.Key_Right):
                    group = self.group_selection
                    if key not in (Qt.Key.Key_Left, Qt.Key.Key_Right) or (
                            (key == Qt.Key.Key_Left) != (group[2:] in self.closed)):
                        self.toggle(group)
                    return True
                if key in (Qt.Key.Key_Delete, Qt.Key.Key_F2):
                    self.plugin.action("remove" if key == Qt.Key.Key_Delete else "name", [self.group_selection])
                    return True
                if key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Home, Qt.Key.Key_End):
                    self.group_selection = None
                    self.update_selected_parents()
                    self.overlay.update()
        if kind == E.ContextMenu:
            if event.reason() == QtGui.QContextMenuEvent.Reason.Keyboard:
                key = self.group_selection
            else:
                key = self.hit(self.view.viewport().mapFromGlobal(event.globalPos()))
            if key in self.groups:
                self.choose_group(key)
                self.plugin.menu([key], event.globalPos())
                return True
            return False
        if watched is not self.view.viewport():
            return False
        if kind not in (E.MouseButtonPress, E.MouseButtonDblClick, E.MouseMove, E.MouseButtonRelease):
            return False
        pos = event.position().toPoint()
        if kind in (E.MouseButtonPress, E.MouseButtonDblClick):
            key = self.hit(pos)
            if key in self.groups:
                if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
                    self.choose_group(key)
                if event.button() == Qt.MouseButton.LeftButton:
                    if kind == E.MouseButtonDblClick:
                        self.toggle(key)
                        self.press = None
                    else:
                        self.press = (pos, key)
                        self.press_keys = [key]
                    self.swallow_release = True
                return True
            self.group_selection = None
            self.swallow_release = False
            self.overlay.update()
            selected = self.selected()
            self.press_keys = (selected if key in selected else [key]) if event.modifiers() == Qt.KeyboardModifier.NoModifier else None
            movable = bool(key and self.groups)
            if movable:
                mod = self.plugin.mods.getMod(key[2:])
                movable = mod is not None and not mod.isSeparator()
            self.press = (pos, key) if (kind == E.MouseButtonPress and movable and
                        event.button() == Qt.MouseButton.LeftButton) else None
            return False
        if kind == E.MouseMove and self.press and event.buttons() & Qt.MouseButton.LeftButton:
            if self.drag_keys is None:
                start, key = self.press
                if (pos - start).manhattanLength() < W.QApplication.startDragDistance():
                    return True
                selected = self.press_keys or self.selected()
                keys = selected if key in selected else [key]
                if key not in self.groups:
                    self.end_native_press()
                self.swallow_release = True
                try:
                    span(self.plugin.root, keys)
                except ValueError as error:
                    self.cancel()
                    self.plugin.report(error)
                    return True
                self.drag_keys = keys
                self.auto_scroll.start()
            self.drop_target = self.target(pos)
            self.overlay.update()
            return True
        if kind == E.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            was_dragging = self.drag_keys is not None
            keys, target, press = self.drag_keys, self.target(pos) if was_dragging else None, self.press
            swallow = self.swallow_release or was_dragging
            self.swallow_release = False
            self.cancel()
            if was_dragging:
                if target:
                    dest, where, _, _ = target
                    if where == "inside" and self.desc:
                        where = "inside_first"
                    self.plugin.move(keys, dest, where)
                self.plugin.schedule()
            elif press and press[1] in self.groups and self.hit(pos) == press[1]:
                key = press[1]
                if self.arrow_rect(self.groups[key][1], self.rect(key)).contains(pos):
                    if event.modifiers() == Qt.KeyboardModifier.ShiftModifier:
                        self.fold_branch(key, key[2:] not in self.closed)
                    else:
                        self.toggle(key)
            return swallow
        return False


class MenuHook(QtCore.QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner

    def eventFilter(self, widget, event):
        try:
            if event.type() != QtCore.QEvent.Type.Show:
                return False
            if isinstance(widget, W.QDialog):
                self.owner.search.export_dialog(widget)
                return False
            if not isinstance(widget, W.QMenu):
                return False
            native = self.owner
            plugin = native.plugin
            if not plugin.valid:
                return False
            menu_type = widget.metaObject().className()
            if ((menu_type == "ModListContextMenu" and widget.parentWidget() is native.view)
                    or menu_type == "ModListGlobalContextMenu"):
                style_context_menu(widget)
            keys = native.context_keys if native.context_keys is not None else native.selected()
            if native.active and native.groups and menu_type in ("ModListContextMenu", "ModListGlobalContextMenu"):
                # Extend the built-in tree commands without running their native half twice.
                for op, source, label in (("expand", "Expand all", "展开所有"), ("collapse", "Collapse all", "折叠所有"),
                                          ("others", "Collapse others", "折叠其他")):
                    title = QtCore.QCoreApplication.translate(menu_type, source).replace("&", "")
                    act = next((a for a in widget.actions() if a.text().replace("&", "") == title), None)
                    if act is not None and not act.property("mo2vsFolds"):
                        act.setProperty("mo2vsFolds", True)
                        act.triggered.connect(lambda checked=False, op=op, k=keys: plugin.action(op, k, native_folds=False))
                    elif act is None and menu_type == "ModListGlobalContextMenu" and op != "others":
                        widget.addAction(label).triggered.connect(lambda checked=False, op=op: plugin.action(op, []))
            if menu_type == "ModListContextMenu" and widget.parentWidget() is native.view:
                self.extend_send_menu(widget, keys)
                if native.can_alias(keys) and widget.findChild(QtGui.QAction, "virtualModAlias") is None:
                    rename = QtCore.QCoreApplication.translate(menu_type, "Rename Mod...").replace("&", "")
                    actions = widget.actions()
                    for i, act in enumerate(actions):
                        if act.text().split("\t", 1)[0].replace("&", "") == rename:
                            alias = QtGui.QAction("设置模组别名…", widget)
                            alias.setObjectName("virtualModAlias")
                            alias.setShortcut(QtGui.QKeySequence(ALIAS_KEY))
                            alias.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
                            alias.setShortcutVisibleInContextMenu(True)
                            alias.triggered.connect(lambda checked=False, k=tuple(keys): plugin.action("name", k))
                            widget.insertAction(actions[i + 1] if i + 1 < len(actions) else None, alias)
                            break
            elif menu_type == "ModListGlobalContextMenu":
                if native.search.timer.isActive():
                    native.search.timer.stop()
                    native.search.sync()
                native.search.bulk_actions(widget)
                # This menu is populated on aboutToShow, including for blank-space clicks.
                texts = {QtCore.QCoreApplication.translate(menu_type, text).replace("&", "")
                         for text in ("Create separator above", "Create separator")}
                for act in widget.actions():
                    if act.text().replace("&", "") in texts:
                        virtual = QtGui.QAction("新建虚拟分隔符…", widget)
                        keys = (native.context_keys if native.context_keys is not None else native.selected()) if widget.parentWidget() is not None else []
                        virtual.triggered.connect(lambda checked=False, k=keys: plugin.action("new", k))
                        widget.insertAction(act, virtual)
                        migrate = QtGui.QAction("一键导入本配置档的原版分隔符", widget)
                        migrate.triggered.connect(lambda: plugin.action("import", []))
                        widget.insertAction(act, migrate)
                        break
        except Exception as error:
            self.owner.plugin.report(error)
        return False

    def extend_send_menu(self, menu, keys):
        def title(source):
            return QtCore.QCoreApplication.translate("ModListContextMenu", source).replace("&", "").strip()
        send_title, separator_title = title("Send to... "), title("Separator...")
        submenu = next((a.menu() for a in menu.actions() if a.text().replace("&", "").strip() == send_title), None)
        if submenu is None or submenu.findChild(QtGui.QAction, "virtualSendToSeparator") is not None:
            return
        for stock in submenu.actions():
            if stock.text().replace("&", "").strip() == separator_title:
                action = QtGui.QAction(stock.icon(), stock.text(), submenu)
                action.setObjectName("virtualSendToSeparator")
                action.setEnabled(stock.isEnabled() and bool(keys) and all(k.startswith("m:") for k in keys))
                action.triggered.connect(lambda checked=False, k=tuple(keys): self.owner.plugin.action("send", k))
                submenu.insertAction(stock, action)
                submenu.removeAction(stock)
                break


class VirtualSeparators(mobase.IPluginTool):
    def __init__(self):
        super().__init__()
        self.organizer = self.mods = self.main = self.ui = self.timer = None
        self.root, self.order, self.members = Section(), [], set()
        self.path = self.raw = None
        self.aliases, self.moved = {}, set()
        self.level_colors = {}
        self.highlight = Rainbow()
        self.palette_complete = False
        self.palette_dialog = None
        self.enabled, self.valid, self.busy = True, False, False
        self.last_error = None

    def name(self):
        return PLUGIN

    def localizedName(self):
        return TITLE

    def author(self):
        return "Codex"

    def description(self):
        return "在 MO2 原生左栏管理无目录分隔符和模组别名，并同步当前配置档的真实优先级。"

    def version(self):
        return mobase.VersionInfo(1, 4, 3)

    def settings(self):
        return []

    def isActive(self):
        return True

    def displayName(self):
        return TITLE

    def tooltip(self):
        return "打开分隔符设置"

    def icon(self):
        return QtGui.QIcon()

    def init(self, organizer):
        self.organizer = organizer
        self.mods = organizer.modList()
        organizer.onUserInterfaceInitialized(self.ui_ready)
        organizer.onProfileChanged(self.profile_changed)
        self.mods.onModMoved(self.record_move)
        self.mods.onModStateChanged(lambda changes: self.schedule())
        self.mods.onModInstalled(self.clear_cache)
        self.mods.onModRemoved(self.clear_cache)
        for hook, function in (("onPluginEnabled", self.enable_ui), ("onPluginDisabled", self.disable_ui)):
            register = getattr(organizer, hook, None)
            if register:
                try:
                    register(PLUGIN, function)
                except TypeError:
                    register(lambda plugin, fn=function: fn() if plugin.name() == PLUGIN else None)
        return True

    def ui_ready(self, main):
        self.main = main
        self.load_palette()
        if self.timer is None:
            self.timer = QtCore.QTimer(main)
            self.timer.setSingleShot(True)
            self.timer.timeout.connect(self.refresh)
            main.destroyed.connect(self.window_gone)
            W.QApplication.instance().aboutToQuit.connect(self.disable_ui)
        # MO2 also announces the main window to tools disabled in a previous session.
        if self.organizer.isPluginEnabled(PLUGIN):
            self.enable_ui()
        else:
            self.disable_ui()

    def window_gone(self, *args):
        self.main = self.ui = self.timer = None
        self.valid = False

    def enable_ui(self):
        self.enabled = True
        if self.main is None or self.ui is not None:
            return
        try:
            view = self.main.findChild(W.QTreeView, "modList")
            if view is None or view.model() is None:
                raise RuntimeError("找不到 MO2 原生左栏 modList。")
            self.ui = NativeList(self, view)
            self.refresh()
        except Exception as error:
            self.report(error)

    def disable_ui(self):
        self.enabled = self.valid = False
        if self.palette_dialog:
            self.palette_dialog.reject()
        if self.timer:
            self.timer.stop()
        if self.ui:
            self.ui.dispose()
            self.ui = None

    def profile_changed(self, *args):
        self.valid = False
        self.moved.clear()
        if self.ui:
            self.ui.cancel()
            self.ui.cancel_send_navigation()
            self.ui.group_selection = None
        self.clear_cache()

    def clear_cache(self, *args):
        self.aliases.clear()
        if self.ui:
            self.ui.search.queue()
        self.schedule()

    def record_move(self, name, old_priority, new_priority):
        if not self.busy:
            self.moved.add(name)
            self.schedule()

    def schedule(self, *args):
        if self.enabled and self.ui and not self.busy and not W.QApplication.closingDown():
            self.timer.start(45)

    def current_path(self):
        profile = self.organizer.profile()
        if profile is None:
            raise RuntimeError("当前没有配置档。")
        return Path(profile.absolutePath()) / LAYOUT_FILE

    def notify(self, text):
        if self.main and self.main.statusBar():
            self.main.statusBar().showMessage(text, 6500)

    def report(self, error):
        message = str(error)
        if self.last_error != message:
            LOG.warning("%s", message, exc_info=error.__traceback__ is not None)
        self.last_error = message
        self.notify(message)

    def refresh(self):
        if not self.enabled or self.busy or self.ui is None:
            return
        if self.ui.drag_keys is not None or self.ui.press is not None:
            self.schedule()
            return
        self.busy = True
        try:
            path = self.current_path()
            raw, live = read_optional(path), ordered_names(self.mods)
            if path != self.path or raw != self.raw or self.order != live or not self.valid:
                root = decode_layout(raw, live, self.moved if path == self.path else ())
                if raw is not None and raw != encode_layout(root):
                    raw = commit_layout(path, raw, live, root, [], self.mods, self.current_path)
                self.path, self.raw, self.order, self.root = path, raw, live, root
                self.members = set(live)
            self.valid, self.last_error = True, None
            self.moved.clear()
            self.ui.rebuild()
        except Exception as error:
            self.valid = False
            self.ui.rebuild()
            self.report(error)
        finally:
            self.busy = False

    def require_current(self):
        if (self.busy or not self.valid or self.path != self.current_path() or self.order != ordered_names(self.mods)
                or self.raw != read_optional(self.path)):
            self.schedule()
            raise RuntimeError("配置档或顺序已变化，请在更新后的列表上重试。")

    def apply(self, root, moving=(), selected=None, uninstall=(), reveal=()):
        self.require_current()
        before = self.order
        removal = None
        if uninstall:
            targets = set(uninstall)
            if list(leaves(root)) != [name for name in before if name not in targets]:
                raise RuntimeError("待保存的布局与确认的卸载清单不一致。")
            removal = lambda: self.uninstall_members(uninstall)
        self.busy = True
        try:
            raw = commit_layout(self.path, self.raw, before, root, list(moving), self.mods, self.current_path,
                                uninstall=removal)
            self.root, self.raw, self.order = root, raw, list(leaves(root))
            self.members = set(self.order)
            if self.ui:
                if reveal:
                    try:
                        self.ui.reveal_groups(reveal)
                    except (OSError, RuntimeError) as error:
                        self.report(error)
                self.ui.rebuild()
                if selected and selected.startswith("g:") and selected in self.ui.locations:
                    self.ui.choose_group(selected)
            if self.order != before and not uninstall:
                # 2.5.2 setPriority emits dataChanged only. Rebuild the native
                # by-priority grouping and virtual filesystem once for the whole move.
                self.organizer.refresh(True)
        except Exception as error:
            if uninstall:
                installed = set(self.mods.allMods())
                removed = sum(name not in installed for name in uninstall)
                if removed:
                    self.valid = False
                    raise RuntimeError(f"实际已卸载 {removed}/{len(uninstall)} 个 Mod，正在更新分组。{error}") from error
            raise
        finally:
            self.busy = False
            self.schedule()
        return True

    def move(self, keys, dest, where):
        self.require_current()
        root = copy.deepcopy(self.root)
        moving = move_in_tree(root, keys, dest, where)
        if encode_layout(root) == encode_layout(self.root):
            return False
        reveal = (dest[2:],) if dest and where in ("inside", "inside_first") else ()
        return self.apply(root, moving, keys[0], reveal=reveal)

    def send_navigation(self):
        mode = self.organizer.persistent(PLUGIN, SEND_NAVIGATION_KEY, "stay")
        return mode if mode in SEND_NAVIGATION else "stay"

    def send_to_separator(self, keys):
        checkpoint = (self.path, self.raw, self.order)
        descending = self.ui.view.header().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        native = {name: name[:-10] for name in self.order if name.casefold().endswith("_separator")
                  and self.mods.getMod(name).isSeparator()}
        choices = separator_choices(self.root, native, descending)
        target = choose_send_target(self.main, choices, keys)
        if target is None:
            return False
        self.require_current()
        if checkpoint != (self.path, self.raw, self.order):
            raise RuntimeError("配置档或分组已变化，请重新选择发送目标。")
        root = copy.deepcopy(self.root)
        moving = send_members(root, keys, target, native, descending)
        mode = self.send_navigation()
        origin = self.ui.send_origin(keys)
        reveal = choices[target][1] if mode != "stay" else ()
        if mode == "separator" and target.startswith("g:"):
            reveal = reveal[:-1]
        if encode_layout(root) != encode_layout(self.root):
            self.apply(root, moving, reveal=reveal)
        elif reveal:
            self.ui.reveal_groups(reveal)
            self.ui.rebuild()
        destinations = ()
        if mode == "mod":
            destinations = tuple("m:" + name for name in (reversed(moving) if descending else moving))
        elif mode == "separator":
            destinations = (target,)
        self.ui.after_send(origin, destinations)
        return True

    def alias(self, name):
        if name not in self.aliases:
            try:
                mod = self.mods.getMod(name)
                value = mod.pluginSetting(PLUGIN, "alias", "") if self.regular(mod) else ""
                self.aliases[name] = value if isinstance(value, str) else ""
            except Exception:
                self.aliases[name] = ""
        return self.aliases[name]

    def load_palette(self):
        self.level_colors = {}
        self.highlight = Rainbow()
        self.palette_complete = False
        value = self.organizer.persistent(PLUGIN, PALETTE_KEY, "")
        if value:
            try:
                self.level_colors, saved = read_palette(value)
                if saved is not None:
                    self.highlight = saved
                self.palette_complete = True
            except (TypeError, ValueError, RecursionError) as error:
                LOG.warning("读取分隔符配色失败：%s", error)

    def level_color(self, depth):
        if not self.palette_complete and depth not in self.level_colors:
            value = self.organizer.persistent(PLUGIN, "levelColor" + str(depth), "")
            color = QtGui.QColor(value) if isinstance(value, str) else QtGui.QColor()
            self.level_colors[depth] = color_hex(color)
        return self.level_colors.get(depth, "")

    def palette_snapshot(self):
        if not self.palette_complete:
            # The legacy host API only supports lookup by key. A rendered tree
            # cannot have more levels than its recursive traversal's stack limit.
            # Scan once, on an explicit palette operation, including unused levels.
            for depth in range(sys.getrecursionlimit()):
                self.level_color(depth)
            self.level_colors = {d: c for d, c in self.level_colors.items() if c}
            self.palette_complete = True
        return self.level_colors.copy()

    def save_palette(self, colors, highlight=None):
        if highlight is None:
            highlight = self.highlight
        self.organizer.setPersistent(PLUGIN, PALETTE_KEY, palette_text(colors, highlight), True)
        self.level_colors = colors.copy()
        self.highlight = highlight
        self.palette_complete = True
        if self.ui:
            self.ui.view.viewport().update()
            self.ui.overlay.update()

    def open_palette(self):
        if self.palette_dialog:
            self.palette_dialog.raise_()
            self.palette_dialog.activateWindow()
            return True
        dialog = self.palette_dialog = PaletteDialog(self)
        try:
            return dialog.exec() == W.QDialog.DialogCode.Accepted
        finally:
            self.palette_dialog = None
            dialog.deleteLater()

    def change_level_color(self, key, reset):
        group, depth = self.ui.groups[key]
        value = ""
        if not reset:
            current = self.level_color(depth) or group.color
            initial = QtGui.QColor(current) if current else self.ui.background(group, depth)
            value = pick_level_color(self.main, depth, initial)
            if not value:
                return False
        colors = self.palette_snapshot()
        if reset:
            colors.pop(depth, None)
        else:
            colors[depth] = value
        self.save_palette(colors)
        return True

    def import_native(self):
        self.require_current()
        # Read the base model so filtering, native folds and sort direction do not omit mods.
        model = self.ui.view.model()
        while isinstance(model, QtCore.QAbstractProxyModel):
            model = model.sourceModel()
        separators = {}
        for row in range(model.rowCount()):
            idx = model.index(row, 0)
            name = self.ui.name(idx)
            mod = self.mods.getMod(name) if name in self.members else None
            if mod is None or not mod.isSeparator():
                continue
            color = idx.data(Qt.ItemDataRole.BackgroundRole)
            if isinstance(color, QtGui.QBrush):
                color = color.color()
            value = color.name(QtGui.QColor.NameFormat.HexArgb) if isinstance(color, QtGui.QColor) and color.isValid() else ""
            title = str(idx.data() or name.removesuffix("_separator"))
            separators[name] = (title, value)
        root = copy.deepcopy(self.root)
        count = import_native_sections(root, separators, self.ui.active and self.ui.desc)
        if not count:
            self.notify("当前配置档没有待导入的原版分隔符。")
            return False
        self.require_current()
        folder = self.path.parent / "virtual-separators-backups" / (
            datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8])
        folder.mkdir(parents=True)
        (folder / LAYOUT_FILE).write_bytes(self.raw if self.raw is not None else encode_layout(self.root))
        modlist = self.path.parent / "modlist.txt"
        if modlist.is_file():
            (folder / modlist.name).write_bytes(modlist.read_bytes())
        for name in separators:
            if Path(name).name != name or name in (".", ".."):
                raise ValueError("原版分隔符目录名无效。")
            dest = folder / "separators" / name
            dest.mkdir(parents=True)
            meta = Path(self.organizer.modsPath()) / name / "meta.ini"
            if meta.is_file():
                (dest / meta.name).write_bytes(meta.read_bytes())
        (folder / "native-separators.json").write_text(json.dumps(
            {"had_layout": self.raw is not None, "priority": self.order, "separators": separators},
            indent=2, ensure_ascii=False), encoding="utf-8")
        self.apply(root)
        if not self.ui.active:
            if self.ui.combo:
                self.ui.combo.setCurrentIndex(0)
            self.ui.view.sortByColumn(self.ui.prio_column, Qt.SortOrder.AscendingOrder)
            self.refresh()
        self.notify(f"已导入 {count} 个原版分隔符。备份：{folder}")
        return True

    @staticmethod
    def regular(mod):
        return mod is not None and not (mod.isSeparator() or mod.isForeign() or mod.isBackup() or mod.isOverwrite())

    def removal_contents(self, section):
        removable, protected = [], []
        for name in leaves(section):
            mod = self.mods.getMod(name)
            if mod is None:
                raise RuntimeError("模组列表已变化，请刷新后重试。")
            if self.regular(mod) and not (self.mods.state(name) & mobase.ModState.ESSENTIAL):
                removable.append(name)
            else:
                protected.append(name)
        return removable, protected

    def removal_choice(self, section, removable, protected):
        box = W.QMessageBox(self.main)
        box.setWindowTitle("移除分隔符")
        box.setIcon(W.QMessageBox.Icon.Question)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(f"移除「{section.title}」时，是否保留组内内容？")
        info = "保留内容会将子分隔符和 Mod 按原顺序提升一级。"
        if removable:
            info += (f"\n\n卸载会移除全部子分隔符，并从磁盘删除组内及子组内的 {len(removable)} 个 Mod，"
                     "包括已停用的 Mod。使用同一 mods 目录的其他配置档也将失去这些 Mod。")
        else:
            info += "\n\n此组没有可卸载的 Mod。"
        if protected:
            info += f"\n{len(protected)} 个受保护或原版分隔符条目将保留在列表中。"
        box.setInformativeText(info)
        details = []
        if removable:
            details.append("将卸载的 Mod\n" + "\n".join(removable))
        if protected:
            details.append("将保留的条目\n" + "\n".join(protected))
        if details:
            box.setDetailedText("\n\n".join(details))
        keep = box.addButton("保留内容", W.QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("卸载组内 Mod" if removable else "移除组及子分隔符",
                                W.QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("取消", W.QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is keep:
            return "keep"
        if box.clickedButton() is discard:
            return "discard"
        return "cancel"

    def uninstall_members(self, names):
        path, raw = self.path, self.raw
        # Flush pending profile changes while all native mod indexes are still valid.
        self.organizer.refresh(True)
        if self.current_path() != path or read_optional(path) != raw or ordered_names(self.mods) != self.order:
            raise RuntimeError("配置档或顺序已变化，请重新选择要卸载的分隔符。")
        if any(self.mods.state(name) & mobase.ModState.ESSENTIAL for name in names):
            raise RuntimeError("组内包含新受保护的条目，请重新确认卸载清单。")
        try:
            for name in names:
                if self.current_path() != path or read_optional(path) != raw:
                    raise RuntimeError("配置档或分组已变化。")
                mod = self.mods.getMod(name)
                if not self.regular(mod) or not self.mods.removeMod(mod):
                    raise RuntimeError(f"MO2 未能卸载「{name}」。")
        finally:
            # Rebuild native indexes from disk before anyone reads profile priorities.
            self.organizer.refresh(False)

    def action(self, which, keys, *, native_folds=True):
        try:
            if which == "palette":
                return self.open_palette() if self.enabled else False
            if which in ("expand", "collapse", "others", "collapse_level", "expand_level"):
                return self.ui.fold_many(which, keys[0] if len(keys) == 1 else None, native=native_folds)
            self.require_current()
            if which == "import":
                return self.import_native()
            if which == "send":
                return self.send_to_separator(keys)
            if which in ("level_color", "reset_level_color"):
                return self.change_level_color(keys[0], which == "reset_level_color")
            checkpoint = (self.path, self.raw, self.order)
            root = copy.deepcopy(self.root)
            key = keys[0] if len(keys) == 1 else None
            found = locate(root, key) if key else None
            node = found[2] if found else None
            if which == "remove" and isinstance(node, Section):
                removable, protected = self.removal_contents(node)
                choice = self.removal_choice(node, removable, protected)
                if choice not in ("keep", "discard"):
                    return False
                self.require_current()
                if checkpoint != (self.path, self.raw, self.order) or self.removal_contents(node) != (removable, protected):
                    raise RuntimeError("配置档或组内内容已变化，请重新选择。")
                parent, i, _ = found
                parent.children[i:i+1] = node.children if choice == "keep" else protected
                return self.apply(root, uninstall=removable if choice == "discard" else ())
            if which in ("new", "child"):
                if which == "child" and not isinstance(node, Section):
                    raise ValueError("请先选中一个虚拟分隔符。")
                title, ok = W.QInputDialog.getText(self.main, "新建虚拟分隔符", "名称（可以重复）")
                if not ok or not title.strip():
                    return False
                result = insert_section(root, keys, title.strip(), which == "child",
                                        lambda n: self.mods.getMod(n).isSeparator())
            elif which == "name" and isinstance(node, Section):
                title, ok = W.QInputDialog.getText(self.main, "重命名虚拟分隔符", "名称", text=node.title)
                if not ok or not title.strip():
                    return False
                node.title, result = title.strip(), key
            elif which == "name" and isinstance(node, str) and self.regular(self.mods.getMod(node)):
                value, ok = W.QInputDialog.getText(self.main, "设置模组别名", node + " 的别名（留空恢复原名）",
                                                   text=self.alias(node))
                if not ok:
                    return False
                self.require_current()
                if checkpoint != (self.path, self.raw, self.order):
                    raise RuntimeError("配置档已变化，请重新选择。")
                if not self.mods.getMod(node).setPluginSetting(PLUGIN, "alias", value.strip()):
                    raise RuntimeError("MO2 未能保存模组别名。")
                self.aliases[node] = value.strip()
                self.ui.search.queue()
                self.ui.view.viewport().update()
                return True
            else:
                return False
            self.require_current()
            if checkpoint != (self.path, self.raw, self.order):
                raise RuntimeError("配置档已变化，请重新选择。")
            if which == "new" and not self.ui.active:
                if self.ui.combo:
                    self.ui.combo.setCurrentIndex(0)
                self.ui.view.sortByColumn(self.ui.prio_column, Qt.SortOrder.AscendingOrder)
                self.refresh()
            return self.apply(root, selected=result, reveal=(node.uid,) if which == "child" else ())
        except Exception as error:
            self.report(error)
            return False

    def fill_menu(self, menu, keys):
        group = len(keys) == 1 and keys[0].startswith("g:")
        actions = [("new", "新建虚拟分隔符…" if self.ui.active else "按优先级新建虚拟分隔符…")]
        if group:
            actions.extend((("child", "新建子分隔符…"), ("name", "重命名分隔符…"), ("remove", "移除分隔符")))
            if keys[0] in self.ui.groups:
                depth = self.ui.groups[keys[0]][1]
                actions.append(("level_color", f"设置第 {depth + 1} 级底色…"))
                if self.level_color(depth):
                    actions.append(("reset_level_color", "恢复本级默认底色"))
        for which, label in actions:
            menu.addAction(label).triggered.connect(lambda checked=False, op=which: self.action(op, keys))
        if group:
            menu.addSeparator()
            siblings = self.ui.sibling_group_ids(keys[0])
            if siblings:
                expand = siblings.issubset(self.ui.closed)
                op = "expand_level" if expand else "collapse_level"
                menu.addAction("展开本级" if expand else "折叠本级").triggered.connect(
                    lambda checked=False, op=op: self.action(op, keys))
            for op, label in (("expand", "展开所有"), ("collapse", "折叠所有"), ("others", "折叠其他")):
                menu.addAction(label).triggered.connect(lambda checked=False, op=op: self.action(op, keys))
        menu.addSeparator()
        menu.addAction("分隔符设置…").triggered.connect(lambda: self.action("palette", []))
        menu.addAction("一键导入本配置档的原版分隔符").triggered.connect(lambda: self.action("import", []))

    def menu(self, keys, point):
        menu = W.QMenu(self.main)
        self.fill_menu(menu, keys)
        style_context_menu(menu)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(point)

    def display(self):
        if not self.enabled:
            return
        if self.main is None:
            self.ui_ready(self._parentWidget().window())
        self.action("palette", [])


def createPlugin():
    return VirtualSeparators()
