"""納管狀態與負載紀錄.

- 已納管 (managed): the agent reported within the lost threshold.
- 失聯 (lost): an agent exists but hasn't reported for longer than the threshold.
- 未納管 (unmanaged): no active agent, or a key was issued but the agent never reported
  (only vCenter / cloud / 人工 know about the host).

The threshold is max(AGENT_LOST_SECONDS, 2 × the agent's own interval), capped at
AGENT_LOST_MAX_SECONDS: an agent that reports every 5 minutes (the public demo) isn't marked lost
between two reports, and an agent can't claim a huge interval to stay 已納管 for hours after it died.
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import DurationField, ExpressionWrapper, F, Value
from django.db.models.functions import Greatest, Least
from django.utils import timezone

from apps.inventory.models import ManagedState, Resource

from .models import Agent, AgentNonce, LoadSample


def lost_after(interval: int) -> timedelta:
    window = min(2 * int(interval or 0), settings.AGENT_LOST_MAX_SECONDS)
    return timedelta(seconds=max(settings.AGENT_LOST_SECONDS, window))


def state_of(agent: Agent | None, now=None) -> str:
    if agent is None or agent.revoked_at is not None:
        return ManagedState.UNMANAGED
    now = now or timezone.now()
    if agent.last_seen_at is None:
        return ManagedState.UNMANAGED  # key issued, agent never reported: not installed yet
    if now - agent.last_seen_at > lost_after(agent.interval):
        return ManagedState.LOST
    return ManagedState.MANAGED


def _set_state(resource_ids, state: str) -> int:
    return Resource.objects.filter(pk__in=resource_ids).exclude(managed_state=state).update(managed_state=state)


class AgentGone(Exception):
    """The key was revoked or rotated while this report was in flight."""


@transaction.atomic
def record_report(agent: Agent, data: dict, now=None) -> LoadSample:
    """Lock the agent row and check its key again: a revoke or re-register that happened after the
    signature was checked must win (otherwise an in-flight report would leave the host 已納管)."""
    now = now or timezone.now()
    fresh = Agent.objects.select_for_update().filter(pk=agent.pk).first()
    if fresh is None or fresh.revoked_at is not None or fresh.key_id != agent.key_id:
        raise AgentGone
    agent = fresh
    load = data["load"]
    snapshot = dict(agent.snapshot or {})
    snapshot.update(
        {
            "load": load,
            "processes": data.get("processes", []),
            "listening": data.get("listening", []),
            "reported_at": now.isoformat(),
        }
    )
    fields = ["snapshot", "last_seen_at", "hostname", "agent_version", "interval"]
    if data.get("hardware"):
        snapshot["hardware"] = data["hardware"]
        agent.hardware_at = now
        fields.append("hardware_at")
    if data.get("boot_time"):
        snapshot["boot_time"] = data["boot_time"]
    agent.snapshot = snapshot
    agent.last_seen_at = now
    agent.hostname = data.get("hostname", "")[:128]
    agent.agent_version = data.get("agent_version", "")[:32]
    agent.interval = data.get("interval") or agent.interval
    agent.save(update_fields=fields)
    _set_state([agent.resource_id], ManagedState.MANAGED)
    return LoadSample.objects.create(
        agent=agent,
        at=now,
        cpu_percent=load["cpu_percent"],
        load1=load["load1"],
        load5=load["load5"],
        load15=load["load15"],
        mem_percent=load["mem_percent"],
        mem_used=load["mem_used"],
        mem_total=load["mem_total"],
        disk_percent=load.get("disk_percent"),
        net_rx_bps=load.get("net_rx_bps"),
        net_tx_bps=load.get("net_tx_bps"),
        process_count=load.get("process_count"),
    )


def mark_lost(now=None) -> int:
    """Hosts whose active agent is past its threshold → 失聯; hosts with no active agent → 未納管.

    One conditional UPDATE each, so a report that lands while the sweep runs can't be overwritten
    with a 失聯 computed from the row as it was before the report."""
    now = now or timezone.now()
    threshold = ExpressionWrapper(
        Greatest(
            Value(settings.AGENT_LOST_SECONDS),
            Least(F("agent__interval") * 2, Value(settings.AGENT_LOST_MAX_SECONDS)),
        )
        * Value(timedelta(seconds=1)),
        output_field=DurationField(),
    )
    lost = (
        Resource.objects.filter(agent__revoked_at=None, agent__last_seen_at__isnull=False)
        .exclude(managed_state=ManagedState.LOST)
        .alias(threshold=threshold)
        .filter(agent__last_seen_at__lt=Value(now) - F("threshold"))
        .update(managed_state=ManagedState.LOST)
    )
    # Safety net: a host left 已納管 / 失聯 without an active agent (a revoke racing a report).
    orphaned = (
        Resource.objects.exclude(managed_state=ManagedState.UNMANAGED)
        .exclude(agent__revoked_at=None, agent__last_seen_at__isnull=False)
        .update(managed_state=ManagedState.UNMANAGED)
    )
    return lost + orphaned


@transaction.atomic
def revoke(agent: Agent, now=None) -> None:
    Agent.objects.select_for_update().filter(pk=agent.pk).update(revoked_at=now or timezone.now())
    agent.revoked_at = now or timezone.now()
    _set_state([agent.resource_id], ManagedState.UNMANAGED)


def purge(now=None) -> dict:
    """Load samples older than AGENT_HISTORY_DAYS and nonces past any possible replay window."""
    now = now or timezone.now()
    samples, _ = LoadSample.objects.filter(at__lt=now - timedelta(days=settings.AGENT_HISTORY_DAYS)).delete()
    nonces, _ = AgentNonce.objects.filter(
        created_at__lt=now - timedelta(seconds=2 * settings.AGENT_MAX_SKEW_SECONDS + 60)
    ).delete()
    return {"samples": samples, "nonces": nonces}
