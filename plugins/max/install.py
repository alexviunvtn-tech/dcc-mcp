"""Put the bridge into 3ds Max. Run with Max closed: python -m plugins.max.install

The package goes to <user scripts>\\dccmcp\\dccmcp_max; a one-line dccmcp_bridge.ms in the user startup
scripts starts it (Max always runs .ms files from there). The stub asks Max for <user scripts> at run time,
so max_dirs() must name the same folder Max reports as getDir #userScripts (see probe.py).
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

BRIDGE = Path(__file__).resolve().parent / "bridge" / "dccmcp_max"
STUB = "dccmcp_bridge.ms"


def max_dirs() -> tuple[Path, Path]:
    """(user scripts, user startup scripts) of 3ds Max 2026, English UI."""
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Autodesk" / "3dsMax" / "2026 - 64bit" / "ENU" / "scripts"
    return base, base / "startup"


def install(scripts: Path, startup: Path) -> None:
    home = scripts / "dccmcp"
    shutil.copytree(BRIDGE, home / "dccmcp_max", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    startup.mkdir(parents=True, exist_ok=True)
    # the path is built by Max at run time, so the .ms stays ASCII whatever the Windows user name is
    stub = ('python.Execute ("import sys; sys.path.insert(0, r\'" + (getDir #userScripts) + '
            '"\\\\dccmcp\'); import dccmcp_max; dccmcp_max.start()")\n')
    (startup / STUB).write_text(stub, encoding="ascii")


def main() -> None:
    scripts, startup = max_dirs()
    install(scripts, startup)
    print(f"bridge copied to {scripts / 'dccmcp'}\nstarter written to {startup / STUB}\n"
          "Start 3ds Max: the MAXScript Listener should say 'DCC-MCP bridge listening on port ...'.")


if __name__ == "__main__":
    sys.exit(main())
