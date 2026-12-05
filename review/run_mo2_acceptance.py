"""Run the plugin in an isolated copy of a Windows MO2 2.5.2 installation."""

import argparse
import configparser
import json
import os
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
MODS = ["Dialogue UI", "Smart Talk", "Patch A", "Patch B", "Other"]
EXISTING_SEPARATOR = "Existing_separator"


def prepare(installed):
    config = configparser.RawConfigParser(strict=False)
    config.read(installed / "ModOrganizer.ini", encoding="utf-8-sig")
    game = Path(
        config["General"]["gamePath"].removeprefix("@ByteArray(").removesuffix(")").replace("\\\\", "\\")
    )
    base = Path(tempfile.mkdtemp(prefix="mo2vs-acceptance-")).resolve()
    host, instance, copy_game = base / "MO2", base / "Instance", base / "Game"
    host.mkdir()
    for name in (
        "dlls",
        "plugins",
        "loot",
        "platforms",
        "qml",
        "resources",
        "styles",
        "stylesheets",
        "translations",
        "tutorials",
    ):
        shutil.copytree(installed / name, host / name, ignore=shutil.ignore_patterns("__pycache__"))
    for pattern in ("*.dll", "*.exe", "*.dat"):
        for src in installed.glob(pattern):
            shutil.copy2(src, host / src.name)
    (copy_game / "Data").mkdir(parents=True)
    for pattern in ("Skyrim*.exe", "*.ini"):
        for src in game.glob(pattern):
            shutil.copy2(src, copy_game / src.name)
    for name in ("Skyrim.esm", "Update.esm", "Dawnguard.esm", "HearthFires.esm", "Dragonborn.esm"):
        shutil.copy2(game / "Data" / name, copy_game / "Data" / name)
    (host / "portable.txt").touch()
    (host / "ModOrganizer.ini").write_text(
        "[General]\ngameName=Skyrim Special Edition\nselected_profile=@ByteArray(Primary)\n"
        f"gamePath=@ByteArray({copy_game.as_posix()})\ngame_edition=Steam\nversion=2.5.2\nfirst_start=false\n"
        f"[Settings]\nbase_directory={instance.as_posix()}\nlanguage=en_US\noffline_mode=true\n"
        "check_for_updates=false\nlog_level=0\ncollapsible_separators_asc=true\ncollapsible_separators_dsc=true\n",
        encoding="utf-8",
    )
    native_tail = ["Removal A", "Removal B", EXISTING_SEPARATOR, "Native member", "Smart Talk Addon", "Empty_separator"]
    for name in [*MODS, *native_tail]:
        (instance / "mods" / name).mkdir(parents=True)
    for name in ("Removal A", "Removal B"):
        (instance / "mods" / name / "fixture.txt").write_text("Disposable acceptance mod")
    (instance / "mods" / EXISTING_SEPARATOR / "meta.ini").write_text("[General]\ncolor=#356b76\n")
    for name in ("Smart Talk", "Patch A"):
        shared = instance / "mods" / name / "meshes" / "mo2vs-fixture.txt"
        shared.parent.mkdir()
        shared.write_text(name, encoding="utf-8")
    header = b"HEDR" + struct.pack("<HfII", 12, 1.7, 0, 0x800)
    cc_files = ["ccBGSSSE001-Fish.esm", "ccQDRSSE001-SurvivalMode.esl"]
    (copy_game / "Skyrim.ccc").write_text("\n".join(cc_files) + "\n", encoding="ascii")
    for name in cc_files:
        flags = 0x201 if name.endswith(".esl") else 1
        (copy_game / "Data" / name).write_bytes(
            struct.pack("<4sIIIIHH", b"TES4", len(header), flags, 0, 0, 44, 0) + header
        )
    (instance / "mods/Smart Talk/SmartTalkTest.esp").write_bytes(
        struct.pack("<4sIIIIHH", b"TES4", len(header), 0, 0, 0, 44, 0) + header
    )
    for profile in ("Primary", "Secondary"):
        target = instance / "profiles" / profile
        target.mkdir(parents=True)
        (target / "settings.ini").write_text("[General]\nLocalSaves=true\nLocalSettings=true\n")
        for name in ("skyrim.ini", "skyrimprefs.ini", "skyrimcustom.ini"):
            (target / name).write_text("[General]\n")
        (target / "modlist.txt").write_text(
            "".join(
                ("-" if name in ("Other", "Removal B") or name.endswith("_separator") else "+") + name + "\n"
                for name in reversed([*MODS, *native_tail])
            )
        )
        (target / "plugins.txt").write_text("*SmartTalkTest.esp\n")
        if profile == "Secondary":
            layout = {
                "version": 1,
                "order": MODS,
                "markers": [
                    [0, "+", "s1", "Repeat"],
                    [1, "-", "s1"],
                    [1, "+", "s2", "Repeat"],
                    [4, "-", "s2"],
                ],
            }
            (target / "virtual-separators.json").write_text(json.dumps(layout))
    return base


