from django.core.management.base import BaseCommand

from apps.agents import services


class Command(BaseCommand):
    help = "立刻跑一次：標出失聯的主機、清掉超過保留天數的負載紀錄（平常由 Celery beat 定時跑）"

    def handle(self, *args, **opts):
        lost = services.mark_lost()
        purged = services.purge()
        self.stdout.write(f"失聯 {lost} 台；清掉負載紀錄 {purged['samples']} 筆、nonce {purged['nonces']} 筆")
