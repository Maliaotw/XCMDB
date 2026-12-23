"""Change the simulated world so the next 立即採集 has something to show.

AWS: terminate tmp-tokyo-01, launch member-api-tokyo-02 (tagged). vCenter: power off one VM.
阿里雲: release tmp-test-sg, stop content-sg-01. Run it again and it finds nothing more to do.
"""

import requests
from django.core.management.base import BaseCommand

from . import _sim


class Command(BaseCommand):
    help = "讓模擬環境發生變化（刪一台、開一台、關一台），示範變更差異"

    def handle(self, *args, **opts):
        self._aws()
        self._vcenter()
        self._aliyun()

    def _aws(self):
        ec2 = _sim.boto("ec2", "ap-northeast-1")
        res = ec2.describe_instances(
            Filters=[
                {"Name": f"tag:{_sim.SIM_TAG}", "Values": ["1"]},
                {"Name": "instance-state-name", "Values": ["pending", "running", "stopped"]},
            ]
        )
        instances = [i for r in res["Reservations"] for i in r["Instances"]]
        by_name = {next((t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"), ""): i for i in instances}
        if "tmp-tokyo-01" in by_name:
            ec2.terminate_instances(InstanceIds=[by_name["tmp-tokyo-01"]["InstanceId"]])
            self.stdout.write("AWS：終止 tmp-tokyo-01")
        if "member-api-tokyo-02" not in by_name and instances:
            ref = instances[0]
            ec2.run_instances(
                ImageId=ref["ImageId"],
                MinCount=1,
                MaxCount=1,
                InstanceType="m6i.large",
                SubnetId=ref["SubnetId"],
                TagSpecifications=[
                    {
                        "ResourceType": "instance",
                        "Tags": [
                            {"Key": "Name", "Value": "member-api-tokyo-02"},
                            {"Key": _sim.SIM_TAG, "Value": "1"},
                            {"Key": "business", "Value": "member"},
                            {"Key": "service", "Value": "member-api"},
                            {"Key": "env", "Value": "prod"},
                        ],
                    }
                ],
            )
            self.stdout.write("AWS：開一台 member-api-tokyo-02（帶 business=member 標籤）")

    def _vcenter(self):
        from pyVim.connect import Disconnect
        from pyVmomi import vim, vmodl

        si = _sim.vcsim()
        try:
            content = si.RetrieveContent()
            view = content.viewManager.CreateContainerView(content.rootFolder, [vim.VirtualMachine], True)
            target = next((v for v in view.view if v.name == "report-stg-vm-01"), None)
            view.Destroy()
            if target is None:
                return
            # Read only the leaf: pyvmomi 9 can't parse vcsim's whole `runtime` object.
            pc = vmodl.query.PropertyCollector
            spec = pc.FilterSpec(
                objectSet=[pc.ObjectSpec(obj=target)],
                propSet=[pc.PropertySpec(type=vim.VirtualMachine, pathSet=["runtime.powerState"])],
            )
            state = content.propertyCollector.RetrieveContents([spec])[0].propSet[0].val
            if state == "poweredOn":
                target.PowerOffVM_Task()
                self.stdout.write("vCenter：關機 report-stg-vm-01")
        finally:
            Disconnect(si)

    def _aliyun(self):
        state = requests.get(f"{_sim.ALIYUN}/_sim/state", timeout=5).json()
        by_name = {i["InstanceName"]: i for i in state["instances"]}
        if "tmp-test-sg" in by_name:
            requests.post(f"{_sim.ALIYUN}/_sim/instances/{by_name['tmp-test-sg']['InstanceId']}/delete", timeout=5)
            self.stdout.write("阿里雲：釋放 tmp-test-sg")
        content = by_name.get("content-sg-01")
        if content and content["Status"] != "Stopped":
            requests.post(f"{_sim.ALIYUN}/_sim/instances/{content['InstanceId']}/stop", timeout=5)
            self.stdout.write("阿里雲：停止 content-sg-01")
