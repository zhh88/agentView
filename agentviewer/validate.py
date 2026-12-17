"""Static validation for project / scene / graph IR."""

from __future__ import annotations

from typing import Any

from .ir import PROJECT_FORMAT, IR_VERSION, SCENE_FORMAT, SCENE_KINDS
from .registry import Registry

Diagnostic = dict[str, Any]


def _diag(severity: str, code: str, message: str, **where: Any) -> Diagnostic:
    item: Diagnostic = {"severity": severity, "code": code, "message": message}
    for key, value in where.items():
        if value is not None:
            item[key] = value
    return item


def _number_triplet(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 3
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
    )


def validate(project: dict[str, Any], registry: Registry) -> list[Diagnostic]:
    diags: list[Diagnostic] = []

    if not isinstance(project, dict):
        return [_diag("error", "E_PROJECT_SHAPE", "project must be an object")]
    if project.get("format") != PROJECT_FORMAT:
        diags.append(_diag("error", "E_PROJECT_FORMAT", f"expected format {PROJECT_FORMAT}"))
    if project.get("version") != IR_VERSION:
        diags.append(_diag("error", "E_PROJECT_VERSION", f"expected version {IR_VERSION}"))

    meta = project.get("meta") or {}
    if not isinstance(meta, dict) or not meta.get("id"):
        diags.append(_diag("error", "E_PROJECT_ID", "meta.id is required"))

    diags.extend(_validate_scene(project.get("scene"), registry))
    diags.extend(_validate_graphs(project.get("graphs"), registry))
    diags.extend(_validate_tests(project.get("tests"), project.get("graphs") or []))
    return diags


def _validate_scene(scene: Any, registry: Registry) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    if scene is None:
        return [_diag("error", "E_SCENE_MISSING", "scene block is required")]
    if scene.get("format") != SCENE_FORMAT:
        diags.append(_diag("error", "E_SCENE_FORMAT", f"expected format {SCENE_FORMAT}"))
    if scene.get("version") != IR_VERSION:
        diags.append(_diag("error", "E_SCENE_VERSION", f"expected scene version {IR_VERSION}"))

    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for prim in scene.get("prims", []):
        prim_id = prim.get("id")
        name = prim.get("name")
        if not prim_id:
            diags.append(_diag("error", "E_PRIM_ID", "prim id is required"))
        elif prim_id in seen_ids:
            diags.append(_diag("error", "E_PRIM_DUP_ID", f"duplicate prim id {prim_id}", prim=prim_id))
        else:
            seen_ids.add(prim_id)
        if not name:
            diags.append(_diag("error", "E_PRIM_NAME", "prim name is required", prim=prim_id))
        elif name in seen_names:
            diags.append(_diag("error", "E_PRIM_DUP_NAME", f"duplicate prim name {name}", prim=prim_id))
        else:
            seen_names.add(name)

        kind = prim.get("kind")
        if kind not in SCENE_KINDS:
            diags.append(_diag("error", "E_PRIM_KIND", f"unsupported prim kind {kind!r}", prim=prim_id))

        if kind in {"mesh", "points", "pointcloud"} and not prim.get("source"):
            diags.append(_diag("error", "E_PRIM_SOURCE", f"{kind} prim needs a source", prim=prim_id))

        transform = prim.get("transform")
        if transform is not None:
            for field in ("location", "rotation", "scale"):
                if field in transform and not _number_triplet(transform[field]):
                    diags.append(
                        _diag("error", "E_PRIM_TRANSFORM", f"transform.{field} must be [x, y, z]", prim=prim_id)
                    )
    return diags


