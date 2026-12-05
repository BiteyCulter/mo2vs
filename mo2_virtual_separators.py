"""MO2 2.5.x tool. Copy this file into the plugins folder next to ModOrganizer.exe."""

from bisect import bisect_left
from dataclasses import dataclass, field
import copy
import json
import logging
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import mobase
from PyQt6 import QtCore, QtGui, QtWidgets


PLUGIN = "Virtual Separators and Aliases"
TITLE = "虚拟分隔符与别名"
LAYOUT_FILE = "virtual-separators.json"
Qt = QtCore.Qt
W = QtWidgets
INDEX_ROLE = int(Qt.ItemDataRole.UserRole) + 1
LOG = logging.getLogger(PLUGIN)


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
            dest, position = node, 0 if where == "inside_first" else len(node.children)
            if node.source and len(node.children) > 1:
                if position == 0 and node.children[0] == node.source:
                    position = 1
                elif position and node.children[-1] == node.source:
                    position -= 1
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
    first, target, count = before.index(moving[0]), after.index(moving[0]), len(moving)
    if (before[first:first+count] != moving or after[target:target+count] != moving
            or before[:first] + before[first+count:] != after[:target] + after[target+count:]):
        raise ValueError("模组顺序已变化，请刷新后重试。")
    work = list(before)
    indices = range(count) if target < first else reversed(range(count))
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


def commit_layout(path, expected, before, root, moving, mods, active_path):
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
        apply_block(mods, before, after, moving, undo)
        if active_path() != path:
            raise RuntimeError("操作期间配置档发生切换。")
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


def readable_text(background, preferred):
    def luminance(color):
        rgb = [v / 255 for v in color.getRgb()[:3]]
        return sum(w * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
                   for w, v in zip((0.2126, 0.7152, 0.0722), rgb))
    bg, fg = luminance(background), luminance(preferred)
    if max(bg + .05, fg + .05) >= 4.5 * min(bg + .05, fg + .05):
        return preferred
    return QtGui.QColor("black" if bg > .179 else "white")


