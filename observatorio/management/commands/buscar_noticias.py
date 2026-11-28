import json

from django.core.management.base import BaseCommand

from observatorio.busqueda import buscar


class Command(BaseCommand):
    help = "Busca noticias mediante Serper."

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int)

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(buscar(options['limite']), ensure_ascii=False))
