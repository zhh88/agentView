#!/usr/bin/env python
"""Install the AgentViewerUE editor plugin into a UE project and enable it."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SRC = ROOT / "ue_plugin" / "AgentViewerUE"
NATIVE_SRC = ROOT / "ue_plugin_native" / "AgentViewerUE"


def install(project: Path, disable: bool = False, native: bool = False) -> None:
    project = project.resolve()
    if project.suffix.lower() != ".uproject" or not project.is_file():
        raise SystemExit(f"not a .uproject file: {project}")
    data = json.loads(project.read_text(encoding="utf-8"))
    plugins = data.setdefault("Plugins", [])
    entry = next((item for item in plugins if item.get("Name") == "AgentViewerUE"), None)
    if disable:
        if entry is not None:
            entry["Enabled"] = False
    else:
        destination = project.parent / "Plugins" / "AgentViewerUE"
        if destination.exists():
            shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PLUGIN_SRC, destination)
        if native:
            if not NATIVE_SRC.is_dir():
                raise SystemExit(f"native overlay missing: {NATIVE_SRC}")
            shutil.copyfile(NATIVE_SRC / "AgentViewerUE.uplugin", destination / "AgentViewerUE.uplugin")
            source_dir = NATIVE_SRC / "Source"
            if source_dir.is_dir():
                shutil.copytree(source_dir, destination / "Source", dirs_exist_ok=True)
        if entry is None:
            plugins.append({"Name": "AgentViewerUE", "Enabled": True})
        else:
            entry["Enabled"] = True
        python_plugin = next((item for item in plugins if item.get("Name") == "PythonScriptPlugin"), None)
        if python_plugin is None:
            plugins.append({"Name": "PythonScriptPlugin", "Enabled": True})
        else:
            python_plugin["Enabled"] = True
    project.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{'disabled' if disable else 'installed'} AgentViewerUE for {project}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Path to a .uproject file")
    parser.add_argument("--disable", action="store_true", help="Only disable the plugin entry")
    parser.add_argument("--native", action="store_true", help="Install the optional C++ Editor module overlay")
    args = parser.parse_args()
    install(Path(args.project), disable=args.disable, native=args.native)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
