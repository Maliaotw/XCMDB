"""Record what the real collectors read from the local simulators, for the public demo.

Needs the local stack's simulators (vcsim, Redfish mockup, moto, the Aliyun simulator) and the
seeded 採集來源. Run once with the simulators freshly filled (`sim_seed`) for `before`, then
`sim_drift`, then again for `after`:

    python manage.py record_demo_snapshots --phase before
    python manage.py sim_drift
    python manage.py record_demo_snapshots --phase after
"""

from django.core.management.base import BaseCommand

from apps.collect.collectors import Credentials, get_collector
from apps.collect.models import CollectSource
from apps.demo import snapshot_io


class Command(BaseCommand):
    help = "用真的 Collector 讀本機模擬器，存成公開 demo 重播用的快照"

    def add_arguments(self, parser):
        parser.add_argument("--phase", choices=snapshot_io.PHASES, required=True)

    def handle(self, *args, **opts):
        snapshot_io.DIR.mkdir(exist_ok=True)
        for source in CollectSource.objects.order_by("kind"):
            collector = get_collector(source.kind)(source, Credentials.from_env(source.credential_env), lambda *_: None)
            snap = collector.collect()
            path = snapshot_io.path_for(source.kind, opts["phase"])
            path.write_text(snapshot_io.dump(snap), encoding="utf-8")
            self.stdout.write(f"{source.name}：{snap.counts()} → {path.name}")
