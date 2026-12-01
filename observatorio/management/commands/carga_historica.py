import json
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings

from django.core.management.base import BaseCommand, CommandError

from observatorio.busqueda import construir_tbs, consultas_activas
from observatorio.listados import fuentes_activas, limite_paginas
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
        parser.add_argument("--tramo", choices=MESES_POR_TRAMO, default="anual")
        parser.add_argument("--max-paginas", type=int, default=3)
        parser.add_argument("--medios", nargs="+", metavar="DOMINIO")
        parser.add_argument("--terminos", nargs="+", metavar="TERMINO")
        parser.add_argument("--confirmar", action="store_true")

    def progreso(self, mensaje):
        self.stdout.write(mensaje)
        self.stdout.flush()

    def handle(self, *args, **options):
        desde, hasta = options["desde"], options["hasta"]
        paginas = options["max_paginas"]
        if desde > hasta or paginas < 1:
            raise CommandError("Revisa el orden de las fechas y usa al menos una página.")
        dominios = [dominio.lower() for dominio in options["medios"] or []]
        fuentes = list(fuentes_activas(dominios))
        rango = f"{desde}:{hasta}"
        paginas_listados = notas = 0
        for fuente in fuentes:
            avance = fuente.avance_historico.get(rango, {})
            restantes = 0 if avance.get("completo") else max(
                0, limite_paginas(fuente, historico=True) - avance.get("pagina", 0),
            )
            if fuente.tipo == "id_secuencial":
                notas += restantes
                paginas_listados += int(bool(restantes and not avance.get("ancla")))
            else:
                paginas_listados += restantes
                notas += restantes * (50 if fuente.tipo == "wordpress_api" else 20)
        resultado = {
            "estimacion": {"fuentes": len(fuentes), "paginas": paginas_listados,
                           "notas": notas, "segundos_pausa": (paginas_listados + notas) * 2},
        }
        self.progreso(
            f"Listados: {len(fuentes)} fuentes, hasta {paginas_listados} páginas pendientes, "
            f"unas {notas} notas y unos {(paginas_listados + notas) * 2} s de pausas."
        )
        if options["confirmar"] and (fuentes or not settings.SERPER_ACTIVO):
            resumen = ejecutar_pipeline(
                desde=desde, hasta=hasta, historico=True, dominios=dominios, incluir_serper=False, progreso=self.progreso,
            )
            resultado.update(resumen)
            if resumen.get("mensaje"):
                self.progreso(resumen["mensaje"])
            self.progreso(
                f"Listados leídos: {resumen['paginas_leidas']} · "
                f"urls_nuevas_listados {resumen['urls_nuevas_listados']} · "
                f"sin_coincidencia {resumen['sin_coincidencia']} · errores_fuente {resumen['errores_fuente']}"
            )
        if settings.SERPER_ACTIVO:
            resultado["serper"] = self.cargar_serper(desde, hasta, dominios, paginas, options)
        self.progreso(json.dumps(resultado, ensure_ascii=False))

    def cargar_serper(self, desde, hasta, dominios, paginas, options):
        tandas = list(rangos(desde, hasta, MESES_POR_TRAMO[options["tramo"]]))
        seleccion = consultas_activas()
        if dominios:
            seleccion = seleccion.filter(medio__dominio__in=dominios)
        if options["terminos"]:
            seleccion = seleccion.filter(termino__in=options["terminos"])
        consultas = list(seleccion.values_list("pk", flat=True))
        filtros = {construir_tbs(desde=inicio, hasta=fin) for inicio, fin in tandas}
        omitidas = RegistroBusqueda.objects.filter(
            consulta_id__in=consultas, tbs__in=filtros, pagina__gte=1, pagina__lte=paginas, estado_http=200,
        ).order_by().values("consulta_id", "tbs", "pagina").distinct().count()
        total = len(tandas) * len(consultas) * paginas
        try:
            tarifa = Decimal(str(settings.SERPER_USD_POR_1000))
            if not tarifa.is_finite() or tarifa < 0:
                raise InvalidOperation
        except InvalidOperation as error:
            raise CommandError("SERPER_USD_POR_1000 debe ser un número no negativo.") from error
        costo = Decimal(total - omitidas) * tarifa / 1000
        self.progreso(
            f"{len(tandas)} rangos × {len(consultas)} consultas × {paginas} páginas = "
            f"{total} consultas máximas. Registradas: {omitidas}. Restantes como máximo: {total - omitidas}. "
            f"Costo estimado restante: USD {costo:.3f}."
        )
        resultado = {"consultas_maximas": total, "consultas_omitidas": omitidas,
                     "costo_estimado_usd": str(costo), "ejecuciones": []}
        if not options["confirmar"] or not consultas:
            return resultado
        for indice, (inicio, fin) in enumerate(tandas, 1):
            resumen = ejecutar_pipeline(
                desde=inicio, hasta=fin, max_paginas=paginas, todas=True, consulta_ids=consultas,
                incluir_listados=False, progreso=self.progreso,
            )
            resultado["ejecuciones"].append(resumen)
            self.progreso(
                f"Rango {indice}/{len(tandas)} · consultas {resumen['consultas_serper']} · "
                f"articulos_nuevos {resumen['articulos_nuevos']} · omitidas {resumen['consultas_omitidas']} · "
                f"redirecciones resueltas {resumen['urls_redireccion_resueltas']}"
            )
        return resultado
