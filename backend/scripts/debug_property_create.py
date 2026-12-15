from pathlib import Path
import runpy
import sys

backend_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(backend_root))
runpy.run_path(
    str(backend_root / "testing" / "manual" / "debug_property_create.py"),
    run_name="__main__",
)