def run(base, phase):
    host = base / "MO2"
    if phase == "detached":
        for name in (EXISTING_SEPARATOR, "Empty_separator"):
            original = (base / "Instance/mods" / name).resolve()
            archived = (base / name).resolve()
            if original.parent != base / "Instance/mods" or archived.parent != base:
                raise RuntimeError("Unexpected fixture path")
            original.rename(archived)
    shutil.copyfile(SOURCE / "mo2_virtual_separators.py", host / "plugins/mo2_virtual_separators.py")
    shutil.copyfile(SOURCE / "review/mo2_host_probe.py", host / "plugins/zz_mo2vs_acceptance.py")
    env = dict(os.environ, MO2VS_ACCEPTANCE_ROOT=str(base), MO2VS_ACCEPTANCE_PHASE=phase)
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    result = base / "checks.jsonl"
    start = result.stat().st_size if result.exists() else 0
    with subprocess.Popen(
        [str(host / "ModOrganizer.exe"), "--multiple"], cwd=host, env=env, startupinfo=startup
    ) as process:
        print(f"MO2 pid {process.pid}, phase {phase}", flush=True)
        try:
            code = process.wait(timeout=100)
        except subprocess.TimeoutExpired:
            process.terminate()
            raise RuntimeError(f"MO2 did not close. Inspect {host / 'logs'}")
    lines = result.read_bytes()[start:].decode("utf-8").splitlines() if result.exists() else []
    checks = [json.loads(line) for line in lines]
    for name, value in checks:
        print(name, ascii(value))
    if code or not checks or checks[-1] != ["pass", phase]:
        raise RuntimeError(f"MO2 exit {code}. Inspect {base}")
    profile = base / "Instance/profiles/Primary"
    lines = (profile / "modlist.txt").read_text(encoding="utf-8-sig").splitlines()
    stored = [entry for entry in reversed(lines) if entry[1:] in MODS]
    expected = ["+Dialogue UI", "+Smart Talk", "-Other", "+Patch A", "+Patch B"]
    if phase == "menus":
        expected = ["+Dialogue UI", "+Smart Talk", "+Patch A", "+Patch B", "-Other"]
    if stored != expected:
        raise RuntimeError(f"{phase}: unexpected priorities or enabled states on disk: {stored}")
    log = (host / "logs/mo_interface.log").read_text(encoding="utf-8-sig", errors="replace")
    registered = "loaded plugin 'Virtual Separators and Aliases' from 'mo2_virtual_separators.py'"
    if log.count(registered) != 1 or any(
        "already" in line.lower() and "virtual separators and aliases" in line.lower()
        for line in log.splitlines()
    ):
        raise RuntimeError(f"Unexpected plugin registration in {host / 'logs/mo_interface.log'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installation", type=Path)
    parser.add_argument(
        "--keep", action="store_true", help="Retain the temporary installation after successful checks"
    )
    args = parser.parse_args()
    fixture = prepare(args.installation)
    print(f"Test instance: {fixture}", flush=True)
    for phase in ("exercise", "restart", "disabled", "detached"):
        run(fixture, phase)
    if (
        not args.keep
        and fixture.parent == Path(tempfile.gettempdir()).resolve()
        and fixture.name.startswith("mo2vs-acceptance-")
    ):
        shutil.rmtree(fixture)
