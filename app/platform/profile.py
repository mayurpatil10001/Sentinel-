"""
Profile loading: config/profiles/<name>.yaml → one adapter per port.

    NIRIKSHAK_PROFILE   laptop (default) | cluster
    NIRIKSHAK_DATA_DIR  overrides the profile's data_dir (market data: raw files, ingest state, Parquet)
    NIRIKSHAK_AI_DIR    model / KB stores and derived datasets ({ai_dir} in the YAML); default = data_dir

Adapters are named "module:Class" in the YAML; only modules under
app.platform are accepted, so a config file can't load arbitrary code.
"""
from __future__ import annotations

import importlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

from app.platform.ports import (
    PORTS, Clock, EventBus, FeatureStore, GraphStore, JobRunner, MarketStore, ModelStore,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILES_DIR = REPO_ROOT / "config" / "profiles"
_PROFILE_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


@dataclass
class Platform:
    profile: str
    data_dir: Path
    clock: Clock
    event_bus: EventBus
    market_store: MarketStore
    graph_store: GraphStore
    feature_store: FeatureStore
    model_store: ModelStore
    job_runner: JobRunner
    ai_dir: Optional[Path] = None


def available_profiles() -> list[str]:
    return sorted(p.stem for p in PROFILES_DIR.glob("*.yaml"))


def load_profile(name: Optional[str] = None) -> dict:
    name = (name or os.environ.get("NIRIKSHAK_PROFILE") or "laptop").strip().lower()
    path = PROFILES_DIR / f"{name}.yaml"
    if not _PROFILE_NAME.match(name) or not path.is_file():
        raise ValueError(f"Unknown profile {name!r}. Available: {available_profiles()} (set NIRIKSHAK_PROFILE).")
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    missing = set(PORTS) - set(cfg.get("adapters", {}))
    if missing:
        raise ValueError(f"Profile {name!r} has no adapter for: {sorted(missing)}")
    return cfg


def _resolve(spec: str):
    module, _, cls = spec.partition(":")
    if not module.startswith("app.platform.") or not cls:
        raise ValueError(f"Adapter {spec!r} must be 'app.platform.<module>:<Class>'.")
    return getattr(importlib.import_module(module), cls)


_shared: Optional[Platform] = None


def get_platform() -> Platform:
    """The process-wide platform for the configured profile (built on first use)."""
    global _shared
    if _shared is None:
        _shared = build_platform()
    return _shared


def build_platform(name: Optional[str] = None, data_dir: Optional[str] = None) -> Platform:
    cfg = load_profile(name)
    root = Path(data_dir or os.environ.get("NIRIKSHAK_DATA_DIR") or cfg.get("data_dir", "var/nirikshak"))
    root = root if root.is_absolute() else REPO_ROOT / root
    ai_root = Path(os.environ.get("NIRIKSHAK_AI_DIR") or root)
    ai_root = ai_root if ai_root.is_absolute() else REPO_ROOT / ai_root
    built = {}
    for port, base in PORTS.items():
        spec = cfg["adapters"][port]
        cls = _resolve(spec["class"])
        if not issubclass(cls, base):
            raise TypeError(f"{spec['class']} does not implement the {base.__name__} port.")
        args = {k: (v.replace("{data_dir}", str(root)).replace("{ai_dir}", str(ai_root)) if isinstance(v, str) else v)
                for k, v in (spec.get("args") or {}).items()}
        built[port] = cls(**args)  # cluster stubs raise NotImplementedError here
    return Platform(profile=cfg["profile"], data_dir=root, ai_dir=ai_root, **built)
