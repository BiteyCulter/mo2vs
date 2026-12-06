"""Acceptance checks run inside a disposable portable MO2 by run_mo2_acceptance.py."""

# Qt invokes these callbacks across a C++ boundary. Return every exception to the test runner.
# ruff: noqa: BLE001

import copy
import json
import os
import time
import traceback
from pathlib import Path
from unittest.mock import patch

import mobase
from PyQt6 import QtCore as C
from PyQt6 import QtGui as G
from PyQt6 import QtWidgets as W

Qt = C.Qt
MODS = ["Dialogue UI", "Smart Talk", "Patch A", "Patch B", "Other"]


def check(condition, detail=None):
    # MO2 runs embedded Python with optimizations enabled.
    if not condition:
        raise AssertionError(detail)


def settle(ms=150):
    loop = C.QEventLoop()
    C.QTimer.singleShot(ms, loop.quit)
    loop.exec()


def until(predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("timed out waiting for " + repr(predicate))
        settle(60)


def flatten(nodes):
    return [
        name
        for node in nodes
        for name in ([node] if isinstance(node, str) else flatten(node["children"]))
    ]


class Probe(mobase.IPlugin):
    def name(self):
        return "Virtual Separators acceptance"

    def author(self):
        return "Codex"

    def description(self):
        return "Checks the isolated test instance"

    def version(self):
        return mobase.VersionInfo(1, 0, 0)

    def settings(self):
        return []

    def init(self, organizer):
        self.host = organizer
        self.base = Path(os.environ["MO2VS_ACCEPTANCE_ROOT"]).resolve()
        self.log = self.base / "checks.jsonl"
        self.record("init", os.environ["MO2VS_ACCEPTANCE_PHASE"])
        self.startup_timer = C.QTimer()
        self.startup_timer.timeout.connect(self.startup_dialog)
        self.startup_timer.start(500)
        organizer.onUserInterfaceInitialized(self.ready)
        return True

    def record(self, name, value):
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps([name, value], ensure_ascii=False) + "\n")

    def ready(self, main):
        self.startup_timer.stop()
        self.main = main
        self.record("ui-ready", str(self.host.profile().absolutePath()))
        C.QTimer.singleShot(900, self.run)

    def startup_dialog(self):
        modal = W.QApplication.activeModalWidget()
        if modal and modal.windowTitle() != getattr(self, "previous_title", None):
            self.previous_title = modal.windowTitle()
            self.record(
                "startup-dialog", [modal.windowTitle(), [w.text() for w in modal.findChildren(W.QLabel)]]
            )

    def run(self):
        try:
            check(Path(self.host.profile().absolutePath()).resolve().is_relative_to(self.base))
            self.view = self.main.findChild(W.QTreeView, "modList")
            self.mods = self.host.modList()
            self.viewport = self.view.viewport()
            self.phase = os.environ["MO2VS_ACCEPTANCE_PHASE"]
            self.main.resize(1350, 900)
            self.main.show()
            delegate = self.view.itemDelegateForColumn(0)
            self.view.sortByColumn(9, Qt.SortOrder.AscendingOrder)
            settle()
            if self.phase == "disabled":
                check(not hasattr(delegate, "owner"))
                check(not self.host.isPluginEnabled("Virtual Separators and Aliases"))
                check(self.order() == [*MODS[:2], "Other", *MODS[2:4]])
                self.check_visible_order()
                native = self.index("Existing")
                check(self.index("Native member").parent() == native, "native separator hierarchy restored")
                self.host.setPersistent("Virtual Separators and Aliases", "enabled", True, True)
            else:
                self.ui = delegate.owner
                self.plugin = self.ui.plugin
                check(self.plugin.valid and self.ui.active, self.plugin.last_error)
                if self.phase == "exercise":
                    self.exercise()
                elif self.phase == "menus":
                    self.check_tool_and_alias()
                    self.host.setPersistent(self.plugin.name(), "sendNavigation", "separator", True)
                    self.click(self.point("m:Smart Talk"))
                    self.send_to("m:Smart Talk", "m:Existing_separator", "Existing")
                    check(self.ui.selected() == ["m:Existing_separator"], "native-only destination")
                    self.plugin.move(["m:Smart Talk"], "m:Dialogue UI", "after")
                    settle(350)
                    self.menu("m:Smart Talk", "新建虚拟分隔符", "菜单验收")
                    check("Smart Talk" in self.section("菜单验收")["children"])
                    test_key = "g:" + self.section("菜单验收")["id"]
                    self.send_to("m:Smart Talk", test_key, "菜单验收", cancel=True)
                    self.menu("m:Smart Talk", "一键导入")
                    check(self.section("Existing")["source_separator"] == "Existing_separator")
                    self.menu(test_key, "折叠所有")
                    edit = self.main.findChild(W.QLineEdit, "modFilterEdit")
                    edit.setText("智能")
                    settle(350)
                    check(self.ui.rect("m:Smart Talk").height() > 0 and "Smart Talk Addon" not in self.ui.indexes)
                    edit.clear()
                    settle(350)
                    check(test_key[2:] in self.ui.closed)
                    self.menu(test_key, "展开所有")
                elif self.phase == "detached":
                    group = self.section("Existing")
                    check("source_separator" not in group and group["children"] == ["Native member", "Smart Talk Addon"], group)
                    check(group.get("color") == "#ff356b76" and self.section("Empty")["children"] == [])
                    check(self.ui.rect("g:" + group["id"]).bottom() < self.ui.rect("m:Native member").top())
                    self.send_to("m:Other", "g:" + self.section("对话")["id"], "对话")
                    check(self.section("对话")["children"] == [*MODS[:2], "Other"])
                    self.check_send_navigation()
                else:
                    saved = "g:" + self.section("对话")["id"]
                    check(self.plugin.send_navigation() == "separator", "send preference survived restart")
                    check(saved[2:] in self.ui.closed and self.ui.rect("m:Smart Talk").height() == 0,
                          "collapsed group survived restart")
                    self.ui.toggle(saved)
                    check(self.order() == [*MODS[:2], "Other", *MODS[2:4]])
                    check(self.section("补丁")["children"] == MODS[2:4])
                    check(self.plugin.alias("Smart Talk") == "智能对话")
                    check(self.section("Existing")["source_separator"] == "Existing_separator")
                    check(self.section("Existing")["children"] == ["Existing_separator", "Native member", "Smart Talk Addon"])
                    check(self.plugin.level_color(1) == "#723b62", "saved level color")
                    check(self.plugin.level_color(12) == "#80224488", "imported palette after restart")
                    check(self.plugin.highlight.enabled and self.plugin.highlight.mode == "both")
                    check(self.plugin.highlight.colors == ("#973f55", "#3269a5", "#8e713d"))
                    self.toggle_in_settings()
            self.record("pass", self.phase)
        except Exception:
            self.record("failed", traceback.format_exc())
        finally:
            C.QTimer.singleShot(200, self.main.close)

    def order(self):
        return [n for n in self.mods.allModsByProfilePriority() if n in MODS]

    def check_visible_order(self):
        shown = [
            n for _, n in sorted((self.view.visualRect(self.index(n)).center().y(), n) for n in MODS)
        ]
        check(shown == self.order(), (shown, self.order()))

    def toggle_in_settings(self):
        errors = []
        toggled = []

        def toggle():
            dialog = W.QApplication.activeModalWidget()
            try:
                tabs = dialog.findChild(W.QTabWidget, "tabWidget")
                tabs.setCurrentWidget(dialog.findChild(W.QWidget, "pluginsTab"))
                tree = dialog.findChild(W.QTreeWidget, "pluginsList")
                items = tree.findItems(
                    "虚拟分隔符与别名", Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive
                )
                check(len(items) == 1, "expected one registered plugin")
                tree.setCurrentItem(items[0])
                version = dialog.findChild(W.QLabel, "versionLabel").text()
                # MO2 2.5.2 displays the canonical four-part form in Settings.
                check(version == "1.4.3.0", version)
                switch = dialog.findChild(W.QCheckBox, "enabledCheckbox")
                for enabled in (False, True, False):
                    switch.click()
                    settle()
                    check(self.host.isPluginEnabled("Virtual Separators and Aliases") == enabled)
                    check(hasattr(self.view.itemDelegateForColumn(0), "owner") == enabled)
                    self.check_visible_order()
                    toggled.append(enabled)
                dialog.accept()
            except Exception:
                errors.append(traceback.format_exc())
                if dialog:
                    dialog.reject()

        C.QTimer.singleShot(180, toggle)
        self.main.findChild(G.QAction, "actionSettings").trigger()
        until(lambda: len(toggled) == 3 or errors)
        check(not errors, errors)
        self.record("settings-plugin-toggle", toggled)

    def layout(self):
        path = Path(self.host.profile().absolutePath()) / "virtual-separators.json"
        data = json.loads(path.read_bytes())
        check(data["version"] in (2, 3))
        check(flatten(data["children"]) == list(self.mods.allModsByProfilePriority()))
        return data["children"]

    def section(self, title):
        return next(n for n in self.layout() if isinstance(n, dict) and n["name"] == title)

    def index(self, name, view=None):
        model = (view or self.view).model()
        hits = model.match(
            model.index(0, 0),
            Qt.ItemDataRole.DisplayRole,
            name,
            1,
            Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive,
        )
        check(hits, name)
        return hits[0]

    def point(self, key, edge="center", x=145):
        rect = self.ui.rect(key)
        if not rect.height() and key.startswith("m:") and not self.ui.groups:
            rect = self.view.visualRect(self.index(key[2:]))
        check(rect.height() > 0, (key, rect, self.ui.ids, self.ui.locations))
        y = {"top": rect.top() + 1, "center": rect.center().y(), "bottom": rect.bottom() - 1}[edge]
        pos = C.QPoint(x, y)
        check(self.viewport.rect().contains(pos), (key, pos, self.viewport.rect()))
        return pos

    def mouse(self, kind, pos, button, buttons, modifiers=Qt.KeyboardModifier.NoModifier):
        event = G.QMouseEvent(
            kind, C.QPointF(pos), C.QPointF(self.viewport.mapToGlobal(pos)), button, buttons, modifiers
        )
        W.QApplication.sendEvent(self.viewport, event)

    def click(self, point, modifiers=Qt.KeyboardModifier.NoModifier):
        self.mouse(
            C.QEvent.Type.MouseButtonPress,
            point,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            modifiers,
        )
        self.mouse(
            C.QEvent.Type.MouseButtonRelease,
            point,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            modifiers,
        )

    def hover(self, point, old):
        self.mouse(C.QEvent.Type.MouseMove, point, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton)
        event = G.QHoverEvent(C.QEvent.Type.HoverMove, C.QPointF(point),
                              C.QPointF(self.viewport.mapToGlobal(point)), C.QPointF(old))
        W.QApplication.sendEvent(self.viewport, event)

    def drag(self, source, target, edge="center", x=145):
        a, b = self.point(source), self.point(target, edge, x)
        self.mouse(
            C.QEvent.Type.MouseButtonPress, a, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton
        )
        for step in range(1, 5):
            self.mouse(
                C.QEvent.Type.MouseMove,
                a + (b - a) * step / 4,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )
        self.mouse(
            C.QEvent.Type.MouseButtonRelease, b, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        )
        settle(400)
        check(not self.plugin.last_error, self.plugin.last_error)

    def menu(self, key, label, value=None):
        pos = self.point(key)
        errors = []
        completed = []

        def dialog():
            modal = W.QApplication.activeModalWidget()
            try:
                if callable(value):
                    value(modal)
                elif label == "移除":
                    check(isinstance(modal, W.QMessageBox) and modal.windowTitle() == "移除分隔符")
                    check(modal.defaultButton().text() == "保留内容")
                    if value == "卸载组内 Mod":
                        check("其他配置档" in modal.informativeText())
                        check("Removal A" in modal.detailedText() and "Removal B" in modal.detailedText())
                    next(button for button in modal.buttons() if button.text() == value).click()
                elif isinstance(value, G.QColor):
                    check(isinstance(modal, W.QColorDialog), str(modal))
                    modal.setCurrentColor(value)
                    modal.accept()
                elif value is not None:
                    check(isinstance(modal, W.QInputDialog), str(modal))
                    modal.setTextValue(value)
                    modal.accept()
                else:
                    check("Smart Talk" in modal.windowTitle(), modal.windowTitle())
                    modal.close()
                completed.append(True)
            except Exception:
                errors.append(traceback.format_exc())
                if modal:
                    modal.close()

        def choose():
            def tr(source):
                return C.QCoreApplication.translate("ModListContextMenu", source).replace("&", "").strip()
            menu = W.QApplication.activePopupWidget()
            try:
                check(isinstance(menu, W.QMenu), str(menu))
                target = menu
                if key.startswith("g:"):
                    level = [a for a in menu.actions() if a.text() in ("折叠本级", "展开本级")]
                    check(len(level) == int(bool(self.ui.paths[key])), (key, [a.text() for a in level]))
                if key.startswith("m:"):
                    check(menu.metaObject().className() == "ModListContextMenu")
                    check(menu.findChild(W.QMenu, "virtualSeparatorActions") is None)
                    if label == "发送到分隔符":
                        target = next(a.menu() for a in menu.actions() if a.menu() and
                                      a.text().replace("&", "").strip() == tr("Send to... "))
                        target.popup(menu.mapToGlobal(C.QPoint(menu.width(), 0)))
                    elif label in ("新建虚拟分隔符", "一键导入", "Disable all matching mods",
                                 "Enable all matching mods", "Export to csv"):
                        target = next(a.menu() for a in menu.actions()
                                      if a.menu() and a.menu().metaObject().className() == "ModListGlobalContextMenu")
                        target.popup(menu.mapToGlobal(C.QPoint(menu.width(), 0)))
                    elif label == "设置模组别名":
                        actions = menu.actions()
                        rename = C.QCoreApplication.translate("ModListContextMenu", "Rename Mod...").replace("&", "")
                        i = next(i for i, a in enumerate(actions) if a.text().replace("&", "") == rename)
                        check(actions[i + 1].objectName() == "virtualModAlias")
                        check(actions[i + 1].shortcut() == G.QKeySequence("Shift+F2"))
                        self.check_menu_hover(menu, actions[i], actions[i + 1])
                command = tr("Separator...") if label == "发送到分隔符" else label
                act = next(a for a in target.actions() if command in a.text().replace("&", ""))
                if label == "折叠本级":
                    self.check_menu_hover(menu, act, next(a for a in menu.actions() if a.text() == "展开所有"))
                if target is not menu:
                    target.close()
                menu.close()
                instant = label in ("一键导入", "折叠所有", "展开所有", "折叠其他", "折叠本级", "展开本级")
                if not instant:
                    C.QTimer.singleShot(100, dialog)
                act.trigger()
                if instant:
                    completed.append(True)
            except Exception:
                errors.append(traceback.format_exc())
                if menu:
                    menu.close()

        C.QTimer.singleShot(80, choose)
        W.QApplication.sendEvent(
            self.viewport,
            G.QContextMenuEvent(G.QContextMenuEvent.Reason.Mouse, pos, self.viewport.mapToGlobal(pos)),
        )
        until(lambda: completed or errors)
        settle(180)
        check(not errors, errors)
        check(not self.plugin.last_error, self.plugin.last_error)

    def check_menu_hover(self, menu, first, second):
        def hover(action):
            pos = menu.actionGeometry(action).center()
            # QMenu intentionally ignores initial motions near the popup point.
            for offset in range(-14, 1, 2):
                point = pos + C.QPoint(offset, 0)
                event = G.QMouseEvent(C.QEvent.Type.MouseMove, C.QPointF(point), C.QPointF(menu.mapToGlobal(point)),
                                      Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
                W.QApplication.sendEvent(menu, event)
            active, hit = menu.activeAction(), menu.actionAt(pos)
            check(active is action, (action.text(), action.isEnabled(), menu.actionGeometry(action).getRect(),
                                     menu.size(), active.text() if active else None, hit.text() if hit else None))
        def pixel(action):
            rect = menu.actionGeometry(action)
            img = menu.grab().toImage()
            scale = img.devicePixelRatio()
            return img.pixelColor(round((rect.left() + 8) * scale), round(rect.center().y() * scale)).name()
        hover(second)
        plain, hot = pixel(first), pixel(second)
        hover(first)
        check(pixel(first) != plain and pixel(second) != hot, (plain, hot, pixel(first), pixel(second)))
        hover(second)
        check(pixel(first) == plain)

    def send_to(self, source, destination, query, *, cancel=False, count=1):
        def pick(dialog):
            options = dialog.findChild(W.QListWidget, "choiceList")
            edit = dialog.findChild(W.QLineEdit, "filterEdit")
            original = [options.item(i).text() for i in range(options.count())]
            role = Qt.ItemDataRole.UserRole
            buttons = dialog.findChild(W.QDialogButtonBox)
            ok = buttons.button(W.QDialogButtonBox.StandardButton.Ok)
            edit.setText("NoSuchSeparatorXYZ")
            check(not ok.isEnabled())
            edit.setText(query)
            settle(50)
            labels = [options.item(i).text() for i in range(options.count())]
            check(len(set(labels)) == count and len(labels) == count, (query, labels))
            matches = [options.item(i) for i in range(options.count()) if options.item(i).data(role) == destination]
            check(len(matches) == 1, (destination, query, original))
            options.setCurrentItem(matches[0])
            check(ok.isEnabled())
            button = W.QDialogButtonBox.StandardButton.Cancel if cancel else W.QDialogButtonBox.StandardButton.Ok
            buttons.button(button).click()
        self.menu(source, "发送到分隔符", pick)

    def check_send_targets(self, d, p):
        before = self.layout()
        targets = []
        for _ in range(2):
            self.menu(d, "新建子分隔符", "发送测试")
            targets.append(self.ui.group_selection)
        self.ui.toggle(d)
        edit = self.main.findChild(W.QLineEdit, "modFilterEdit")
        edit.setText("Other")
        settle(350)
        self.send_to("m:Other", targets[1], "对话 › 发送测试", cancel=True, count=2)
        edit.clear()
        settle(350)
        check(d[2:] in self.ui.closed and self.order() == MODS)
        self.click(self.point("m:Patch A"))
        self.click(self.point("m:Other"), Qt.KeyboardModifier.ControlModifier)
        self.send_to("m:Other", targets[1], "对话 › 发送测试", count=2)
        added = self.section("对话")["children"][-2:]
        check([(g["id"], g["children"]) for g in added] ==
              [(targets[0][2:], []), (targets[1][2:], ["Patch A", "Other"])], added)
        check(self.section("补丁")["children"] == ["Patch B"])
        check(d[2:] in self.ui.closed)
        self.ui.toggle(d)
        self.plugin.move(["m:Patch A"], p, "inside_first")
        settle(350)
        self.plugin.move(["m:Other"], p, "after")
        settle(350)
        for key in targets:
            self.menu(key, "移除", "保留内容")
        check(self.layout() == before)
        self.set_send_navigation(d, "separator")
        self.click(self.point("m:Smart Talk"))
        self.send_to("m:Smart Talk", "m:Existing_separator", "Existing")
        check(self.ui.selected() == ["m:Existing_separator"])
        self.set_send_navigation(d, "stay")
        names = list(self.mods.allModsByProfilePriority())
        cut = names.index("Empty_separator")
        check(names[cut-2:cut] == ["Smart Talk Addon", "Smart Talk"], names)
        self.plugin.move(["m:Smart Talk"], d, "inside")
        settle(350)
        check(self.layout() == before)
        self.record("send-to-separator", ["filtered nested duplicates", "scattered selection", "native target"])

    def set_send_navigation(self, key, mode):
        def configure(dialog):
            combo = dialog.send_navigation
            combo.setCurrentIndex(combo.findData(mode))
            dialog.accept()
        self.menu(key, "分隔符设置", configure)

    def check_send_navigation(self):
        original = copy.deepcopy(self.plugin.root)
        section = type(original)
        tree = section(children=self.plugin.order)
        source = section("Source", "nav-source", MODS[:2])
        dest = section("Destination", "nav-dest", ["Patch B", *[section(str(i), f"inside{i}") for i in range(50)]])
        start = tree.children.index("Dialogue UI")
        tree.children[start:start + 2] = [source, *[section(str(i), f"before{i}") for i in range(50)]]
        end = tree.children.index("Patch B")
        tree.children[end:end + 1] = [dest, *[section(str(i), f"after{i}") for i in range(50)]]
        bar = self.view.verticalScrollBar()
        for mode in ("mod", "separator", "stay"):
            self.plugin.apply(copy.deepcopy(tree))
            settle(180)
            bar.setValue(0)
            if dest.uid not in self.ui.closed:
                self.ui.toggle("g:nav-dest")
            self.set_send_navigation("g:nav-source", mode)
            bar.setValue(self.ui.rect("g:nav-source").top() - 10)
            start_y = self.ui.rect("g:nav-source").top()
            self.click(self.point("m:Smart Talk"))
            self.send_to("m:Smart Talk", "g:nav-dest", "Destination", count=51)
            settle(300)
            row = {"mod": "m:Smart Talk", "separator": "g:nav-dest", "stay": "g:nav-source"}[mode]
            rect = self.ui.rect(row)
            check(self.viewport.rect().contains(rect.center()) and self.ui.hit(rect.center()) == row,
                  (mode, row, rect, self.viewport.rect(), bar.value()))
            if mode != "stay":
                check(self.ui.selected() == [row], (self.ui.selected(), row))
            if mode == "stay":
                check(abs(rect.top() - start_y) <= 1, (rect.top(), start_y))
            check((dest.uid in self.ui.closed) == (mode != "mod"), mode)
            self.plugin.apply(copy.deepcopy(original), ["Smart Talk"])
            settle(350)
        self.record("send-navigation", ["mod", "separator", "stay"])

    def check_tool_and_alias(self):
        errors = []
        seen = []
        def inspect_dialog():
            dialog = W.QApplication.activeModalWidget()
            try:
                if seen:
                    check(isinstance(dialog, W.QInputDialog) and "Smart Talk" in dialog.labelText(), str(dialog))
                    check(dialog.textValue() == "临时别名")
                    dialog.setTextValue("智能对话")
                    dialog.accept()
                else:
                    check(dialog is self.plugin.palette_dialog and dialog.windowTitle() == "分隔符设置")
                    dialog.reject()
                seen.append(True)
            except Exception:
                errors.append(traceback.format_exc())
                if dialog:
                    dialog.close()

        tools_menu = self.main.findChild(G.QAction, "actionTool").menu()
        tools_menu.popup(self.main.mapToGlobal(C.QPoint(30, 30)))
        entry = next(a for a in tools_menu.actions() if a.text().replace("&", "") == "虚拟分隔符与别名")
        tools_menu.close()
        C.QTimer.singleShot(100, inspect_dialog)
        entry.trigger()
        until(lambda: seen or errors)
        check(not errors, errors)
        self.menu("m:Smart Talk", "设置模组别名", "临时别名")
        self.click(self.point("m:Smart Talk"))
        W.QApplication.setActiveWindow(self.main)
        self.view.setFocus()
        settle(100)
        check(self.plugin.alias("Smart Talk") == "临时别名")
        check(self.view.hasFocus() and self.ui.selected() == ["m:Smart Talk"],
              (str(W.QApplication.focusWidget()), self.view.hasFocus(), self.ui.selected()))
        C.QTimer.singleShot(100, inspect_dialog)
        for kind in (C.QEvent.Type.KeyPress, C.QEvent.Type.KeyRelease):
            W.QApplication.sendEvent(self.view, G.QKeyEvent(kind, Qt.Key.Key_F2, Qt.KeyboardModifier.ShiftModifier))
        until(lambda: len(seen) == 2 or errors)
        check(not errors and self.plugin.alias("Smart Talk") == "智能对话", errors)
        self.record("tool-settings-and-alias-shortcut", seen)

    def check_group_across_cc(self, title):
        original = self.layout()
        priorities = list(self.mods.allModsByProfilePriority())
        cc_rows = [name for name in priorities if name.startswith("Creation Club: ")]
        check(len(cc_rows) == 2, cc_rows)
        group = self.section(title)
        heading, members = "g:" + group["id"], group["children"]
        above_cc = [n for n in priorities if n not in members]
        cut = above_cc.index(cc_rows[0])
        above_cc[cut:cut] = members
        for up, down in (("top", "bottom"), ("center", "center")):
            self.drag(heading, "m:" + cc_rows[0], up)
            check(list(self.mods.allModsByProfilePriority()) == above_cc)
            check(self.section(title)["children"] == members)
            check(self.ui.rect("m:" + members[-1]).bottom() < self.ui.rect("m:" + cc_rows[0]).top())
            self.drag(heading, "m:" + cc_rows[-1], down)
            check(self.layout() == original)
            check(list(self.mods.allModsByProfilePriority()) == priorities)
        self.record("whole-group-above-and-below-cc", cc_rows)

    def exercise(self):
        check(self.order() == MODS, self.order())
        self.check_uninstall_group()
        model, selection = self.view.model(), self.view.selectionModel()
        folders = set(Path(self.host.modsPath()).iterdir())
        check(self.mods.getMod("Existing_separator").isSeparator())
        priorities = [self.mods.priority(n) for n in MODS]
        for a, b, title in [("Dialogue UI", "Smart Talk", "对话"), ("Patch A", "Patch B", "补丁")]:
            self.click(self.point("m:" + a))
            self.click(self.point("m:" + b), Qt.KeyboardModifier.ShiftModifier)
            self.menu("m:" + b, "新建虚拟分隔符", title)
            check(self.section(title)["children"] == [a, b])
        self.record("native-menu-create", self.layout())
        self.check_group_across_cc("对话")
        d, p = ("g:" + self.section(name)["id"] for name in ("对话", "补丁"))
        self.check_send_targets(d, p)
        self.set_rainbow(p, True, "horizontal")
        sequence = self.plugin.highlight.colors
        check((self.band_color(d), self.band_color(p)) == sequence[:2], "horizontal siblings")
        check(self.row_color("Existing_separator") == sequence[2], ("native separator", self.row_color("Existing_separator")))
        check(self.row_color("Empty_separator") == sequence[3], "second native separator")
        self.drag(p, d)
        check(self.section("对话")["children"][-1]["id"] == p[2:])
        check(self.order() == MODS)
        self.menu(d, "折叠所有")
        check({d[2:], p[2:]} <= self.ui.closed)
        self.menu(d, "展开所有")
        check(not self.ui.closed)
        self.click(self.point("m:Other"))
        settle()
        W.QApplication.sendEvent(self.viewport, C.QEvent(C.QEvent.Type.Leave))
        check(self.band_color(d) == self.band_color(p) == sequence[0], "horizontal resets in each parent")
        self.set_rainbow(p, True, "vertical")
        parent_color, child_color = self.band_color(d), self.band_color(p)
        check((parent_color, child_color) == sequence[:2], "vertical nesting")
        previous = self.point("m:Other")
        self.hover(previous, previous)
        plain = self.row_color("Patch A")
        body, heading = self.point("m:Patch A"), self.point(p)
        self.hover(body, previous)
        native_hover = self.row_color("Patch A")
        self.hover(heading, body)
        check(self.row_color("Patch A") == plain, ("heading hovered its member", plain, self.row_color("Patch A")))
        hovered = self.band_color(p)
        check(hovered != child_color, "header hover")
        self.hover(body, heading)
        check(self.row_color("Patch A") == native_hover, "native hover did not return to the body")
        self.hover(heading, body)
        self.record("header-member-hover", [plain, native_hover, self.row_color("Patch A")])
        self.click(self.point(p))
        check(self.band_color(p) not in (child_color, hovered), "stronger selection")
        self.click(self.point("m:Patch A"))
        check(self.band_color(d) != parent_color and self.band_color(p) != child_color, "nested selection")
        self.record("nested-header-colors", [parent_color, child_color])
        self.set_rainbow(p, False, "both")
        self.menu(p, "设置第 2 级底色", G.QColor("#723b62"))
        self.check_palette_settings(p)
        self.click(self.point("m:Other"))
        settle(200)
        W.QApplication.sendEvent(self.viewport, C.QEvent(C.QEvent.Type.Leave))
        check(self.plugin.level_color(1) == "#723b62", "level preference")
        check(self.band_color(p) == "#723b62", self.band_color(p))
        self.drag(p, "m:Patch B", "bottom", 1)
        check(self.section("补丁")["id"] == p[2:])
        check(self.order() == MODS)
        check([self.mods.priority(n) for n in MODS] == priorities)
        self.menu(d, "新建子分隔符", "补丁")
        empty = "g:" + self.section("对话")["children"][-1]["id"]
        check(empty != p)
        self.menu(empty, "折叠其他")
        check(p[2:] in self.ui.closed and d[2:] not in self.ui.closed and empty[2:] not in self.ui.closed)
        self.menu(empty, "展开所有")
        self.menu(empty, "新建子分隔符", "三级示例")
        grandchild = self.ui.group_selection
        self.menu(d, "新建子分隔符", "同级乙")
        sibling = self.ui.group_selection
        self.menu(p, "新建子分隔符", "其他分支")
        other = self.ui.group_selection
        self.ui.toggle(grandchild)
        self.ui.toggle(other)
        before = self.plugin.path.read_bytes()
        self.menu(empty, "折叠本级")
        check(self.ui.closed == {empty[2:], sibling[2:], grandchild[2:], other[2:]}, self.ui.closed)
        self.menu(sibling, "展开本级")
        check(self.ui.closed == {grandchild[2:], other[2:]}, self.ui.closed)
        self.menu(grandchild, "展开本级")
        check(self.ui.closed == {other[2:]} and self.plugin.path.read_bytes() == before)
        self.record("sibling-fold-and-menu-hover", True)
        self.menu(sibling, "移除", "保留内容")
        self.menu(other, "移除", "保留内容")
        self.set_rainbow(d, True, "both")
        actual = [self.band_color(k) for k in (d, empty, p, grandchild)]
        check(actual == ["#973f55", "#3269a5", "#3269a5", "#8e713d"], actual)
        self.record("combined-rainbow-pixels", actual)
        self.menu(grandchild, "移除", "保留内容")
        self.click(self.ui.arrow_rect(1, self.ui.rect(empty)).center())
        check(empty[2:] in self.ui.closed)
        self.drag("m:Smart Talk", empty)
        check(self.section("对话")["children"][-1]["children"] == ["Smart Talk"])
        check(empty[2:] not in self.ui.closed)
        self.menu(empty, "重命名", "临时子组")
        check(self.section("对话")["children"][-1]["name"] == "临时子组")
        self.menu(empty, "移除", "保留内容")
        check(self.section("对话")["children"] == MODS[:2])
        self.record("nested-empty-fold-promote", self.order())
        self.check_tool_and_alias()
        self.set_rainbow(d, True, "both")
        self.verify_native_controls()
        self.drag(p, "m:Other", "bottom")
        check(self.order() == [*MODS[:2], "Other", *MODS[2:4]], self.order())
        self.layout()
        check(set(Path(self.host.modsPath()).iterdir()) == folders)
        self.record("move-group", self.order())
        self.check_visible_order()
        self.drag(p, d, "top")
        self.check_winner("Smart Talk")
        self.drag(p, "m:Other", "top")
        check(self.order() == MODS)
        self.check_winner("Patch A")
        self.edit_priority("Smart Talk", self.mods.priority("Patch A"))
        check(self.section("补丁")["children"] == ["Patch A", "Smart Talk", "Patch B"], self.layout())
        check(self.section("对话")["children"] == ["Dialogue UI"])
        self.record("native-priority-edit", self.layout())
        self.check_winner("Smart Talk")
        self.drag("m:Smart Talk", d)
        check(self.order() == MODS)
        self.drag(p, "m:Other", "bottom")
        self.profiles()
        self.set_rainbow(d, False, "both")
        self.import_separators()
        self.set_rainbow(d, True, "both")
        check(self.view.model() is model and self.view.selectionModel() is selection)
        check(set(Path(self.host.modsPath()).iterdir()) == folders)
        self.ui.toggle(d)
        check(d[2:] in self.ui.closed)
        self.set_send_navigation(d, "separator")

    def edit_priority(self, name, priority):
        idx = self.index(name).siblingAtColumn(self.ui.prio_column)
        editor = self.open_editor(idx)
        editor.setText(str(priority))
        W.QApplication.sendEvent(
            editor,
            G.QKeyEvent(C.QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier),
        )
        settle(700)
        check(self.mods.priority(name) == priority, (name, priority, self.mods.priority(name)))

    def check_uninstall_group(self):
        names = ["Removal A", "Removal B"]
        mods_dir = Path(self.host.modsPath()).resolve()
        check(mods_dir == self.base / "Instance/mods", "unexpected mods directory")
        for name in names:
            check((mods_dir / name).resolve() == mods_dir / name and (mods_dir / name / "fixture.txt").is_file())
        self.click(self.point("m:" + names[0]))
        self.click(self.point("m:" + names[1]), Qt.KeyboardModifier.ShiftModifier)
        self.menu("m:Removal B", "新建虚拟分隔符", "卸载测试")
        key = "g:" + self.section("卸载测试")["id"]
        self.menu(key, "新建子分隔符", "子组")
        nested = self.ui.group_selection
        self.drag("m:Removal B", nested)
        before = self.plugin.path.read_bytes()
        initial = list(self.mods.allModsByProfilePriority())
        self.menu(key, "移除", "取消")
        check(before == self.plugin.path.read_bytes() and all((mods_dir / name).is_dir() for name in names))
        self.menu(key, "移除", "卸载组内 Mod")
        until(lambda: self.plugin.valid and key not in self.ui.groups)
        check(all(not (mods_dir / name).exists() and self.mods.getMod(name) is None for name in names))
        check(list(self.mods.allModsByProfilePriority()) == [n for n in initial if n not in names])
        check(nested not in self.ui.groups and all(n not in flatten(self.layout()) for n in names))
        self.record("remove-and-uninstall", names)

    def set_rainbow(self, key, enabled, mode):
        def configure(dialog):
            panel = dialog.rainbow
            dialog.tabs.setCurrentWidget(panel)
            panel.enabled.setChecked(enabled)
            panel.mode.setCurrentIndex(panel.mode.findData(mode))
            dialog.findChild(W.QDialogButtonBox).button(W.QDialogButtonBox.StandardButton.Ok).click()
        self.menu(key, "分隔符设置", configure)
        self.click(self.point("m:Other"))
        settle(200)
        W.QApplication.sendEvent(self.viewport, C.QEvent(C.QEvent.Type.Leave))

    def check_palette_settings(self, key):
        source, exported = self.base / "palette-in.json", self.base / "palette-out.json"
        doc = {"format": "mo2vs.palette", "version": 2, "levels": {"2": "#723b62", "13": "#80224488"},
               "highlight": {"enabled": False, "mode": "both", "colors": ["#973f55", "#3269a5", "#8e713d"]}}
        source.write_text(json.dumps(doc), encoding="utf-8")

        def edit(dialog, save):
            check(dialog.windowTitle() == "分隔符设置")
            with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(source), "")):
                dialog.import_button.click()
            with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(exported), "")):
                dialog.export_button.click()
            check(json.loads(exported.read_bytes()) == doc)
            check(self.plugin.level_color(12) == "", "unsaved color reached the list")
            button = W.QDialogButtonBox.StandardButton.Ok if save else W.QDialogButtonBox.StandardButton.Cancel
            dialog.findChild(W.QDialogButtonBox).button(button).click()

        self.menu(key, "分隔符设置", lambda dialog: edit(dialog, False))
        check(self.plugin.level_color(12) == "")
        self.menu(key, "分隔符设置", lambda dialog: edit(dialog, True))
        check(self.plugin.level_color(12) == "#80224488")
        self.record("palette-settings-import-export", doc["levels"])

    def import_separators(self):
        initial = list(self.mods.allModsByProfilePriority())
        layout_path = self.plugin.path
        original = layout_path.read_bytes()
        native = self.index("Existing")
        self.view.collapse(native)
        self.menu("m:Smart Talk", "一键导入")
        imported = self.section("Existing")
        check(json.loads(layout_path.read_bytes())["version"] == 3)
        check(imported["children"] == ["Existing_separator", "Native member", "Smart Talk Addon"], imported)
        check(imported.get("color") == "#ff356b76", imported)
        key = "g:" + imported["id"]
        self.send_to("m:Smart Talk", key, "Existing", cancel=True)
        check("m:Existing_separator" not in self.ui.locations and self.ui.hit(self.point(key)) == key)
        check(self.ui.rect(key).bottom() < self.ui.rect("m:Native member").top())
        check(self.band_color(key) == "#356b76", self.band_color(key))
        check(self.section("Empty")["children"] == ["Empty_separator"])
        self.ui.toggle(key)
        check(self.ui.rect("m:Native member").height() == 0)
        self.ui.toggle(key)
        self.view.sortByColumn(9, Qt.SortOrder.DescendingOrder)
        settle(300)
        check(self.ui.rect(key).bottom() < self.ui.rect("m:Native member").top(), "descending header")
        self.view.sortByColumn(9, Qt.SortOrder.AscendingOrder)
        settle(300)
        check(list(self.mods.allModsByProfilePriority()) == initial)
        self.drag(key, "m:Other", "top")
        moved = list(self.mods.allModsByProfilePriority())
        check(moved.index("Native member") < moved.index("Other") and self.section("Existing") == imported)
        self.drag(key, "g:" + self.section("补丁")["id"], "bottom")
        check(list(self.mods.allModsByProfilePriority()) == initial, self.layout())
        backups = list((layout_path.parent / "virtual-separators-backups").iterdir())
        check(len(backups) == 1 and (backups[0] / layout_path.name).read_bytes() == original)
        after = layout_path.read_bytes()
        check(not self.plugin.action("import", []))
        check(layout_path.read_bytes() == after and list(backups[0].parent.iterdir()) == backups)
        self.record("native-import", [imported["name"], imported["color"], len(backups)])

    def open_editor(self, idx):
        self.view.setCurrentIndex(idx)
        self.view.edit(idx)
        visible = [editor for editor in self.viewport.findChildren(W.QLineEdit) if editor.isVisible()]
        check(
            len(visible) == 1 and visible[0].text() == str(idx.data(Qt.ItemDataRole.EditRole)),
            (
                idx.column(),
                idx.data(),
                [(e.text(), e.isVisible()) for e in self.viewport.findChildren(W.QLineEdit)],
            ),
        )
        return visible[0]

    def profiles(self):
        primary = self.layout()
        dialog = "g:" + self.section("对话")["id"]
        self.ui.toggle(dialog)
        combo = self.main.findChild(W.QComboBox, "profileBox")
        for name in ["Secondary", "Primary"]:
            i = combo.findText(name)
            check(i >= 0)
            combo.setCurrentIndex(i)
            until(
                lambda expected=name: (
                    self.host.profileName() == expected and self.plugin.path.parent.name == expected
                )
            )
            settle(400)
            if name == "Secondary":
                check(all(self.mods.getMod(n) is None for n in ("Removal A", "Removal B")))
                check("s1" not in self.ui.closed and "s2" not in self.ui.closed, "new profile starts open")
                self.ui.toggle("g:s1")
                groups = [n for n in self.layout() if isinstance(n, dict)]
                check(
                    [(g["name"], g["id"], g["children"]) for g in groups]
                    == [("Repeat", "s1", MODS[:1]), ("Repeat", "s2", MODS[1:4])]
                )
                self.view.sortByColumn(9, Qt.SortOrder.DescendingOrder)
                edit = self.main.findChild(W.QLineEdit, "modFilterEdit")
                edit.setText("Native member")
                settle(350)
                check(self.plugin.action("import", []), self.plugin.last_error)
                edit.clear()
                settle(350)
                check(self.section("Empty")["children"] == ["Native member", "Smart Talk Addon", "Empty_separator"])
                key = "g:" + self.section("Empty")["id"]
                check(self.ui.rect(key).bottom() < self.ui.rect("m:Native member").top())
                self.view.sortByColumn(9, Qt.SortOrder.AscendingOrder)
                settle(300)
            else:
                check(self.layout() == primary)
                check(dialog[2:] in self.ui.closed and "s1" not in self.ui.closed, "profile-specific folds")
                self.ui.toggle(dialog)
        self.record("profile-switch-migration", True)

    def verify_native_controls(self):
        idx = self.index("Smart Talk")
        check(idx.data(Qt.ItemDataRole.EditRole) == "Smart Talk")
        check(self.plugin.alias("Smart Talk") == "智能对话")
        editor = self.open_editor(idx)
        W.QApplication.sendEvent(
            editor,
            G.QKeyEvent(C.QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier),
        )
        settle()
        style = self.ui.alias_style
        original = style.drawControl
        labels = []

        def capture(control, option, painter, widget=None):
            if option.index == idx and style.label:
                labels.append(style.label)
            original(control, option, painter, widget)

        style.drawControl = capture
        try:
            self.view.grab()
        finally:
            del style.drawControl
        check("智能对话(Smart Talk)" in labels, labels)
        option = W.QStyleOptionViewItem()
        option.initFrom(self.view)
        option.rect = self.view.visualRect(idx)
        W.QStyledItemDelegate().initStyleOption(option, idx)
        option = self.ui.delegates[0].body_option(option, idx, self.ui.rows["Smart Talk"])
        box = self.view.style().subElementRect(
            W.QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, self.view
        )
        self.click(box.center())
        settle(350)
        check(
            self.index("Smart Talk").data(Qt.ItemDataRole.CheckStateRole)
            == Qt.CheckState.Unchecked.value
        )
        self.click(box.center())
        settle(700)
        check(
            self.index("Smart Talk").data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked.value
        )
        self.click(self.point("m:Smart Talk"))
        self.menu("m:Smart Talk", "Information")
        edit = self.main.findChild(W.QLineEdit, "modFilterEdit")
        edit.setText("Smart Talk")
        settle(450)
        check(self.index("Smart Talk").isValid() and "Patch A" not in self.ui.indexes)
        edit.clear()
        settle(200)
        heading = "g:" + self.section("对话")["id"]
        self.ui.toggle(heading)
        for query in ("智能", "对话 tALk", "智能|Other"):
            edit.setText(query)
            settle(350)
            check("Smart Talk" in self.ui.indexes and self.ui.rect("m:Smart Talk").height() > 0,
                  (query, self.ui.indexes.keys(), self.plugin.last_error))
            check(("Other" in self.ui.indexes) == ("Other" in query) and "Patch A" not in self.ui.indexes)
            check("Smart Talk Addon" not in self.ui.indexes, "alias matched a different, similarly named mod")
            check(edit.text() == query)
        filters = self.main.findChild(W.QTreeWidget, "filters")
        active, = filters.findItems("<Active>", Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive, 1)
        filters.setCurrentItem(active)
        def next_filter_state():
            W.QApplication.sendEvent(filters, G.QKeyEvent(C.QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
            settle(350)
        next_filter_state()
        check("Smart Talk" in self.ui.indexes and "Other" not in self.ui.indexes, "alias plus Active")
        next_filter_state()
        check("Smart Talk" not in self.ui.indexes and "Other" in self.ui.indexes, "alias plus inverted Active")
        next_filter_state()
        edit.setText("智能")
        settle(350)
        self.check_alias_match_actions()
        self.view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        settle(300)
        match, collision = self.index("Smart Talk"), self.index("Smart Talk Addon")
        check(self.view.visualRect(match).height() > 0 and self.view.isRowHidden(collision.row(), collision.parent()))
        self.view.selectAll()
        check("m:Smart Talk Addon" not in self.ui.selected())
        self.view.selectionModel().clear()
        self.view.sortByColumn(9, Qt.SortOrder.AscendingOrder)
        settle(300)
        self.menu("m:Smart Talk", "设置模组别名", "替换别名")
        settle(250)
        check("Smart Talk" not in self.ui.indexes, "alias edit invalidates old result")
        edit.setText("替换")
        settle(350)
        self.menu("m:Smart Talk", "设置模组别名", "智能对话")
        self.record("alias-filter", ["substring", "mixed terms", "OR", "Active", "renamed"])
        edit.clear()
        settle(350)
        check(heading[2:] in self.ui.closed and self.ui.rect("m:Smart Talk").height() == 0)
        self.ui.toggle(heading)
        self.check_conflict()
        self.record("native-alias-checkbox-info-filter", labels[0])

    def check_alias_match_actions(self):
        def confirmed(dialog):
            check(isinstance(dialog, W.QMessageBox) and "1" in dialog.text(), "exact bulk count")
            dialog.button(W.QMessageBox.StandardButton.Yes).click()
        self.menu("m:Smart Talk", "Disable all matching mods", confirmed)
        settle(400)
        check(not self.mods.state("Smart Talk") & mobase.ModState.ACTIVE)
        check(bool(self.mods.state("Smart Talk Addon") & mobase.ModState.ACTIVE), "unmatched mod was disabled")
        self.menu("m:Smart Talk", "Enable all matching mods", confirmed)
        settle(400)
        check(bool(self.mods.state("Smart Talk") & mobase.ModState.ACTIVE))
        output = []
        def capture():
            preview = W.QApplication.activeModalWidget()
            if preview is not None:
                editor = preview.findChild(W.QTextEdit, "textEdit")
                output.append(editor.toPlainText() if editor else "")
                preview.close()
        def visible_csv(dialog):
            visible = next(b for b in dialog.findChildren(W.QRadioButton) if "visible" in b.text().lower())
            visible.click()
            next(b for b in dialog.findChildren(W.QCheckBox) if b.text() == "Mod_Priority").setChecked(False)
            C.QTimer.singleShot(150, capture)
            dialog.accept()
        self.menu("m:Smart Talk", "Export to csv", visible_csv)
        check(len(output) == 1 and "Smart Talk" in output[0] and "Smart Talk Addon" not in output[0]
              and "#Mod_Priority" not in output[0], output)

    def check_conflict(self):
        self.check_winner("Patch A")
        right = self.main.findChild(W.QTreeView, "espList")
        idx = self.index("SmartTalkTest.esp", right)
        background = Qt.ItemDataRole.BackgroundRole
        self.click(self.point("m:Other"))
        settle(200)
        plain = idx.data(background)
        color = self.row_color("Patch A")
        unchanged = self.row_color("Patch B")
        group = "g:" + self.section("补丁")["id"]
        unmarked = self.band_color(group)
        self.click(self.point("m:Smart Talk"))
        settle(200)
        check(idx.data(background) != plain, (plain, idx.data(background)))
        marked = self.row_color("Patch A")
        check(color != marked and unchanged == self.row_color("Patch B"), (color, marked))
        check(self.band_color(group) != unmarked and self.ui.group_marks.get(group), "expanded conflict header")
        self.ui.toggle(group)
        settle(200)
        check(self.ui.rect("m:Patch A").height() == 0 and self.ui.group_marks.get(group), "folded conflict header")
        self.ui.toggle(group)
        self.record("conflict-and-plugin-highlight", [color, marked, idx.data(background).name()])
        self.click(self.point("m:Other"))
        right.clearSelection()
        settle(200)
        baseline = self.row_color("Smart Talk")
        right.setCurrentIndex(idx)
        settle(200)
        origin = self.row_color("Smart Talk")
        check(origin != baseline, (baseline, origin))
        check(self.ui.group_marks.get("g:" + self.section("对话")["id"]), "plugin origin header")
        right.clearSelection()
        self.record("plugin-to-mod-highlight", [baseline, origin])

    def row_color(self, name):
        rect = self.ui.rect("m:" + name)
        x = self.view.header().sectionViewportPosition(0) + self.view.columnWidth(0) - 9
        image = self.viewport.grab().toImage()
        scale = image.devicePixelRatio()
        return image.pixelColor(round(x * scale), round(rect.center().y() * scale)).name()

    def band_color(self, key):
        rect = self.ui.rect(key)
        img = self.viewport.grab().toImage()
        scale = img.devicePixelRatio()
        return img.pixelColor(round((rect.right() - 16) * scale), round(rect.center().y() * scale)).name()

    def check_winner(self, expected):
        path = "meshes/mo2vs-fixture.txt"
        until(lambda: Path(self.host.resolvePath(path)).read_text(encoding="utf-8") == expected)
        other = "Smart Talk" if expected == "Patch A" else "Patch A"
        tips = [
            self.index(n).siblingAtColumn(1).data(Qt.ItemDataRole.ToolTipRole) for n in (expected, other)
        ]
        check(
            "Overwrites loose files" in (tips[0] or "")
            and any(t in (tips[1] or "") for t in ["Overwritten loose files", "Redundant"]),
            tips,
        )
        self.record("conflict-winner", [expected, *tips])


def createPlugin():
    return Probe()
