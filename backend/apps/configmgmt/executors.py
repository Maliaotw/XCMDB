"""執行器介面：XCMDB 決定「哪些主機、寫什麼」，執行器只負責送過去並回報每台的結果.

`AnsibleExecutor` runs a playbook XCMDB generates (never one a user wrote) through
ansible-runner over SSH. `SimExecutor` keeps files in memory, for tests and for a public demo
without containers. A SaltStack or Nornir executor would implement the same `execute()`.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import shutil
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass

from django.conf import settings

log = logging.getLogger(__name__)


@dataclass
class HostTarget:
    key: str  # inventory name, e.g. "h42" (never a user-controlled string)
    name: str
    address: str
    port: int
    user: str
    content: str | None = None  # file kind: the rendered file
    users: list[dict] | None = None  # users kind: validated accounts


@dataclass
class Plan:
    kind: str  # "file" | "users"
    check: bool  # dry-run
    hosts: list[HostTarget]
    dest: str = ""
    mode: str = "0644"
    validate: str | None = None  # command with %s, from models.VALIDATE_COMMANDS only


@dataclass
class HostResult:
    key: str
    status: str  # "ok" | "changed" | "failed" | "unreachable"
    diff: str = ""
    message: str = ""


@dataclass
class Hooks:
    on_host: Callable[[HostResult], None]
    on_log: Callable[[str], None] = lambda _msg: None
    #: asked between events; True stops the run (the host results so far stay)
    should_stop: Callable[[], bool] = lambda: False
    started: Callable[[str], None] = lambda _key: None


class ExecutorError(Exception):
    """The executor itself could not run (no key, no ansible…): every host fails with this reason."""


def unified(before: str, after: str, path: str) -> str:
    return "".join(
        difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True), f"a{path}", f"b{path}")
    )


# ---------------------------------------------------------------------------------- simulator
class SimExecutor:
    """In-memory hosts: `FILES[(address, path)] = content`, `USERS[address] = {name: shell}`.
    An address in `DOWN` is unreachable. Same results as Ansible for the same inputs."""

    name = "sim"
    FILES: dict[tuple[str, str], str] = {}
    USERS: dict[str, dict[str, str]] = {}
    DOWN: set[str] = set()
    lock = threading.Lock()

    @classmethod
    def reset(cls):
        cls.FILES, cls.USERS, cls.DOWN = {}, {}, set()

    def execute(self, plan: Plan, hooks: Hooks) -> None:
        for h in plan.hosts:
            if hooks.should_stop():
                return
            hooks.started(h.key)
            with self.lock:
                hooks.on_host(self._one(plan, h))

    def _one(self, plan: Plan, h: HostTarget) -> HostResult:
        if h.address in self.DOWN:
            return HostResult(h.key, "unreachable", message=f"連不上 {h.address}:{h.port}（模擬主機關機）")
        if plan.kind == "file":
            before = self.FILES.get((h.address, plan.dest), "")
            after = h.content or ""
            if before == after:
                return HostResult(h.key, "ok")
            if plan.validate and "sshd" in plan.validate and "PermitRootLogin maybe" in after:
                return HostResult(h.key, "failed", message="寫入前檢查失敗：sshd -t 不接受這份設定")
            if not plan.check:
                self.FILES[(h.address, plan.dest)] = after
            return HostResult(h.key, "changed", diff=unified(before, after, plan.dest))
        accounts = self.USERS.setdefault(h.address, {}) if not plan.check else dict(self.USERS.get(h.address, {}))
        changed = []
        for u in h.users or []:
            have = accounts.get(u["name"])
            if u["state"] == "present" and have != u["shell"]:
                changed.append(f"{u['name']}: {'新增' if have is None else '改 shell'}")
                accounts[u["name"]] = u["shell"]
            elif u["state"] == "absent" and have is not None:
                changed.append(f"{u['name']}: 刪除")
                accounts.pop(u["name"])
        if changed:
            return HostResult(h.key, "changed", diff="\n".join(changed) + "\n")
        return HostResult(h.key, "ok")


# ---------------------------------------------------------------------------------- ansible
class AnsibleExecutor:
    """ansible-runner → ansible-playbook over SSH. Host results stream in as Ansible reports them."""

    name = "ansible"

    def _key_file(self) -> str:
        path = settings.CONFIG_SSH_KEY_FILE
        if not path or not os.path.isfile(path):
            raise ExecutorError(f"找不到下發用的 SSH 金鑰（CONFIG_SSH_KEY_FILE={path or '未設定'}）")
        return path

    def _playbook(self, plan: Plan, files_dir: str) -> list[dict]:
        if plan.kind == "file":
            copy = {
                # copy with `src` never templates the file: what XCMDB rendered is exactly what lands
                "src": os.path.join(files_dir, "{{ inventory_hostname }}"),
                "dest": plan.dest,
                "mode": plan.mode,
                "owner": "root",
                "group": "root",
            }
            if plan.validate:
                copy["validate"] = plan.validate
            task = {"name": "xcmdb-file", "ansible.builtin.copy": copy}
        else:
            task = {
                "name": "xcmdb-users",
                "ansible.builtin.user": {
                    "name": "{{ item.name }}",
                    "shell": "{{ item.shell }}",
                    "state": "{{ item.state }}",
                },
                # values were validated against strict patterns (no braces), so templating them is inert
                "loop": "{{ xcmdb_users }}",
                "loop_control": {"label": "{{ item.name }}"},
            }
        return [{"name": "xcmdb", "hosts": "all", "gather_facts": False, "tasks": [task]}]

    def _inventory(self, plan: Plan, key_file: str) -> dict:
        hosts = {}
        for h in plan.hosts:
            entry = {
                "ansible_host": h.address,
                "ansible_port": h.port,
                "ansible_user": h.user,
                "ansible_ssh_private_key_file": key_file,
            }
            if plan.kind == "users":
                entry["xcmdb_users"] = h.users or []
            hosts[h.key] = entry
        return {"all": {"hosts": hosts}}

    def execute(self, plan: Plan, hooks: Hooks) -> None:
        import ansible_runner

        key_file = self._key_file()
        workdir = tempfile.mkdtemp(prefix="xcmdb-run-")
        try:
            files_dir = os.path.join(workdir, "rendered")
            os.makedirs(files_dir, mode=0o700)
            for h in plan.hosts:
                if plan.kind == "file":
                    with open(os.path.join(files_dir, h.key), "w", encoding="utf-8") as fh:
                        fh.write(h.content or "")
            by_key = {h.key: h for h in plan.hosts}
            seen: dict[str, HostResult] = {}
            item_lines: dict[str, list[str]] = {}

            def handler(event: dict) -> bool:
                kind = event.get("event", "")
                data = event.get("event_data") or {}
                key = data.get("host")
                if key not in by_key:
                    if kind == "verbose" and event.get("stdout"):
                        hooks.on_log(event["stdout"][:500])
                    return True
                res = data.get("res") or {}
                if kind == "runner_on_start":
                    hooks.started(key)
                elif kind in ("runner_item_on_ok", "runner_item_on_failed"):
                    item = (res.get("item") or {}).get("name", "?")
                    if kind == "runner_item_on_failed":
                        item_lines.setdefault(key, []).append(f"{item}: 失敗（{_msg(res)}）")
                    elif res.get("changed"):
                        verb = {"absent": "刪除"}.get(res.get("state"), "新增或更新")
                        item_lines.setdefault(key, []).append(f"{item}: {verb}")
                elif kind == "runner_on_ok":
                    changed = bool(res.get("changed"))
                    diff = _diff_text(res.get("diff"), plan.dest) if plan.kind == "file" else ""
                    if plan.kind == "users":
                        diff = "\n".join(item_lines.get(key, [])) + ("\n" if item_lines.get(key) else "")
                    seen[key] = HostResult(key, "changed" if changed else "ok", diff=diff)
                    hooks.on_host(seen[key])
                elif kind == "runner_on_failed" and not data.get("ignore_errors"):
                    msg = _msg(res)
                    if plan.kind == "users" and item_lines.get(key):
                        msg = "；".join(item_lines[key])
                    seen[key] = HostResult(key, "failed", message=msg)
                    hooks.on_host(seen[key])
                elif kind == "runner_on_unreachable":
                    seen[key] = HostResult(key, "unreachable", message=_msg(res))
                    hooks.on_host(seen[key])
                return True

            envvars = {
                "ANSIBLE_HOST_KEY_CHECKING": str(settings.CONFIG_SSH_HOST_KEY_CHECKING),
                "ANSIBLE_PYTHON_INTERPRETER": "auto_silent",
                "ANSIBLE_TIMEOUT": str(settings.CONFIG_SSH_CONNECT_TIMEOUT),
                "ANSIBLE_RETRY_FILES_ENABLED": "False",
                # no sftp/scp needed on either side; one SSH session per module
                "ANSIBLE_SSH_TRANSFER_METHOD": "piped",
                "ANSIBLE_PIPELINING": "True",
                "ANSIBLE_FORKS": str(settings.CONFIG_FORKS),
                "ANSIBLE_LOCAL_TEMP": os.path.join(workdir, "tmp"),
                "ANSIBLE_NOCOLOR": "True",
                "ANSIBLE_DEPRECATION_WARNINGS": "False",
                "ANSIBLE_SSH_ARGS": "-o ControlMaster=no -o UserKnownHostsFile=/dev/null"
                if not settings.CONFIG_SSH_HOST_KEY_CHECKING
                else "-o ControlMaster=no",
            }
            hooks.on_log(
                f"ansible-runner：{len(plan.hosts)} 台，{'dry-run（--check --diff）' if plan.check else '正式（--diff）'}"
            )
            result = ansible_runner.run(
                private_data_dir=workdir,
                playbook=self._playbook(plan, files_dir),
                inventory=self._inventory(plan, key_file),
                cmdline="--check --diff" if plan.check else "--diff",
                envvars=envvars,
                event_handler=handler,
                cancel_callback=hooks.should_stop,
                quiet=True,
                timeout=settings.CONFIG_RUN_TIMEOUT,
                settings={"suppress_ansible_output": True, "suppress_output_file": True},
            )
            hooks.on_log(f"ansible-playbook 結束：{result.status}（rc={result.rc}）")
            if result.status in ("timeout", "canceled"):
                why = "超過時間限制" if result.status == "timeout" else "被取消"
                for h in plan.hosts:
                    if h.key not in seen:
                        hooks.on_host(HostResult(h.key, "failed", message=f"沒有結果：任務{why}"))
                return
            for h in plan.hosts:
                if h.key not in seen:
                    hooks.on_host(HostResult(h.key, "failed", message=f"Ansible 沒有回報這台（{result.status}）"))
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


def _msg(res: dict) -> str:
    msg = res.get("msg") or res.get("stderr") or res.get("module_stderr") or ""
    if not isinstance(msg, str):
        msg = json.dumps(msg, ensure_ascii=False)
    return msg.strip()[:2000] or "失敗（Ansible 沒有給原因）"


def _diff_text(diff, dest: str) -> str:
    entries = diff if isinstance(diff, list) else [diff] if isinstance(diff, dict) else []
    out = []
    for d in entries:
        before, after = d.get("before"), d.get("after")
        if isinstance(before, str) or isinstance(after, str):
            out.append(
                unified(before if isinstance(before, str) else "", after if isinstance(after, str) else "", dest)
            )
    return "".join(out)


EXECUTORS = {"ansible": AnsibleExecutor, "sim": SimExecutor}


def get_executor(name: str | None = None):
    name = name or settings.CONFIG_EXECUTOR
    try:
        return EXECUTORS[name]()
    except KeyError as exc:
        raise ExecutorError(f"不認得的執行器：{name}") from exc
