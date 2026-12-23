from rest_framework import serializers

from apps.inventory.models import ManagedState, Resource

from . import services
from .models import HOST_KINDS, Agent

# --------------------------------------------------------------------------- agent → XCMDB (input)
_name = {"max_length": 64, "allow_blank": True}
BIGINT_MAX = 2**63 - 1  # the columns' limits: a bigger number must be a 400, not a 500
INT_MAX = 2**31 - 1


class DiskSerializer(serializers.Serializer):
    mount = serializers.CharField(max_length=255)
    total = serializers.IntegerField(min_value=0, max_value=BIGINT_MAX)
    used = serializers.IntegerField(min_value=0, max_value=BIGINT_MAX, required=False)
    percent = serializers.FloatField(min_value=0, max_value=100, required=False)


class NicSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=64)
    mac = serializers.CharField(max_length=32, allow_blank=True, required=False)
    addresses = serializers.ListField(child=serializers.CharField(max_length=64), max_length=16, required=False)


class HardwareSerializer(serializers.Serializer):
    os = serializers.CharField(max_length=128, allow_blank=True, required=False)
    kernel = serializers.CharField(max_length=128, allow_blank=True, required=False)
    arch = serializers.CharField(max_length=32, allow_blank=True, required=False)
    cpu_model = serializers.CharField(max_length=128, allow_blank=True, required=False)
    cpu_count = serializers.IntegerField(min_value=1, max_value=4096, required=False)
    mem_total = serializers.IntegerField(min_value=0, max_value=BIGINT_MAX, required=False)
    disks = DiskSerializer(many=True, required=False, max_length=32)
    nics = NicSerializer(many=True, required=False, max_length=32)


class LoadSerializer(serializers.Serializer):
    cpu_percent = serializers.FloatField(min_value=0, max_value=100)
    load1 = serializers.FloatField(min_value=0, max_value=100000)
    load5 = serializers.FloatField(min_value=0, max_value=100000)
    load15 = serializers.FloatField(min_value=0, max_value=100000)
    mem_total = serializers.IntegerField(min_value=1, max_value=BIGINT_MAX)
    mem_used = serializers.IntegerField(min_value=0, max_value=BIGINT_MAX)
    mem_percent = serializers.FloatField(min_value=0, max_value=100)
    disk_percent = serializers.FloatField(min_value=0, max_value=100, required=False, allow_null=True)
    disks = DiskSerializer(many=True, required=False, max_length=32)
    net_rx_bps = serializers.FloatField(min_value=0, required=False, allow_null=True)
    net_tx_bps = serializers.FloatField(min_value=0, required=False, allow_null=True)
    process_count = serializers.IntegerField(min_value=0, max_value=INT_MAX, required=False, allow_null=True)


class ProcessSerializer(serializers.Serializer):
    """No command line on purpose: arguments often carry passwords and tokens."""

    pid = serializers.IntegerField(min_value=0, max_value=INT_MAX)
    name = serializers.CharField(**_name)
    user = serializers.CharField(max_length=64, allow_blank=True, required=False)
    cpu_percent = serializers.FloatField(min_value=0, max_value=100000)
    mem_percent = serializers.FloatField(min_value=0, max_value=100)
    rss = serializers.IntegerField(min_value=0, max_value=BIGINT_MAX, required=False)


class ListenSerializer(serializers.Serializer):
    proto = serializers.ChoiceField(choices=["tcp", "tcp6", "udp", "udp6"])
    address = serializers.CharField(max_length=64)
    port = serializers.IntegerField(min_value=0, max_value=65535)
    pid = serializers.IntegerField(min_value=0, max_value=INT_MAX, required=False, allow_null=True)
    process = serializers.CharField(**_name, required=False)


