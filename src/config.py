"""Settings in ~/.config/jk-battery-indicator/config.json"""
import json
import os
import pathlib

from gi.repository import GLib

PATH = pathlib.Path(GLib.get_user_config_dir()) / "jk-battery-indicator" / "config.json"


def load():
    try:
        data = json.loads(PATH.read_text())
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except ValueError as e:
        print("Ignoring broken", PATH, e, flush=True)
        return {}


def save(data):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, PATH)
