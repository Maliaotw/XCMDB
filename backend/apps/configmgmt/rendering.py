"""Render a template version for one host, in a Jinja2 sandbox, before Ansible sees anything.

Why here and not in Ansible: Ansible templates run on the controller with lookups (`pipe`,
`file`, `env`…), so a template author could run commands on the XCMDB worker and read its
secrets. Rendered here with `SandboxedEnvironment`, a template can only use the variables it is
given; Ansible gets plain bytes (`copy src=`, which never templates) and validated values.
"""

from __future__ import annotations

import json
import os
import re
import resource
import select
import signal
import time
from dataclasses import dataclass, field

from jinja2 import StrictUndefined, TemplateError
from jinja2.sandbox import SandboxedEnvironment

from .models import TemplateKind

MAX_RENDERED_BYTES = 256 * 1024
MAX_VARS_BYTES = 64 * 1024

_env = SandboxedEnvironment(undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True)

USER_NAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
SHELLS = ("/bin/sh", "/bin/bash", "/bin/ash", "/sbin/nologin", "/usr/sbin/nologin", "/bin/false")
#: accounts a template must never touch (we SSH in as one of them)
PROTECTED_USERS = {"root", "sshd", "nobody", "daemon", "bin"}


class RenderError(Exception):
    """The template or its variables are wrong for this host: the host fails, nothing is sent."""


@dataclass
class HostContext:
    name: str
    address: str
    ip: str | None
    #: names from 公司 down to the host's own node, e.g. ["青石網路", "支付", "支付 API", "prod"]
    node_path: list[str] = field(default_factory=list)
    env: str | None = None


def merge(*layers: dict) -> dict:
    """Later layers win, key by key (top level only: a list or a dict is replaced, not merged)."""
    out: dict = {}
    for layer in layers:
        if layer:
            out.update(layer)
    return out


def render_file(content: str, variables: dict, host: HostContext, *, template_name: str, version: int) -> str:
    context = {
        **variables,
        "host": {
            "name": host.name,
            "address": host.address,
            "ip": host.ip,
            "node_path": host.node_path,
            "env": host.env,
        },
        "template_name": template_name,
        "version": version,
    }
    try:
        text = _env.from_string(content).render(context)
    except TemplateError as exc:  # includes SecurityError and undefined variables
        raise RenderError(f"模板錯誤：{exc}") from exc
    except Exception as exc:  # a filter blew up on a bad value
        raise RenderError(f"模板錯誤：{exc.__class__.__name__}: {exc}") from exc
    if len(text.encode()) > MAX_RENDERED_BYTES:
        raise RenderError(f"產生的檔案超過 {MAX_RENDERED_BYTES // 1024} KB")
    return text


def check_syntax(content: str) -> None:
    """For the editor: a template that can't even parse is refused at save time."""
    try:
        _env.parse(content)
    except TemplateError as exc:
        raise RenderError(f"Jinja2 語法錯誤：{exc}") from exc


def users_spec(variables: dict, protected: tuple[str, ...] = ()) -> list[dict]:
    """`users` → [{"name", "shell", "state"}]; anything that isn't plainly a Linux user is refused.
    `protected`: more accounts to leave alone, e.g. the one XCMDB itself logs in with on that host."""
    raw = variables.get("users")
    if not isinstance(raw, list) or not raw:
        raise RenderError('變數 users 要是一個清單，例如 [{"name": "deploy", "shell": "/bin/sh"}]')
    out, seen = [], set()
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise RenderError(f"users 第 {i} 筆要是物件")
        name = item.get("name")
        if not isinstance(name, str) or not USER_NAME.match(name):
            raise RenderError(f"users 第 {i} 筆的 name 不是合法的帳號名稱")
        if name in PROTECTED_USERS:
            raise RenderError(f"不能用模板管理系統帳號 {name}")
        if name in protected:
            raise RenderError(f"{name} 是 XCMDB 登入這台主機用的帳號，不能用模板改它")
        if name in seen:
            raise RenderError(f"users 裡 {name} 出現兩次")
        seen.add(name)
        shell = item.get("shell", "/bin/sh")
        if shell not in SHELLS:
            raise RenderError(f"{name} 的 shell 只能是 {', '.join(SHELLS)}")
        state = item.get("state", "present")
        if state not in ("present", "absent"):
            raise RenderError(f"{name} 的 state 只能是 present 或 absent")
        extra = set(item) - {"name", "shell", "state"}
        if extra:
            raise RenderError(f"{name} 有不認得的欄位：{', '.join(sorted(extra))}")
        out.append({"name": name, "shell": shell, "state": state})
    return out


