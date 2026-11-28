from django.conf import settings
from django.utils import timezone

from .analisis import analizar
from .articulos import reintentar_errores
from .busqueda import buscar
from .deduplicacion import deduplicar
from .fuentes import Descargador, descargar
from .models import Articulo, EjecucionPipeline


def ejecutar_pipeline(limite=None, limite_articulos=None, *, periodo=None, desde=None, hasta=None,
                      max_paginas=1, todas=False, consulta_ids=None):
    rotacion = periodo is None and desde is None and hasta is None
    ejecucion = EjecucionPipeline.objects.create()
    resumen = {}
    descargador = Descargador()
    textos = {}
    try:
        resumen["reintentos"] = reintentar_errores()
        resumen.update(buscar(
            limite, periodo, desde, hasta, max_paginas=max_paginas, todas=todas,
            rotacion=rotacion, consulta_ids=consulta_ids,
        ))
        if resumen.get("estado") == "sin_consultas":
            ejecucion.estado = "sin_consultas"
            return {"id": ejecucion.pk, "duplicados": 0, **resumen}
        maximo = max(0, settings.MAX_ARTICULOS_POR_EJECUCION)
        if limite_articulos is not None:
            maximo = max(0, min(maximo, limite_articulos))
        descargados = list(Articulo.objects.filter(
            estado=Articulo.Estado.DESCARGADO
        ).order_by("pk").values_list("pk", flat=True)[:maximo])
        resumen.update(descargar(descargador, textos, limite=maximo - len(descargados)))
        analisis = analizar(descargador, textos, ids=[*descargados, *textos])
        resumen["duplicados"] += analisis.pop("duplicados", 0)
        resumen.update(analisis)
        resumen.update(deduplicar())
    except Exception:
        ejecucion.estado = "error"
        raise
    else:
        ejecucion.estado = "con_errores" if any(
            valor for clave, valor in resumen.items() if clave.startswith("errores_")
        ) else "completado"
    finally:
        textos.clear()
        ejecucion.fin = timezone.now()
        ejecucion.resumen = resumen
        ejecucion.save(update_fields=["fin", "estado", "resumen"])
    return {"id": ejecucion.pk, "estado": ejecucion.estado, **resumen}
