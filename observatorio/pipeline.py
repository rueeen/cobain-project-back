from django.utils import timezone

from .analisis import analizar
from .busqueda import buscar
from .deduplicacion import deduplicar
from .fuentes import Descargador, descargar
from .models import EjecucionPipeline


def ejecutar_pipeline(limite=None):
    ejecucion = EjecucionPipeline.objects.create()
    resumen = {}
    descargador = Descargador()
    textos = {}
    try:
        resumen.update(buscar(limite))
        resumen.update(descargar(descargador, textos))
        resumen.update(analizar(descargador, textos))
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
