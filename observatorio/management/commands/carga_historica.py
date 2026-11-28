from datetime import date, timedelta

from django.core.management.base import BaseCommand, CommandError

from observatorio.busqueda import construir_tbs, consultas_activas
from observatorio.models import RegistroBusqueda
from observatorio.pipeline import ejecutar_pipeline


MESES_POR_TRAMO = {"mensual": 1, "trimestral": 3, "anual": 12}


def rangos(desde, hasta, meses):
    while desde <= hasta:
        indice = ((desde.month - 1) // meses + 1) * meses
        anio = desde.year + indice // 12
        fin = hasta
        if anio <= date.max.year:
            siguiente = date(anio, indice % 12 + 1, 1)
            fin = min(hasta, siguiente - timedelta(days=1))
        yield desde, fin
        if fin == hasta:
            break
        desde = fin + timedelta(days=1)


class Command(BaseCommand):
    help = "Estima o ejecuta una carga histórica por rangos de calendario."

    def add_arguments(self, parser):
        parser.add_argument("--desde", type=date.fromisoformat, required=True)
        parser.add_argument("--hasta", type=date.fromisoformat, required=True)
        parser.add_argument("--tramo", choices=MESES_POR_TRAMO, default="trimestral")
        parser.add_argument("--max-paginas", type=int, default=2)
        parser.add_argument("--confirmar", action="store_true")

    def handle(self, *args, **options):
        desde, hasta = options["desde"], options["hasta"]
        paginas = options["max_paginas"]
        if desde > hasta or paginas < 1:
            raise CommandError("Revisa el orden de las fechas y usa al menos una página.")
        tandas = list(rangos(desde, hasta, MESES_POR_TRAMO[options["tramo"]]))
        consultas = list(consultas_activas().values_list("pk", flat=True))
        filtros = {construir_tbs(desde=inicio, hasta=fin) for inicio, fin in tandas}
        omitidas = RegistroBusqueda.objects.filter(
            consulta_id__in=consultas, tbs__in=filtros, pagina__gte=1, pagina__lte=paginas, estado_http=200,
        ).order_by().values("consulta_id", "tbs", "pagina").distinct().count()
        total = len(tandas) * len(consultas) * paginas
        self.stdout.write(
            f"{len(tandas)} rangos × {len(consultas)} consultas × {paginas} páginas = "
            f"{total} consultas máximas. Registradas: {omitidas}. Restantes como máximo: {total - omitidas}."
        )
        if not options["confirmar"]:
            return
        for indice, (inicio, fin) in enumerate(tandas, 1):
            resumen = ejecutar_pipeline(desde=inicio, hasta=fin, max_paginas=paginas, todas=True)
            self.stdout.write(
                f"Rango {indice}/{len(tandas)} · consultas {resumen['consultas_serper']} · "
                f"nuevos {resumen['articulos_nuevos']} · omitidas {resumen['consultas_omitidas']}"
            )
