from django.core.management.base import BaseCommand

from apps.demo import services


class Command(BaseCommand):
    help = "重置公開 demo：重建示範資料、每個來源先採集一次、更新模擬 agent 清單"

    def add_arguments(self, parser):
        parser.add_argument("--if-stale", action="store_true", help="只有超過 DEMO_RESET_HOURS 才重置")

    def handle(self, *args, **opts):
        from apps.demo.models import DemoState

        if opts["if_stale"] and not services.needs_reset(DemoState.get()):
            self.stdout.write("demo 資料還新，不重置")
            return
        self.stdout.write(f"demo 已重置：{services.reset()}")
