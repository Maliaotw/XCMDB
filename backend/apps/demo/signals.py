from celery.signals import worker_ready


@worker_ready.connect
def _boot(sender=None, **kwargs):
    from .tasks import demo_boot

    demo_boot.delay()