class ReportSerializer(serializers.Serializer):
    hostname = serializers.CharField(max_length=128, allow_blank=True, required=False)
    agent_version = serializers.CharField(max_length=32, allow_blank=True, required=False)
    interval = serializers.IntegerField(min_value=5, max_value=3600, required=False)
    boot_time = serializers.IntegerField(min_value=0, required=False)
    hardware = HardwareSerializer(required=False)
    load = LoadSerializer()
    processes = ProcessSerializer(many=True, max_length=20, required=False)
    listening = ListenSerializer(many=True, max_length=200, required=False)

    def validate(self, attrs):
        load = attrs["load"]
        if load["mem_used"] > load["mem_total"]:
            raise serializers.ValidationError({"load": "mem_used 大於 mem_total"})
        return attrs


class ReportAcceptedSerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=ManagedState.choices)
    interval = serializers.IntegerField()


# --------------------------------------------------------------------------- XCMDB → browser
class AgentSerializer(serializers.ModelSerializer):
    resource = serializers.PrimaryKeyRelatedField(queryset=Resource.objects.filter(kind__in=HOST_KINDS))
    resource_name = serializers.CharField(source="resource.name", read_only=True)
    resource_kind = serializers.CharField(source="resource.kind", read_only=True)
    resource_ip = serializers.IPAddressField(source="resource.ip", read_only=True, allow_null=True)
    node = serializers.IntegerField(source="resource.node_id", read_only=True, allow_null=True)
    node_label = serializers.SerializerMethodField()
    state = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Agent
        fields = [
            "id",
            "resource",
            "resource_name",
            "resource_kind",
            "resource_ip",
            "node",
            "node_label",
            "key_id",
            "hostname",
            "agent_version",
            "interval",
            "last_seen_at",
            "state",
            "created_by_name",
            "created_at",
            "revoked_at",
        ]
        read_only_fields = [
            "key_id",
            "hostname",
            "agent_version",
            "interval",
            "last_seen_at",
            "created_at",
            "revoked_at",
        ]

    def get_node_label(self, obj) -> str | None:
        node_id = obj.resource.node_id
        if node_id is None:
            return None
        labels = self.context.get("node_labels")
        if labels is None:
            from apps.inventory.naming import node_label_map

            labels = self.context["node_labels"] = node_label_map()
        return labels.get(node_id)

    def get_state(self, obj) -> str:
        return services.state_of(obj)

    def get_created_by_name(self, obj) -> str:
        user = obj.created_by
        return str(user) if user else ""


class AgentDetailSerializer(AgentSerializer):
    hardware = serializers.JSONField(source="snapshot.hardware", read_only=True, default=None)
    load = serializers.JSONField(source="snapshot.load", read_only=True, default=None)
    processes = ProcessSerializer(source="snapshot.processes", many=True, read_only=True, default=list)
    listening = ListenSerializer(source="snapshot.listening", many=True, read_only=True, default=list)
    hardware_at = serializers.DateTimeField(read_only=True)
    lost_after_seconds = serializers.SerializerMethodField()

    class Meta(AgentSerializer.Meta):
        fields = [
            *AgentSerializer.Meta.fields,
            "hardware",
            "hardware_at",
            "load",
            "processes",
            "listening",
            "lost_after_seconds",
        ]

    def get_lost_after_seconds(self, obj) -> int:
        return int(services.lost_after(obj.interval).total_seconds())


class AgentCreatedSerializer(AgentSerializer):
    secret = serializers.CharField(read_only=True, help_text="只在建立（或換金鑰）時回傳這一次")

    class Meta(AgentSerializer.Meta):
        fields = [*AgentSerializer.Meta.fields, "secret"]


class LoadPointSerializer(serializers.Serializer):
    at = serializers.DateTimeField()
    cpu_percent = serializers.FloatField()
    load1 = serializers.FloatField()
    mem_percent = serializers.FloatField()
    disk_percent = serializers.FloatField(allow_null=True)
    net_rx_bps = serializers.FloatField(allow_null=True)
    net_tx_bps = serializers.FloatField(allow_null=True)


class LoadSeriesSerializer(serializers.Serializer):
    hours = serializers.IntegerField()
    bucket_seconds = serializers.IntegerField()
    points = LoadPointSerializer(many=True)
