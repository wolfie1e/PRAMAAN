"""Safe loading and validation of policy packs, tenant bindings and the trust registry.

* ``yaml`` documents are parsed with a SafeLoader subclass that **rejects anchors/aliases** (no
  "billion laughs" expansion) and size-limited before parsing.
* Every document is validated by strict pydantic models (unknown keys are errors).
* Cross-pack validation: overlapping versions of the same pack, unknown pack references, and
  contradictory contact windows (an empty conjunction) are rejected at load time.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from pramaan.policy.model import PolicyPack, TenantConfig
from pramaan.policy.resolver import PolicyStore, TrustRegistry

MAX_POLICY_FILE_BYTES = 1 << 20


class PolicyError(ValueError):
    """A policy document or the policy set as a whole is invalid."""


class _NoAliasSafeLoader(yaml.SafeLoader):
    def compose_node(self, parent: Any, index: Any) -> Any:  # type: ignore[override]
        if self.check_event(yaml.AliasEvent):
            event = self.peek_event()
            raise PolicyError(
                f"YAML aliases are not permitted in policy files (line {event.start_mark.line + 1})"
            )
        node = super().compose_node(parent, index)
        if node is not None and getattr(node, "anchor", None):
            raise PolicyError("YAML anchors are not permitted in policy files")
        return node


def safe_load_yaml(path: Path) -> Any:
    size = path.stat().st_size
    if size > MAX_POLICY_FILE_BYTES:
        raise PolicyError(f"{path}: policy file too large ({size} bytes)")
    text = path.read_text(encoding="utf-8")
    try:
        return yaml.load(text, Loader=_NoAliasSafeLoader)
    except yaml.YAMLError as exc:
        raise PolicyError(f"{path}: invalid YAML: {exc}") from exc


def load_pack(path: Path) -> PolicyPack:
    data = safe_load_yaml(path)
    try:
        return PolicyPack.model_validate(data)
    except ValidationError as exc:
        raise PolicyError(f"{path}: {exc}") from exc


def load_policy_store(config_dir: Path) -> PolicyStore:
    """Load all packs under ``config_dir/policies``, tenants and trust registry; validate the set."""
    policy_dir = config_dir / "policies"
    packs: list[PolicyPack] = []
    for path in sorted(policy_dir.rglob("*.yaml")):
        packs.append(load_pack(path))
    if not packs:
        raise PolicyError(f"no policy packs found under {policy_dir}")

    tenants_raw = safe_load_yaml(config_dir / "tenants.yaml")
    if not isinstance(tenants_raw, dict) or "tenants" not in tenants_raw:
        raise PolicyError("tenants.yaml must contain a top-level 'tenants' mapping")
    try:
        tenants = {tid: TenantConfig.model_validate(cfg) for tid, cfg in tenants_raw["tenants"].items()}
    except ValidationError as exc:
        raise PolicyError(f"tenants.yaml: {exc}") from exc

    trust_raw = safe_load_yaml(config_dir / "trust" / "registry.yaml")
    try:
        trust = TrustRegistry.from_mapping(trust_raw)
    except (ValueError, TypeError, KeyError) as exc:
        raise PolicyError(f"trust registry: {exc}") from exc

    store = PolicyStore(packs=packs, tenants=tenants, trust=trust)
    problems = store.validate()
    if problems:
        raise PolicyError("policy set invalid:\n  - " + "\n  - ".join(problems))
    return store
