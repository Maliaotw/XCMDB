"""Fill the simulators with 青石網路-shaped data (idempotent).

moto: 2 regions × VPC + 6 EC2 each + RDS, tagged business/service/env like the CMDB tree.
vcsim: custom fields business/service/env on VMs, VMs renamed to business names.
The Aliyun simulator and the Redfish mockup come with their own data.
"""

from django.core.management.base import BaseCommand

from . import _sim

# (name, business, service, env)
EC2 = {
    "ap-northeast-1": [
        ("pay-api-tokyo-01", "pay", "pay-api", "prod"),
        ("pay-api-tokyo-02", "pay", "pay-api", "prod"),
        ("settle-tokyo-01", "pay", "settle", "prod"),
        ("member-api-tokyo-01", "member", "member-api", "prod"),
        ("sso-tokyo-stg-01", "member", "sso", "staging"),
        ("tmp-tokyo-01", None, None, None),
    ],
    "ap-southeast-1": [
        ("content-api-sg-01", "content", "content-api", "prod"),
        ("reco-sg-01", "content", "reco", "prod"),
        ("report-sg-01", "data", "report", "prod"),
        ("dwh-sg-stg-01", "data", "dwh", "staging"),
        ("bastion-sg-01", None, None, None),
        ("tmp-sg-01", None, None, None),
    ],
}
RDS = {
    "ap-northeast-1": [("pay-tokyo-db-01", "pay", "pay-api", "prod", "postgres")],
    "ap-southeast-1": [("content-sg-db-01", "content", "content-api", "prod", "mysql")],
}
VM_NAMES = [
    ("pay-api-prod-vm-01", "pay", "pay-api", "prod"),
    ("pay-api-prod-vm-02", "pay", "pay-api", "prod"),
    ("risk-prod-vm-01", "pay", "risk", "prod"),
    ("member-api-prod-vm-01", "member", "member-api", "prod"),
    ("member-admin-stg-vm-01", "member", "member-admin", "staging"),
    ("reco-prod-vm-01", "content", "reco", "prod"),
    ("dwh-prod-vm-01", "data", "dwh", "prod"),
    ("report-stg-vm-01", "data", "report", "staging"),
    ("virt-prod-vm-01", "it", "virt", "prod"),
    ("bastion-vm-01", None, None, None),
]


def _tags(name, business, service, env):
    t = [{"Key": "Name", "Value": name}, {"Key": _sim.SIM_TAG, "Value": "1"}]
    if business:
        t += [
            {"Key": "business", "Value": business},
            {"Key": "service", "Value": service},
            {"Key": "env", "Value": env},
        ]
    return t


class Command(BaseCommand):
    help = "把模擬器填上示範資料（moto、vcsim）；重跑不會重複"

    def add_arguments(self, parser):
        parser.add_argument("--only", choices=["aws", "vcenter"], help="只處理一個模擬器")

    def handle(self, *args, **opts):
        if opts["only"] in (None, "aws"):
            _sim.wait_for("moto", _sim.http_ok(f"{_sim.MOTO}/moto-api/"))
            self._aws()
        if opts["only"] in (None, "vcenter"):
            _sim.wait_for("vcsim", lambda: _sim.vcsim())
            self._vcenter()

    def _aws(self):
        for i, region in enumerate(_sim.AWS_REGIONS):
            ec2 = _sim.boto("ec2", region)
            existing = ec2.describe_instances(Filters=[{"Name": f"tag:{_sim.SIM_TAG}", "Values": ["1"]}])
            if any(r["Instances"] for r in existing["Reservations"]):
                self.stdout.write(f"moto {region}：已經有資料，略過")
                continue
            vpc = ec2.create_vpc(CidrBlock=f"10.{100 + i}.0.0/16")["Vpc"]["VpcId"]
            ec2.create_tags(Resources=[vpc], Tags=[{"Key": "Name", "Value": f"{region}-main"}])
            subnet = ec2.create_subnet(VpcId=vpc, CidrBlock=f"10.{100 + i}.1.0/24")["Subnet"]["SubnetId"]
            subnet2 = ec2.create_subnet(VpcId=vpc, CidrBlock=f"10.{100 + i}.2.0/24", AvailabilityZone=f"{region}c")
            image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
            for name, business, service, env in EC2[region]:
                ec2.run_instances(
                    ImageId=image,
                    MinCount=1,
                    MaxCount=1,
                    InstanceType="m6i.large" if business else "t3.micro",
                    SubnetId=subnet,
                    TagSpecifications=[{"ResourceType": "instance", "Tags": _tags(name, business, service, env)}],
                )
            rds = _sim.boto("rds", region)
            rds.create_db_subnet_group(
                DBSubnetGroupName="main",
                DBSubnetGroupDescription="main",
                SubnetIds=[subnet, subnet2["Subnet"]["SubnetId"]],
            )
            for db_id, business, service, env, engine in RDS[region]:
                rds.create_db_instance(
                    DBInstanceIdentifier=db_id,
                    DBInstanceClass="db.r6g.large",
                    Engine=engine,
                    DBSubnetGroupName="main",
                    MasterUsername="demo",
                    MasterUserPassword="sim-only-not-a-secret",
                    Tags=[t for t in _tags(db_id, business, service, env) if t["Key"] != "Name"],
                )
            self.stdout.write(
                self.style.SUCCESS(f"moto {region}：VPC 1、EC2 {len(EC2[region])}、RDS {len(RDS[region])}")
            )

    def _vcenter(self):
        from pyVim.connect import Disconnect
        from pyVmomi import vim

        si = _sim.vcsim()
        try:
            content = si.RetrieveContent()
            cfm = content.customFieldsManager
            fields = {f.name: f for f in (cfm.field or [])}
            for name in ("business", "service", "env"):
                if name not in fields:
                    fields[name] = cfm.AddCustomFieldDef(name=name, moType=vim.VirtualMachine)
            view = content.viewManager.CreateContainerView(content.rootFolder, [vim.VirtualMachine], True)
            vms = sorted(view.view, key=lambda v: v._moId)
            view.Destroy()
            renamed = 0
            for vm, (name, business, service, env) in zip(vms, VM_NAMES, strict=False):
                if vm.name != name:
                    vm.Rename_Task(name)
                    renamed += 1
                for key, value in (("business", business), ("service", service), ("env", env)):
                    if value:
                        cfm.SetField(entity=vm, key=fields[key].key, value=value)
            self.stdout.write(self.style.SUCCESS(f"vcsim：VM {len(vms)} 台，改名 {renamed} 台，設定業務線欄位"))
        finally:
            Disconnect(si)
