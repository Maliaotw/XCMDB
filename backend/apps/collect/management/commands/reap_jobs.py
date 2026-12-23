"""看守者：put jobs whose worker died back in the queue (or fail them after max attempts).

Runs as its own process (compose service `reaper`), never as a Celery task: a task would run on
the very worker pool it is supposed to watch, so a dead single worker would never be noticed.

    python manage.py reap_jobs            # once
    python manage.py reap_jobs --every 30 # forever, every 30 s
"""

import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.collect.runner import reap_stale


class Command(BaseCommand):
    help = "把 worker 中斷的採集任務重新排隊（超過重試次數就標成失敗）"

    def add_arguments(self, parser):
        parser.add_argument("--every", type=float, default=0, help="每幾秒跑一次；0＝只跑一次")

    def handle(self, *args, **opts):
        every = opts["every"]
        self.stdout.write(f"reaper: stale after {settings.COLLECT_STALE_SECONDS}s, every {every or 'once'}s")
        while True:
            n = reap_stale()
            if n:
                self.stdout.write(f"reaper: {n} job(s) reaped")
            if not every:
                return
            time.sleep(every)
            close_old_connections()  # a long-lived loop must not keep a dead DB connection
