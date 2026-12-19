"""Auto-start the persistent AgentViewer UE bridge when the editor loads Python."""

import os

try:
    if os.environ.get("AGENTVIEWER_UE_BRIDGE_DISABLE", "").lower() not in ("1", "true", "yes"):
        from av_ue_bridge import start_from_environment

        start_from_environment()
except Exception as exc:  # never block editor startup
    try:
        import unreal

        unreal.log_error(f"[AgentViewerUE] bridge auto-start failed: {exc}")
    except Exception:
        pass
