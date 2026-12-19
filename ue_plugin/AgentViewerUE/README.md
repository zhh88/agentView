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
`actor.delete`, `world.save`.

Actors created by the bridge use labels with the `AV_` prefix. Scene clear and
state only touch those actors, never unrelated user actors.

## Boundaries

- Video rendering (PIE/MRQ) is still executed by agentViewer's asynchronous UE
  render worker; the persistent bridge currently owns scene authoring/state.
- Constraints (pendulum joints) and ropes are applied by the render pipeline,
  not by this bridge yet.
