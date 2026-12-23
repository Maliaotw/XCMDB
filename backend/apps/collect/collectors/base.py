"""The contract between collectors and the reconciler.

A `Snapshot` is everything one source reports *right now*, as plain data. Collectors only read
the upstream and normalise; the reconciler alone decides what changed. That split is what makes
runs idempotent (same snapshot → no changes) and lets tests feed hand-written snapshots.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


class CollectError(Exception):
    """The upstream could not be read (connection, auth, bad response). The job retries these."""

    retryable = True


class ConfigError(CollectError):
    """Retrying won't help: wrong region, account mismatch, two sources claiming one account…
    The job fails on the first attempt so a person fixes the source instead of waiting for 3 tries."""

    retryable = False


class Cancelled(Exception):  # noqa: N818 — it is a signal, not an error
    """The job was cancelled between two steps."""


class Superseded(Exception):  # noqa: N818
    """Another attempt owns the job now (the reaper re-queued it); this attempt must not write."""


#: Item kinds the reconciler understands, in the order it applies them (parents first).
STRUCTURE_KINDS = ("cluster", "hypervisor", "region", "vpc")
RESOURCE_KINDS = ("server", "vm", "cloud_instance", "cloud_database")


@dataclass(frozen=True)
class Item:
    kind: str
    key: str  # stable id at the source: VM instanceUuid, EC2 instance id, server serial number…
    fields: dict[str, Any]
    tags: dict[str, str] = field(default_factory=dict)
    parent: str | None = (
        None  # key of the parent item (cluster of a host, host of a VM, region/vpc of a cloud resource)
    )


@dataclass
class Snapshot:
    #: source-level facts: vCenter version / uuid, cloud account id…
    meta: dict[str, Any] = field(default_factory=dict)
    items: list[Item] = field(default_factory=list)

    def of(self, kind: str) -> list[Item]:
        return [i for i in self.items if i.kind == kind]

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for i in self.items:
            out[i.kind] = out.get(i.kind, 0) + 1
        return out


@dataclass(frozen=True)
class Credentials:
    username: str = ""
    password: str = ""
    access_key_id: str = ""
    access_key_secret: str = ""

    @classmethod
    def from_env(cls, prefix: str) -> Credentials:
        """Credentials live in the environment (or a secret store that fills it), never in the database."""
        if not prefix:
            return cls()

        def get(name: str) -> str:
            return os.environ.get(f"{prefix}_{name}", "")

        return cls(
            username=get("USERNAME"),
            password=get("PASSWORD"),
            access_key_id=get("ACCESS_KEY_ID"),
            access_key_secret=get("ACCESS_KEY_SECRET"),
        )


#: progress(percent, message) — also the place a job checks for cancellation and beats its heartbeat
Progress = Callable[[int, str], None]


def no_progress(_percent: int, _message: str) -> None:
    return None
