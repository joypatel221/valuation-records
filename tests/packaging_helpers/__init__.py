import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("make_update", Path(__file__).resolve().parents[2] / "packaging" / "make_update.py")
make_update = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(make_update)
