# AgentViewer UE Bridge

Persistent UE Editor plugin (Python/content-only). It starts a local HTTP tool
service inside the open editor, so the Agent/application driver can apply scene
IR and inspect/mutate the current level without launching UnrealEditor per call.

## Install

Copy this folder into a UE project's `Plugins/AgentViewerUE/` (or run
`python tools/install_ue_plugin.py --project <path-to.uproject>`), enable
`PythonScriptPlugin`, then open the editor. `init_unreal.py` auto-starts the
service on `127.0.0.1:8765` (configurable via `AGENTVIEWER_UE_BRIDGE_HOST`,
`AGENTVIEWER_UE_BRIDGE_PORT`, `AGENTVIEWER_UE_BRIDGE_TOKEN`).

## HTTP contract

- `GET /health`
- `GET /capabilities`
- `GET /state`
- `POST /invoke` `{action, arguments}`

Actions: `state.get`, `scene.apply`, `scene.clear`, `actor.spawn`,
`actor.set_transform`, `actor.set_material`, `actor.set_physics`,
`actor.delete`, `world.save`, `render.start`, `render.status`.

Actors created by the bridge use labels with the `AV_` prefix. Scene clear and
state only touch those actors, never unrelated user actors.

`render.start` runs agentViewer's existing `bridge.py` PIE/MRQ render inside this
already-open editor, with `keepEditorOpen` set: it temporarily clears `AV_`
actors, renders with the bridge scene, cleans up the temporary actors, and then
restores the applied `AV_` scene after the report is written. `render.status`
reports the last render. Scene/actor actions are wrapped in UE editor
transactions so Ctrl+Z can undo them.

## Boundaries

- Persistent rendering depends on agentViewer's `agentviewer` Python package
  path being supplied by the server (`root` argument, normally the repo root).
- Constraints (pendulum joints) and ropes are applied by the render bridge, but
  not by the persistent scene-edit actions yet.
- If the bridge is offline, agentViewer falls back to launching a batch UE
  render process.
