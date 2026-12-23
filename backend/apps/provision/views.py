import django_filters
from django.db import IntegrityError, transaction
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.rbac.drf import ScopedViewSetMixin
from core.exceptions import Conflict

from . import services
from .models import RequestStatus, VMRequest
from .serializers import VMRequestDetailSerializer, VMRequestSerializer

#: what a requester may change on a draft (never status, approval, attempts…)
EDITABLE = {"node", "cluster", "name", "cpu", "memory_gb", "disk_gb", "network", "os", "reason"}


class VMRequestFilter(django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(choices=RequestStatus.choices)
    requester = django_filters.NumberFilter()
    node = django_filters.NumberFilter()
    mine = django_filters.BooleanFilter(method="filter_mine", label="只看我送的")

    class Meta:
        model = VMRequest
        fields = ["status", "requester", "node", "mine"]

    def filter_mine(self, qs, _name, value):
        return qs.filter(requester=self.request.user) if value else qs


class VMRequestViewSet(
    ScopedViewSetMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """VM 申請：草稿 → 待核准 → 佈建中 → 完成／失敗（或駁回、撤回）.

    - 看：`request.view`；建立、修改草稿、送出、撤回：該環境的 `vm.request`，而且只有申請人能改自己的單。
    - 核准、駁回走 `/approvals/{id}/approve|reject`；失敗後重試要 `approval.decide`。
    - 核准後由 Celery 佈建：叢集是 vCenter 採集來源採到的，就真的在那台 vCenter（本機 vcsim）建 VM；否則模擬。
    """

    queryset = VMRequest.objects.select_related("node", "cluster__vcenter", "requester", "approval__decided_by", "vm")
    view_permission = "request.view"
    change_permission = "vm.request"
    action_permissions = {"submit": "vm.request", "withdraw": "vm.request", "retry": "approval.decide"}
    filterset_class = VMRequestFilter
    search_fields = ["name"]
    ordering = ["-created_at", "-id"]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_serializer_class(self):
        return VMRequestDetailSerializer if self.action == "retrieve" else VMRequestSerializer

    def get_serializer(self, *args, **kwargs):
        serializer = super().get_serializer(*args, **kwargs)
        field = getattr(serializer, "fields", {}).get("cluster")
        if field is not None:
            from apps.collect.visibility import line_owned_hidden
            from apps.virtualization.models import Cluster

            field.queryset = Cluster.objects.exclude(vcenter__in=line_owned_hidden(self.request.user, "vcenter"))
        return serializer

    def _save(self, serializer, **kwargs):
        try:
            with transaction.atomic():
                return self.audited_save(serializer, **kwargs)
        except IntegrityError as exc:
            if "uniq_open_vm_request_name" in str(exc):
                raise Conflict("這個環境在這個叢集已經有同名、還沒結束的 VM 申請") from exc
            raise

    def perform_create(self, serializer):
        self._check_target(serializer)
        self._save(serializer, requester=self.request.user)

    def perform_update(self, serializer):
        from apps.audit import services as audit

        with transaction.atomic():
            req = VMRequest.objects.select_for_update().get(pk=serializer.instance.pk)
            if req.requester_id != self.request.user.pk:
                raise exceptions.PermissionDenied("只有申請人能改這張申請")
            if req.status != RequestStatus.DRAFT:
                raise Conflict(f"申請已經是「{req.get_status_display()}」，不能再改；要改請撤回後重送")
            serializer.instance = req
            self._check_target(serializer)
            before = audit.snapshot(req)
            # Write only the form's fields, and only while it is still a draft: a submit/approve that
            # raced this edit must never be overwritten by a save of the whole (stale) row.
            fields = {k: v for k, v in serializer.validated_data.items() if k in EDITABLE}
            try:
                with transaction.atomic():
                    moved = VMRequest.objects.filter(pk=req.pk, status=RequestStatus.DRAFT).update(**fields)
            except IntegrityError as exc:
                if "uniq_open_vm_request_name" in str(exc):
                    raise Conflict("這個環境在這個叢集已經有同名、還沒結束的 VM 申請") from exc
                raise
            if not moved:
                raise Conflict("申請已經不是草稿，不能再改")
            req.refresh_from_db()
            serializer.instance = req
            changes = audit.diff(before, audit.snapshot(req))
            if changes:
                audit.record(
                    self.request,
                    audit.AuditAction.UPDATE,
                    target_type="vmrequest",
                    target_id=req.pk,
                    target_name=str(req),
                    node=req.node,
                    changes=changes,
                )

    def _reply(self, req):
        return Response(
            VMRequestDetailSerializer(self.get_queryset().get(pk=req.pk), context={"request": self.request}).data
        )

    @extend_schema(request=None, responses={200: VMRequestDetailSerializer})
    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        """送出申請（草稿 → 待核准），同時建立一張審批單."""
        return self._reply(services.submit(self.get_object(), request.user, request))

    @extend_schema(request=None, responses={200: VMRequestDetailSerializer})
    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        """撤回（草稿或待核准）."""
        return self._reply(services.withdraw(self.get_object(), request.user, request))

    @extend_schema(request=None, responses={200: VMRequestDetailSerializer})
    @action(detail=True, methods=["post"])
    def retry(self, request, pk=None):
        """佈建失敗後重試（失敗 → 佈建中）."""
        return self._reply(services.retry(self.get_object(), request.user, request))
