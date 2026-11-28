import json

from django.core.management.base import BaseCommand

from observatorio.deduplicacion import deduplicar


class Command(BaseCommand):
    help = "Fusiona casos coincidentes entre medios."

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(deduplicar(), ensure_ascii=False))
