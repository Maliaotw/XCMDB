"""Collectors: one per upstream kind. Each returns a `Snapshot`; none of them touch the database."""

from .base import CollectError, ConfigError, Credentials, Item, Snapshot

__all__ = ["CollectError", "ConfigError", "Credentials", "Item", "Snapshot", "get_collector"]


def get_collector(kind: str):
    """The collector class for a source kind. Imported lazily so a missing SDK only breaks its own kind."""
    from django.conf import settings

    from apps.collect.models import SourceKind

    if settings.DEMO_LITE:  # the public demo runs no simulators: replay what they returned
        from apps.demo.replay import ReplayCollector

        return ReplayCollector
    if kind == SourceKind.VCENTER:
        from .vsphere import VSphereCollector

        return VSphereCollector
    if kind == SourceKind.REDFISH:
        from .redfish import RedfishCollector

        return RedfishCollector
    if kind == SourceKind.AWS:
        from .cloud import AwsCollector

        return AwsCollector
    if kind == SourceKind.ALIYUN:
        from .cloud import AliyunCollector

        return AliyunCollector
    raise ConfigError(f"不支援的來源類型：{kind}")
