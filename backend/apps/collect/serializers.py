from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from .models import AttributionRule, ChangeRecord, CollectSource, Job


class JobBriefSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Job
        fields = ["id", "status", "status_label", "progress", "stats", "error", "created_at", "finished_at"]
        read_only_fields = fields


CREDENTIAL_ENV_RE = r"^XCMDB_[A-Z0-9_]{1,50}$"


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

    def validate_credential_env(self, value):
        """Only XCMDB_* prefixes: a source must never be able to read DEMO_PASSWORD, DATABASE_* …"""
        import re

        if value and not re.match(CREDENTIAL_ENV_RE, value):
            raise serializers.ValidationError("前綴要是 XCMDB_ 開頭的大寫英數字，例如 XCMDB_VCENTER_TPE")
        return value

    def validate(self, attrs):
        """Where a source connects and with whose credentials are platform decisions: a line's
        collect.change can manage its sources but can't point one at a new host or borrow another
        line's (or the platform's) credentials — that would send them to the new host."""
        from apps.rbac.services import has_on_node

        request = self.context.get("request")
        if request is not None and not has_on_node(request.user, "collect.change", None):
            for field in ("endpoint", "credential_env"):
                if field in attrs and attrs[field] != getattr(self.instance, field, ""):
                    raise PermissionDenied("位址和憑證只有平台管理員（綁在公司節點）能設定")
            if self.instance is not None and self.instance.credential_env:
                # How the platform's credentials are sent (protocol, TLS checks) is a platform decision too.
                if "kind" in attrs and attrs["kind"] != self.instance.kind:
                    raise PermissionDenied("這個來源用平台的憑證，類型只有平台管理員能改")
                if "config" in attrs:
                    old, new = self.instance.config or {}, attrs["config"] or {}
                    if any(old.get(k) != new.get(k) for k in ("verify_tls", "timeout")):
                        raise PermissionDenied("這個來源用平台的憑證，TLS 與逾時設定只有平台管理員能改")
        kind = attrs.get("kind", getattr(self.instance, "kind", None))
        cred = attrs.get("credential_env", getattr(self.instance, "credential_env", ""))
        if kind in ("aws", "aliyun") and not cred:
            # Without it, the cloud SDKs fall back to whatever credentials the worker happens to have.
            raise serializers.ValidationError({"credential_env": "雲端來源一定要指定憑證環境變數前綴"})
        return attrs

    def validate_config(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("設定要是 JSON 物件")
        for forbidden in ("password", "secret", "access_key_secret", "token"):
            if any(forbidden in str(k).lower() for k in value):
                raise serializers.ValidationError("憑證不要放在設定裡；請用「憑證環境變數前綴」")
        return value


class JobSerializer(serializers.ModelSerializer):
    source_name = serializers.CharField(
        source="source.name", read_only=True
    )  # jobs are only listed with their source visible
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
    source_name = serializers.SerializerMethodField(help_text="看不到的來源顯示「（範圍外）」")
    changes = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_source_name(self, obj):
        from .visibility import source_name

        return source_name(self.context.get("request"), obj.source)

    @extend_schema_field(FieldChangeSerializer(many=True))
    def get_changes(self, obj):
        """A 業務線 change may name a line the reader can't see (the resource moved since): redact it."""
        from .visibility import HIDDEN, can_see_node

        request = self.context.get("request")
        out = []
        for c in obj.changes or []:
            c = dict(c)
            if c.get("field") == "node" and not can_see_node(request, c.pop("node_id", None)):
                c["new"], c["reason"] = HIDDEN, HIDDEN
            c.pop("node_id", None)
            out.append(c)
        return FieldChangeSerializer(out, many=True).data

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
        return obj.node.full_name()  # rules are listed only for nodes the reader can see

    def validate(self, attrs):
        match = attrs.get("match", getattr(self.instance, "match", None))
        key = attrs.get("key", getattr(self.instance, "key", ""))
        if match == "tag" and not key:
            raise serializers.ValidationError({"key": "比對標籤時要填標籤鍵"})
        return attrs
