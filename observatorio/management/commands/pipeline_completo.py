import json

from django.core.management.base import BaseCommand

from observatorio.pipeline import ejecutar_pipeline


class Command(BaseCommand):
    help = "Ejecuta la búsqueda, descarga, análisis y deduplicación."

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int)

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(ejecutar_pipeline(options['limite']), ensure_ascii=False))
