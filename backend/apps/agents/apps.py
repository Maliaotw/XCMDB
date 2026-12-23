from django.apps import AppConfig


class AgentsConfig(AppConfig):
    name = "apps.agents"
    verbose_name = "Agent 與負載"

    def ready(self):
        from . import schema  # noqa: F401  (registers the OpenAPI security scheme)
