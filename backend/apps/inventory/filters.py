import django_filters
from django.db.models import Q

from apps.org.models import BusinessNode

from .models import ManagedState, Resource, ResourceKind, Source, Status


class ResourceFilter(django_filters.FilterSet):
    node = django_filters.NumberFilter(method="filter_node", label="業務線節點（含整棵子樹）")
    unassigned = django_filters.BooleanFilter(field_name="node", lookup_expr="isnull", label="只看未歸屬")
    kind = django_filters.MultipleChoiceFilter(choices=ResourceKind.choices)
    source = django_filters.MultipleChoiceFilter(choices=Source.choices)
    status = django_filters.MultipleChoiceFilter(choices=Status.choices)
    managed_state = django_filters.MultipleChoiceFilter(choices=ManagedState.choices)
    owner = django_filters.NumberFilter()
    gone = django_filters.BooleanFilter(
        field_name="gone_at", lookup_expr="isnull", exclude=True, label="只看已消失（false＝只看還在的）"
    )
    collected_by = django_filters.NumberFilter(label="採集來源")
    q = django_filters.CharFilter(method="filter_q", label="名稱或 IP")

    class Meta:
        model = Resource
        fields = [
            "node",
            "unassigned",
            "kind",
            "source",
            "status",
            "managed_state",
            "owner",
            "gone",
            "collected_by",
            "q",
        ]

    def filter_node(self, queryset, name, value):
        path = BusinessNode.objects.filter(pk=value).values_list("path", flat=True).first()
        if path is None:
            return queryset.none()
        return queryset.filter(node__path__startswith=path)

    def filter_q(self, queryset, name, value):
        value = value.strip()
        if not value:
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(ip__startswith=value))
