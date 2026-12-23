from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.inventory.models import Resource
from apps.org.models import BusinessNode
from apps.rbac import services as rbac

from .models import (
    ConfigRun,
    ConfigRunHost,
    ConfigTemplate,
    HostAccess,
    RunMode,
    TemplateKind,
    TemplateVars,
    TemplateVersion,
)
from .rendering import RenderError, check_syntax, dest_allowed, validate_defaults


def _name(u):
    return (u.display_name or u.username) if u else None


def _node_label(node):
    return node.full_name() if node is not None else "平台共用"


class VersionBriefSerializer(serializers.ModelSerializer):
    class Meta:
        model = TemplateVersion
        fields = ["id", "number", "note", "created_at"]
        read_only_fields = fields


class TemplateVersionSerializer(serializers.ModelSerializer):
    created_by_name = serializers.SerializerMethodField()
    # A config file's leading/trailing whitespace is content (a cron line needs its final newline).
    content = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    validate_label = serializers.CharField(source="get_validate_display", read_only=True)

    class Meta:
        model = TemplateVersion
        fields = [
            "id",
            "template",
            "number",
            "content",
            "dest",
            "mode",
            "validate",
            "validate_label",
            "defaults",
            "note",
            "created_by_name",
            "created_at",
        ]
        read_only_fields = ["id", "template", "number", "created_by_name", "created_at"]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_created_by_name(self, obj):
        return _name(obj.created_by)

    def validate(self, attrs):
        kind = self.context["template"].kind
        try:
            validate_defaults(kind, attrs.get("defaults", {}))
            if kind == TemplateKind.FILE:
                if not attrs.get("dest"):
                    raise serializers.ValidationError({"dest": ["設定檔要有目的路徑"]})
                if ".." in attrs["dest"].split("/"):
                    raise serializers.ValidationError({"dest": ["路徑不能有 .."]})
                if not dest_allowed(attrs["dest"]):
                    from django.conf import settings

                    raise serializers.ValidationError(
                        {"dest": [f"只能寫到這些目錄底下：{'、'.join(settings.CONFIG_DEST_PREFIXES)}"]}
                    )
                if not attrs.get("content", "").strip():
                    raise serializers.ValidationError({"content": ["設定檔內容不能是空的"]})
                check_syntax(attrs["content"])
            else:
                attrs["content"], attrs["dest"] = "", ""
        except RenderError as exc:
            raise serializers.ValidationError({"content" if "語法" in str(exc) else "defaults": [str(exc)]}) from exc
        return attrs


class ConfigTemplateSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    node_label = serializers.SerializerMethodField()
    latest_version = serializers.SerializerMethodField()
    version_count = serializers.IntegerField(source="versions.count", read_only=True)
    can_edit = serializers.SerializerMethodField(help_text="目前登入者能不能改這個模板（出新版、改變數）")
    can_push = serializers.SerializerMethodField(help_text="目前登入者有沒有地方能下發這個模板")

    class Meta:
        model = ConfigTemplate
        fields = [
            "id",
            "name",
            "code",
            "kind",
            "kind_label",
            "description",
            "node",
            "node_label",
            "latest_version",
            "version_count",
            "can_edit",
            "can_push",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
        validators = []  # (node, code) uniqueness: the database decides, the view answers 409

    def get_fields(self):
        fields = super().get_fields()
        if self.instance is not None and not isinstance(self.instance, list | tuple) and hasattr(self.instance, "pk"):
            fields["kind"].read_only = True  # a version is written for one kind
        return fields

    @extend_schema_field(serializers.CharField())
    def get_node_label(self, obj):
        return _node_label(obj.node)

    @extend_schema_field(VersionBriefSerializer(allow_null=True))
    def get_latest_version(self, obj):
        v = obj.latest_version()
        return VersionBriefSerializer(v).data if v else None

    def _user(self):
        request = self.context.get("request")
        return getattr(request, "user", None)

    @extend_schema_field(serializers.BooleanField())
    def get_can_edit(self, obj):
        return rbac.has_on_node(self._user(), "config.edit", obj.node)

    @extend_schema_field(serializers.BooleanField())
    def get_can_push(self, obj):
        scope = rbac.scope_for(self._user(), "config.push")
        if scope.empty:
            return False
        if obj.node is None or scope.everything:
            return True
        return any(p.startswith(obj.node.path) or obj.node.path.startswith(p) for p in scope.paths)


class TemplateVarsSerializer(serializers.ModelSerializer):
    scope_label = serializers.SerializerMethodField()
    scope_node = serializers.SerializerMethodField(help_text="這筆覆蓋算在哪個業務線節點（主機覆蓋＝主機所在節點）")
    node = serializers.PrimaryKeyRelatedField(queryset=BusinessNode.objects.all(), required=False, allow_null=True)
    resource = serializers.PrimaryKeyRelatedField(queryset=Resource.objects.all(), required=False, allow_null=True)

    class Meta:
        model = TemplateVars
        fields = ["id", "template", "node", "resource", "scope_label", "scope_node", "values", "updated_at"]
        read_only_fields = ["id", "scope_label", "scope_node", "updated_at"]
        # The partial unique constraints would make node *and* resource required; the database
        # enforces them and the view turns a duplicate into 409.
        validators = []

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_scope_node(self, obj):
        return obj.node_id if obj.node_id else obj.resource.node_id

    @extend_schema_field(serializers.CharField())
    def get_scope_label(self, obj):
        if obj.resource_id:
            return f"主機 {obj.resource.name}"
        return obj.node.full_name()

    def validate(self, attrs):
        node = attrs.get("node", getattr(self.instance, "node", None))
        resource = attrs.get("resource", getattr(self.instance, "resource", None))
        if (node is None) == (resource is None):
            raise serializers.ValidationError({"node": ["要指定業務線節點或主機其中一個"]})
        template = attrs.get("template", getattr(self.instance, "template", None))
        try:
            validate_defaults(template.kind, attrs.get("values", getattr(self.instance, "values", {})))
        except RenderError as exc:
            raise serializers.ValidationError({"values": [str(exc)]}) from exc
        return attrs


class HostAccessSerializer(serializers.ModelSerializer):
    resource_name = serializers.CharField(source="resource.name", read_only=True)
    resource_ip = serializers.IPAddressField(source="resource.ip", read_only=True, allow_null=True)
    resource_kind = serializers.CharField(source="resource.kind", read_only=True)
    node = serializers.IntegerField(source="resource.node_id", read_only=True, allow_null=True)
    node_label = serializers.SerializerMethodField()

    class Meta:
        model = HostAccess
        fields = [
            "id",
            "resource",
            "resource_name",
            "resource_ip",
            "resource_kind",
            "node",
            "node_label",
            "address",
            "port",
            "user",
            "enabled",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def get_fields(self):
        fields = super().get_fields()
        if self.instance is not None and hasattr(self.instance, "pk"):
            fields["resource"].read_only = True
        return fields

    @extend_schema_field(serializers.CharField())
    def get_node_label(self, obj):
        node = obj.resource.node
        return node.full_name() if node is not None else "未歸屬"

    def validate_port(self, value):
        if not 1 <= value <= 65535:
            raise serializers.ValidationError("埠號要在 1 到 65535 之間")
        return value

    def validate_resource(self, value):
        if value.kind not in ("server", "vm", "cloud_instance"):
            raise serializers.ValidationError("只有伺服器、虛擬機和雲主機能登記成可下發主機")
        return value


class RunHostSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = ConfigRunHost
        fields = [
            "id",
            "resource",
            "name",
            "address",
            "status",
            "status_label",
            "diff",
            "message",
            "variables",
            "finished_at",
        ]
        read_only_fields = fields


class ConfigRunSerializer(serializers.ModelSerializer):
    mode_label = serializers.CharField(source="get_mode_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    node_label = serializers.SerializerMethodField()
    template = serializers.IntegerField(source="version.template_id", read_only=True)
    template_name = serializers.CharField(source="version.template.name", read_only=True)
    version_number = serializers.IntegerField(source="version.number", read_only=True)
    requested_by_name = serializers.SerializerMethodField()
    approval_status = serializers.CharField(source="approval.status", read_only=True, default=None, allow_null=True)
    decided_by_name = serializers.SerializerMethodField()
    host_count = serializers.IntegerField(source="hosts.count", read_only=True)

    class Meta:
        model = ConfigRun
        fields = [
            "id",
            "version",
            "template",
            "template_name",
            "version_number",
            "node",
            "node_label",
            "mode",
            "mode_label",
            "status",
            "status_label",
            "requested_by",
            "requested_by_name",
            "needs_approval",
            "approval",
            "approval_status",
            "decided_by_name",
            "parent",
            "executor",
            "stats",
            "host_count",
            "error",
            "created_at",
            "started_at",
            "finished_at",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.CharField())
    def get_node_label(self, obj):
        return obj.node.full_name()

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_requested_by_name(self, obj):
        return _name(obj.requested_by)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_decided_by_name(self, obj):
        return _name(obj.approval.decided_by) if obj.approval_id else None


class ConfigRunDetailSerializer(ConfigRunSerializer):
    hosts = RunHostSerializer(many=True, read_only=True)
    dest = serializers.CharField(source="version.dest", read_only=True)

    class Meta(ConfigRunSerializer.Meta):
        fields = [*ConfigRunSerializer.Meta.fields, "dest", "log", "hosts"]
        read_only_fields = fields


class RunCreateSerializer(serializers.Serializer):
    version = serializers.PrimaryKeyRelatedField(queryset=TemplateVersion.objects.select_related("template__node"))
    node = serializers.PrimaryKeyRelatedField(queryset=BusinessNode.objects.all())
    mode = serializers.ChoiceField(choices=RunMode.choices, default=RunMode.CHECK)
    resources = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        max_length=200,
        help_text="只下發這幾台（留空＝節點底下全部）",
    )
    tags = serializers.DictField(
        child=serializers.CharField(max_length=128),
        required=False,
        help_text='只下發標籤符合的主機，例如 {"role": "web"}',
    )


class RerunSerializer(serializers.Serializer):
    only_failed = serializers.BooleanField(default=True, help_text="只重跑失敗或連不上的主機")
    version = serializers.PrimaryKeyRelatedField(
        queryset=TemplateVersion.objects.all(), required=False, help_text="換成同模板的另一個版本（舊版＝回滾）"
    )


class RunPreviewSerializer(serializers.Serializer):
    host_count = serializers.IntegerField()
    hosts = serializers.ListField(child=serializers.CharField())
    needs_approval = serializers.BooleanField()
