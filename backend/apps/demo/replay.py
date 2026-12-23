"""ReplayCollector: the public demo's stand-in for vcsim, the Redfish mockup, moto and the Aliyun
simulator. It returns what the real collectors read from those simulators (recorded by
`record_demo_snapshots`), so the reconciler, attribution, change records and the 任務中心 all run
for real; only the upstream is a file.

A source's first run replays `before` (the simulators right after `sim_seed`); every later run
replays `after` (after `sim_drift`: one instance terminated, one launched, one VM powered off, one
ECS released and one stopped). The demo resets with one baseline run per source, so the
visitor's 立即採集 shows that diff once, and every run after it shows no change (idempotent).
"""

from __future__ import annotations

from apps.collect.collectors.base import ConfigError, Credentials, Progress, Snapshot, no_progress
from apps.collect.models import JobStatus

from . import snapshot_io


class ReplayCollector:
    def __init__(self, source, credentials: Credentials, progress: Progress = no_progress):
        self.source = source
        self.progress = progress

    def phase(self) -> str:
        done = self.source.jobs.filter(status=JobStatus.SUCCEEDED).exists()
        return "after" if done else "before"

    def collect(self) -> Snapshot:
        phase = self.phase()
        path = snapshot_io.path_for(self.source.kind, phase)
        if not path.exists():
            raise ConfigError(f"公開 demo 沒有這種來源的快照：{self.source.kind}")
        self.progress(40, f"讀取錄好的模擬器快照（{'初始' if phase == 'before' else '變化後'}）")
        return snapshot_io.load(self.source.kind, phase)
