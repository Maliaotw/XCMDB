"""The public demo's housekeeping: reset, baseline collection, simulated agents.

Everything here runs on the demo's single Celery worker (`--pool solo`), so a reset never overlaps
a collection job or a simulator round.
"""

from __future__ import annotations

import io
import json
import logging
from datetime import timedelta

import requests
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from apps.agents import signing
from apps.agents.models import Agent
from apps.agents.seed import _spec
from apps.agents.sim import SimHost
from apps.collect import runner
from apps.collect.models import CollectSource, Job, JobStatus, JobTrigger
from apps.inventory.models import ManagedState

from .models import DemoState

log = logging.getLogger(__name__)
REPORT_PATH = "/api/v1/agent/report"


def needs_reset(state: DemoState, now=None) -> bool:
    now = now or timezone.now()
    return state.last_reset_at is None or state.last_reset_at <= now - timedelta(hours=settings.DEMO_RESET_HOURS)


def reset() -> dict:
    """Fresh 青石網路: seed, the simulator's agent list, one baseline collection per source, nginx v1.

    The agent list is saved right after the seed: a later step failing (a visitor's 立即採集 racing
    the baseline, say) must not leave the simulator reporting for agents the seed just deleted."""
    out = io.StringIO()
    from apps.accounts.models import LoginLog
    from apps.audit.models import AuditLog

    with connection.cursor() as cur:
        # Audit rows are append-only (UPDATE / DELETE refused by a trigger); TRUNCATE is how the demo
        # starts a clean day, so what visitors wrote yesterday can't pile up on a 1 GB free database.
        cur.execute(f"TRUNCATE {AuditLog._meta.db_table}, {LoginLog._meta.db_table}")
    call_command("seed_demo", reset=True, stdout=out)
    sim = [
        {"key_id": a.key_id, "resource": a.resource.name, "mem_gb": mem, "cpus": cpu}
        for a in Agent.objects.select_related("resource").exclude(resource__managed_state=ManagedState.LOST)
        for mem, cpu in [_spec(a.resource)]
    ]
    DemoState.objects.update_or_create(
        pk=1, defaults={"last_reset_at": timezone.now(), "sim_agents": sim, "sim_hosts": {}}
    )
    baseline = collect_baseline()
    baseline["config"] = _step("config baseline", push_baseline_config)
    log.info("demo reset: %s; baseline %s; %d simulated agents", out.getvalue().strip(), baseline, len(sim))
    return {"baseline": baseline, "sim_agents": len(sim)}


def _step(name: str, fn) -> str:
    try:
        return fn()
    except Exception:  # one failed step must not cost the visitor the rest of the demo
        log.exception("demo reset: %s failed", name)
        return "failed"


def collect_baseline() -> dict:
    """Run every source once, in this process, so the visitor's 立即採集 has a diff to show.
    If a visitor already started one (the one-active-job rule), theirs is the baseline."""
    stats = {}
    for source in CollectSource.objects.filter(enabled=True).order_by("kind"):

        def run(source=source):
            job, created = runner.start_job(source, trigger=JobTrigger.SCHEDULE)
            if not created:
                return f"visitor's job #{job.pk}"
            runner.run_job(job.pk)  # here and now; the queued message finds it done and does nothing
            job.refresh_from_db()
            return job.status

        stats[source.kind] = _step(f"baseline {source.kind}", run)
    return stats


def push_baseline_config() -> str:
    """nginx v1 on 支付 API / staging, so 配置下發 has a history and v2's dry-run has a diff to show.
    The demo's hosts are simulated (CONFIG_EXECUTOR=demo-sim) and kept in DemoState."""
    from apps.accounts.models import User
    from apps.configmgmt import runner as config_runner
    from apps.configmgmt import services as config
    from apps.configmgmt.models import RunMode, TemplateVersion
    from apps.org.models import BusinessNode

    node = BusinessNode.objects.filter(code="staging", parent__code="pay-api").first()
    version = TemplateVersion.objects.filter(template__code="nginx-site", number=1).first()
    user = User.objects.filter(username="ops").first()
    if not (node and version and user):
        return "skipped"
    run = config.create_run(version=version, node=node, mode=RunMode.APPLY, user=user)
    config_runner.run(run.pk)  # here and now; the queued message finds it done and does nothing
    run.refresh_from_db()
    return run.status


