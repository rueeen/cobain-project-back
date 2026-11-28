import json

from django.core.management.base import BaseCommand

from observatorio.fuentes import Descargador, descargar


class Command(BaseCommand):
    help = "Descarga artículos pendientes y conserva su huella."

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(descargar(Descargador()), ensure_ascii=False))
