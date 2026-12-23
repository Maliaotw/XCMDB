"""SimExecutor whose hosts survive a restart: the demo container restarts on every wake-up, and an
empty in-memory host would turn the visitor's v1 → v2 dry-run into "the whole file is new"."""

from __future__ import annotations

from django.db import transaction

from apps.configmgmt.executors import Hooks, Plan, SimExecutor

from .models import DemoState


class DemoSimExecutor(SimExecutor):
    name = "sim"

    def execute(self, plan: Plan, hooks: Hooks) -> None:
        with self.lock:
            state = DemoState.get()
            hosts = state.sim_hosts or {}
            SimExecutor.FILES = {(a, p): c for a, p, c in hosts.get("files", [])}
            SimExecutor.USERS = {a: dict(u) for a, u in hosts.get("users", {}).items()}
        super().execute(plan, hooks)
        if not plan.check:
            with self.lock, transaction.atomic():
                state = DemoState.objects.select_for_update().get(pk=state.pk)
                state.sim_hosts = {
                    "files": [[a, p, c] for (a, p), c in sorted(SimExecutor.FILES.items())],
                    "users": SimExecutor.USERS,
                }
                state.save(update_fields=["sim_hosts"])
