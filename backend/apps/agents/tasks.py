from celery import shared_task

from . import services


@shared_task(ignore_result=True)
def mark_lost_agents() -> int:
    return services.mark_lost()


@shared_task(ignore_result=True)
def purge_agent_data() -> dict:
    return services.purge()