class AliasStyle(W.QProxyStyle):
    """Replace just the label after the MO2 delegate has prepared its colours and flags."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.label = ""
        self.capturing = False
        self.marker = QtGui.QColor()

    def drawControl(self, control, option, painter, widget=None):
        if self.capturing:
            if control == W.QStyle.ControlElement.CE_ItemViewItem:
                brush = option.backgroundBrush
                if brush.style() != Qt.BrushStyle.NoBrush:
                    self.marker = brush.color()
            return
        if control == W.QStyle.ControlElement.CE_ItemViewItem and self.label:
            option = W.QStyleOptionViewItem(option)
            option.text = self.label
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
        if label:
            self.owner.alias_style.label = shown_name(label, name)
            opt.widget = self.owner.style_widget
        try:
            self.original.paint(painter, opt, idx)
        finally:
            if label:
                self.owner.alias_style.label = ""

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
            selected = key == owner.group_selection or (owner.drop_target and owner.drop_target[:2] == (key, "inside"))
            bg = owner.background(group, depth)
            marks = owner.group_marks.get(key, ())
            for mark in marks:
                bg = mix_colors(bg, mark, max(.3, mark.alphaF()))
            accent = palette.highlight().color()
            if key in owner.selected_parents:
                bg = mix_colors(bg, accent, .48)
            if key == owner.hover_group:
                bg = mix_colors(bg, palette.buttonText().color(), .20)
            if selected:
                bg = accent
            painter.fillRect(rect, bg)
            color = readable_text(bg, palette.highlightedText().color() if selected else palette.buttonText().color())
            if selected:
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


class NativeList(QtCore.QObject):
    def __init__(self, plugin, view):
        super().__init__(view)
        self.plugin, self.view = plugin, view
        self.rows, self.locations, self.indexes, self.groups, self.paths = {}, {}, {}, {}, {}
        self.ids, self.free_headers = [], []
        self.free_offset, self.context_keys = 0, None
        self.own_hidden = set()
        self.group_selection = None
        self.hover_group = None
        self.group_marks, self.selected_parents = {}, set()
        self.opened_sources, self.source_keys = set(), {}
        self.viewport_tracking = view.viewport().hasMouseTracking()
        view.viewport().setMouseTracking(True)
        self.active = self.desc = self.swallow_release = self.sending_release = False
        self.press = self.press_keys = self.drag_keys = self.drop_target = None
        self.closed = set()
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
        model = view.model()
        while model is not None:
            self.listen(model.modelAboutToBeReset, self.model_resetting)
            for sig in (model.modelReset, model.layoutChanged, model.dataChanged, model.rowsInserted,
                        model.rowsRemoved, model.rowsMoved):
                self.listen(sig, plugin.schedule)
            model = model.sourceModel() if isinstance(model, QtCore.QAbstractProxyModel) else None
        self.listen(view.header().sortIndicatorChanged, plugin.schedule)
        self.listen(view.selectionModel().selectionChanged, self.native_selection_changed)
        self.esp_view = plugin.main.findChild(W.QTreeView, "espList")
        if self.esp_view and self.esp_view.selectionModel():
            self.listen(self.esp_view.selectionModel().selectionChanged, self.schedule_marks)
        self.listen(view.expanded, plugin.schedule)
        self.listen(view.collapsed, plugin.schedule)
        if self.combo:
            self.listen(self.combo.currentIndexChanged, plugin.schedule)
        self.listen(view.horizontalScrollBar().valueChanged, self.update_overlay)
        self.listen(view.verticalScrollBar().valueChanged, self.update_overlay)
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
        palette = self.view.palette()
        custom = self.plugin.level_color(depth) or group.color
        if custom:
            tint = QtGui.QColor(custom)
            return mix_colors(palette.base().color(), tint, tint.alphaF())
        hues = (214, 162, 38, 279, 12, 190)
        tint = QtGui.QColor.fromHsv(hues[depth % len(hues)], 132, 173)
        return mix_colors(palette.button().color(), tint, .38)

    def schedule_marks(self, *args):
        if self.active and self.groups:
            self.mark_timer.start()

    def update_selected_parents(self):
        self.selected_parents = {group for idx in self.view.selectionModel().selectedRows(0)
                                 for group in self.paths.get("m:" + str(self.name(idx)), ())}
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
        if args and not self.drag_keys and self.view.viewport().underMouse():
            self.update_hover(self.view.viewport().mapFromGlobal(QtGui.QCursor.pos()))
        self.overlay.update()

    def update_hover(self, point=None):
        key = self.hit(point) if point is not None else None
        hovered = key if key in self.groups else None
        if hovered != self.hover_group:
            self.hover_group = hovered
            self.overlay.update()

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

    def rebuild(self):
        view = self.view
        self.ids = list(self.plugin.mods.allMods())
        self.active = self.plugin.valid and (not self.combo or self.combo.currentIndex() == 0) and (
            view.header().sortIndicatorSection() == self.prio_column)
        self.desc = view.header().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        self.closed = self.plugin.folds.setdefault(self.plugin.path, set())
        self.rows, self.locations, self.indexes, self.groups, self.paths = {}, {}, {}, {}, {}
        self.free_headers = []
        self.source_keys = {}
        def find_sources(group):
            for child in group.children:
                if isinstance(child, Section):
                    if child.source and child.source in child.children:
                        mod = self.plugin.mods.getMod(child.source)
                        if mod is not None and mod.isSeparator():
                            self.source_keys[child.source] = key_for(child)
                    find_sources(child)
        if self.active:
            find_sources(self.plugin.root)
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
            self.set_hidden(set())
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
                if view.isRowHidden(i, parent) and ref not in self.own_hidden:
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
        filtering = self.filter_button is not None and not self.filter_button.isHidden()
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
        hidden = set()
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
        self.update_hover(view.viewport().mapFromGlobal(QtGui.QCursor.pos()) if view.viewport().underMouse() else None)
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

    def native_selection_changed(self, selected, deselected):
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

    def toggle(self, key):
        uid = key[2:]
        if uid in self.closed:
            self.closed.remove(uid)
        else:
            self.closed.add(uid)
        self.rebuild()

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
        if watched is self.view.viewport():
            if kind == E.MouseMove and not self.drag_keys:
                self.update_hover(event.position().toPoint())
            elif kind == E.Leave:
                self.update_hover()
        if kind == E.Resize and watched is self.view.viewport():
            self.update_overlay()
            return False
        if self.sending_release:
            return False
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
                    self.toggle(key)
            return swallow
        return False


class MenuHook(QtCore.QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner

    def eventFilter(self, widget, event):
        try:
            if event.type() != QtCore.QEvent.Type.Show or not isinstance(widget, W.QMenu):
                return False
            native = self.owner
            plugin = native.plugin
            if not plugin.valid:
                return False
            menu_type = widget.metaObject().className()
            if menu_type == "ModListContextMenu" and widget.parentWidget() is native.view:
                if widget.findChild(W.QMenu, "virtualSeparatorActions") is None:
                    sub = widget.addMenu(TITLE)
                    sub.setObjectName("virtualSeparatorActions")
                    plugin.fill_menu(sub, native.context_keys if native.context_keys is not None else native.selected())
            elif menu_type == "ModListGlobalContextMenu":
                # This menu is populated on aboutToShow, including for blank-space clicks.
                texts = {QtCore.QCoreApplication.translate(menu_type, text).replace("&", "")
                         for text in ("Create separator above", "Create separator")}
                for act in widget.actions():
                    if act.text().replace("&", "") in texts:
                        virtual = QtGui.QAction("新建虚拟分隔符…", widget)
                        keys = (native.context_keys if native.context_keys is not None else native.selected()) if widget.parentWidget() is not None else []
                        virtual.triggered.connect(lambda checked=False, k=keys: plugin.action("new", k))
                        widget.insertAction(act, virtual)
                        if widget.parentWidget() is None:
                            migrate = QtGui.QAction("一键导入本配置档的原版分隔符", widget)
                            migrate.triggered.connect(lambda: plugin.action("import", []))
                            widget.insertAction(act, migrate)
                        break
        except Exception as error:
            self.owner.plugin.report(error)
        return False


class VirtualSeparators(mobase.IPluginTool):
    def __init__(self):
        super().__init__()
        self.organizer = self.mods = self.main = self.ui = self.timer = None
        self.root, self.order, self.members = Section(), [], set()
        self.path = self.raw = None
        self.folds, self.aliases, self.moved = {}, {}, set()
        self.level_colors = {}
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
        return mobase.VersionInfo(1, 0, 0)

    def settings(self):
        return []

    def isActive(self):
        return True

    def displayName(self):
        return TITLE

    def tooltip(self):
        return "管理原生列表中选定的模组或虚拟分隔符"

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
            self.ui.group_selection = None
        self.clear_cache()

    def clear_cache(self, *args):
        self.aliases.clear()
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
        if (not self.valid or self.path != self.current_path() or self.order != ordered_names(self.mods)
                or self.raw != read_optional(self.path)):
            self.schedule()
            raise RuntimeError("配置档或顺序已变化，请在更新后的列表上重试。")

    def apply(self, root, moving=(), selected=None):
        self.require_current()
        before = self.order
        self.busy = True
        try:
            raw = commit_layout(self.path, self.raw, before, root, list(moving), self.mods, self.current_path)
            self.root, self.raw, self.order = root, raw, list(leaves(root))
            self.members = set(self.order)
            if self.ui:
                self.ui.rebuild()
                if selected and selected.startswith("g:") and selected in self.ui.locations:
                    self.ui.choose_group(selected)
            if self.order != before:
                # 2.5.2 setPriority emits dataChanged only. Rebuild the native
                # by-priority grouping and virtual filesystem once for the whole move.
                self.organizer.refresh(True)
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
        if where in ("inside", "inside_first") and dest:
            self.folds.setdefault(self.path, set()).discard(dest[2:])
        return self.apply(root, moving, keys[0])

    def alias(self, name):
        if name not in self.aliases:
            try:
                mod = self.mods.getMod(name)
                value = mod.pluginSetting(PLUGIN, "alias", "") if self.regular(mod) else ""
                self.aliases[name] = value if isinstance(value, str) else ""
            except Exception:
                self.aliases[name] = ""
        return self.aliases[name]

    def level_color(self, depth):
        if depth not in self.level_colors:
            value = self.organizer.persistent(PLUGIN, "levelColor" + str(depth), "")
            self.level_colors[depth] = value if isinstance(value, str) and QtGui.QColor(value).isValid() else ""
        return self.level_colors[depth]

    def change_level_color(self, key, reset):
        group, depth = self.ui.groups[key]
        value = ""
        if not reset:
            color = W.QColorDialog.getColor(self.ui.background(group, depth), self.main,
                                            f"选择第 {depth + 1} 级分隔符底色")
            if not color.isValid():
                return False
            value = color.name()
        self.organizer.setPersistent(PLUGIN, "levelColor" + str(depth), value, True)
        self.level_colors[depth] = value
        if self.ui:
            self.ui.overlay.update()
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

    def action(self, which, keys):
        try:
            self.require_current()
            if which == "import":
                return self.import_native()
            if which in ("level_color", "reset_level_color"):
                return self.change_level_color(keys[0], which == "reset_level_color")
            checkpoint = (self.path, self.raw, self.order)
            root = copy.deepcopy(self.root)
            key = keys[0] if len(keys) == 1 else None
            found = locate(root, key) if key else None
            node = found[2] if found else None
            if which == "remove" and isinstance(node, Section):
                parent, i, _ = found
                parent.children[i:i+1] = node.children
                self.ui.group_selection = None
                return self.apply(root)
            if which in ("new", "child"):
                if which == "child" and not isinstance(node, Section):
                    raise ValueError("请先选中一个虚拟分隔符。")
                title, ok = W.QInputDialog.getText(self.main, "新建虚拟分隔符", "名称（可以重复）")
                if not ok or not title.strip():
                    return False
                result = insert_section(root, keys, title.strip(), which == "child",
                                        lambda n: self.mods.getMod(n).isSeparator())
                if which == "child":
                    self.ui.closed.discard(node.uid)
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
            return self.apply(root, selected=result)
        except Exception as error:
            self.report(error)
            return False

    def fill_menu(self, menu, keys):
        group = len(keys) == 1 and keys[0].startswith("g:")
        regular = len(keys) == 1 and keys[0].startswith("m:") and self.regular(self.mods.getMod(keys[0][2:]))
        actions = [("new", "新建虚拟分隔符…" if self.ui.active else "按优先级新建虚拟分隔符…")]
        if group:
            actions.extend((("child", "新建子分隔符…"), ("name", "重命名分隔符…"), ("remove", "移除分隔符，保留内容")))
            if keys[0] in self.ui.groups:
                depth = self.ui.groups[keys[0]][1]
                actions.append(("level_color", f"设置第 {depth + 1} 级底色…"))
                if self.level_color(depth):
                    actions.append(("reset_level_color", "恢复本级默认底色"))
        elif regular:
            actions.append(("name", "设置模组别名…"))
        for which, label in actions:
            menu.addAction(label).triggered.connect(lambda checked=False, op=which: self.action(op, keys))
        menu.addSeparator()
        menu.addAction("一键导入本配置档的原版分隔符").triggered.connect(lambda: self.action("import", []))

    def menu(self, keys, point):
        menu = W.QMenu(self.main)
        self.fill_menu(menu, keys)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(point)

    def display(self):
        if not self.enabled:
            return
        if self.main is None:
            self.ui_ready(self._parentWidget().window())
        if self.ui is None:
            self.enable_ui()
        if self.ui is not None:
            self.refresh()
            if self.valid:
                self.menu(self.ui.selected(), QtGui.QCursor.pos())


def createPlugin():
    return VirtualSeparators()
