from celery import shared_task

from . import runner


@shared_task(acks_late=True, reject_on_worker_lost=True, ignore_result=True)
def provision_vm_task(request_id: int) -> None:
    runner.run(request_id)
