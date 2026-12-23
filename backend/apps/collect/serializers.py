from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import AttributionRule, ChangeRecord, CollectSource, Job


class JobBriefSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Job
        fields = ["id", "status", "status_label", "progress", "stats", "error", "created_at", "finished_at"]
        read_only_fields = fields


class CollectSourceSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    last_job = serializers.SerializerMethodField()
    resource_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = CollectSource
        fields = [
            "id",
            "name",
            "kind",
            "kind_label",
            "endpoint",
            "config",
            "credential_env",
            "node",
            "enabled",
            "interval_minutes",
            "resource_count",
            "last_job",
            "created_at",
        ]
        read_only_fields = ["created_at"]

    @extend_schema_field(JobBriefSerializer(allow_null=True))
    def get_last_job(self, obj):
        jobs = getattr(obj, "recent_jobs", None)
        job = jobs[0] if jobs else None
        return JobBriefSerializer(job).data if job else None

    def validate_config(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("設定要是 JSON 物件")
        for forbidden in ("password", "secret", "access_key_secret", "token"):
            if any(forbidden in str(k).lower() for k in value):
                raise serializers.ValidationError("憑證不要放在設定裡；請用「憑證環境變數前綴」")
        return value


class JobSerializer(serializers.ModelSerializer):
    source_name = serializers.CharField(source="source.name", read_only=True)
    source_kind = serializers.CharField(source="source.kind", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    trigger_label = serializers.CharField(source="get_trigger_display", read_only=True)
    requested_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Job
        fields = [
            "id",
            "source",
            "source_name",
            "source_kind",
            "trigger",
            "trigger_label",
            "requested_by",
            "requested_by_name",
            "status",
            "status_label",
            "attempts",
            "max_attempts",
            "progress",
            "stats",
            "error",
            "cancel_requested",
            "heartbeat_at",
            "created_at",
            "started_at",
            "finished_at",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_requested_by_name(self, obj):
        u = obj.requested_by
        return (u.display_name or u.username) if u else None


class JobDetailSerializer(JobSerializer):
    class Meta(JobSerializer.Meta):
        fields = JobSerializer.Meta.fields + ["log"]
        read_only_fields = fields


class FieldChangeSerializer(serializers.Serializer):
    field = serializers.CharField()
    label = serializers.CharField()
    old = serializers.CharField(allow_null=True)
    new = serializers.CharField(allow_null=True)
    reason = serializers.CharField(required=False)


class ChangeRecordSerializer(serializers.ModelSerializer):
    action_label = serializers.CharField(source="get_action_display", read_only=True)
    source_name = serializers.CharField(source="source.name", read_only=True, default=None)
    changes = FieldChangeSerializer(many=True, read_only=True)

    class Meta:
        model = ChangeRecord
        fields = [
            "id",
            "job",
            "source",
            "source_name",
            "resource",
            "resource_kind",
            "resource_name",
            "action",
            "action_label",
            "changes",
            "created_at",
        ]
        read_only_fields = fields


class AttributionRuleSerializer(serializers.ModelSerializer):
    match_label = serializers.CharField(source="get_match_display", read_only=True)
    node_label = serializers.SerializerMethodField()

    class Meta:
        model = AttributionRule
        fields = ["id", "priority", "match", "match_label", "key", "value", "node", "node_label", "enabled"]

    @extend_schema_field(serializers.CharField())
    def get_node_label(self, obj):
        return obj.node.full_name()

    def validate(self, attrs):
        match = attrs.get("match", getattr(self.instance, "match", None))
        key = attrs.get("key", getattr(self.instance, "key", ""))
        if match == "tag" and not key:
            raise serializers.ValidationError({"key": "比對標籤時要填標籤鍵"})
        return attrs
