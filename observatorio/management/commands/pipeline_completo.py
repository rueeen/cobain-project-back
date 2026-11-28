import json

from django.core.management.base import BaseCommand

from observatorio.busqueda import argumentos_fecha

from observatorio.pipeline import ejecutar_pipeline


class Command(BaseCommand):
    help = "Ejecuta la búsqueda, descarga, análisis y deduplicación."

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int)
        argumentos_fecha(parser)

    def handle(self, *args, **options):
        filtros = {campo: options[campo] for campo in ("periodo", "desde", "hasta")}
        self.stdout.write(json.dumps(ejecutar_pipeline(options["limite"], **filtros), ensure_ascii=False))
