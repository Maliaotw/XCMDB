from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _sync(sender, **kwargs):
    from .services import sync_registry

    sync_registry()


class RbacConfig(AppConfig):
    name = "apps.rbac"
    verbose_name = "權限"

    def ready(self):
        post_migrate.connect(_sync, sender=self)
