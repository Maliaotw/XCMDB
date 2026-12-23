from celery import shared_task

from . import runner


@shared_task(acks_late=True, reject_on_worker_lost=True, ignore_result=True)
def run_config_task(run_id: int) -> None:
    runner.run(run_id)
