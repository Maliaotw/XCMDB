from celery import shared_task

from . import services


@shared_task(ignore_result=True)
def demo_boot() -> dict:
    return services.boot()


@shared_task(ignore_result=True)
def demo_reset() -> dict:
    return services.reset()


@shared_task(ignore_result=True)
def demo_tick() -> dict:
    return services.tick()


@shared_task(ignore_result=True)
def demo_reap() -> dict:
    """The local stack runs the reaper as its own process. The demo has one container: when its
    worker dies the whole container restarts, and `demo_boot` reaps on the way up; this catches
    the rest (a job whose heartbeat thread died while the worker lived)."""
    from apps.collect.runner import reap_stale
    from apps.configmgmt.runner import reap_stale as reap_config_runs
    from apps.provision.runner import reap_stale as reap_provisioning

    reaped = {"jobs": reap_stale(), "vm_requests": reap_provisioning(), "config_runs": reap_config_runs()}
    return {"reaped": reaped, "requeued": services.requeue_orphans()}


@shared_task(ignore_result=True)
def demo_heal() -> dict:
    return services.heal()
