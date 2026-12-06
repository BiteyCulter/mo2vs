"""Private regression harness. Uses real Qt widgets and a double for the MO2 host."""
import importlib.util
import itertools
import json
import logging
import os
import sys
import tempfile
import types
import unittest
from enum import IntFlag
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt6 import QtCore, QtGui, QtWidgets
    BINDING = "PyQt6"
except ImportError:
    from PyQt5 import QtCore, QtGui, QtWidgets
    compat = types.ModuleType("PyQt6")
    compat.QtCore, compat.QtGui, compat.QtWidgets = QtCore, QtGui, QtWidgets
    sys.modules["PyQt6"] = compat
    BINDING = "PyQt5 Qt API compatibility harness"

class State(IntFlag):
    EXISTS=1; ACTIVE=2; ESSENTIAL=4

mobase=types.ModuleType("mobase")
mobase.ModState=State; mobase.IPluginTool=object
mobase.ReleaseType=types.SimpleNamespace(FINAL=0)
mobase.VersionInfo=lambda *args: args
sys.modules["mobase"]=mobase
file=Path(__file__).resolve().parents[1]/"mo2_virtual_separators.py"
spec=importlib.util.spec_from_file_location("virtual_separator_plugin",file)
p=importlib.util.module_from_spec(spec); spec.loader.exec_module(p)
app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
logging.disable(logging.ERROR)

class Mod:
    def __init__(self,name):
        self.name=name;self.settings={};self.active=True
    def isSeparator(self):return self.name.endswith("_separator")
    def isForeign(self):return self.name=="unmanaged"
    def isBackup(self):return False
    def isOverwrite(self):return False
    def pluginSetting(self,plugin,key,default):return self.settings.get((plugin,key),default)
    def setPluginSetting(self,plugin,key,value):
        self.settings[plugin,key]=value; return True

class Mods:
    def __init__(self,names,base=11):
        self.names=list(names);self.mods={n:Mod(n) for n in names};self.base=base
        self.moves=[];self.fail_at=0;self.subscriptions={}
    def allModsByProfilePriority(self):return list(self.names)
    def getMod(self,n):return self.mods.get(n)
    def displayName(self,n):return n
    def priority(self,n):return self.base+self.names.index(n)
    def setPriority(self,n,p):
        self.moves.append((n,p))
        if self.fail_at==len(self.moves) or n=="unmanaged":return True
        start=self.names.index(n)
        self.names.pop(start);self.names.insert(p-self.base,n)
        if "onModMoved" in self.subscriptions:self.subscriptions["onModMoved"](n,self.base+start,p)
        return True
    def state(self,n):
        m=self.mods[n]
        return State.EXISTS|(State.ESSENTIAL if m.isSeparator() or m.isForeign() else State.ACTIVE if m.active else State(0))
    def setActive(self,n,value):
        self.mods[n].active=value
        if "onModStateChanged" in self.subscriptions:self.subscriptions["onModStateChanged"]({n:self.state(n)})
        return True
    def __getattr__(self,k):
        if k in ("onModMoved","onModStateChanged","onModInstalled","onModRemoved"):
            def register(fn):self.subscriptions[k]=fn; return True
            return register
        raise AttributeError(k)

class Organizer:
    def __init__(self,mods,path):self.mods=mods;self.path=path;self.callbacks={};self.preferences={}
    def persistent(self,plugin,key,default):return self.preferences.get((plugin,key),default)
    def setPersistent(self,plugin,key,value,sync):self.preferences[plugin,key]=value
    def modList(self):return self.mods
    def modsPath(self):return str(self.path/"mods")
    def isPluginEnabled(self,name):return True
    def profile(self):return types.SimpleNamespace(absolutePath=lambda:str(self.path))
    def onUserInterfaceInitialized(self,fn):self.callbacks["ready"]=fn;return True
    def onProfileChanged(self,fn):self.callbacks["profile"]=fn;return True
    def onPluginEnabled(self,name,fn):self.callbacks["enable"]=fn
    def onPluginDisabled(self,name,fn):self.callbacks["disable"]=fn