def _validate_graphs(graphs: Any, registry: Registry) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    if not isinstance(graphs, list):
        return [_diag("error", "E_GRAPHS_SHAPE", "graphs must be a list")]

    for graph in graphs:
        graph_id = graph.get("id")
        if not graph_id:
            diags.append(_diag("error", "E_GRAPH_ID", "graph id is required"))
            continue
        nodes = graph.get("nodes", [])
        edges = graph.get("edges", [])
        node_map: dict[str, dict[str, Any]] = {}
        for node in nodes:
            node_id = node.get("id")
            node_type = node.get("type")
            if not node_id:
                diags.append(_diag("error", "E_NODE_ID", "node id is required", graph=graph_id))
                continue
            if node_id in node_map:
                diags.append(_diag("error", "E_NODE_DUP_ID", f"duplicate node id {node_id}", graph=graph_id, node=node_id))
                continue
            node_map[node_id] = node
            if not registry.node(node_type):
                diags.append(
                    _diag("error", "E_UNKNOWN_NODE", f"unknown node type {node_type!r}", graph=graph_id, node=node_id)
                )
                continue
            diags.extend(_validate_props(graph_id, node, registry))

        var_names = {v.get("name") for v in graph.get("variables", []) if isinstance(v, dict)}
        for node in nodes:
            node_type = node.get("type")
            if node_type in {"var.get", "var.set"}:
                name = (node.get("args") or {}).get("name")
                if name and name not in var_names:
                    diags.append(
                        _diag(
                            "warning",
                            "W_VAR_UNDEFINED",
                            f"variable {name!r} is not declared on graph {graph_id}",
                            graph=graph_id,
                            node=node.get("id"),
                        )
                    )

        diags.extend(_validate_edges(graph_id, node_map, edges, registry))
        diags.extend(_exec_cycle_check(graph_id, node_map, edges, registry))
        diags.extend(_data_cycle_check(graph_id, node_map, edges, registry))

    return diags


def _validate_props(graph_id: Any, node: dict[str, Any], registry: Registry) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    node_type = node.get("type")
    spec = registry.node(node_type) or {}
    args = node.get("args") or {}
    for prop in spec.get("properties", []):
        if prop.get("required") and args.get(prop["name"]) in (None, ""):
            diags.append(
                _diag(
                    "error",
                    "E_MISSING_PROP",
                    f"node {node_type} requires property {prop['name']!r}",
                    graph=graph_id,
                    node=node.get("id"),
                )
            )
    known = {p["name"] for p in spec.get("properties", [])}
    for key in args:
        if key not in known:
            diags.append(
                _diag(
                    "warning",
                    "W_UNKNOWN_PROP",
                    f"node {node_type} has no property {key!r}",
                    graph=graph_id,
                    node=node.get("id"),
                )
            )
    return diags


def _validate_edges(graph_id: Any, node_map: dict[str, dict[str, Any]], edges: list[dict[str, Any]], registry: Registry) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    seen: set[tuple[str, str, str, str]] = set()
    for edge in edges:
        edge_id = edge.get("id")
        src = edge.get("from") or {}
        dst = edge.get("to") or {}
        src_node = node_map.get(src.get("node"))
        dst_node = node_map.get(dst.get("node"))
        if not src_node or not dst_node:
            diags.append(
                _diag("error", "E_EDGE_DANGLING", "edge references a missing node", graph=graph_id, edge=edge_id)
            )
            continue
        out_pin = registry.output_pin(src_node.get("type"), src.get("pin"))
        in_pin = registry.input_pin(dst_node.get("type"), dst.get("pin"))
        if not out_pin:
            diags.append(
                _diag("error", "E_UNKNOWN_PIN", f"node has no output pin {src.get('pin')!r}", graph=graph_id, edge=edge_id)
            )
            continue
        if not in_pin:
            diags.append(
                _diag("error", "E_UNKNOWN_PIN", f"node has no input pin {dst.get('pin')!r}", graph=graph_id, edge=edge_id)
            )
            continue
        key = (src["node"], src["pin"], dst["node"], dst["pin"])
        if key in seen:
            diags.append(_diag("warning", "W_DUP_EDGE", "duplicate edge", graph=graph_id, edge=edge_id))
        seen.add(key)

        src_exec = registry.is_exec(out_pin["pin"])
        dst_exec = registry.is_exec(in_pin["pin"])
        if src_exec != dst_exec:
            diags.append(
                _diag("error", "E_PIN_KIND", "cannot connect an exec pin to a data pin", graph=graph_id, edge=edge_id)
            )
            continue
        if src_exec:
            continue
        verdict = registry.compatible(registry.pin_type(out_pin["pin"]), registry.pin_type(in_pin["pin"]))
        if verdict == "error":
            diags.append(
                _diag(
                    "error",
                    "E_TYPE_MISMATCH",
                    f"cannot connect {registry.pin_type(out_pin['pin'])} to {registry.pin_type(in_pin['pin'])}",
                    graph=graph_id,
                    edge=edge_id,
                )
            )
        elif verdict == "warn":
            diags.append(
                _diag("warning", "W_NUMERIC_NARROW", "float to int narrows the value", graph=graph_id, edge=edge_id)
            )
    return diags


