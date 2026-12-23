from django.db import models


class DemoState(models.Model):
    """One row: when the public demo last reset, and which agents its simulator reports for.

    The demo runs on a host with no persistent disk, so the simulated agents' list lives here
    instead of a credentials file. No secret is stored: each one is derived from AGENT_MASTER_KEY.
    """

    last_reset_at = models.DateTimeField("上次重置", null=True, blank=True)
    #: [{"key_id", "resource", "mem_gb", "cpus"}] — the hosts the simulator reports for
    sim_agents = models.JSONField("模擬 agent", default=list, blank=True)
    #: the in-memory config hosts ({"files": [[address, path, content]], "users": {address: {name: shell}}}),
    #: kept here so a container restart (every wake-up on a free host) doesn't empty them
    sim_hosts = models.JSONField("模擬配置主機", default=dict, blank=True)

    class Meta:
        verbose_name = "公開 demo 狀態"

    def __str__(self) -> str:
        return f"demo（上次重置 {self.last_reset_at}）"

    @classmethod
    def get(cls) -> "DemoState":
        return cls.objects.get_or_create(pk=1)[0]