class Core(unittest.TestCase):
    def test_send_destinations_keep_ids_across_sort_and_hide_imported_markers(self):
        native = {"Old_separator": "Old", "Stock_separator": "Stock"}
        old = p.Section("Imported", "old", ["Old_separator", "member"], source="Old_separator")
        parent = p.Section("Parent", "parent", [p.Section("Same", "one"), old, p.Section("Same", "two")])
        tree = p.Section(children=[parent, "Stock_separator"])
        expected = {
            "g:parent": ("Parent", ("parent",)),
            "g:one": ("Parent › Same [1/2]", ("parent", "one")),
            "g:old": ("Parent › Imported", ("parent", "old")),
            "g:two": ("Parent › Same [2/2]", ("parent", "two")),
            "m:Stock_separator": ("Stock（原版）", ()),
        }
        for desc in (False, True):
            result = p.separator_choices(tree, native, desc)
            self.assertEqual(result, expected)
            self.assertEqual(list(result), ["m:Stock_separator", "g:parent", "g:two", "g:old", "g:one"]
                             if desc else list(expected))

    def test_send_preserves_native_boundaries_in_both_directions(self):
        native = {"Old_separator": "Old", "End_separator": "End"}
        for desc in (False, True):
            old = p.Section("Imported", "old", ["Old_separator", "member"], source="Old_separator")
            root = p.Section(children=["A", old, "B", "End_separator", "C", "D"])
            self.assertEqual(p.send_members(root, ["m:D", "m:A"], "m:End_separator", native, desc), ["A", "D"])
            self.assertEqual(root.children, [old, "B", "End_separator", "C", "A", "D"] if not desc else
                             [old, "A", "D", "B", "End_separator", "C"])
            p.send_members(root, ["m:D", "m:B"], "g:old", native, desc)
            self.assertEqual(old.children, ["Old_separator", "D", "B", "member"] if desc else
                             ["Old_separator", "member", "B", "D"])
            original = p.encode_layout(root)
            for keys in (["m:Old_separator"], ["m:B", "m:missing"], ["g:old"]):
                with self.assertRaises(ValueError):
                    p.send_members(root, keys, "m:End_separator", native, desc)
                self.assertEqual(original, p.encode_layout(root))

    def test_alias_terms_use_native_remainder_and_not_name_prefixes(self):
        aliases = {"Smart Talk": "智能对话", "Other": "对话补丁", "Smart Talk Addon": ""}
        self.assertEqual(p.alias_queries("对话 tALk||Other", aliases, aliases.get),
                         {"tALk": {"Smart Talk", "Other"}})
        self.assertEqual(p.alias_queries("智能对话(Smart Talk)", aliases, aliases.get), {"": {"Smart Talk"}})
        self.assertFalse(p.alias_queries("smart talk", aliases, aliases.get))
        self.assertEqual(p.alias_queries("智能;补丁", aliases, aliases.get), {"": {"Smart Talk", "Other"}})

    def test_alias_visible_csv_preserves_native_columns_and_quoting(self):
        data = '"#Mod_Priority","#Mod_Name","#Note"\n"0004","Talk","a, b\nline"\n"0005","Talk Addon","other"\n'
        self.assertEqual(p.matching_csv(data, {4}, False), data[:data.index('"0005"')])
        self.assertEqual(p.matching_csv(data, {4}, True), '"#Mod_Name","#Note"\n"Talk","a, b\nline"\n')

    def test_palette_format(self):
        colors = {11: "#80224488", 1: "#123456"}
        data = json.loads(p.palette_text(colors))
        self.assertEqual(list(data["levels"]), ["2", "12"])
        self.assertEqual(p.read_palette(p.palette_text(colors)), (colors, None))
        for invalid in ({"0": "#123456"}, {"02": "#123456"}, {"1": "red"},
                        {"1": "#12"}, {"1": 123456}, {"2147483648": "#123456"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                p.read_palette(json.dumps({**data, "levels": invalid}))
        for invalid in ({**data, "version": True}, {**data, "version": 2}, {"children": []}, []):
            with self.assertRaises(ValueError):
                p.read_palette(json.dumps(invalid))
        with self.assertRaises(ValueError):
            p.read_palette('{"format":"mo2vs.palette","version":1,"levels":{"1":"#111111","1":"#222222"}}')

    def test_rainbow_format_roundtrip_and_rejects_incomplete_schemes(self):
        stops = ("#80224488", "#bb8855")
        for enabled in (True, False):
            for mode in ("horizontal", "vertical", "both"):
                value = p.Rainbow(enabled, mode, stops)
                self.assertEqual(p.read_palette(p.palette_text({2: "#123456"}, value)),
                                 ({2: "#123456"}, value))
        doc = json.loads(p.palette_text({}, p.Rainbow()))
        for fields in ({"enabled": 1}, {"mode": "unknown"}, {"mode": []}, {"colors": []},
                       {"colors": ["#ffff"]}, {"colors": "#abc123"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                p.read_palette(json.dumps({**doc, "highlight": {**doc["highlight"], **fields}}))

    def test_import_native_in_both_orders(self):
        names = ["Left", "A_separator", "Middle", "B_separator", "Right"]
        sources = {"A_separator": ("A", "#ff356b76"), "B_separator": ("B", "")}
        for descending, expected in [(False, [["A_separator", "Middle"], ["B_separator", "Right"]]),
                                     (True, [["Left", "A_separator"], ["Middle", "B_separator"]])]:
            root = p.Section(children=names)
            self.assertEqual(p.import_native_sections(root, sources, descending), 2)
            self.assertEqual([g.children for g in root.children if isinstance(g, p.Section)], expected)
            raw = p.encode_layout(root)
            self.assertEqual(list(p.leaves(root)), names)
            self.assertEqual(p.import_native_sections(root, sources, descending), 0)
            self.assertEqual(p.encode_layout(root), raw)
            live = [n for n in names if n not in sources]
            independent = p.decode_layout(raw, live)
            groups = [g for g in independent.children if isinstance(g, p.Section)]
            self.assertEqual([(g.title, g.source) for g in groups], [("A", ""), ("B", "")])
            self.assertEqual(groups[0].color, "#ff356b76")
            self.assertEqual(list(p.leaves(p.read_tree(p.encode_layout(independent)))), live)

    def test_native_import_preserves_existing_subtree(self):
        nested = p.Section("保留", "existing", ["B"])
        root = p.Section(children=["Start_separator", "A", nested, "C", "End_separator"])
        sources = {name: (name.removesuffix("_separator"), "") for name in ("Start_separator", "End_separator")}
        self.assertEqual(p.import_native_sections(root, sources), 2)
        start, end = root.children
        self.assertEqual(start.children, ["Start_separator", "A", nested, "C"])
        self.assertEqual(end.children, ["End_separator"])
        self.assertEqual(p.import_native_sections(root, sources), 0)

    def test_blocks_exhaustive(self):
        count=0
        for n in range(1,9):
            source=list("ABCDEFGH"[:n])
            for a in range(n):
                for b in range(a+1,n+1):
                    block=source[a:b]; others=source[:a]+source[b:]
                    for target in range(len(others)+1):
                        final=others[:target]+block+others[target:]
                        mods=Mods(source);p.apply_block(mods,source,final,block,[])
                        self.assertEqual(final,mods.names)
                        self.assertLessEqual(len(mods.moves),len(block));count+=1
        print("block arrangements:",count)

    def test_send_scattered_mods_and_native_priority_rollback(self):
        source = list("ABCDEFG")
        for count in range(1, len(source) + 1):
            for selection in itertools.combinations(source, count):
                moving = list(selection)
                others = [n for n in source if n not in selection]
                for cut in range(len(others) + 1):
                    after = others[:cut] + moving + others[cut:]
                    mods = Mods(source)
                    p.apply_block(mods, source, after, moving, [])
                    self.assertEqual(mods.names, after)
                    self.assertTrue(all(name in selection for name, _ in mods.moves))
                    self.assertLessEqual(len(mods.moves), count)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / p.LAYOUT_FILE
            mods = Mods(source)
            mods.fail_at = 2
            with self.assertRaises(RuntimeError):
                p.commit_layout(path, None, source, p.Section(children=list("BDFACEG")), list("ACE"),
                                mods, lambda: path)
            self.assertEqual(mods.names, source)
            self.assertFalse(path.exists())
    def test_duplicate_nested_and_empty(self):
        g=p.Section("补丁","a",["A",p.Section("补丁","b",[]),p.Section("补丁","c",["B"])])
        root=p.Section(children=[g,p.Section("补丁","d",[]),"C"])
        raw=p.encode_layout(root); self.assertEqual(raw,p.encode_layout(p.decode_layout(raw,["A","B","C"])))
        with self.assertRaises(ValueError):p.move_in_tree(root,["g:a"],"g:c","inside")
        self.assertEqual(raw,p.encode_layout(root))
        for names in itertools.permutations("ABC"):
            restored=p.decode_layout(raw,list(names))
            self.assertEqual(list(p.leaves(restored)),list(names))
            self.assertEqual(p.locate(restored,"g:b")[2].children,[])
        for names in [[],["B"],["U","A","B","C"],["A","new","B","C","E"],["ä","文","新"]]:
            reconstructed=p.decode_layout(raw,names)
            self.assertEqual(list(p.leaves(reconstructed)),names)
            self.assertEqual(p.encode_layout(reconstructed),p.encode_layout(p.decode_layout(p.encode_layout(reconstructed),names)))
    def test_anchors(self):
        root=p.Section(children=["A",p.Section("g","id",["B","C"]),"D"])
        raw=p.encode_layout(root)
        expected={"ABCD":["B","C"],"XABCD":["B","C"],"ACD":["C"],"ADCB":["C","B"],"ABCDX":["B","C"]}
        for sequence,group in expected.items():
            self.assertEqual(p.locate(p.decode_layout(raw,list(sequence)),"g:id")[2].children,group)
        singleton=p.encode_layout(p.Section(children=["A",p.Section("G","id",["B"]),"C"]))
        self.assertEqual(p.locate(p.decode_layout(singleton,["A","新名称","C"]),"g:id")[2].children,["新名称"])
    def test_malformed(self):
        invalid=[b"{",b"[]",b'{"version":2}',b'{"version":1,"order":["X","X"],"markers":[]}',
                 b'{"version":1,"order":[],"markers":[[0,"+","a","A"]]}',
                 b'{"version":1,"order":[],"markers":[[0,"+","a","A"],[0,"-","b"]]}']
        for data in invalid:
            with self.assertRaises(ValueError):p.decode_layout(data,["X"])
    def test_insert_group(self):
        r=p.Section(children=["A","B","Physical_separator","C",p.Section("补丁","G",["D"])])
        key=p.insert_section(r,["m:A"],"补丁",False,lambda n:n.endswith("_separator"))
        self.assertEqual(p.locate(r,key)[2].children,["A","B"])
        key2=p.insert_section(r,[key],"补丁",True,lambda n:False)
        self.assertEqual(p.locate(r,key2)[0].uid,key[2:]);self.assertNotEqual(key,key2)
        with self.assertRaises(ValueError):p.span(r,["m:A","m:C"])
    def test_transaction_and_partial_failure(self):
        initial=list("ABCDE");final=list("CDEAB")
        desired=p.Section(children=[p.Section("G","u",final)])
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/p.LAYOUT_FILE
            mods=Mods(initial);mods.fail_at=2
            with self.assertRaises(RuntimeError):p.commit_layout(path,None,initial,desired,list("AB"),mods,lambda:path)
            self.assertEqual(mods.names,initial);self.assertEqual(list(Path(tmp).iterdir()),[])
            self.assertEqual(p.commit_layout(path,None,initial,desired,list("AB"),mods,lambda:path),path.read_bytes())
            self.assertEqual(mods.names,final);self.assertEqual([f.name for f in path.parent.iterdir()],[path.name])
            with self.assertRaises(RuntimeError):p.commit_layout(path,None,final,desired,[],mods,lambda:path)
            self.assertEqual(mods.names,final)
    def test_failed_sidecar_commit_restores_order(self):
        initial=list("ABCDEF");final=list("CDEFAB");mods=Mods(initial)
        class Broken(QtCore.QSaveFile):
            def commit(self):return False
        with tempfile.TemporaryDirectory() as tmp,patch.object(QtCore,"QSaveFile",Broken):
            path=Path(tmp)/p.LAYOUT_FILE
            with self.assertRaises(OSError):p.commit_layout(path,None,initial,p.Section(children=final),list("AB"),mods,lambda:path)
            self.assertEqual(mods.names,initial);self.assertFalse(path.exists())
    def test_concurrent_writer(self):
        initial=list("ABC");mods=Mods(initial)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/p.LAYOUT_FILE; lock=QtCore.QLockFile(str(path)+".lock");self.assertTrue(lock.tryLock(0))
            try:
                with self.assertRaises(RuntimeError):p.commit_layout(path,None,initial,p.Section(children=initial),[],mods,lambda:path)
            finally:lock.unlock()
            self.assertEqual(mods.moves,[]);self.assertFalse(path.exists())

if __name__ == "__main__":
    unittest.main()
