"""Engine-agnostic IR execution.

One executor, several runtimes. The mock backend and the in-engine UE bridge
both call this module, so "what the graph means" cannot drift between them.
The runtime interface is deliberately tiny (spawn / set_transform / print);
everything else (variables, math, branch, tracing, step budget) lives here.
"""

from __future__ import annotations

from typing import Any

from .ir import prim_by_name

MAX_STEPS = 10000
TICK_DELTA = 0.016


class ExecutionError(RuntimeError):
    pass


class GraphExecutor:
    """Executes one graph against a runtime.

    Runtime protocol:
        spawn(prim: dict) -> None
        set_transform(prim_name: str, location: str, rotation: str, scale: str) -> None
        print(text: str) -> None
    """

    def __init__(self, project: dict[str, Any], graph: dict[str, Any], runtime: Any) -> None:
        self.project = project
        self.graph = graph
        self.graph_id = graph.get("id")
        self.runtime = runtime
        self.nodes: dict[str, dict[str, Any]] = {n["id"]: n for n in graph.get("nodes", [])}
        self.variables: dict[str, Any] = {}
        for var in graph.get("variables", []):
            if isinstance(var, dict) and var.get("name"):
                self.variables[var["name"]] = var.get("default")
        self.trace: list[dict[str, Any]] = []
        self.cache: dict[tuple[str, str], Any] = {}
        self.steps = 0

    # -- public ---------------------------------------------------------

    def run(self) -> None:
        for node in self._events("event.begin_play"):
            self._run_chain(node["id"])
        for node in self._events("event.tick"):
            self._run_chain(node["id"])

    # -- execution ------------------------------------------------------

    def _events(self, node_type: str) -> list[dict[str, Any]]:
        return [n for n in self.nodes.values() if n.get("type") == node_type]

    def _run_chain(self, start_id: str) -> None:
        work: list[tuple[str, str]] = [(start_id, "exec")]
        while work:
            node_id, out_pin = work.pop()
            self.steps += 1
            if self.steps > MAX_STEPS:
                raise ExecutionError(f"execution exceeded {MAX_STEPS} steps")
            work.extend(reversed(self._exec_node(node_id, out_pin)))

    def _exec_node(self, node_id: str, out_pin: str) -> list[tuple[str, str]]:
        node = self.nodes.get(node_id)
        if node is None:
            raise ExecutionError(f"unknown node {node_id}")
        node_type = node.get("type")
        args = node.get("args") or {}
        message = ""

        if node_type == "event.begin_play":
            message = "BeginPlay"
        elif node_type == "event.tick":
            self.cache[(node_id, "delta")] = TICK_DELTA
            message = f"Tick dt={TICK_DELTA}"
        elif node_type == "var.get":
            return []
        elif node_type == "var.set":
            name = args.get("name")
            value = self._eval_input(node_id, "value")
            self.variables[name] = value
            message = f"set {name} = {value!r}"
        elif node_type == "flow.print":
            text = str(self._eval_input(node_id, "text"))
            self.runtime.print(text)
            message = "print: " + text
        elif node_type == "flow.branch":
            condition = bool(self._eval_input(node_id, "condition"))
            self._trace(node_id, node_type, f"branch -> {'true' if condition else 'false'}")
            return self._exec_targets(node_id, "true" if condition else "false")
        elif node_type == "scene.spawn_prim":
            prim_name = args.get("prim")
            prim = prim_by_name(self.project, prim_name or "")
            if prim is None:
                raise ExecutionError(f"scene has no prim {prim_name!r}")
            self.runtime.spawn(prim)
            self.cache[(node_id, "prim")] = prim.get("name")
            message = f"spawn {prim.get('name')}"
        elif node_type == "scene.set_transform":
            prim_name = args.get("prim")
            if prim_by_name(self.project, prim_name or "") is None:
                raise ExecutionError(f"scene has no prim {prim_name!r}")
            self.runtime.set_transform(
                prim_name,
                args.get("location", "0,0,0"),
                args.get("rotation", "0,0,0"),
                args.get("scale", "1,1,1"),
            )
            message = f"transform {prim_name}"
        elif node_type == "action.verb":
            label = args.get("label") or args.get("verb") or "action"
            verb = args.get("verb") or ""
            description = args.get("description") or ""
            message = f"{label} [{verb}] {description}".strip()
        elif node_type == "assert.motion":
            message = f"assert motion {args.get('name', '')} min={args.get('min', 0)}"
        elif node_type == "assert.artifact":
            message = f"assert artifact {args.get('name', 'screenshot')}"
        else:
            raise ExecutionError(f"runtime cannot execute node type {node_type!r}")

        self._trace(node_id, node_type, message)
        return self._exec_targets(node_id, "exec")

    def _exec_targets(self, node_id: str, out_pin: str) -> list[tuple[str, str]]:
        targets: list[tuple[str, str]] = []
        for edge in self.graph.get("edges", []):
            src = edge.get("from") or {}
            dst = edge.get("to") or {}
            if src.get("node") == node_id and src.get("pin") == out_pin:
                targets.append((dst.get("node"), dst.get("pin")))
        return targets

    # -- data -----------------------------------------------------------

    def _eval_input(self, node_id: str, pin_name: str) -> Any:
        for edge in self.graph.get("edges", []):
            dst = edge.get("to") or {}
            if dst.get("node") == node_id and dst.get("pin") == pin_name:
                src = edge.get("from") or {}
                return self._eval_pin(src.get("node"), src.get("pin"))
        raise ExecutionError(f"input {pin_name!r} of {node_id} is not connected")

    def _eval_pin(self, node_id: str, pin_name: str, seen: set[tuple[str, str]] | None = None) -> Any:
        key = (node_id, pin_name)
        if key in self.cache:
            return self.cache[key]
        seen = set() if seen is None else seen
        if key in seen:
            raise ExecutionError(f"data cycle at {node_id}.{pin_name}")
        seen.add(key)

        node = self.nodes.get(node_id)
        if node is None:
            raise ExecutionError(f"unknown node {node_id}")
        node_type = node.get("type")
        args = node.get("args") or {}

        if node_type == "literal.float":
            value = float(args.get("value", 0))
        elif node_type == "literal.bool":
            value = bool(args.get("value", False))
        elif node_type == "literal.string":
            value = str(args.get("value", ""))
        elif node_type == "var.get":
            name = args.get("name")
            if name not in self.variables:
                raise ExecutionError(f"variable {name!r} is not declared")
            value = self.variables[name]
        elif node_type in {"math.add", "math.subtract", "math.multiply", "math.divide"}:
            a = float(self._eval_input(node_id, "a"))
            b = float(self._eval_input(node_id, "b"))
            if node_type == "math.add":
                value = a + b
            elif node_type == "math.subtract":
                value = a - b
            elif node_type == "math.multiply":
                value = a * b
            else:
                if b == 0:
                    raise ExecutionError("division by zero")
                value = a / b
        elif node_type == "compare.greater":
            a = float(self._eval_input(node_id, "a"))
            b = float(self._eval_input(node_id, "b"))
            value = a > b
        else:
            raise ExecutionError(f"output of {node_type} is not available before its exec step")

        self.cache[key] = value
        return value

    # -- trace ----------------------------------------------------------

    def _trace(self, node_id: str, node_type: str, message: str) -> None:
        self.trace.append(
            {
                "step": len(self.trace) + 1,
                "graph": self.graph_id,
                "node": node_id,
                "type": node_type,
                "message": message,
            }
        )
