import json

from django.core.management.base import BaseCommand
from django.core.serializers.json import DjangoJSONEncoder

from observatorio.actualizacion_deis import actualizar_deis


class Command(BaseCommand):
    help = "Descarga e importa la última publicación preliminar del DEIS."

    def add_arguments(self, parser):
        parser.add_argument("--url")
        parser.add_argument("--dias-atras", type=int, default=21)
        parser.add_argument("--solo-columnas", action="store_true")
        parser.add_argument("--forzar", action="store_true")

    def handle(self, *args, **options):
        resultado = actualizar_deis(**{
            clave: options[clave] for clave in ("url", "dias_atras", "solo_columnas", "forzar")
        })
        self.stdout.write(json.dumps(resultado, ensure_ascii=False, cls=DjangoJSONEncoder, indent=2))
