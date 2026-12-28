"""HouseSim developer bench: mock HA REST + short closed-loop house physics."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "FIXTURES_DIR",
    "DEFAULT_BENCH_TOKEN",
    "ArchetypePackage",
    "PhysicsState",
    "StateStore",
    "ContractBundle",
    "build_contract",
    "load_archetype",
    "start_mock_rest",
    "stop_mock_rest",
    "step_physics",
]

_MODULES = {
    "FIXTURES_DIR": "archetype",
    "ArchetypePackage": "archetype",
    "load_archetype": "archetype",
    "ContractBundle": "contract",
    "build_contract": "contract",
    "DEFAULT_BENCH_TOKEN": "mock_rest",
    "start_mock_rest": "mock_rest",
    "stop_mock_rest": "mock_rest",
    "StateStore": "state_store",
    "PhysicsState": "stepper",
    "step_physics": "stepper",
}


def __getattr__(name: str) -> Any:
    if name not in _MODULES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(f"{__name__}.{_MODULES[name]}"), name)
