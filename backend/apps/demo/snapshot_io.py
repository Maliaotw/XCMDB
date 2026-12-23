"""Snapshots as JSON files: what the real collectors read from the local simulators, kept for the
public demo (which runs no simulator containers). Plain data both ways, so a recorded file goes
through the same `Reconciler` as a live run."""

from __future__ import annotations

import json
from pathlib import Path

from apps.collect.collectors.base import Item, Snapshot

DIR = Path(__file__).resolve().parent / "snapshots"
#: before = after `sim_seed`; after = after `sim_drift` (one terminated, one launched, one stopped…)
PHASES = ("before", "after")


def path_for(kind: str, phase: str) -> Path:
    return DIR / f"{kind}-{phase}.json"


def dump(snap: Snapshot) -> str:
    data = {
        "meta": snap.meta,
        "items": [
            {"kind": i.kind, "key": i.key, "parent": i.parent, "fields": i.fields, "tags": i.tags}
            for i in sorted(snap.items, key=lambda i: (i.kind, i.key))
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n"


def load(kind: str, phase: str) -> Snapshot:
    data = json.loads(path_for(kind, phase).read_text(encoding="utf-8"))
    return Snapshot(
        meta=data["meta"],
        items=[
            Item(kind=i["kind"], key=i["key"], fields=i["fields"], tags=i["tags"], parent=i["parent"])
            for i in data["items"]
        ],
    )