def tick(now=None, session: requests.Session | None = None) -> dict:
    """One round of simulated agents: signed reports through the real /api/v1/agent/report."""
    now = now or timezone.now()
    state = DemoState.get()
    agents = {a.key_id: a for a in Agent.objects.filter(key_id__in=[s["key_id"] for s in state.sim_agents])}
    session = session or requests.Session()
    server = settings.DEMO_AGENT_SERVER.rstrip("/")
    interval = settings.DEMO_AGENT_INTERVAL
    ok = failed = 0
    for spec in state.sim_agents:
        agent = agents.get(spec["key_id"])
        if agent is None or agent.revoked_at is not None:
            continue
        host = SimHost(agent.key_id, spec["resource"], mem_gb=spec["mem_gb"], cpus=spec["cpus"])
        report = host.report(now, interval, with_hardware=now.minute < interval // 60 or agent.hardware_at is None)
        body = json.dumps(report, separators=(",", ":")).encode()
        secret = signing.derive_secret(agent.key_id, agent.salt)
        headers = {
            **signing.sign_headers(agent.key_id, secret, "POST", REPORT_PATH, body),
            "Content-Type": "application/json",
        }
        try:
            resp = session.post(server + REPORT_PATH, data=body, headers=headers, timeout=10)
            ok, failed = (ok + 1, failed) if resp.status_code == 200 else (ok, failed + 1)
            if resp.status_code != 200:
                log.warning("demo agent %s: HTTP %s %s", spec["resource"], resp.status_code, resp.text[:200])
        except requests.RequestException as exc:
            failed += 1
            log.warning("demo agent %s: %s", spec["resource"], exc)
    return {"ok": ok, "failed": failed}


def requeue_orphans(older_than: int | None = None) -> dict:
    """Rows waiting for a Celery message that will never come (the free Key Value keeps nothing
    across a restart): send it again. A duplicate is harmless, every runner claims under a lock."""
    from apps.configmgmt import runner as config_runner
    from apps.configmgmt.models import ConfigRun, RunStatus
    from apps.provision import runner as provision_runner
    from apps.provision.models import RequestStatus, VMRequest

    cutoff = timezone.now() - timedelta(seconds=older_than if older_than is not None else settings.DEMO_ORPHAN_SECONDS)
    jobs = list(Job.objects.filter(status=JobStatus.PENDING, created_at__lt=cutoff))
    for job in jobs:
        runner.enqueue(job)
    runs = list(ConfigRun.objects.filter(status=RunStatus.QUEUED, running=False, created_at__lt=cutoff))
    for run in runs:
        config_runner.enqueue(run)
    reqs = list(VMRequest.objects.filter(status=RequestStatus.PROVISIONING, running=False, created_at__lt=cutoff))
    for req in reqs:
        provision_runner.enqueue(req)
    return {"jobs": len(jobs), "config_runs": len(runs), "vm_requests": len(reqs)}


def heal_reason() -> str:
    """Why the demo can't be used as is anymore (empty = fine). Anyone can change its data; a few
    changes would leave every later visitor with an empty or stuck demo until the nightly reset."""
    from apps.accounts.models import User
    from apps.inventory.management.commands.seed_demo import DEMO_USERS

    for username, _name, role, _path, _desc in DEMO_USERS:
        user = User.objects.filter(username=username, is_active=True).first()
        if user is None or not user.role_bindings.filter(role__code=role).exists():
            return f"示範帳號 {username} 沒有 {role} 權限了"
    state = DemoState.get()
    keys = [a["key_id"] for a in state.sim_agents]
    alive = Agent.objects.filter(key_id__in=keys, revoked_at__isnull=True).count()
    if keys and alive < len(keys) // 2:
        return f"模擬 agent 只剩 {alive} 台"
    with connection.cursor() as cur:
        cur.execute("SELECT pg_database_size(current_database())")
        size_mb = cur.fetchone()[0] // 2**20
    if size_mb > settings.DEMO_MAX_DB_MB:
        return f"資料庫 {size_mb} MB，超過 {settings.DEMO_MAX_DB_MB} MB"
    return ""


def heal() -> dict:
    reason = heal_reason()
    if reason:
        log.warning("demo heal: %s → reset", reason)
        reset()
    return {"reset": bool(reason), "reason": reason}


def boot() -> dict:
    """On every worker start: recover what a dead container left behind, reset when stale or broken,
    report once."""
    from apps.configmgmt.runner import reap_stale as reap_config_runs
    from apps.provision.runner import reap_stale as reap_provisioning

    reaped = {"jobs": runner.reap_stale(), "vm_requests": reap_provisioning(), "config_runs": reap_config_runs()}
    state = DemoState.get()
    did_reset, reason = needs_reset(state), ""
    if did_reset:
        reset()
    else:
        reason = heal_reason()
        if reason:
            log.warning("demo boot: %s → reset", reason)
            reset()
            did_reset = True
    requeued = requeue_orphans(older_than=0)  # nothing from before this start has a message anymore
    return {"reaped": reaped, "requeued": requeued, "reset": did_reset, "reason": reason, "agents": tick()}
