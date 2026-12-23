from celery import shared_task

from . import runner


@shared_task(acks_late=True, reject_on_worker_lost=True, ignore_result=True)
def run_job_task(job_id: int) -> None:
    runner.run_job(job_id)


@shared_task(ignore_result=True)
def reap_stale_jobs() -> int:
    return runner.reap_stale()


@shared_task(ignore_result=True)
def schedule_due_sources() -> int:
    return runner.schedule_due()
