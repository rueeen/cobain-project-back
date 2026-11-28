import json

from django.core.management.base import BaseCommand

from observatorio.busqueda import argumentos_fecha

from observatorio.busqueda import buscar


class Command(BaseCommand):
    help = "Busca noticias mediante Serper."

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int)
        argumentos_fecha(parser)
        parser.add_argument("--pagina", type=int, default=1)

    def handle(self, *args, **options):
        filtros = {campo: options[campo] for campo in ("periodo", "desde", "hasta", "pagina")}
        self.stdout.write(json.dumps(buscar(options["limite"], **filtros), ensure_ascii=False))
