from datetime import timedelta

from django.conf import settings
from django.core.management.base import CommandError
from django.utils import timezone

from .actualizacion_deis import actualizar_deis, ultima_actualizacion
from .analisis import analizar
from .articulos import reintentar_errores
from .busqueda import buscar
from .deduplicacion import deduplicar
from .fuentes import Descargador, descargar
from .listados import fuentes_activas, leer_listados
from .models import Articulo, EjecucionPipeline


def procesar_articulos(descargador, resumen, maximo, *, ids=None, preextraidos=None, progreso=None):
    textos = {}
    descargados = Articulo.objects.filter(estado=Articulo.Estado.DESCARGADO)
    if ids is not None:
        descargados = descargados.filter(pk__in=ids)
    descargados = list(descargados.order_by("pk").values_list("pk", flat=True)[:maximo])
    try:
        descarga = descargar(
            descargador, textos, limite=maximo - len(descargados), ids=ids,
            preextraidos=preextraidos, progreso=progreso,
        )
        analisis = analizar(descargador, textos, ids=[*descargados, *textos], progreso=progreso)
        for contadores in (descarga, analisis):
            for clave, cantidad in contadores.items():
                resumen[clave] = resumen.get(clave, 0) + cantidad
    finally:
        textos.clear()


def ejecutar_pipeline(limite=None, limite_articulos=None, *, periodo=None, desde=None, hasta=None,
                      max_paginas=1, todas=False, consulta_ids=None, historico=False, dominios=None,
                      incluir_listados=True, incluir_serper=True, progreso=None):
    rotacion = periodo is None and desde is None and hasta is None
    ejecucion = EjecucionPipeline.objects.create()
    resumen = dict.fromkeys((
        "fuentes_leidas", "paginas_leidas", "urls_nuevas_listados", "sin_coincidencia", "errores_fuente",
        "consultas_serper", "consultas_omitidas", "articulos_nuevos", "urls_redireccion_resueltas",
        "urls_no_resueltas", "duplicados",
    ), 0)
    descargador = Descargador()
    maximo = max(0, settings.MAX_ARTICULOS_POR_EJECUCION)
    if limite_articulos is not None:
        maximo = max(0, min(maximo, limite_articulos))
    try:
        if settings.DEIS_ACTUALIZAR_EN_PIPELINE and not historico:
            anterior = ultima_actualizacion()
            if not anterior or anterior.fecha_descarga <= timezone.now() - timedelta(days=7):
                try:
                    resumen["deis"] = actualizar_deis()
                except CommandError as error:
                    resumen["deis"] = {"estado": "error", "mensaje": str(error)}
                    resumen["errores_deis"] = 1
        fuentes = list(fuentes_activas(dominios)) if incluir_listados else []
        serper = incluir_serper and settings.SERPER_ACTIVO
        if not fuentes and not serper:
            ejecucion.estado = "sin_fuentes"
            resumen["mensaje"] = "No hay fuentes de listado activas y Serper está desactivado."
            return {"id": ejecucion.pk, "estado": ejecucion.estado, **resumen}

        resumen["reintentos"] = reintentar_errores()

        def procesar_pagina(ids, preextraidos):
            if not maximo:
                return
            pendientes = list(Articulo.objects.filter(pk__in=ids, estado__in=[
                Articulo.Estado.PENDIENTE, Articulo.Estado.DESCARGADO,
            ]).values_list("pk", flat=True))
            for inicio in range(0, len(pendientes), maximo):
                procesar_articulos(
                    descargador, resumen, maximo, ids=pendientes[inicio:inicio + maximo],
                    preextraidos=preextraidos, progreso=progreso,
                )

        if historico:
            leer_listados(
                descargador, fuentes, resumen, desde=desde, hasta=hasta,
                procesar=procesar_pagina, progreso=progreso,
            )
        else:
            leer_listados(descargador, fuentes, resumen, progreso=progreso)
        if serper:
            busqueda = buscar(
                limite, periodo, desde, hasta, max_paginas=max_paginas, todas=todas,
                rotacion=rotacion, consulta_ids=consulta_ids,
            )
            if fuentes:
                busqueda.pop("estado", None)
                busqueda.pop("mensaje", None)
            resumen.update(busqueda)
        if not historico and resumen.get("estado") != "sin_consultas":
            procesar_articulos(descargador, resumen, maximo, progreso=progreso)
        if resumen.get("estado") != "sin_consultas":
            resumen.update(deduplicar())
    except Exception:
        ejecucion.estado = "error"
        raise
    else:
        ejecucion.estado = resumen.pop("estado", None) or ("con_errores" if any(
            valor for clave, valor in resumen.items() if clave.startswith("errores_")
        ) else "completado")
    finally:
        ejecucion.fin = timezone.now()
        ejecucion.resumen = resumen
        ejecucion.save(update_fields=["fin", "estado", "resumen"])
    return {"id": ejecucion.pk, "estado": ejecucion.estado, **resumen}
