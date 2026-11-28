import requests
from django.conf import settings
from django.core.management.base import CommandError
from django.utils import timezone

from .fuentes import pertenece, url_publicable
from .models import Articulo, BusquedaSerper, ConsultaBusqueda, Medio


def buscar(limite=None):
    maximo = max(0, settings.MAX_BUSQUEDAS_POR_EJECUCION)
    if limite is not None:
        maximo = max(0, min(maximo, limite))
    resumen = {"consultas_serper": 0, "articulos_nuevos": 0, "errores_serper": 0,
               "urls_omitidas": 0}
    consultas = list(ConsultaBusqueda.objects.filter(activa=True).order_by(
        "ultima_ejecucion", "pk"
    )[:maximo])
    if consultas and not settings.SERPER_API_KEY:
        raise CommandError("Configura SERPER_API_KEY.")
    medios = sorted(Medio.objects.filter(activo=True), key=lambda medio: -len(medio.dominio))
    with requests.Session() as sesion:
        for consulta in consultas:
            BusquedaSerper.objects.create()
            consulta.ultima_ejecucion = timezone.now()
            consulta.save(update_fields=["ultima_ejecucion"])
            resumen["consultas_serper"] += 1
            try:
                respuesta = sesion.post(
                    "https://google.serper.dev/search", timeout=15, allow_redirects=False,
                    headers={"X-API-KEY": settings.SERPER_API_KEY},
                    json={"q": consulta.texto, "gl": "cl", "hl": "es", "num": 10},
                )
                if respuesta.status_code != 200:
                    resumen["errores_serper"] += 1
                    continue
                resultados = respuesta.json().get("organic", [])
                if not isinstance(resultados, list):
                    raise ValueError("Resultados inválidos.")
            except (requests.RequestException, ValueError, AttributeError):
                resumen["errores_serper"] += 1
                continue
            for resultado in resultados:
                if not isinstance(resultado, dict) or not isinstance(resultado.get("link"), str):
                    continue
                try:
                    url, host = url_publicable(resultado["link"])
                except ValueError:
                    resumen["urls_omitidas"] += 1
                    continue
                medio = next((medio for medio in medios if pertenece(host, medio.dominio)), None)
                if medio:
                    _, creado = Articulo.objects.get_or_create(
                        url=url, defaults={"medio": medio, "titulo": "Nota de prensa"}
                    )
                    resumen["articulos_nuevos"] += creado
    return resumen
