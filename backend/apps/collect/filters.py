import django_filters

from .models import ChangeAction, ChangeRecord, Job, JobStatus

# Ids are plain numbers, not ModelChoiceFilters: those validate against the whole table, so an
# out-of-scope id (200, empty) and a missing one (400) would answer differently — an existence oracle.


class JobFilter(django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(choices=JobStatus.choices)
    source = django_filters.NumberFilter()

    class Meta:
        model = Job
        fields = ["source", "status", "trigger"]


class ChangeFilter(django_filters.FilterSet):
    action = django_filters.MultipleChoiceFilter(choices=ChangeAction.choices)
    since = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="gte")
    q = django_filters.CharFilter(field_name="resource_name", lookup_expr="icontains", label="資源名稱")
    job = django_filters.NumberFilter()
    source = django_filters.NumberFilter()
    resource = django_filters.NumberFilter()

    class Meta:
        model = ChangeRecord
        fields = ["job", "source", "resource", "resource_kind", "action", "since", "q"]