def _adjacency(edges: list[dict[str, Any]], exec_only: bool, registry: Registry, node_map: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    graph: dict[str, list[str]] = {nid: [] for nid in node_map}
    for edge in edges:
        src = edge.get("from") or {}
        dst = edge.get("to") or {}
        out_pin = registry.output_pin((node_map.get(src.get("node")) or {}).get("type"), src.get("pin"))
        if not out_pin:
            continue
        if registry.is_exec(out_pin["pin"]) != exec_only:
            continue
        if src.get("node") in graph and dst.get("node") in graph:
            graph[src["node"]].append(dst["node"])
    return graph


def _cycle(graph: dict[str, list[str]]) -> list[str] | None:
    state: dict[str, int] = {}

    def visit(node: str, stack: list[str]) -> list[str] | None:
        if state.get(node) == 1:
            if node in stack:
                return stack[stack.index(node):] + [node]
            return [node]
        if state.get(node) == 2:
            return None
        state[node] = 1
        stack.append(node)
        for nxt in graph.get(node, []):
            found = visit(nxt, stack)
            if found:
                return found
        stack.pop()
        state[node] = 2
        return None

    for node in graph:
        found = visit(node, [])
        if found:
            return found
    return None


def _exec_cycle_check(
    graph_id: Any,
    node_map: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
    registry: Registry,
) -> list[Diagnostic]:
    graph = _adjacency(edges, True, registry, node_map)
    cycle = _cycle(graph)
    if cycle:
        return [
            _diag(
                "error",
                "E_EXEC_CYCLE",
                "execution flow contains a cycle: " + " -> ".join(cycle),
                graph=graph_id,
            )
        ]
    return []


def _data_cycle_check(
    graph_id: Any,
    node_map: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
    registry: Registry,
) -> list[Diagnostic]:
    graph = _adjacency(edges, False, registry, node_map)
    cycle = _cycle(graph)
    if cycle:
        return [
            _diag(
                "error",
                "E_DATA_CYCLE",
                "data flow contains a cycle: " + " -> ".join(cycle),
                graph=graph_id,
            )
        ]
    return []


def _validate_tests(tests: Any, graphs: list[dict[str, Any]]) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    if tests is None:
        return diags
    if not isinstance(tests, list):
        return [_diag("error", "E_TESTS_SHAPE", "tests must be a list")]
    allowed = {"assert_var", "assert_trace", "assert_scene", "assert_artifact", "assert_motion", "assert_visual"}
    for test in tests:
        if not test.get("id"):
            diags.append(_diag("error", "E_TEST_ID", "test id is required"))
        for step in test.get("steps", []):
            kind = step.get("kind")
            if kind not in allowed:
                diags.append(
                    _diag("error", "E_TEST_STEP", f"unsupported test step {kind!r}", test=test.get("id"))
                )
            if kind == "assert_var" and not step.get("name"):
                diags.append(_diag("error", "E_TEST_STEP", "assert_var needs a variable name", test=test.get("id")))
            if kind == "assert_artifact":
                continue
            if kind == "assert_motion":
                if not step.get("name"):
                    diags.append(_diag("error", "E_TEST_STEP", "assert_motion needs a prim name", test=test.get("id")))
                continue
            if kind == "assert_visual":
                continue
            if step.get("op") not in {"==", "!=", ">", "<", ">=", "<=", "contains", "count"}:
                diags.append(
                    _diag("error", "E_TEST_OP", f"unsupported operator {step.get('op')!r}", test=test.get("id"))
                )
    return diags
