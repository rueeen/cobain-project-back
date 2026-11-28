from django.core.management.base import BaseCommand

from observatorio.excel import generar_excel, nombre_excel


class Command(BaseCommand):
    help = "Genera el informe Excel con datos de prensa e información oficial."

    def add_arguments(self, parser):
        parser.add_argument("--salida")

    def handle(self, *args, **options):
        ruta = options["salida"] or nombre_excel()
        generar_excel(ruta)
        self.stdout.write(ruta)
