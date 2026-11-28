import json
from argparse import BooleanOptionalAction

from django.core.management.base import BaseCommand, CommandError

from observatorio.deis import guardar_deis, leer_deis


class Command(BaseCommand):
    help = "Importa años completos del DEIS desde un CSV, TXT o ZIP."

    def add_arguments(self, parser):
        parser.add_argument("ruta_csv")
        parser.add_argument("--encoding")
        parser.add_argument("--delimitador")
        parser.add_argument("--preliminar", action=BooleanOptionalAction, default=False)

    def handle(self, *args, **options):
        try:
            with open(options["ruta_csv"], "rb") as entrada:
                resumen, conteo = leer_deis(
                    entrada, str(options["ruta_csv"]), encoding=options["encoding"],
                    delimitador=options["delimitador"],
                )
        except OSError as error:
            raise CommandError(f"No se pudo abrir el archivo DEIS ({type(error).__name__}).") from None
        guardar_deis(resumen, conteo, options["preliminar"])
        self.stdout.write(f"Defunciones incluidas: {resumen['defunciones_incluidas']}. Grupos: {resumen['grupos']}.")
        self.stdout.write(f"Causas X no reconocidas: {resumen['causa_x_no_reconocida']}.")
        if resumen["causa_x_no_reconocida"]:
            self.stdout.write("Ejemplos: " + ", ".join(resumen["ejemplos_causa_x_no_reconocida"]))
        self.stdout.write(json.dumps(resumen["diagnostico_por_anio"], ensure_ascii=False))
        if resumen["mensaje"]:
            self.stdout.write(resumen["mensaje"])
