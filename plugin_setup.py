"""on: put the status line into ~/.claude and the user settings. off: take it out. sync: refresh the copy.

A plugin cannot declare the main status line itself, and its own folder changes with every version, so
the settings point at a copy in ~/.claude. The SessionStart hook runs `sync`, which updates that copy
after a plugin update. It never creates one and never touches the settings.
"""
import filecmp, json, os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
SRC, DEST = os.path.join(HERE, "statusline.py"), os.path.join(BASE, "statusline.py")
SETTINGS, OURS = os.path.join(BASE, "settings.json"), "ultra_effort_enter"  # a word only our script has


def ours():
    try:
        with open(DEST, encoding="utf-8") as f:
            return OURS in f.read()
    except OSError:
        return False


def copy():
    shutil.copyfile(SRC, DEST + ".new")
    os.replace(DEST + ".new", DEST)  # the status line runs every second: never leave half a file


def main(what):
    if what == "sync":
        if ours() and not filecmp.cmp(SRC, DEST, shallow=False):
            copy()
    elif what == "on":
        os.makedirs(BASE, exist_ok=True)
        if os.path.exists(DEST) and not ours():
            shutil.copy2(DEST, DEST + ".bak")
            print(f"your old script is kept as {DEST}.bak")
        copy()
        cmd = f'"{sys.executable}" "{DEST}"'.replace("\\", "/")
        sys.exit(subprocess.call([sys.executable, os.path.join(HERE, "merge_settings.py"), SETTINGS, cmd]))
    elif what == "off":
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                settings = json.load(f)
        except FileNotFoundError:
            settings = {}
        if "statusline.py" in str(settings.get("statusLine", {}).get("command", "")):
            shutil.copy2(SETTINGS, SETTINGS + ".bak")
            del settings["statusLine"]
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump(settings, f, indent=2, ensure_ascii=False)
                f.write("\n")
            print("status line off")
        else:
            print("the settings do not use this status line; nothing changed")
    else:
        sys.exit("usage: plugin_setup.py on | off | sync")


main(sys.argv[1] if len(sys.argv) > 1 else "")
