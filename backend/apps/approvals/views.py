import django_filters
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.rbac.drf import ScopedViewSetMixin

from . import services
from .models import ApprovalKind, ApprovalRequest, ApprovalStatus
from .serializers import ApprovalRequestSerializer, DecisionSerializer


class ApprovalFilter(django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(choices=ApprovalStatus.choices)
    kind = django_filters.ChoiceFilter(choices=ApprovalKind.choices)
    requester = django_filters.NumberFilter()

    class Meta:
        model = ApprovalRequest
        fields = ["status", "kind", "requester"]


class ApprovalRequestViewSet(
    ScopedViewSetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """審批. 申請單由各自的功能建立（例如 VM 申請送出時）；這裡只看和決定。

    核准或駁回要該業務線的 `approval.decide`，而且不能審批自己送的申請（資料庫也擋）。
    同一張申請只能被決定一次：第二個人會拿到 409。
    """

    queryset = ApprovalRequest.objects.select_related("node", "requester", "decided_by", "vm_request", "config_run")
    serializer_class = ApprovalRequestSerializer
    view_permission = "request.view"
    change_permission = "approval.decide"
    action_permissions = {"approve": "approval.decide", "reject": "approval.decide"}
    filterset_class = ApprovalFilter
    ordering = ["-created_at", "-id"]

    def _decide(self, request, approve: bool):
        approval = self.get_object()
        body = DecisionSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        approval = services.decide(
            approval, request.user, approve=approve, comment=body.validated_data["comment"], request=request
        )
        return Response(self.get_serializer(self.get_queryset().get(pk=approval.pk)).data)

    @extend_schema(request=DecisionSerializer, responses={200: ApprovalRequestSerializer})
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        """核准."""
        return self._decide(request, True)

    @extend_schema(request=DecisionSerializer, responses={200: ApprovalRequestSerializer})
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        """駁回."""
        return self._decide(request, False)
