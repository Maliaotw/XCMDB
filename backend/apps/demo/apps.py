from django.apps import AppConfig


class DemoConfig(AppConfig):
    name = "apps.demo"
    verbose_name = "公開 demo"

    def ready(self):
        from django.conf import settings

        from apps.configmgmt.executors import EXECUTORS

        from .executor import DemoSimExecutor

        EXECUTORS["demo-sim"] = DemoSimExecutor  # CONFIG_EXECUTOR under DEMO_LITE

        if settings.DEMO_LITE:
            from . import signals  # noqa: F401  (boots the demo when the Celery worker is ready)
