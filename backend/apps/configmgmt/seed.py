"""示範資料：5 台假主機（compose 裡的 sshd 容器）、3 個內建模板、幾筆變數覆蓋."""

from __future__ import annotations

import os

NGINX_V1 = """# 由 XCMDB 下發：{{ template_name }} v{{ version }}（{{ host.node_path | join(' / ') }}），請勿手動修改
upstream app {
{%- for port in upstream_ports %}
    server 127.0.0.1:{{ port }};
{%- endfor %}
}

server {
    listen {{ listen_port }};
    server_name {{ server_name | default(host.name) }};
    client_max_body_size {{ client_max_body_size }};

    location / {
        proxy_pass http://app;
    }
}
"""

NGINX_V2 = NGINX_V1.replace(
    "    client_max_body_size {{ client_max_body_size }};\n",
    "    client_max_body_size {{ client_max_body_size }};\n    gzip {{ 'on' if gzip else 'off' }};\n",
)

SSHD = """# 由 XCMDB 下發：{{ template_name }} v{{ version }}，請勿手動修改
PermitRootLogin {{ permit_root_login }}
PasswordAuthentication no
MaxAuthTries {{ max_auth_tries }}
ClientAliveInterval {{ client_alive_interval }}
"""

NGINX_DEFAULTS = {"listen_port": 80, "upstream_ports": [8000], "client_max_body_size": "10m"}

#: (name, env, display IP); the address XCMDB connects to comes from SIM_FAKEHOSTS
FAKE_HOSTS = [
    ("pay-api-prod-web-01", "prod", "10.88.0.11"),
    ("pay-api-prod-web-02", "prod", "10.88.0.12"),
    ("pay-api-prod-web-03", "prod", "10.88.0.13"),
    ("pay-api-staging-web-01", "staging", "10.88.0.21"),
    ("pay-api-staging-web-02", "staging", "10.88.0.22"),
]


def fake_host_addresses() -> list[tuple[str, int]]:
    """SIM_FAKEHOSTS="fakehost-1,fakehost-2:2222,…" (compose service names by default)."""
    raw = os.environ.get("SIM_FAKEHOSTS", ",".join(f"fakehost-{i}" for i in range(1, 6)))
    out = []
    for item in raw.split(","):
        host, _, port = item.strip().partition(":")
        out.append((host, int(port or 22)))
    return out


def seed(env_nodes: dict, owner=None, admin=None) -> dict:
    from apps.virtualization.models import VirtualMachine

    from .models import ConfigTemplate, HostAccess, TemplateKind, TemplateVars, TemplateVersion, Validator

    hosts = []
    for (name, env, ip), (address, port) in zip(FAKE_HOSTS, fake_host_addresses(), strict=False):
        vm = VirtualMachine.objects.create(
            name=name,
            uuid=f"fakehost-{name}",
            ip=ip,
            cpu=2,
            memory_gb=2,
            disk_gb=20,
            os="Alpine Linux（假主機容器）",
            node=env_nodes[("pay-api", env)],
            owner=owner,
            tags={"business": "pay", "service": "pay-api", "env": env, "role": "web"},
            remark="配置下發的假主機：compose 裡的 sshd 容器，Ansible 真的用 SSH 連它",
        )
        HostAccess.objects.create(resource=vm, address=address, port=port, user="root")
        hosts.append(vm)

    nginx = ConfigTemplate.objects.create(
        name="nginx 站台設定",
        code="nginx-site",
        kind=TemplateKind.FILE,
        description="反向代理到應用程式；upstream 埠和上傳大小依業務線、環境覆蓋。",
    )
    TemplateVersion.objects.create(
        template=nginx,
        number=1,
        content=NGINX_V1,
        dest="/etc/nginx/http.d/xcmdb-app.conf",
        defaults=NGINX_DEFAULTS,
        note="第一版",
        created_by=admin,
    )
    TemplateVersion.objects.create(
        template=nginx,
        number=2,
        content=NGINX_V2,
        dest="/etc/nginx/http.d/xcmdb-app.conf",
        defaults={**NGINX_DEFAULTS, "gzip": True},
        note="加上 gzip",
        created_by=admin,
    )
    sshd = ConfigTemplate.objects.create(
        name="sshd 安全設定",
        code="sshd-hardening",
        kind=TemplateKind.FILE,
        description="寫進 sshd_config.d；寫入前先用 sshd -t 檢查，設定錯了不會蓋掉主機上的檔案。",
    )
    TemplateVersion.objects.create(
        template=sshd,
        number=1,
        content=SSHD,
        dest="/etc/ssh/sshd_config.d/50-xcmdb.conf",
        mode="0600",
        validate=Validator.SSHD,
        defaults={"permit_root_login": "prohibit-password", "max_auth_tries": 3, "client_alive_interval": 300},
        note="第一版",
        created_by=admin,
    )
    users = ConfigTemplate.objects.create(
        name="系統使用者",
        code="system-users",
        kind=TemplateKind.USERS,
        description="每台主機上該有的帳號；業務線可以加自己的。",
    )
    TemplateVersion.objects.create(
        template=users,
        number=1,
        defaults={
            "users": [
                {"name": "deploy", "shell": "/bin/sh"},
                {"name": "monitor", "shell": "/sbin/nologin"},
            ]
        },
        note="第一版",
        created_by=admin,
    )
    pay = env_nodes[("pay-api", "prod")].parent.parent
    TemplateVars.objects.create(template=nginx, node=pay, values={"client_max_body_size": "20m"})
    TemplateVars.objects.create(
        template=nginx, node=env_nodes[("pay-api", "prod")], values={"upstream_ports": [8000, 8001]}
    )
    TemplateVars.objects.create(template=nginx, resource=hosts[2], values={"server_name": "pay-api.qingshi.example"})
    return {"hosts": len(hosts), "templates": ConfigTemplate.objects.count()}


def wipe() -> None:
    from .models import ConfigRun, ConfigTemplate, HostAccess, TemplateVars, TemplateVersion

    ConfigRun.objects.all().delete()
    TemplateVars.objects.all().delete()
    TemplateVersion.objects.all().delete()
    ConfigTemplate.objects.all().delete()
    HostAccess.objects.all().delete()
