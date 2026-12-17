"""Node registry loader and pin type rules."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .ir import base_dir


class RegistryError(RuntimeError):
    pass


class Registry:
    """Node type registry.

    Product contract: every node type is a JSON record; adding a node never
    requires changing the editor or the runner. Adapters advertise support per
    node type through registry/capabilities.json.
    """

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.pins: dict[str, dict[str, Any]] = data.get("pins", {})
        self.nodes: dict[str, dict[str, Any]] = data.get("nodes", {})
        if not self.nodes:
            raise RegistryError("registry has no node types")

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Registry":
        source = Path(path) if path else base_dir() / "registry" / "nodes.json"
        return cls(json.loads(source.read_text(encoding="utf-8")))

    def node(self, node_type: str) -> dict[str, Any] | None:
        return self.nodes.get(node_type)

    def pin(self, pin_name: str) -> dict[str, Any] | None:
        return self.pins.get(pin_name)

    def is_exec(self, pin_name: str) -> bool:
        pin = self.pins.get(pin_name, {})
        return pin.get("kind") == "exec"

    def pin_type(self, pin_name: str) -> str:
        pin = self.pins.get(pin_name, {})
        if pin.get("kind") == "exec":
            return "exec"
        return str(pin.get("type", "any"))

    def output_pin(self, node_type: str, pin_name: str) -> dict[str, Any] | None:
        node = self.node(node_type)
        if not node:
            return None
        return next((p for p in node.get("outputs", []) if p.get("name") == pin_name), None)

    def input_pin(self, node_type: str, pin_name: str) -> dict[str, Any] | None:
        node = self.node(node_type)
        if not node:
            return None
        return next((p for p in node.get("inputs", []) if p.get("name") == pin_name), None)

    def default_args(self, node_type: str) -> dict[str, Any]:
        node = self.node(node_type) or {}
        args: dict[str, Any] = {}
        for prop in node.get("properties", []):
            args[prop["name"]] = prop.get("default", "")
        return args

    @staticmethod
    def compatible(src_pin: str, dst_pin: str) -> str:
        """Return 'ok', 'warn' or 'error' for a data connection."""
        if src_pin == dst_pin:
            return "ok"
        if src_pin == "any" or dst_pin == "any":
            return "ok"
        numeric = {"int", "float"}
        if src_pin in numeric and dst_pin in numeric:
            return "warn" if src_pin == "float" and dst_pin == "int" else "ok"
        return "error"

    def capabilities(self) -> dict[str, Any]:
        path = base_dir() / "registry" / "capabilities.json"
        return json.loads(path.read_text(encoding="utf-8"))
