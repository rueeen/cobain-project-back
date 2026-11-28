import csv
import re
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from observatorio.models import CIE10, DatoOficialDEIS, tramo_etario


COLUMNAS = {
    "anio": "ANO_DEF",
    "comuna": "COMUNA_RESIDENCIA",
    "sexo": "SEXO",
    "edad": "EDAD_CANT",
    "unidad_edad": "EDAD_TIPO",
    "causa": "DIAG1",
}
COMUNA = "15101"
SEXOS_DEIS = {
    "1": "M", "M": "M", "masculino": "M", "hombre": "M",
    "2": "F", "F": "F", "femenino": "F", "mujer": "F",
}


def edad_en_anios(fila):
    unidad = fila[COLUMNAS["unidad_edad"]].strip()
    cantidad = fila[COLUMNAS["edad"]].strip()
    if not cantidad.isdecimal():
        return None
    edad = int(cantidad)
    if unidad == "1" and edad <= 125:
        return edad
    if unidad in {"2", "3", "4"} and edad < 99:
        return 0
    return None


class Command(BaseCommand):
    help = "Importa archivos DEIS de defunciones. Usa años completos para reemplazar su serie."

    def add_arguments(self, parser):
        parser.add_argument("ruta_csv")
        parser.add_argument("--encoding", default="utf-8-sig")
        parser.add_argument("--delimitador", default=";")

    def handle(self, *args, **options):
        conteo = Counter()
        anios = set()
        if len(options["delimitador"]) != 1:
            raise CommandError("El delimitador debe ser un carácter.")
        try:
            with open(options["ruta_csv"], encoding=options["encoding"], newline="") as entrada:
                lector = csv.DictReader(entrada, delimiter=options["delimitador"], strict=True)
                faltan = set(COLUMNAS.values()) - set(lector.fieldnames or ())
                if faltan:
                    raise CommandError(f"Faltan columnas: {', '.join(sorted(faltan))}.")
                for fila in lector:
                    if None in fila or any(fila[campo] is None for campo in COLUMNAS.values()):
                        raise CommandError(f"Fila incompleta o desalineada: {lector.line_num}.")
                    anio = int(fila[COLUMNAS["anio"]])
                    if not 1900 <= anio <= 2100:
                        raise ValueError
                    anios.add(anio)
                    comuna = fila[COLUMNAS["comuna"]].strip()
                    grupo = fila[COLUMNAS["causa"]].strip().upper()
                    if not re.fullmatch(r"X\d{2}(?:\.?[0-9])?", grupo):
                        continue
                    if comuna != COMUNA or not re.fullmatch(CIE10, grupo[:3]):
                        continue
                    sexo = fila[COLUMNAS["sexo"]].strip()
                    conteo[anio, SEXOS_DEIS.get(sexo, SEXOS_DEIS.get(sexo.lower(), "Sin dato")),
                           tramo_etario(edad_en_anios(fila)), grupo[:3]] += 1
        except (OSError, UnicodeError, ValueError, csv.Error) as error:
            raise CommandError(f"No se pudo importar el CSV ({type(error).__name__}).") from None
        if not anios:
            raise CommandError("El archivo no contiene defunciones.")
        with transaction.atomic():
            DatoOficialDEIS.objects.filter(comuna_codigo=COMUNA, anio__in=anios).delete()
            DatoOficialDEIS.objects.bulk_create([
                DatoOficialDEIS(anio=anio, comuna_codigo=COMUNA, sexo=sexo, tramo_etario=tramo,
                                grupo_cie10=grupo, cantidad=cantidad)
                for (anio, sexo, tramo, grupo), cantidad in conteo.items()
            ])
        self.stdout.write(f"Defunciones incluidas: {sum(conteo.values())}. Grupos: {len(conteo)}.")
