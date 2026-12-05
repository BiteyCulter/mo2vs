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
        native_action=menu.addAction("Native mod information")
        menu.popup(self.view.mapToGlobal(pt));app.processEvents()
        self.assertIn(native_action,menu.actions())
        self.assertTrue(menu.findChild(QtWidgets.QMenu,"virtualSeparatorActions"))
        menu.close()
        with patch.object(QtWidgets.QInputDialog,"getText",return_value=("智能对话",True)):
            self.assertTrue(self.plugin.action("name",["m:Smart Talk"]))
        self.view.viewport().repaint()
        self.assertEqual(self.plugin.alias("Smart Talk"),"智能对话")
        self.assertEqual(source_idx.data(Qt.ItemDataRole.EditRole),"Smart Talk")
        if not getattr(self, "cpp_owned", False):
            self.assertTrue(any(m is self.proxy for m,_ in self.original.calls))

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
        self.assertNotEqual(color("g:patch"), second)
        app.sendEvent(self.view.viewport(), QtCore.QEvent(QtCore.QEvent.Type.Leave))
        self.assertEqual(color("g:patch"), second)
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, pos=self.pt("g:patch"))
        self.assertEqual(color("g:patch"), self.view.palette().highlight().color().name())
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, pos=self.pt("m:Patch B"))
        self.assertEqual(self.ui.selected_parents, {"g:dialog", "g:patch", third})
        self.view.selectionModel().clear()
        with patch.object(QtWidgets.QColorDialog, "getColor", return_value=QtGui.QColor("#713754")):
            self.assertTrue(self.plugin.action("level_color", ["g:patch"]))
        self.assertEqual(color("g:patch"), "#713754")
        self.plugin.level_colors.clear()
        self.assertEqual(self.plugin.level_color(1), "#713754")
        self.plugin.action("reset_level_color", ["g:patch"])
        self.assertEqual(color("g:patch"), second)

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


class CppOwned(Dialogs):
    cpp_owned=True


if __name__=="__main__":
    unittest.main()
