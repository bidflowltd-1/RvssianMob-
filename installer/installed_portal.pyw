"""Start the local demo member portal and preserve diagnostic output."""
import os
import runpy
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
os.chdir(root)
private = root / "private"
private.mkdir(exist_ok=True)
os.environ["AURUM_PAYMENTS"] = "demo"
os.environ["AURUM_PUBLIC_ORIGIN"] = "http://127.0.0.1:8790"
os.environ["AURUM_MEMBER_PORT"] = "8790"
os.environ.pop("AURUM_MEMBER_DB", None)
sys.path.insert(0, str(root / "membership"))
sys.argv = [str(root / "membership" / "portal.py"), "serve"]
with (private / "member-portal.log").open("a", encoding="utf8", buffering=1) as log:
    sys.stdout = sys.stderr = log
    runpy.run_path(sys.argv[0], run_name="__main__")
