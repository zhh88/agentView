# AgentViewerUE native overlay

This directory is an optional C++ Editor module overlay for the canonical
Python/content plugin at `ue_plugin/AgentViewerUE`.

- Install the Python/content form (no compiler needed):
  `python tools/install_ue_plugin.py --project <uproject>`
- Install the native module form (requires UE C++ build support):
  `python tools/install_ue_plugin.py --project <uproject> --native`

The native form adds `Source/AgentViewerUE` and a `Modules` descriptor. On
`PostEngineInit`, `FAgentViewerUEModule` waits for Python to become available
and calls the same `av_ue_bridge.start_from_environment()` entry point. The
bridge implementation, HTTP protocol, scene IR handling and render integration
remain shared in `Content/Python/av_ue_bridge.py` so both forms behave the same.

Build the native form with UnrealBuildTool after installation (or open the
project in an IDE and build its Editor target). The Python-only form remains
the default for blueprint-only projects and quick installs.
