"""種子資料：虛構公司「青石網路」. Deterministic (fixed random seed) so screenshots and tests agree.

python manage.py seed_demo            # only if the database has no resources yet
python manage.py seed_demo --reset    # wipe demo data and rebuild
"""

import os
import random
from datetime import date, timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.assets.models import IDC, Device, DeviceKind, Rack
from apps.cloud.models import VPC, CloudAccount, CloudDatabase, CloudInstance, CloudRegion, Provider
from apps.collect.models import AttributionRule, CollectSource, RuleMatch, SourceKind
from apps.inventory.models import Resource, Status
from apps.org.models import BusinessNode, NodeKind
from apps.rbac.models import Role, RoleBinding
from apps.rbac.services import sync_registry
from apps.virtualization.models import Cluster, Hypervisor, PowerState, VCenter, VirtualMachine

LINES = [
    ("member", "會員", [("member-api", "會員 API"), ("member-admin", "會員後台"), ("sso", "登入服務")]),
    ("pay", "支付", [("pay-api", "支付 API"), ("settle", "清結算"), ("risk", "風控")]),
    ("content", "內容", [("content-api", "內容 API"), ("reco", "推薦")]),
    ("data", "數據", [("dwh", "數據倉儲"), ("report", "報表")]),
    ("it", "內部 IT", [("dc-net", "機房網路"), ("virt", "虛擬化平台")]),
]
ENVS = [("prod", "prod"), ("staging", "staging")]
BUSINESS_SERVICES = [s for code, _, services in LINES if code != "it" for s, _ in services]

IDCS = [
    ("tpe-nh", "台北內湖", "台北市內湖區（虛構）", 5),
    ("ntpc-bq", "新北板橋", "新北市板橋區（虛構）", 4),
    ("txg", "台中", "台中市西屯區（虛構）", 3),
]

OWNERS = [
    ("amy.chen", "陳怡君"),
    ("kevin.lin", "林家豪"),
    ("grace.wu", "吳雅婷"),
    ("jason.huang", "黃志明"),
    ("iris.tsai", "蔡佩珊"),
]

DEMO_USERS = [
    # username, display name, role code, node path (codes), description
    ("admin", "示範管理員", "admin", [], "公司節點的管理員：看得到全部，含未歸屬"),
    ("ops", "示範維運（支付）", "ops", ["pay"], "只在「支付」業務線有維運權限"),
    ("viewer", "示範稽核", "viewer", [], "全公司唯讀"),
]

UNASSIGNED_RATIO = 0.08


