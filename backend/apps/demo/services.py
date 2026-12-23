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
from django.utils import timezone

from apps.agents import signing
from apps.agents.models import Agent
from apps.agents.seed import _spec
from apps.agents.sim import SimHost
from apps.collect import runner
from apps.collect.models import CollectSource, Job, JobTrigger
from apps.inventory.models import ManagedState

from .models import DemoState

log = logging.getLogger(__name__)
REPORT_PATH = "/api/v1/agent/report"


def needs_reset(state: DemoState, now=None) -> bool:
    now = now or timezone.now()
    return state.last_reset_at is None or state.last_reset_at <= now - timedelta(hours=settings.DEMO_RESET_HOURS)


def reset() -> dict:
    """Fresh 青石網路: seed, one baseline collection per source, the simulator's agent list."""
    out = io.StringIO()
    call_command("seed_demo", reset=True, stdout=out)
    DemoState.objects.filter(pk=1).update(sim_hosts={})  # the config hosts start empty, like new machines
    baseline = collect_baseline()
    baseline["config"] = push_baseline_config()
    sim = [
        {"key_id": a.key_id, "resource": a.resource.name, "mem_gb": mem, "cpus": cpu}
        for a in Agent.objects.select_related("resource").exclude(resource__managed_state=ManagedState.LOST)
        for mem, cpu in [_spec(a.resource)]
    ]
    state = DemoState.get()
    state.last_reset_at, state.sim_agents = timezone.now(), sim
    state.save()
    log.info("demo reset: %s; baseline %s; %d simulated agents", out.getvalue().strip(), baseline, len(sim))
    return {"baseline": baseline, "sim_agents": len(sim)}


def collect_baseline() -> dict:
    """Run every source once, in this process, so the visitor's 立即採集 has a diff to show."""
    stats = {}
    for source in CollectSource.objects.filter(enabled=True).order_by("kind"):
        job = Job.objects.create(source=source, trigger=JobTrigger.SCHEDULE, log=runner._line("建立任務（demo 重置）"))
        runner.run_job(job.pk)
        job.refresh_from_db()
        stats[source.kind] = job.status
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


def boot() -> dict:
    """On every worker start: recover what a dead container left behind, reset when stale, report once."""
    from apps.configmgmt.runner import reap_stale as reap_config_runs
    from apps.provision.runner import reap_stale as reap_provisioning

    reaped = {"jobs": runner.reap_stale(), "vm_requests": reap_provisioning(), "config_runs": reap_config_runs()}
    state = DemoState.get()
    did_reset = needs_reset(state)
    if did_reset:
        reset()
    return {"reaped": reaped, "reset": did_reset, "agents": tick()}
