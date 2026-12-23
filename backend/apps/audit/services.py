"""Writing audit rows. Views call `record(...)`; generic CRUD goes through `ScopedViewSetMixin`."""

from __future__ import annotations

import datetime
import decimal
import ipaddress

from django.db import models

from .models import AuditAction, AuditLog

#: fields never worth a diff line (they change on every save or say nothing to a person)
SKIP_FIELDS = {"id", "created_at", "updated_at", "last_seen_at", "path", "depth", "kind", "resource_ptr", "password"}


def _client_ip(request) -> str | None:
    if request is None:
        return None
    from rest_framework.throttling import BaseThrottle

    ident = BaseThrottle().get_ident(request)
    try:
        ipaddress.ip_address(ident)
    except ValueError:
        return None
    return ident


def _display(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (datetime.date, datetime.datetime, decimal.Decimal)):
        return str(value)
    if isinstance(value, (dict, list)):
        import json

        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def snapshot(obj) -> dict[str, dict]:
    """field name → {"label", "value", "node_id"?} for the concrete, person-meaningful fields."""
    out: dict[str, dict] = {}
    for f in obj._meta.concrete_fields:
        if f.name in SKIP_FIELDS or f.name.endswith("_ptr") or not f.editable:
            continue
        entry: dict = {"label": str(f.verbose_name)}
        if isinstance(f, models.ForeignKey):
            related = getattr(obj, f.name, None)
            entry["value"] = _display(related)
            if f.related_model._meta.label == "org.BusinessNode":
                entry["node_id"] = getattr(obj, f.attname)
                entry["value"] = related.full_name() if related is not None else None
        else:
            raw = getattr(obj, f.attname)
            if f.choices and raw not in (None, ""):
                raw = dict(f.flatchoices).get(raw, raw)
            entry["value"] = _display(raw)
        out[f.name] = entry
    return out


def diff(before: dict[str, dict], after: dict[str, dict]) -> list[dict]:
    changes = []
    for name, new in after.items():
        old = before.get(name, {"value": None})
        if old.get("value") != new.get("value"):
            line = {"field": name, "label": new["label"], "old": old.get("value"), "new": new.get("value")}
            if "node_id" in new:
                line["old_node_id"] = old.get("node_id")
                line["node_id"] = new.get("node_id")
            changes.append(line)
    return changes


def created(after: dict[str, dict]) -> list[dict]:
    return [line for line in diff({}, after) if line["new"] is not None]


def record(
    request,
    action: str,
    *,
    target_type: str,
    target_id="",
    target_name: str = "",
    node=None,
    prev_node=None,
    changes: list | None = None,
    actor=None,
    system: bool = False,
) -> AuditLog:
    """`node=None` means platform-level (機房、角色…): only someone bound on the 公司 node sees it."""
    user = None if system else actor if actor is not None else getattr(request, "user", None)
    if user is not None and not getattr(user, "is_authenticated", False):
        user = None
    via = ""
    if request is not None and user is not None:
        via = "token" if getattr(user, "_xcmdb_token", None) is not None else "web"
    return AuditLog.objects.create(
        actor=user,
        actor_name=(user.display_name or user.username) if user is not None else ("系統" if system else ""),
        action=action,
        target_type=target_type[:32],
        target_id=str(target_id or "")[:64],
        target_name=str(target_name or "")[:200],
        node_path=node.path if node is not None else "",
        node_name=node.full_name() if node is not None else "",
        prev_node_path=getattr(prev_node, "path", "") or "",
        changes=_clip(changes or []),
        ip=_client_ip(request),
        via=via,
    )


#: an audit row is forever (append-only), so a huge field value is kept as its first part
CHANGE_VALUE_MAX = 2000


def _clip(changes: list) -> list:
    out = []
    for c in changes:
        if isinstance(c, dict):
            c = {
                k: (
                    v[:CHANGE_VALUE_MAX] + f"…（共 {len(v)} 字）"
                    if isinstance(v, str) and len(v) > CHANGE_VALUE_MAX
                    else v
                )
                for k, v in c.items()
            }
        out.append(c)
    return out


def target_type_of(obj) -> str:
    return obj._meta.model_name


__all__ = ["AuditAction", "record", "snapshot", "diff", "created", "target_type_of"]