class Command(BaseCommand):
    help = "建立「青石網路」示範資料（業務線樹、機房、機櫃、設備、vCenter、VM、AWS、阿里雲、示範帳號）"

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="先清掉現有資料")
        parser.add_argument("--seed", type=int, default=20261223)

    def handle(self, *args, **opts):
        has_data = Resource.objects.exists() or BusinessNode.objects.exists() or IDC.objects.exists()
        if has_data and not opts["reset"]:
            self.stdout.write("已經有資料，略過（要重建請加 --reset）")
            return
        self.rng = random.Random(opts["seed"])
        with transaction.atomic():
            if opts["reset"]:
                self._wipe()
            sync_registry()
            self._users()
            self._tree()
            self._bindings()
            self._idc()
            self._virtualization()
            self._cloud()
            self._collect()
            self._requests()
            self._config()
            self._links()
            self._agents()
        self._report()

    # ------------------------------------------------------------------ helpers
    def _wipe(self):
        from apps.agents.seed import wipe as wipe_agents
        from apps.approvals.models import ApprovalRequest
        from apps.configmgmt.seed import wipe as wipe_config
        from apps.provision.models import VMRequest
        from apps.topology.models import Link

        wipe_agents()
        Link.objects.all().delete()
        wipe_config()
        VMRequest.objects.all().delete()
        ApprovalRequest.objects.all().delete()
        AttributionRule.objects.all().delete()
        CollectSource.objects.all().delete()  # jobs and change records go with it
        RoleBinding.objects.all().delete()
        VirtualMachine.objects.all().delete()
        Hypervisor.objects.all().delete()
        Cluster.objects.all().delete()
        VCenter.objects.all().delete()
        CloudInstance.objects.all().delete()
        CloudDatabase.objects.all().delete()
        VPC.objects.all().delete()
        CloudRegion.objects.all().delete()
        CloudAccount.objects.all().delete()
        Device.objects.all().delete()
        Rack.objects.all().delete()
        IDC.objects.all().delete()
        Resource.objects.all().delete()
        for depth in range(3, -1, -1):
            BusinessNode.objects.filter(depth=depth).delete()
        User.objects.filter(username__in=[u for u, *_ in DEMO_USERS] + [u for u, _ in OWNERS]).delete()

    def _pick_env(self, service_codes=None):
        """Random env node for a business resource, or None for 未歸屬."""
        if self.rng.random() < UNASSIGNED_RATIO:
            return None
        svc = self.rng.choice(service_codes or BUSINESS_SERVICES)
        env = "prod" if self.rng.random() < 0.7 else "staging"
        return self.env_nodes[(svc, env)]

    def _owner(self):
        return self.rng.choice(self.owners)

    def _tags_for(self, node):
        if node is None:
            return {}
        svc = node.parent
        return {"business": svc.parent.code, "service": svc.code, "env": node.code}

    # ------------------------------------------------------------------ steps
    def _users(self):
        password = settings.DEMO_PASSWORD
        self.demo_users = {}
        for username, name, *_ in DEMO_USERS:
            user, _ = User.objects.get_or_create(username=username, defaults={"display_name": name})
            user.display_name = name
            user.set_password(password)
            user.save()
            self.demo_users[username] = user
        self.owners = []
        for username, name in OWNERS:
            user, _ = User.objects.get_or_create(username=username, defaults={"display_name": name})
            user.set_unusable_password()
            user.save()
            self.owners.append(user)

    def _tree(self):
        self.root = BusinessNode.objects.create(name="青石網路", code="qingshi", kind=NodeKind.COMPANY)
        self.lines = {}
        self.services = {}
        self.env_nodes = {}
        for i, (code, name, services) in enumerate(LINES):
            line = BusinessNode.objects.create(
                name=name, code=code, kind=NodeKind.LINE, parent=self.root, sort=i, owner=self.rng.choice(self.owners)
            )
            self.lines[code] = line
            for j, (scode, sname) in enumerate(services):
                svc = BusinessNode.objects.create(name=sname, code=scode, kind=NodeKind.SERVICE, parent=line, sort=j)
                self.services[scode] = svc
                for k, (ecode, ename) in enumerate(ENVS):
                    self.env_nodes[(scode, ecode)] = BusinessNode.objects.create(
                        name=ename, code=ecode, kind=NodeKind.ENV, parent=svc, sort=k
                    )

    def _bindings(self):
        roles = {r.code: r for r in Role.objects.all()}
        for username, _, role, node_codes, _ in DEMO_USERS:
            node = self.root
            for c in node_codes:
                node = node.children.get(code=c)
            RoleBinding.objects.create(user=self.demo_users[username], role=roles[role], node=node)

    def _idc(self):
        rng = self.rng
        self.racks = []
        for code, name, address, rack_count in IDCS:
            idc = IDC.objects.create(code=code, name=name, address=address, contact="機房值班台（虛構）")
            for r in range(rack_count):
                self.racks.append(
                    Rack.objects.create(idc=idc, name=f"{chr(65 + r // 3)}{r % 3 + 1:02d}", height=42, max_power_w=8000)
                )
        next_u = {rack.pk: 1 for rack in self.racks}

        def place(height):
            for _ in range(50):
                rack = rng.choice(self.racks)
                if next_u[rack.pk] + height - 1 <= rack.height - 2:  # keep the top 2U as spare
                    u = next_u[rack.pk]
                    next_u[rack.pk] += height + (1 if rng.random() < 0.25 else 0)
                    return rack, u
            return None, None

        today = date.today()
        expiring_left = 8
        self.esxi_servers = []
        counter = {"n": 0}

        def warranty():
            nonlocal expiring_left
            if expiring_left > 0 and rng.random() < 0.06:
                expiring_left -= 1
                return today + timedelta(days=rng.randint(5, 85))
            return today + timedelta(days=rng.randint(200, 1400))

        def make(kind, name, height, node, **extra):
            counter["n"] += 1
            rack, u = place(height)
            return Device.objects.create(
                device_kind=kind,
                name=name,
                sn=f"QS{counter['n']:05d}",
                asset_no=f"QS-ASSET-{counter['n']:05d}",
                rack=rack,
                u_start=u,
                u_height=height,
                node=node,
                owner=self._owner() if node else None,
                status=Status.IN_USE if rack else Status.IDLE,
                warranty_until=warranty(),
                **extra,
            )

        # 16 ESXi hosts + 104 business servers = 120 servers
        virt_prod = self.env_nodes[("virt", "prod")]
        for i in range(16):
            self.esxi_servers.append(
                make(
                    DeviceKind.SERVER,
                    f"esxi-{i + 1:02d}",
                    2,
                    virt_prod,
                    manufacturer="Dell",
                    model="PowerEdge R750",
                    cpu_cores=64,
                    memory_gb=768,
                    disk_gb=3840,
                    ip=f"10.10.1.{i + 11}",
                    mgmt_ip=f"10.99.1.{i + 11}",
                )
            )
        for i in range(104):
            node = self._pick_env()
            prefix = node.parent.code if node else "srv"
            env = node.code if node else "na"
            make(
                DeviceKind.SERVER,
                f"{prefix}-{env}-{i + 1:03d}",
                rng.choice([1, 1, 2]),
                node,
                manufacturer=rng.choice(["Dell", "HPE", "Lenovo"]),
                model=rng.choice(["R650", "DL360 Gen11", "SR630 V3"]),
                cpu_cores=rng.choice([16, 32, 48]),
                memory_gb=rng.choice([64, 128, 256]),
                disk_gb=rng.choice([960, 1920]),
                ip=f"10.20.{i // 200}.{i % 200 + 10}",
                mgmt_ip=f"10.99.2.{i % 250 + 1}",
            )
        net_node = self.env_nodes[("dc-net", "prod")]
        for i in range(30):
            role = "core" if i < 4 else ("agg" if i < 10 else "tor")
            make(
                DeviceKind.NETWORK,
                f"sw-{role}-{i + 1:02d}",
                1,
                net_node,
                manufacturer=rng.choice(["Cisco", "Arista", "Juniper"]),
                model="48x25G",
                mgmt_ip=f"10.99.3.{i + 1}",
            )
        for i in range(10):
            make(
                DeviceKind.STORAGE,
                f"nas-{i + 1:02d}",
                rng.choice([2, 3, 4]),
                virt_prod,
                manufacturer=rng.choice(["NetApp", "Synology"]),
                model="AFF A250",
                disk_gb=rng.choice([61440, 122880]),
            )
        for i in range(20):
            node = net_node if rng.random() < 0.6 else None
            make(DeviceKind.OTHER, f"{rng.choice(['pdu', 'kvm', 'console'])}-{i + 1:02d}", 1, node, manufacturer="APC")

    def _virtualization(self):
        rng = self.rng
        self.hypervisors = []
        idx = 0
        for vname, site in [("vc-tpe", "台北"), ("vc-txg", "台中")]:
            vc = VCenter.objects.create(name=vname, host=f"{vname}.qingshi.example", version="8.0.3")
            for c in range(2):
                cluster = Cluster.objects.create(vcenter=vc, name=f"{site}-cluster-{c + 1}")
                for _ in range(4):
                    server = self.esxi_servers[idx]
                    idx += 1
                    self.hypervisors.append(
                        Hypervisor.objects.create(
                            cluster=cluster,
                            device=server,
                            name=f"{server.name}.qingshi.example",
                            ip=server.ip,
                            version="8.0 U3",
                            cpu_cores=server.cpu_cores,
                            memory_gb=server.memory_gb,
                        )
                    )
        for i in range(300):
            node = self._pick_env()
            prefix = node.parent.code if node else "vm"
            env = node.code if node else "na"
            VirtualMachine.objects.create(
                name=f"{prefix}-{env}-vm-{i + 1:03d}",
                uuid=f"4210{i:04d}-0000-4000-8000-{i:012d}",
                ip=f"10.30.{i // 250}.{i % 250 + 1}",
                os=rng.choice(["Ubuntu 24.04", "Rocky Linux 9", "Debian 12", "Windows Server 2022"]),
                cpu=rng.choice([2, 4, 8]),
                memory_gb=rng.choice([4, 8, 16, 32]),
                disk_gb=rng.choice([60, 100, 200]),
                power_state=PowerState.ON if rng.random() < 0.9 else PowerState.OFF,
                hypervisor=rng.choice(self.hypervisors),
                node=node,
                owner=self._owner() if node else None,
            )

    def _cloud(self):
        rng = self.rng
        specs = [
            (
                Provider.AWS,
                "qingshi-prod",
                "111122223333",
                [("ap-northeast-1", "東京"), ("ap-southeast-1", "新加坡")],
                60,
                8,
                ["t3.medium", "m6i.large", "c6i.xlarge"],
                ["mysql", "postgres"],
                "db.r6g.large",
            ),
            (
                Provider.ALIYUN,
                "qingshi-cn",
                "1234567890123456",
                [("cn-hongkong", "香港"), ("ap-southeast-1", "新加坡")],
                40,
                4,
                ["ecs.g7.large", "ecs.c7.xlarge"],
                ["MySQL", "PostgreSQL"],
                "mysql.n2.medium.1",
            ),
        ]
        for provider, name, account_id, regions, n_inst, n_db, types, engines, db_class in specs:
            account = CloudAccount.objects.create(provider=provider, name=name, account_id=account_id)
            region_objs = []
            for r, (code, rname) in enumerate(regions):
                region = CloudRegion.objects.create(account=account, code=code, name=rname)
                vpc = VPC.objects.create(
                    region=region,
                    vpc_id=f"vpc-{provider}-{r + 1:03d}",
                    name=f"{rname}-main",
                    cidr=f"172.{16 + r}.0.0/16",
                )
                region_objs.append((region, vpc))
            for i in range(n_inst):
                region, vpc = rng.choice(region_objs)
                node = self._pick_env()
                prefix = node.parent.code if node else "cloud"
                env = node.code if node else "na"
                iid = f"i-{provider[:2]}{i:010x}" if provider == Provider.AWS else f"i-{provider[:2]}{i:012d}"
                CloudInstance.objects.create(
                    region=region,
                    vpc=vpc,
                    name=f"{prefix}-{env}-{provider}-{i + 1:03d}",
                    instance_id=iid,
                    instance_type=rng.choice(types),
                    ip=f"172.{16 + region_objs.index((region, vpc))}.{i // 200}.{i % 200 + 10}",
                    public_ip=None,
                    state="running" if rng.random() < 0.93 else "stopped",
                    zone=f"{region.code}{rng.choice('abc')}",
                    node=node,
                    owner=self._owner() if node else None,
                    tags=self._tags_for(node),
                )
            for i in range(n_db):
                region, vpc = rng.choice(region_objs)
                node = self._pick_env()
                prefix = node.parent.code if node else "db"
                env = node.code if node else "na"
                CloudDatabase.objects.create(
                    region=region,
                    vpc=vpc,
                    name=f"{prefix}-{env}-{provider}-db-{i + 1:02d}",
                    db_id=f"{provider}-db-{i + 1:03d}",
                    engine=rng.choice(engines),
                    engine_version="8.0",
                    db_class=db_class,
                    endpoint=f"{provider}-db-{i + 1:03d}.{region.code}.example.internal",
                    node=node,
                    owner=self._owner() if node else None,
                    tags=self._tags_for(node),
                )

    def _collect(self):
        """採集來源 pointing at the local simulators (docker compose service names by default)."""
        env = os.environ.get
        sources = [
            (
                "模擬 vCenter（vcsim）",
                SourceKind.VCENTER,
                env("SIM_VCSIM_ENDPOINT", "vcsim:8989"),
                {"verify_tls": False},
                "XCMDB_VCSIM",
            ),
            ("模擬 iDRAC（Redfish）", SourceKind.REDFISH, env("SIM_REDFISH_ENDPOINT", "http://redfish:8000"), {}, ""),
            (
                "模擬 AWS（moto）",
                SourceKind.AWS,
                env("SIM_MOTO_ENDPOINT", "http://moto:5000"),
                {"regions": ["ap-northeast-1", "ap-southeast-1"]},
                "XCMDB_MOTO",
            ),
            (
                "模擬阿里雲",
                SourceKind.ALIYUN,
                env("SIM_ALIYUN_ENDPOINT", "http://aliyun-sim:9000"),
                {"regions": ["cn-hongkong", "ap-southeast-1"], "account_id": "sim-aliyun-0001"},
                "XCMDB_ALIYUN_SIM",
            ),
        ]
        for name, kind, endpoint, config, cred in sources:
            CollectSource.objects.create(name=name, kind=kind, endpoint=endpoint, config=config, credential_env=cred)
        # One explicit rule to show rules win over tags: bastion hosts belong to 內部 IT / 機房網路 / prod.
        AttributionRule.objects.create(
            priority=10, match=RuleMatch.NAME_PREFIX, value="bastion-", node=self.env_nodes[("dc-net", "prod")]
        )

    def _requests(self):
        """Two VM 申請 so the 審批 page isn't empty: one waiting for admin, one already built (simulated)."""
        from apps.approvals import services as approvals
        from apps.approvals.models import ApprovalKind
        from apps.provision.models import RequestStatus, VMRequest

        ops, admin = self.demo_users["ops"], self.demo_users["admin"]
        cluster = Cluster.objects.order_by("vcenter__name", "name").first()
        prod = self.env_nodes[("pay-api", "prod")]
        now = timezone.now()
        for name, cpu, mem, status in [("pay-api-prod-new-01", 4, 8, "pending"), ("pay-api-prod-new-00", 2, 4, "done")]:
            approval = approvals.open_request(
                kind=ApprovalKind.VM_PROVISION,
                title=f"VM 申請：{name}（{cpu} vCPU / {mem} GB / 60 GB）",
                node=prod,
                requester=ops,
            )
            req = VMRequest.objects.create(
                requester=ops,
                node=prod,
                cluster=cluster,
                name=name,
                cpu=cpu,
                memory_gb=mem,
                reason="支付 API 擴容（示範資料）",
                status=RequestStatus.PENDING,
                approval=approval,
                submitted_at=now,
            )
            if status == "done":
                vm = VirtualMachine.objects.create(
                    name=name,
                    uuid=f"seed-request-{req.pk}",
                    cpu=cpu,
                    memory_gb=mem,
                    disk_gb=60,
                    node=prod,
                    owner=ops,
                    hypervisor=cluster.hypervisors.order_by("name").first(),
                    os="Ubuntu 24.04",
                )
                type(approval).objects.filter(pk=approval.pk).update(
                    status="approved", decided_by=admin, decided_at=now
                )
                VMRequest.objects.filter(pk=req.pk).update(
                    status=RequestStatus.DONE,
                    vm=vm,
                    vm_uuid=vm.uuid,
                    provisioner="sim",
                    attempts=1,
                    finished_at=now,
                    log="（示範資料）已核准並模擬佈建完成\n",
                )

    def _config(self):
        """配置管理：5 台假主機、3 個內建模板（nginx 有兩版可以示範回滾）、變數覆蓋."""
        from apps.configmgmt.seed import seed

        self.config_counts = seed(self.env_nodes, owner=self.demo_users["ops"], admin=self.demo_users["admin"])

    def _links(self):
        """實體連線：核心 → 匯聚 → ToR → 伺服器（網路拓樸用）."""
        from apps.topology.seed import seed

        self.link_count = seed()

    def _agents(self):
        """40 台主機裝了 agent：5 台假主機容器跑真的 agent、33 台模擬、2 台刻意失聯."""
        from apps.agents.seed import seed
        from apps.configmgmt.models import HostAccess

        fake = [h.resource for h in HostAccess.objects.select_related("resource").order_by("resource__name")]
        self.agent_counts = seed(fake, self.rng, created_by=self.demo_users["admin"])

    def _report(self):
        total = Resource.objects.count()
        unassigned = Resource.objects.filter(node=None).count()
        self.stdout.write(
            self.style.SUCCESS(
                f"完成：業務線節點 {BusinessNode.objects.count()}、機房 {IDC.objects.count()}、機櫃 {Rack.objects.count()}、"
                f"實體設備 {Device.objects.count()}、ESXi {Hypervisor.objects.count()}、VM {VirtualMachine.objects.count()}、"
                f"雲主機 {CloudInstance.objects.count()}、雲資料庫 {CloudDatabase.objects.count()}；"
                f"資源合計 {total}，未歸屬 {unassigned}（{unassigned * 100 // max(total, 1)}%）；"
                f"採集來源 {CollectSource.objects.count()}；"
                f"配置模板 {getattr(self, 'config_counts', {}).get('templates', 0)}、"
                f"可下發主機 {getattr(self, 'config_counts', {}).get('hosts', 0)}；"
                f"連線 {getattr(self, 'link_count', 0)}、"
                f"Agent {getattr(self, 'agent_counts', {}).get('agents', 0)}"
                f"（失聯 {getattr(self, 'agent_counts', {}).get('lost', 0)}）"
            )
        )
        self.stdout.write("示範帳號：" + "、".join(f"{u}（{d}）" for u, _, _, _, d in DEMO_USERS))
