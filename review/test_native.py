import itertools
import json
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from review.test_mo2_plugin import p, app, Mod, Mods, Organizer, QtCore, QtGui, QtWidgets
from PyQt6.QtTest import QTest

Qt = QtCore.Qt


class Host(Organizer):
    def __init__(self, mods, profile, model):
        super().__init__(mods, profile)
        self.model = model
        self.refreshed = 0

    def onNextRefresh(self, callback, immediate):
        assert immediate
        callback()
        return True

    def refresh(self, save_changes):
        assert save_changes
        self.refreshed += 1
        for row, name in enumerate(self.mods.allMods()):
            if name in self.mods.names:
                self.model.item(row, 9).setData(self.mods.priority(name), Qt.ItemDataRole.DisplayRole)


class ModListContextMenu(QtWidgets.QMenu):
    pass


class TrackingDelegate(QtWidgets.QStyledItemDelegate):
    def __init__(self, parent):
        super().__init__(parent)
        self.calls = []

    def paint(self, painter, option, index):
        self.calls.append((index.model(), index.data(p.INDEX_ROLE)))
        super().paint(painter, option, index)


class Dialogs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.mods = Mods(["Dialogue UI","Smart Talk","Patch A","Patch B","Other"])
        self.mods.mods["Overwrite"] = Mod("Overwrite")
        self.mods.allMods = lambda: sorted(self.mods.mods)
        self.window = QtWidgets.QMainWindow()
        if getattr(self, "cpp_owned", False):
            from PyQt6 import QtDesigner, sip
            form = QtDesigner.QFormBuilder()
            data = QtCore.QBuffer()
            data.setData(b'<ui version="4.0"><class>HostList</class><widget class="QTreeView" name="modList"/></ui>')
            data.open(QtCore.QIODevice.OpenModeFlag.ReadOnly)
            self.view = form.load(data, self.window)
            self.assertFalse(sip.ispycreated(self.view))
            self.assertFalse(sip.ispycreated(self.view.itemDelegate()))
        else:
            self.view = QtWidgets.QTreeView(self.window)
        self.window.setCentralWidget(self.view)
        self.view.setObjectName("modList")
        self.view.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setUniformRowHeights(True)
        self.original = self.view.itemDelegate()
        if not getattr(self, "cpp_owned", False):
            self.original = TrackingDelegate(self.view)
            self.view.setItemDelegate(self.original)
        self.default = self.view.itemDelegate()
        self.native = QtGui.QStandardItemModel(0,11,self.view)
        for mid, name in enumerate(self.mods.allMods()):
            cols = [QtGui.QStandardItem() for _ in range(11)]
            for col in cols:
                col.setData(mid,p.INDEX_ROLE)
            cols[0].setText(name)
            cols[0].setCheckable(name != "Overwrite")
            cols[9].setData(999 if name=="Overwrite" else self.mods.priority(name), Qt.ItemDataRole.DisplayRole)
            self.native.appendRow(cols)
        self.proxy=QtCore.QSortFilterProxyModel(self.view)
        self.proxy.setSourceModel(self.native)
        self.proxy.setDynamicSortFilter(True)
        self.view.setModel(self.proxy)
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(9,Qt.SortOrder.AscendingOrder)
        self.view.setColumnWidth(0,360)
        for col in range(1,11):
            self.view.setColumnHidden(col,col!=9)
        self.selection=self.view.selectionModel()
        self.host=Host(self.mods,self.path,self.native)
        self.plugin=p.createPlugin()
        self.plugin.init(self.host)
        self.window.resize(660,450)
        self.window.show()
        self.host.callbacks["ready"](self.window)
        QTest.qWait(10)
        self.ui=self.plugin.ui
        self.assertTrue(self.ui.active)
        self.assertTrue(self.plugin.valid)
        self.P=self.path/p.LAYOUT_FILE

    def tearDown(self):
        self.plugin.disable_ui()
        self.window.close()
        self.window.deleteLater()
        app.processEvents()
        self.tmp.cleanup()

    def setup_groups(self):
        self.R=p.Section(children=[p.Section("对话","dialog",["Dialogue UI","Smart Talk"]),
             p.Section("补丁","patch",["Patch A","Patch B"]),"Other"])
        self.plugin.apply(self.R)
        app.processEvents()

    def long_send_layout(self):
        headings = [p.Section(str(i), str(i)) for i in range(75)]
        self.plugin.apply(p.Section(children=["Dialogue UI", "Smart Talk", *headings, "Patch A",
                                              p.Section("Destination", "dest", ["Patch B"]), "Other"]))
        QTest.qWait(75)

    def test_send_jump_lands_on_moved_mod_after_refresh(self):
        self.long_send_layout()
        self.host.setPersistent(p.PLUGIN, "sendNavigation", "mod", True)
        self.view.verticalScrollBar().setValue(0)
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, pos=self.pt("m:Dialogue UI"))
        with patch.object(p, "choose_send_target", return_value="g:dest"):
            self.assertTrue(self.plugin.action("send", ["m:Dialogue UI"]))
        QTest.qWait(160)
        row = self.ui.rect("m:Dialogue UI")
        self.assertTrue(self.view.viewport().rect().contains(row.center()), (row, self.view.viewport().rect()))
        self.assertEqual(self.ui.selected(), ["m:Dialogue UI"])

    def test_send_navigation_settings_require_ok_and_survive_reopening(self):
        self.assertEqual(self.plugin.send_navigation(), "stay")
        dialog = p.PaletteDialog(self.plugin)
        self.assertEqual(dialog.send_navigation.count(), 3)
        dialog.send_navigation.setCurrentIndex(dialog.send_navigation.findData("separator"))
        dialog.reject()
        self.assertEqual(self.plugin.send_navigation(), "stay")
        dialog = p.PaletteDialog(self.plugin)
        dialog.send_navigation.setCurrentIndex(dialog.send_navigation.findData("separator"))
        dialog.accept()
        self.assertEqual(p.PaletteDialog(self.plugin).send_navigation.currentData(), "separator")
        self.assertNotIn((p.PLUGIN, p.PALETTE_KEY), self.host.preferences)

    def test_send_stay_restores_stationary_heading_after_delayed_host_scroll(self):
        self.long_send_layout()
        bar = self.view.verticalScrollBar()
        bar.setValue(28 * self.ui.unit + 5)
        anchor = self.ui.hit(QtCore.QPoint(10, 0))
        top = self.ui.rect(anchor).top()
        self.ui.toggle("g:dest")
        pending = []
        with patch.object(self.host, "onNextRefresh", side_effect=lambda cb, now: pending.append(cb)), \
             patch.object(p, "choose_send_target", return_value="g:dest"):
            self.assertTrue(self.plugin.action("send", ["m:Dialogue UI"]))
        bar.setValue(bar.maximum())
        pending.pop()()
        QTest.qWait(80)
        self.assertEqual(self.ui.rect(anchor).top(), top)
        self.assertIn("dest", self.ui.closed)

    def test_send_heading_resolves_band_in_descending_view_and_keeps_its_fold(self):
        self.long_send_layout()
        self.view.sortByColumn(9, Qt.SortOrder.DescendingOrder)
        QTest.qWait(80)
        self.ui.toggle("g:dest")
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())
        self.host.setPersistent(p.PLUGIN, "sendNavigation", "separator", True)
        with patch.object(p, "choose_send_target", return_value="g:dest"):
            self.assertTrue(self.plugin.action("send", ["m:Dialogue UI"]))
        QTest.qWait(120)
        row = self.ui.rect("g:dest")
        self.assertTrue(self.view.viewport().rect().contains(row.center()))
        self.assertEqual(self.ui.hit(row.center()), "g:dest")
        self.assertIn("dest", self.ui.closed)
        self.assertEqual(self.ui.group_selection, "g:dest")

    def test_send_multiple_focuses_first_mod_in_descending_display_order(self):
        self.long_send_layout()
        self.view.sortByColumn(9, Qt.SortOrder.DescendingOrder)
        QTest.qWait(80)
        self.host.setPersistent(p.PLUGIN, p.SEND_NAVIGATION_KEY, "mod", True)
        with patch.object(p, "choose_send_target", return_value="g:dest"):
            self.assertTrue(self.plugin.action("send", ["m:Dialogue UI", "m:Smart Talk"]))
        QTest.qWait(120)
        self.assertEqual(self.ui.name(self.view.currentIndex()), "Smart Talk")
        self.assertEqual(set(self.ui.selected()), {"m:Dialogue UI", "m:Smart Talk"})
        self.assertTrue(self.view.viewport().rect().contains(self.ui.rect("m:Smart Talk").center()))

    def test_send_filtered_target_and_user_scroll_do_not_force_a_later_jump(self):
        self.long_send_layout()
        self.host.setPersistent(p.PLUGIN, "sendNavigation", "separator", True)
        self.proxy.setFilterFixedString("Patch A")
        QTest.qWait(80)
        bar = self.view.verticalScrollBar()
        bar.setValue(22 * self.ui.unit)
        pending = []
        with patch.object(self.host, "onNextRefresh", side_effect=lambda cb, now: pending.append(cb)), \
             patch.object(p, "choose_send_target", return_value="g:dest"):
            self.assertTrue(self.plugin.action("send", ["m:Patch A"]))
        # Change the filter while the native model is refreshing. The destination now has no visible members.
        self.proxy.setFilterFixedString("Smart Talk")
        QTest.qWait(80)
        pending.pop()()
        QTest.qWait(80)
        self.assertNotEqual(self.ui.group_selection, "g:dest")
        self.assertFalse(self.proxy.filterRegularExpression().match("Patch A").hasMatch())
        self.proxy.setFilterFixedString("")
        QTest.qWait(80)
        with patch.object(self.host, "onNextRefresh", side_effect=lambda cb, now: pending.append(cb)), \
             patch.object(p, "choose_send_target", return_value="g:dest"):
            self.assertTrue(self.plugin.action("send", ["m:Other"]))
        bar.setValue(20 * self.ui.unit)
        bar.triggerAction(QtWidgets.QAbstractSlider.SliderAction.SliderSingleStepAdd)
        chosen = bar.value()
        pending.pop()()
        QTest.qWait(80)
        self.assertEqual(bar.value(), chosen)

    def test_send_cancel_or_profile_change_keeps_both_profiles_and_priorities(self):
        self.setup_groups()
        old = self.P.read_bytes()
        other = self.path / "secondary"
        other.mkdir()
        def switch(*args):
            self.host.path = other
            return "g:patch"
        for pick in (lambda *args: None, switch):
            with patch.object(p, "choose_send_target", side_effect=pick):
                self.assertFalse(self.plugin.action("send", ["m:Dialogue UI", "m:Other"]))
            self.assertEqual(self.P.read_bytes(), old)
            self.assertFalse((other / p.LAYOUT_FILE).exists())
            self.assertEqual(self.mods.moves, [])
        self.assertIn("配置档", self.plugin.last_error)
        self.host.path = self.path

    def mouse(self, a, b):
        vp=self.view.viewport()
        QTest.mousePress(vp,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier,a)
        for step in (1,2,3,4):
            QTest.mouseMove(vp,a+(b-a)*step/4,5)
        QTest.mouseRelease(vp,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier,b)
        app.processEvents()

    def pt(self,key,part="middle",x=140):
        rect=self.ui.rect(key)
        self.assertGreater(rect.height(),0,key)
        y={"above":rect.top()+1,"middle":rect.center().y(),"below":rect.bottom()-1}[part]
        return QtCore.QPoint(x,y)

    def test_pointer_in_out_and_real_priority(self):
        self.setup_groups()
        self.assertIs(self.view.model(),self.proxy)
        self.assertIs(self.view.selectionModel(),self.selection)
        self.assertEqual(self.window.findChildren(QtWidgets.QTreeView),[self.view])
        self.mouse(self.pt("g:patch"),self.pt("g:dialog"))
        self.assertEqual(p.locate(self.plugin.root,"g:patch")[0].uid,"dialog")
        self.assertEqual(self.mods.moves,[])
        self.mouse(self.pt("g:patch"),self.pt("m:Patch B","below",x=1))
        self.assertEqual(p.locate(self.plugin.root,"g:patch")[0].uid,"")
        self.assertEqual(self.mods.moves,[])
        self.mouse(self.pt("g:patch"),self.pt("m:Other","below"))
        self.assertEqual(self.mods.names,["Dialogue UI","Smart Talk","Other","Patch A","Patch B"])
        self.assertEqual(self.host.refreshed,1)
        self.assertEqual(list(p.leaves(p.read_tree(self.P.read_bytes()))),self.mods.names)
        self.assertEqual(set(self.path.iterdir()),{self.P})

    def test_new_group_crosses_same_mod_in_both_directions(self):
        members = ["Patch A", "Patch B"]
        with patch.object(QtWidgets.QInputDialog, "getText", return_value=("汉化", True)):
            self.assertTrue(self.plugin.action("new", ["m:" + n for n in members]))
        heading = self.ui.group_selection
        target = "m:Smart Talk"
        original = self.P.read_bytes()
        for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
            self.view.sortByColumn(9, order)
            QTest.qWait(100)
            with self.subTest(order=order):
                for expected in (["Dialogue UI", *members, "Smart Talk", "Other"],
                                 ["Dialogue UI", "Smart Talk", *members, "Other"]):
                    self.mouse(self.pt(heading), self.pt(target))
                    self.assertEqual(self.mods.names, expected)
                    tree = p.read_tree(self.P.read_bytes())
                    self.assertEqual(list(p.leaves(tree)), expected)
                    self.assertEqual(p.locate(tree, heading)[2].children, members)
                self.assertEqual(self.P.read_bytes(), original)
        self.assertEqual({n for n, priority in self.mods.moves}, set(members))

    def test_native_controls_and_headers(self):
        self.setup_groups()
        dlg=self.ui.groups["g:dialog"]
        QTest.mouseClick(self.view.viewport(),Qt.MouseButton.LeftButton,pos=self.ui.arrow_rect(dlg[1],self.ui.rect("g:dialog")).center())
        self.assertIn("dialog",self.ui.closed)
        self.assertEqual(self.ui.rect("m:Dialogue UI").height(),0)
        self.assertEqual(self.ui.hit(self.pt("g:dialog")),"g:dialog")
        self.mouse(self.pt("m:Other"),self.pt("g:dialog"))
        self.assertEqual(p.locate(self.plugin.root,"m:Other")[0].uid,"dialog")
        self.assertNotIn("dialog",self.ui.closed)
        self.assertEqual(self.mods.names,["Dialogue UI","Smart Talk","Other","Patch A","Patch B"])
        pt=self.pt("m:Smart Talk")
        QTest.mouseClick(self.view.viewport(),Qt.MouseButton.LeftButton,pos=pt)
        self.assertEqual(self.ui.selected(),["m:Smart Talk"])
        source_idx=self.proxy.mapToSource(self.view.currentIndex())
        self.assertEqual(source_idx.data(),"Smart Talk")
        opt=QtWidgets.QStyleOptionViewItem()
        idx=self.view.currentIndex()
        opt.rect=self.view.visualRect(idx)
        opt=self.ui.delegates[0].body_option(opt,idx,self.ui.rows["Smart Talk"])
        QtWidgets.QStyledItemDelegate().initStyleOption(opt,idx)
        r=self.view.style().subElementRect(QtWidgets.QStyle.SubElement.SE_ItemViewItemCheckIndicator,opt,self.view)
        QTest.mouseClick(self.view.viewport(),Qt.MouseButton.LeftButton,pos=r.center())
        self.assertEqual(source_idx.data(Qt.ItemDataRole.CheckStateRole),Qt.CheckState.Checked.value)
        menu=ModListContextMenu(self.view)
        rename=menu.addAction("Rename Mod...")
        native_action=menu.addAction("Native mod information")
        menu.popup(self.view.mapToGlobal(pt));app.processEvents()
        alias = menu.findChild(QtGui.QAction, "virtualModAlias")
        self.assertEqual(menu.actions(), [rename, alias, native_action])
        self.assertIsNone(menu.findChild(QtWidgets.QMenu, "virtualSeparatorActions"))
        self.assertEqual(alias.shortcut(), QtGui.QKeySequence("Shift+F2"))
        menu.close()
        with patch.object(QtWidgets.QInputDialog,"getText",return_value=("智能对话",True)):
            alias.trigger()
        self.view.viewport().repaint()
        self.assertEqual(self.plugin.alias("Smart Talk"),"智能对话")
        self.assertEqual(source_idx.data(Qt.ItemDataRole.EditRole),"Smart Talk")
        if not getattr(self, "cpp_owned", False):
            self.assertTrue(any(m is self.proxy for m,_ in self.original.calls))

    def test_fold_commands_restore_by_id_and_profile(self):
        g = p.Section
        root = g(children=[g("同名", "a/b", [g("目标", "target", [g("子", "inner", self.mods.names[:1])]),
                                              g("同名", "sibling", self.mods.names[1:2])]),
                           g("同名", "other", self.mods.names[2:])])
        self.plugin.apply(root)
        original = self.P.read_bytes()
        self.assertEqual(self.ui.closed, set())
        self.plugin.action("collapse", [])
        self.assertEqual(self.ui.closed, {"a/b", "target", "inner", "sibling", "other"})
        self.plugin.action("others", ["g:target"])
        expected = {"inner", "sibling", "other"}
        self.assertEqual(self.ui.closed, expected)
        self.assertTrue(self.ui.rect("g:target").height() > 0)
        second = self.path / "Second"
        second.mkdir()
        (second / p.LAYOUT_FILE).write_bytes(original)
        self.host.path = second
        self.plugin.profile_changed()
        self.plugin.refresh()
        self.assertEqual(self.ui.closed, set())
        self.ui.toggle("g:a/b")
        self.host.path = self.path
        self.plugin.profile_changed()
        self.plugin.refresh()
        self.assertEqual(self.ui.closed, expected)
        self.plugin.disable_ui()
        self.plugin.enable_ui()
        self.ui = self.plugin.ui
        self.assertEqual(self.ui.closed, expected)
        self.plugin.action("expand", [])
        self.assertEqual(self.ui.closed, set())
        self.assertEqual(self.P.read_bytes(), original)
        self.assertEqual(self.mods.moves, [])

    def test_new_child_opens_persisted_parent(self):
        self.setup_groups()
        self.ui.toggle("g:dialog")
        with patch.object(QtWidgets.QInputDialog, "getText", return_value=("新建", True)):
            self.assertTrue(self.plugin.action("child", ["g:dialog"]))
        self.plugin.disable_ui()
        self.plugin.enable_ui()
        self.ui = self.plugin.ui
        self.assertFalse(self.ui.closed)

    def test_fold_level_uses_only_direct_siblings_of_the_clicked_heading(self):
        g = p.Section
        root = g(children=[
            g("1", "one", [g("a", "a", [g("同名", "aa", self.mods.names[:1]),
                                        g("同名", "ab", self.mods.names[1:2])]),
                           g("b", "b", [g("同名", "ba", self.mods.names[2:3])]), g("c", "c")]),
            g("2", "two", [g("a", "d", self.mods.names[3:4]), g("b", "e", self.mods.names[4:]), g("f", "f")]),
            g("3", "three")])
        self.plugin.apply(root)
        raw = self.P.read_bytes()
        def level_actions(key):
            menu = QtWidgets.QMenu(self.window)
            self.plugin.fill_menu(menu, [key])
            return [a for a in menu.actions() if a.text() in ("展开本级", "折叠本级")]
        for key in ("g:one", "g:two", "g:three"):
            self.assertFalse(level_actions(key))
            self.assertFalse(self.plugin.action("collapse_level", [key]))
        for key in ("g:ab", "g:b", "g:e"):
            self.ui.toggle(key)
        self.ui.choose_group("g:a")
        action, = level_actions("g:a")
        self.assertEqual(action.text(), "折叠本级")
        action.trigger()
        self.assertEqual(self.ui.closed, {"a", "b", "c", "ab", "e"})
        self.assertEqual(self.ui.selected(), ["g:a"])
        action, = level_actions("g:c")
        self.assertEqual(action.text(), "展开本级")
        action.trigger()
        self.assertEqual(self.ui.closed, {"ab", "e"})
        self.view.sortByColumn(9, Qt.SortOrder.DescendingOrder)
        QTest.qWait(90)
        level_actions("g:aa")[0].trigger()
        self.assertEqual(self.ui.closed, {"aa", "ab", "e"})
        self.plugin.disable_ui()
        self.plugin.enable_ui()
        self.ui = self.plugin.ui
        self.assertEqual(self.ui.closed, {"aa", "ab", "e"})
        self.assertEqual(self.P.read_bytes(), raw)
        self.assertEqual(self.mods.moves, [])

    def test_menu_hover_moves_without_triggering_commands(self):
        self.setup_groups()
        self.plugin.menu(["g:dialog"], self.view.mapToGlobal(QtCore.QPoint(20, 20)))
        app.processEvents()
        menu = QtWidgets.QApplication.activePopupWidget()
        self.assertIsInstance(menu, QtWidgets.QMenu)
        first, second = menu.actions()[:2]
        triggered = []
        menu.triggered.connect(triggered.append)
        def move(action):
            pos = menu.actionGeometry(action).center()
            app.sendEvent(menu, QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, QtCore.QPointF(pos),
                          QtCore.QPointF(menu.mapToGlobal(pos)), Qt.MouseButton.NoButton,
                          Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            self.assertIs(menu.activeAction(), action)
        def pixel(action):
            rect = menu.actionGeometry(action)
            image = menu.grab().toImage()
            scale = image.devicePixelRatio()
            return image.pixelColor(round((rect.left() + 8) * scale), round(rect.center().y() * scale)).name()
        try:
            move(second)
            plain, hot = pixel(first), pixel(second)
            move(first)
            self.assertNotEqual(plain, pixel(first))
            self.assertNotEqual(hot, pixel(second))
            move(second)
            self.assertEqual(plain, pixel(first))
            self.assertFalse(triggered)
        finally:
            menu.close()

    def test_recursive_fold_shortcuts(self):
        self.setup_groups()
        self.plugin.move(["g:patch"], "g:dialog", "inside")
        self.ui.choose_group("g:dialog")
        raw = self.P.read_bytes()
        QTest.keyClick(self.view, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.ui.closed, {"dialog", "patch"})
        pos = self.ui.arrow_rect(0, self.ui.rect("g:dialog")).center()
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos)
        self.assertFalse(self.ui.closed)
        self.ui.choose_group("g:patch")
        self.plugin.action("collapse", [])
        self.assertEqual(self.ui.selected(), ["g:dialog"])
        self.assertEqual(self.P.read_bytes(), raw)

    def test_external_sync_restart_migration(self):
        old={"version":1,"order":self.mods.names.copy(),"markers":[[0,"+","dialog","对话"],[2,"-","dialog"],
             [2,"+","patch","补丁"],[4,"-","patch"]]}
        self.P.write_text(json.dumps(old),encoding="utf-8")
        self.plugin.refresh()
        self.assertEqual(json.loads(self.P.read_bytes())["version"],2)
        self.mods.setPriority("Smart Talk",self.mods.priority("Patch A"))
        self.host.refresh(True)
        QTest.qWait(120)
        self.assertEqual(p.locate(self.plugin.root,"g:dialog")[2].children,["Dialogue UI"])
        self.assertEqual(p.locate(self.plugin.root,"g:patch")[2].children,["Patch A","Smart Talk","Patch B"])
        self.assertEqual(self.mods.moves,[("Smart Talk",13)])
        self.plugin.disable_ui();self.plugin.enable_ui();app.processEvents()
        self.assertEqual(list(p.leaves(self.plugin.root)),self.mods.names)
        self.assertEqual(p.locate(self.plugin.root,"m:Patch A")[0].uid,"patch")

    def test_empty_nested_duplicate_and_sort(self):
        self.setup_groups()
        with patch.object(QtWidgets.QInputDialog,"getText",return_value=("补丁",True)):
            self.assertTrue(self.plugin.action("child",["g:dialog"]))
            empty=self.ui.group_selection
            self.assertEqual(p.locate(self.plugin.root,empty)[2].children,[])
            self.assertTrue(self.plugin.action("child",[empty]))
            inner=self.ui.group_selection
            self.assertNotEqual(empty,inner)
        self.mouse(self.pt("m:Other"), self.pt(inner))
        self.assertEqual(p.locate(self.plugin.root,"m:Other")[0].uid,inner[2:])
        self.assertEqual(list(p.leaves(self.plugin.root)),self.mods.names)
        self.view.sortByColumn(9,Qt.SortOrder.DescendingOrder)
        QTest.qWait(100)
        self.assertTrue(self.ui.desc)
        self.mouse(self.pt("m:Patch A"), self.pt("g:dialog"))
        self.assertEqual(p.locate(self.plugin.root,"m:Patch A")[0].uid,"dialog")
        self.assertEqual(self.mods.names[0],"Patch A")
        self.view.sortByColumn(0,Qt.SortOrder.AscendingOrder)
        QTest.qWait(100)
        self.assertFalse(self.ui.active)
        self.assertIs(self.view.model(),self.proxy)

    def test_alias_style_paint(self):
        self.setup_groups()
        with patch.object(QtWidgets.QInputDialog,"getText",return_value=("智能对话",True)):
            self.assertTrue(self.plugin.action("name",["m:Smart Talk"]))
        seen=[]
        original=self.ui.alias_style.drawControl
        def capture(control,option,painter,widget=None):
            if self.ui.alias_style.label:
                seen.append((option.index.model(),self.ui.alias_style.label))
            return original(control,option,painter,widget)
        with patch.object(self.ui.alias_style,"drawControl",capture):
            self.view.grab()
        self.assertIn((self.proxy,"智能对话(Smart Talk)"),seen)

    def test_header_hover_selection_and_level_color(self):
        self.setup_groups()
        self.plugin.move(["g:patch"], "g:dialog", "inside")
        with patch.object(QtWidgets.QInputDialog, "getText", return_value=("三级", True)):
            self.assertTrue(self.plugin.action("new", ["m:Patch B"]))
        third = self.ui.group_selection
        self.ui.group_selection = None
        self.ui.update_selected_parents()
        app.sendEvent(self.view.viewport(), QtCore.QEvent(QtCore.QEvent.Type.Leave))
        def color(key):
            rect = self.ui.rect(key)
            return self.ui.overlay.grab().toImage().pixelColor(rect.right()-12, rect.center().y()).name()
        first, second = color("g:dialog"), color("g:patch")
        self.assertEqual(len({first, second, color(third)}), 3)
        pos = self.pt("g:patch")
        app.sendEvent(self.view.viewport(), QtGui.QMouseEvent(
            QtCore.QEvent.Type.MouseMove, QtCore.QPointF(pos),
            QtCore.QPointF(self.view.viewport().mapToGlobal(pos)),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(color("g:patch"), second)
        app.sendEvent(self.view.viewport(), QtCore.QEvent(QtCore.QEvent.Type.Leave))
        self.assertEqual(color("g:patch"), second)
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, pos=self.pt("g:patch"))
        self.assertEqual(color("g:patch"), second)
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, pos=self.pt("m:Patch B"))
        self.assertEqual(self.ui.selected_parents, {"g:dialog", "g:patch", third})
        self.view.selectionModel().clear()
        with patch.object(QtWidgets.QColorDialog, "getColor", return_value=QtGui.QColor("#713754")):
            self.assertTrue(self.plugin.action("level_color", ["g:patch"]))
        self.assertEqual(color("g:patch"), "#713754")
        self.plugin.load_palette()
        self.assertEqual(self.plugin.level_color(1), "#713754")
        self.plugin.action("reset_level_color", ["g:patch"])
        self.assertEqual(color("g:patch"), second)

    def test_hover_over_virtual_bands_does_not_hover_the_native_body(self):
        inner = p.Section("综合修复", "inner", self.mods.names[:2])
        outer = p.Section("修复", "outer", [p.Section("引擎修复", "mid", [inner])])
        self.view.setStyleSheet("QTreeView::item:hover { background: #d14870; }")
        self.plugin.apply(p.Section(children=[outer, *self.mods.names[2:], p.Section("空组", "empty")]))
        self.view.selectionModel().clear()
        vp = self.view.viewport()

        def hover(key, x=140):
            pos = self.pt(key, x=x)
            local, screen = QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos))
            app.sendEvent(vp, QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, local, screen,
                          Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            app.sendEvent(vp, QtGui.QHoverEvent(QtCore.QEvent.Type.HoverMove, local, screen, local))

        def body_colors(key):
            r = self.ui.rect(key)
            img = vp.grab().toImage()
            scale = img.devicePixelRatio()
            return [img.pixelColor(round(x * scale), round(r.center().y() * scale)).name()
                    for x in (225, self.view.header().sectionViewportPosition(9) + 10)]

        for member, headings in [("m:Dialogue UI", ["g:outer", "g:mid", "g:inner"]),
                                 ("m:Other", ["g:empty"])]:
            for enabled in (True, False):
                self.plugin.save_palette({}, p.Rainbow(enabled))
                app.sendEvent(vp, QtCore.QEvent(QtCore.QEvent.Type.Leave))
                plain = body_colors(member)
                hover(member)
                self.assertNotEqual(body_colors(member), plain)
                for key in headings:
                    for x in (8, 140):
                        hover(key, x)
                        self.assertEqual(self.ui.hover_group, key)
                        self.assertEqual(body_colors(member), plain, (member, key, x))
                hover(member)
                self.assertNotEqual(body_colors(member), plain)
        self.assertFalse(self.view.selectionModel().hasSelection())
        member = "m:Dialogue UI"
        QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=self.pt(member))
        app.sendEvent(vp, QtCore.QEvent(QtCore.QEvent.Type.Leave))
        selected = body_colors(member)
        hover("g:inner")
        self.assertEqual(self.ui.selected(), [member])
        self.assertEqual(body_colors(member), selected)

    def test_settings_draft_files_and_legacy_colors(self):
        self.host.setPersistent(p.PLUGIN, "levelColor0", "#345678", True)
        self.host.setPersistent(p.PLUGIN, "levelColor17", "#765432", True)
        self.plugin.load_palette()
        out = self.path / "palette.json"
        dialog = p.PaletteDialog(self.plugin)
        self.assertEqual(dialog.colors, {0: "#345678", 17: "#765432"})
        with patch.object(QtWidgets.QColorDialog, "getColor", return_value=QtGui.QColor("#aa776655")):
            dialog.edit_button.click()
        self.assertEqual(self.plugin.level_color(0), "#345678")
        with patch.object(QtWidgets.QFileDialog, "getSaveFileName", return_value=(str(out), "")):
            dialog.export_button.click()
        self.assertEqual(p.read_palette(out.read_text("utf-8")),
                         ({0: "#aa776655", 17: "#765432"}, p.Rainbow()))
        dialog.reject()
        self.assertEqual(self.plugin.palette_snapshot(), {0: "#345678", 17: "#765432"})
        out.write_text(p.palette_text({2: "#112233"}), encoding="utf-8-sig")
        dialog = p.PaletteDialog(self.plugin)
        with patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(out), "")):
            dialog.import_button.click()
        self.assertEqual(dialog.colors, {2: "#112233"})
        self.assertEqual(self.plugin.level_color(17), "#765432")
        dialog.accept()
        self.plugin.load_palette()
        self.assertEqual(self.plugin.palette_snapshot(), {2: "#112233"})
        self.assertEqual(self.plugin.level_color(17), "")
        self.assertFalse(self.P.exists())

    def test_rainbow_band_sequence_and_interactions(self):
        g = p.Section
        order = self.mods.names.copy()
        tree = g(children=[g("同名", "a", [g("子", "a1", [order[0]]), order[1], g("子", "a2")]),
                           order[2], g("同名", "b", [g("子", "b1", [g("孙", "b11", order[3:])])])])
        self.plugin.apply(tree)
        raw = self.P.read_bytes()
        self.view.selectionModel().clear()
        self.ui.update_hover()
        stops = ("#813232", "#28674d", "#394e8d")
        keys = ["g:a", "g:a1", "g:a2", "g:b", "g:b1", "g:b11"]
        def pixel(key):
            r = self.ui.rect(key)
            return self.ui.overlay.grab().toImage().pixelColor(r.right()-12, r.center().y()).name()
        for mode, positions in [("horizontal", [0, 0, 1, 1, 0, 0]),
                                ("vertical", [0, 1, 1, 0, 1, 2]),
                                ("both", [0, 1, 2, 1, 2, 0])]:
            self.plugin.save_palette({}, p.Rainbow(True, mode, stops))
            self.assertEqual([pixel(k) for k in keys], [stops[i] for i in positions])
        self.ui.toggle("g:a")
        self.ui.update_hover()
        self.assertEqual(pixel("g:b1"), stops[2])
        self.proxy.setFilterFixedString("Other")
        QTest.qWait(100)
        self.ui.update_hover()
        self.assertEqual(pixel("g:b1"), stops[2])
        self.proxy.setFilterFixedString("")
        self.view.sortByColumn(9, Qt.SortOrder.DescendingOrder)
        QTest.qWait(100)
        self.ui.update_hover()
        self.assertEqual(pixel("g:b1"), stops[2])
        self.ui.update_hover(self.pt("g:b1"))
        hovered = pixel("g:b1")
        self.assertNotEqual(hovered, stops[2])
        self.ui.choose_group("g:b1")
        self.assertNotIn(pixel("g:b1"), (stops[2], hovered))
        self.assertNotEqual(pixel("g:b"), stops[1])
        self.assertEqual(self.P.read_bytes(), raw)
        self.assertEqual(self.mods.moves, [])
        self.plugin.move(["g:b"], "g:a", "before")
        self.assertEqual(self.ui.color_positions["g:b"], (0, 0, 0))
        self.assertEqual(self.ui.color_positions["g:b11"], (2, 0, 2))

    def test_rainbow_editor_and_legacy_import(self):
        old = p.Rainbow(True, "horizontal", ("#112233", "#445566"))
        self.plugin.save_palette({}, old)
        dialog = p.PaletteDialog(self.plugin)
        panel = dialog.rainbow
        panel.mode.setCurrentIndex(panel.mode.findData("both"))
        with patch.object(QtWidgets.QColorDialog, "getColor", return_value=QtGui.QColor("#778899")):
            panel.add_color()
        panel.move_color(1)
        self.assertEqual(panel.value().colors, ("#112233", "#445566", "#778899"))
        panel.remove_color()
        panel.remove_color()
        panel.remove_color()
        self.assertEqual(panel.value().colors, ("#112233",))
        with patch.object(QtWidgets.QColorDialog, "getColor", return_value=QtGui.QColor("#80556677")):
            panel.edit_color()
        draft = panel.value()
        self.assertEqual(draft.colors, ("#80556677",))
        path = self.path / "legacy.json"
        path.write_text(p.palette_text({0: "#123456"}), encoding="utf-8")
        with patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            dialog.import_file()
            self.assertEqual(panel.value(), draft)
            path.write_text(p.palette_text({}, old).replace('"horizontal"', '"bad"'), encoding="utf-8")
            with patch.object(QtWidgets.QMessageBox, "warning") as warn:
                dialog.import_file()
                warn.assert_called_once()
            self.assertEqual((dialog.colors, panel.value()), ({0: "#123456"}, draft))
        dialog.reject()
        self.assertEqual((self.plugin.palette_snapshot(), self.plugin.highlight), ({}, old))

    def test_palette_invalid_files_and_cancel(self):
        dialog = p.PaletteDialog(self.plugin)
        dialog.colors[0] = "#123456"
        path = self.path / "bad.json"
        path.write_text('{"version": 3, "children": []}', encoding="utf-8")
        with patch.object(QtWidgets.QMessageBox, "warning") as warn:
            with patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
                dialog.import_file()
            warn.assert_called_once()
            with patch.object(QtWidgets.QFileDialog, "getSaveFileName", return_value=(str(self.path), "")):
                dialog.export_file()
            self.assertEqual(warn.call_count, 2)
            with patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=("", "")):
                dialog.import_file()
            self.assertEqual(warn.call_count, 2)
        self.assertEqual(dialog.colors, {0: "#123456"})
        dialog.reject()
        self.assertEqual(self.plugin.palette_snapshot(), {})

    def test_import_from_stock_profile_and_remove_virtual_group(self):
        self.mods.getMod("Patch A").isSeparator = lambda: True
        original_dir = Path(self.host.modsPath()) / "Patch A"
        original_dir.mkdir(parents=True)
        (original_dir / "meta.ini").write_bytes(b"[General]\ncolor=#112233\n")
        raw = b"# fixture\r\n-Other\r\n"
        (self.path / "modlist.txt").write_bytes(raw)
        self.assertFalse(self.P.exists())
        self.assertTrue(self.plugin.action("import", []))
        group = next(g for g in self.plugin.root.children if isinstance(g, p.Section))
        self.assertEqual(group.children, ["Patch A", "Patch B", "Other"])
        key = p.key_for(group)
        self.assertNotIn("m:Patch A", self.ui.locations)
        self.assertEqual(self.ui.hit(self.pt(key)), key)
        backup, = (self.path / "virtual-separators-backups").iterdir()
        self.assertEqual((backup / "modlist.txt").read_bytes(), raw)
        self.assertEqual((backup / "separators/Patch A/meta.ini").read_bytes(), (original_dir / "meta.ini").read_bytes())
        self.assertEqual(p.read_tree((backup / p.LAYOUT_FILE).read_bytes()).children, self.mods.names)
        with patch.object(self.plugin, "removal_choice", return_value="keep"):
            self.assertTrue(self.plugin.action("remove", [key]))
        self.assertEqual(self.plugin.root.children, self.mods.names)
        self.assertEqual(self.mods.moves, [])
        self.assertEqual((self.path / "modlist.txt").read_bytes(), raw)

    def test_no_native_model_swap_and_restore(self):
        self.setup_groups()
        self.ui.toggle("g:dialog")
        self.assertTrue(any(self.view.isRowHidden(i,QtCore.QModelIndex()) for i in range(self.proxy.rowCount())))
        self.host.callbacks["disable"]()
        self.assertIs(self.view.model(),self.proxy)
        self.assertIs(self.view.selectionModel(),self.selection)
        self.assertIs(self.view.itemDelegate(),self.default)
        self.assertIsNone(self.view.itemDelegateForColumn(0))
        self.assertTrue(self.view.uniformRowHeights())
        self.assertFalse(any(self.view.isRowHidden(i,QtCore.QModelIndex()) for i in range(self.proxy.rowCount())))
        self.host.callbacks["enable"]()
        app.processEvents()
        self.assertIs(self.view.model(),self.proxy)
        self.assertEqual(self.window.findChildren(QtWidgets.QTreeView),[self.view])

    def test_remove_dialog_delete_key_and_escape(self):
        self.setup_groups()
        self.ui.choose_group("g:dialog")
        raw = self.P.read_bytes()
        seen = []
        def cancel_popup():
            dialog = QtWidgets.QApplication.activeModalWidget()
            seen.append((dialog.windowTitle(), dialog.defaultButton().text(), dialog.detailedText(),
                         dialog.informativeText()))
            QTest.keyClick(dialog, Qt.Key.Key_Escape)
        QtCore.QTimer.singleShot(0, cancel_popup)
        QTest.keyClick(self.view, Qt.Key.Key_Delete)
        self.assertEqual(seen[0][:2], ("移除分隔符", "保留内容"))
        self.assertIn("Smart Talk", seen[0][2])
        self.assertIn("其他配置档", seen[0][3])
        self.assertEqual(self.P.read_bytes(), raw)
        self.assertEqual(self.ui.selected(), ["g:dialog"])

    def test_group_uninstall_respects_protected_items_and_partial_failure(self):
        self.setup_groups()
        self.plugin.move(["g:patch"], "g:dialog", "inside")
        self.mods.getMod("Smart Talk").isForeign = lambda: True
        self.mods.getMod("Patch A").active = False
        calls = []
        def remove(mod):
            calls.append(mod.name)
            if mod.name == "Patch B" and len(calls) == 3:
                return False
            self.mods.names.remove(mod.name)
            del self.mods.mods[mod.name]
            return True
        with patch.object(self.plugin, "removal_choice", return_value="discard") as choose, \
             patch.object(self.mods, "removeMod", side_effect=remove, create=True), \
             patch.object(self.host, "refresh"):
            self.assertFalse(self.plugin.action("remove", ["g:dialog"]))
            self.assertEqual(choose.call_args.args[1:], (["Dialogue UI", "Patch A", "Patch B"], ["Smart Talk"]))
            self.assertIn("2/3", self.plugin.last_error)
            self.plugin.refresh()
            partial = p.read_tree(self.P.read_bytes())
            self.assertEqual(p.locate(partial, "g:patch")[2].children, ["Patch B"])
            self.assertEqual(list(p.leaves(partial)), ["Smart Talk", "Patch B", "Other"])
            self.assertTrue(self.plugin.action("remove", ["g:dialog"]))
        self.assertEqual(self.mods.names, ["Smart Talk", "Other"])
        self.assertEqual(p.read_tree(self.P.read_bytes()).children, self.mods.names)
        self.assertEqual(calls, ["Dialogue UI", "Patch A", "Patch B", "Patch B"])

    def test_group_uninstall_rechecks_dialog_and_lock(self):
        self.setup_groups()
        raw = self.P.read_bytes()
        def switch_profile(*args):
            self.host.path = self.path / "another-profile"
            return "discard"
        with patch.object(self.mods, "removeMod", create=True) as uninstall:
            with patch.object(self.plugin, "removal_choice", side_effect=switch_profile):
                self.assertFalse(self.plugin.action("remove", ["g:dialog"]))
            self.host.path = self.path
            with patch.object(self.plugin, "removal_choice", return_value="discard"):
                lock = QtCore.QLockFile(str(self.P)+".lock")
                self.assertTrue(lock.tryLock(0))
                try:
                    self.assertFalse(self.plugin.action("remove", ["g:dialog"]))
                finally:
                    lock.unlock()
            uninstall.assert_not_called()
        self.assertEqual(self.P.read_bytes(), raw)

    def test_keep_preserves_nested_group_and_empty_discard_preserves_mods(self):
        self.setup_groups()
        self.plugin.move(["g:patch"], "g:dialog", "inside")
        initial = list(self.mods.names)
        with patch.object(self.mods, "removeMod", create=True) as uninstall:
            with patch.object(self.plugin, "removal_choice", return_value="keep"):
                self.assertTrue(self.plugin.action("remove", ["g:dialog"]))
            self.assertEqual([p.key_for(n) for n in self.plugin.root.children],
                             ["m:Dialogue UI", "m:Smart Talk", "g:patch", "m:Other"])
            self.assertEqual(p.locate(self.plugin.root, "g:patch")[2].children, ["Patch A", "Patch B"])
            with patch.object(QtWidgets.QInputDialog, "getText", return_value=("空组", True)):
                self.assertTrue(self.plugin.action("child", ["g:patch"]))
            empty = self.ui.group_selection
            with patch.object(self.plugin, "removal_choice", return_value="discard"):
                self.assertTrue(self.plugin.action("remove", [empty]))
            uninstall.assert_not_called()
        self.assertEqual(list(p.leaves(p.read_tree(self.P.read_bytes()))), initial)

    def test_native_selection_after_heading(self):
        self.setup_groups()
        self.ui.choose_group("g:patch")
        index = QtCore.QModelIndex(self.ui.indexes["Smart Talk"]).siblingAtColumn(9)
        self.view.setCurrentIndex(index)
        self.assertEqual(self.ui.selected(), ["m:Smart Talk"])
        QTest.keyClick(self.view, Qt.Key.Key_Return)
        self.assertNotIn("patch", self.ui.closed)

    def test_disabled_at_startup(self):
        self.plugin.disable_ui()
        plugin = p.createPlugin()
        self.host.isPluginEnabled = lambda name: False
        plugin.init(self.host)
        self.host.callbacks["ready"](self.window)
        self.assertIsNone(plugin.ui)
        self.assertIsNone(self.view.itemDelegateForColumn(0))
        self.host.callbacks["enable"]()
        self.assertTrue(plugin.ui.active)
        self.host.callbacks["disable"]()
        self.assertIsNone(self.view.itemDelegateForColumn(0))

    def test_corrupt_file_stale_write_and_profile_switch(self):
        self.setup_groups()
        raw=self.P.read_bytes()
        self.P.write_bytes(b"broken")
        with self.assertRaises(RuntimeError):
            self.plugin.move(["g:patch"],"m:Other","after")
        self.plugin.refresh()
        self.assertFalse(self.plugin.valid)
        self.assertFalse(self.ui.active)
        self.assertEqual(self.P.read_bytes(),b"broken")
        self.assertEqual(self.mods.moves,[])
        self.P.write_bytes(raw)
        self.plugin.refresh()
        self.assertTrue(self.plugin.valid)
        other=self.path/"B"
        other.mkdir()
        self.host.path=other
        self.host.callbacks["profile"](None,self.host.profile())
        QTest.qWait(90)
        self.assertFalse(self.ui.groups)
        self.assertFalse((other/p.LAYOUT_FILE).exists())
        self.host.path=self.path
        self.host.callbacks["profile"](None,self.host.profile())
        QTest.qWait(90)
        self.assertIn("g:patch",self.ui.groups)

    def test_cycle_cancel_and_inside_empty(self):
        self.setup_groups()
        with patch.object(QtWidgets.QInputDialog,"getText",return_value=("空组",True)):
            self.assertTrue(self.plugin.action("child",["g:dialog"]))
        empty=self.ui.group_selection
        raw=self.P.read_bytes()
        self.mouse(self.pt("g:dialog"),self.pt(empty))
        self.assertEqual(self.P.read_bytes(),raw)
        self.assertFalse(self.mods.moves)
        self.mouse(self.pt("m:Other"),self.pt(empty))
        self.assertEqual(p.locate(self.plugin.root,"m:Other")[0].uid,empty[2:])
        self.assertEqual(self.mods.names,["Dialogue UI","Smart Talk","Other","Patch A","Patch B"])
        handler=self.mods.subscriptions["onModStateChanged"]
        with self.assertRaises(TypeError): handler("abc",0)
        handler({"abc":0})

    def test_filter_native_order_and_editing(self):
        self.setup_groups()
        self.proxy.setFilterFixedString("Patch")
        QTest.qWait(100)
        self.assertNotIn("g:dialog",self.ui.locations)
        self.assertIn("g:patch",self.ui.locations)
        self.assertEqual(self.mods.moves,[])
        self.proxy.setFilterFixedString("")
        QTest.qWait(100)
        self.assertIn("g:dialog",self.ui.locations)
        key="m:Smart Talk"
        idx=QtCore.QModelIndex(self.ui.indexes["Smart Talk"])
        self.view.edit(idx)
        app.processEvents()
        editor=self.view.findChild(QtWidgets.QLineEdit)
        self.assertIsNotNone(editor)
        self.assertEqual(editor.text(),"Smart Talk")
        self.assertGreaterEqual(editor.geometry().top(),self.ui.rect(key).top())
        QTest.keyClick(editor,Qt.Key.Key_Escape)

    def test_virtual_group_menu_and_global_native_entry(self):
        self.setup_groups()
        pos=self.pt("g:dialog")
        e=QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse,pos,self.view.viewport().mapToGlobal(pos))
        with patch.object(self.plugin,"menu") as menu:
            app.sendEvent(self.view.viewport(),e)
            self.assertEqual(menu.call_args.args[0],["g:dialog"])
        class ModListGlobalContextMenu(QtWidgets.QMenu):
            pass
        menu=ModListGlobalContextMenu(self.window)
        native=menu.addAction("Create separator above")
        other=menu.addAction("Install mod above")
        self.ui.context_keys=["m:Patch A"]
        menu.popup(self.view.mapToGlobal(pos));app.processEvents()
        self.assertTrue(native.isVisible());self.assertTrue(other.isVisible())
        new=next(a for a in menu.actions() if a.text()=="新建虚拟分隔符…")
        with patch.object(QtWidgets.QInputDialog,"getText",return_value=("嵌套",True)):
            new.trigger()
        menu.close()
        self.assertEqual(p.locate(self.plugin.root,"m:Patch A")[0].title,"嵌套")

    def test_native_nested_index_and_scroll(self):
        # A base-model row may already be a child in the stock by-priority proxy.
        no_parent=self.native.invisibleRootItem()
        a=self.mods.allMods().index("Dialogue UI")
        b=self.mods.allMods().index("Smart Talk")
        carrier=self.native.item(a,0)
        row=no_parent.takeRow(b)
        carrier.appendRow(row)
        self.view.expand(self.proxy.mapFromSource(carrier.index()))
        self.setup_groups()
        self.assertTrue(self.ui.indexes["Smart Talk"].parent().isValid())
        pos=self.pt("m:Smart Talk")
        QTest.mouseClick(self.view.viewport(),Qt.MouseButton.LeftButton,pos=pos)
        idx=self.view.currentIndex()
        self.assertTrue(self.proxy.mapToSource(idx).parent().isValid())
        self.assertEqual(self.proxy.mapToSource(idx).data(),"Smart Talk")
        self.ui.toggle("g:dialog")
        self.assertTrue(self.ui.rect("g:dialog").height()>0)
        self.ui.toggle("g:dialog")
        self.assertEqual(self.ui.hit(self.pt("m:Smart Talk")),"m:Smart Talk")


    def test_scroll_past_many_empty_headings(self):
        sections=[p.Section(str(i),str(i)) for i in range(90)]
        self.plugin.apply(p.Section(children=sections+self.mods.names))
        QTest.qWait(60)
        self.assertEqual(self.view.verticalScrollMode(),QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        bar=self.view.verticalScrollBar()
        self.assertGreater(bar.maximum(),600)
        bar.setValue(min(bar.maximum(), 70*self.ui.unit))
        app.processEvents()
        key="g:75"
        self.assertTrue(self.view.viewport().rect().contains(self.pt(key)))
        self.assertEqual(self.ui.hit(self.pt(key)),key)
        self.mouse(self.pt("g:76"),self.pt("g:75"))
        self.assertEqual(p.locate(self.plugin.root,"g:76")[0].uid,"75")
        self.assertEqual(self.mods.moves,[])

    def test_storage_avoids_nonmoved_neighbour(self):
        self.setup_groups()
        # A native change with no move notification still sends a Qt data/layout change.
        callback=self.mods.subscriptions.pop("onModMoved")
        self.mods.setPriority("Smart Talk",self.mods.priority("Patch A"))
        self.host.refresh(True)
        QTest.qWait(90)
        self.assertEqual(p.locate(self.plugin.root,"m:Patch A")[0].uid,"patch")
        self.assertEqual(p.locate(self.plugin.root,"m:Smart Talk")[0].uid,"patch")
        self.mods.subscriptions["onModMoved"]=callback

    def test_context_create_out_of_priority_mode(self):
        self.view.sortByColumn(0,Qt.SortOrder.AscendingOrder)
        QTest.qWait(80)
        self.assertFalse(self.ui.active)
        with patch.object(QtWidgets.QInputDialog,"getText",return_value=("新分组",True)):
            self.assertTrue(self.plugin.action("new",["m:Smart Talk"]))
        self.assertTrue(self.ui.active)
        self.assertEqual(self.view.header().sortIndicatorSection(),9)
        self.assertEqual(self.mods.moves,[])
        self.assertEqual(set(self.path.iterdir()),{self.P})

    def test_alias_shortcut_uses_single_mod_in_any_sort(self):
        self.setup_groups()
        self.window.activateWindow()
        self.view.setFocus()
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, pos=self.pt("m:Smart Talk"))
        with patch.object(self.plugin, "action") as action:
            QTest.keyClick(self.view, Qt.Key.Key_F2, Qt.KeyboardModifier.ShiftModifier)
            action.assert_called_once_with("name", ["m:Smart Talk"])
            action.reset_mock()
            self.ui.choose_group("g:dialog")
            QTest.keyClick(self.view, Qt.Key.Key_F2, Qt.KeyboardModifier.ShiftModifier)
            action.assert_not_called()
            for name in ("Patch A", "Patch B"):
                QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton,
                                 Qt.KeyboardModifier.ControlModifier, pos=self.pt("m:" + name))
            QTest.keyClick(self.view, Qt.Key.Key_F2, Qt.KeyboardModifier.ShiftModifier)
            action.assert_not_called()
            self.view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
            QTest.qWait(90)
            idx = self.proxy.match(self.proxy.index(0, 0), Qt.ItemDataRole.DisplayRole, "Smart Talk")[0]
            QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, pos=self.view.visualRect(idx).center())
            self.assertEqual(self.ui.selected(), ["m:Smart Talk"])
            self.assertTrue(self.view.hasFocus())
            QTest.keyClick(self.view, Qt.Key.Key_F2, Qt.KeyboardModifier.ShiftModifier)
            action.assert_called_once_with("name", ["m:Smart Talk"])
            action.reset_mock()
            with patch.object(self.mods.getMod("Smart Talk"), "isForeign", return_value=True):
                QTest.keyClick(self.view, Qt.Key.Key_F2, Qt.KeyboardModifier.ShiftModifier)
                action.assert_not_called()
            QTest.keyClick(self.view, Qt.Key.Key_F2)
            action.assert_not_called()
            editor = self.view.viewport().findChild(QtWidgets.QLineEdit)
            self.assertIsNotNone(editor)
            QTest.keyClick(editor, Qt.Key.Key_F2, Qt.KeyboardModifier.ShiftModifier)
            action.assert_not_called()

    def test_tool_entry_opens_settings_without_selection_or_layout(self):
        self.plugin.valid = False
        with patch.object(self.plugin, "open_palette") as settings, patch.object(self.plugin, "menu") as menu:
            self.plugin.display()
            settings.assert_called_once_with()
            menu.assert_not_called()

    def test_alias_menu_uses_clicked_mod_and_skips_ineligible_rows(self):
        self.setup_groups()
        self.ui.choose_group("g:dialog")
        for keys in (["m:Patch B"], ["g:dialog"], ["m:Patch A", "m:Patch B"], ["m:Overwrite"]):
            self.ui.context_keys = keys
            menu = ModListContextMenu(self.view)
            menu.addAction("Rename Mod...")
            menu.popup(self.view.mapToGlobal(self.pt("m:Patch B")))
            app.processEvents()
            alias = menu.findChild(QtGui.QAction, "virtualModAlias")
            menu.close()
            if keys == ["m:Patch B"]:
                self.assertIsNotNone(alias)
                with patch.object(QtWidgets.QInputDialog, "getText", return_value=("右键目标", True)):
                    alias.trigger()
                self.assertEqual(self.plugin.alias("Patch B"), "右键目标")
            else:
                self.assertIsNone(alias)


class CppOwned(Dialogs):
    cpp_owned=True


if __name__=="__main__":
    unittest.main()
