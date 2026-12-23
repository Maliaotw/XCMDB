import django_filters

from .models import ChangeAction, ChangeRecord, Job, JobStatus


class JobFilter(django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(choices=JobStatus.choices)

    class Meta:
        model = Job
        fields = ["source", "status", "trigger"]


class ChangeFilter(django_filters.FilterSet):
    action = django_filters.MultipleChoiceFilter(choices=ChangeAction.choices)
    since = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="gte")
    q = django_filters.CharFilter(field_name="resource_name", lookup_expr="icontains", label="資源名稱")

    class Meta:
        model = ChangeRecord
        fields = ["job", "source", "resource", "resource_kind", "action", "since", "q"]
