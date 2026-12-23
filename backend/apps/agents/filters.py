import django_filters

from apps.inventory.models import ManagedState, ResourceKind

from .models import Agent


class AgentFilter(django_filters.FilterSet):
    # Plain ids, not ModelChoiceFilters: those validate against every resource and answer 400 for an id
    # that doesn't exist but 200 for one outside your scope (an existence oracle).
    resource = django_filters.NumberFilter(field_name="resource_id")
    resource__kind = django_filters.ChoiceFilter(field_name="resource__kind", choices=ResourceKind.choices)
    resource__managed_state = django_filters.ChoiceFilter(
        field_name="resource__managed_state", choices=ManagedState.choices
    )

    class Meta:
        model = Agent
        fields = ["resource", "resource__kind", "resource__managed_state"]