def describe_users(spec: list[dict]) -> str:
    """What a users push intends, as the 'after' side of a diff."""
    lines = []
    for u in spec:
        verb = "存在" if u["state"] == "present" else "不存在"
        lines.append(f"{u['name']}: {verb}" + (f"（shell {u['shell']}）" if u["state"] == "present" else ""))
    return "\n".join(lines) + "\n"


def validate_defaults(kind: str, defaults) -> None:
    if not isinstance(defaults, dict):
        raise RenderError("預設變數要是 JSON 物件")
    if len(json.dumps(defaults, ensure_ascii=False).encode()) > MAX_VARS_BYTES:
        raise RenderError(f"變數超過 {MAX_VARS_BYTES // 1024} KB")
    if kind == TemplateKind.USERS and "users" in defaults:
        users_spec(defaults)


def dest_allowed(dest: str) -> bool:
    from django.conf import settings

    parts = dest.split("/")
    if ".." in parts or "." in parts:
        return False
    return any(dest.startswith(p) and len(dest) > len(p) for p in settings.CONFIG_DEST_PREFIXES)


def render_isolated(content: str, variables: dict, host: HostContext, *, template_name: str, version: int) -> str:
    """`render_file` in a forked child with a time and memory limit.

    The sandbox stops attribute tricks, not `{% for a in range(99999) %}{% for b in range(99999) %}`
    or `'x' * 10**9`. In a child those cost at most CONFIG_RENDER_TIMEOUT seconds and
    CONFIG_RENDER_MEMORY_MB of extra memory, and the worker carries on with the next host.
    """
    from django.conf import settings

    # Everything the child needs is imported before the fork: the worker has a heartbeat thread, and
    # a lock held by it at fork time would freeze the child (the timeout below would still end it).
    timeout = settings.CONFIG_RENDER_TIMEOUT
    memory = settings.CONFIG_RENDER_MEMORY_MB
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:  # child: render, write one JSON line, exit without running any parent cleanup
        code = 0
        try:
            os.close(r)
            try:
                with open("/proc/self/statm") as fh:
                    current = int(fh.read().split()[0]) * os.sysconf("SC_PAGE_SIZE")
                limit = current + memory * 1024 * 1024
                resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
            except (OSError, ValueError):
                pass
            try:
                out = {"ok": render_file(content, variables, host, template_name=template_name, version=version)}
            except RenderError as exc:
                out = {"error": str(exc)}
            except MemoryError:
                out = {"error": f"模板錯誤：渲染用掉超過 {memory} MB 記憶體"}
            data = json.dumps(out).encode()
            view = memoryview(data)
            while view:
                view = view[os.write(w, view) :]
        except BaseException:
            code = 1
        finally:
            os._exit(code)
    os.close(w)
    chunks, deadline = [], time.monotonic() + timeout
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                os.kill(pid, signal.SIGKILL)
                raise RenderError(f"模板錯誤：渲染超過 {timeout:g} 秒，已中止")
            ready, _, _ = select.select([r], [], [], left)
            if not ready:
                continue
            chunk = os.read(r, 65536)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        os.close(r)
        os.waitpid(pid, 0)
    try:
        out = json.loads(b"".join(chunks) or b"{}")
    except ValueError:
        out = {}
    if "ok" in out:
        return out["ok"]
    raise RenderError(out.get("error") or "模板錯誤：渲染程序異常結束（可能用掉太多記憶體）")
