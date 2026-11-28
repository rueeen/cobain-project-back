import json

from django.core.management.base import BaseCommand

from observatorio.analisis import analizar
from observatorio.fuentes import Descargador


class Command(BaseCommand):
    help = "Analiza los artículos descargados."

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(analizar(Descargador()), ensure_ascii=False))
