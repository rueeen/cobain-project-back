from datetime import date, timedelta
from urllib.parse import unquote, urlsplit

import requests
from django.conf import settings
from django.core.management.base import CommandError
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from .fuentes import pertenece, url_publicable
from .models import Articulo, ConsultaBusqueda, Medio, RegistroBusqueda
from .redirecciones import HOSTS_GOOGLE, ResolverGoogle, es_redireccion_google

PERIODOS = ("d", "w", "m", "y")
RESULTADOS_POR_PAGINA = 10
SIN_CONSULTAS = "No hay consultas activas. Ejecuta: python manage.py sembrar_consultas"


def construir_tbs(periodo=None, desde=None, hasta=None):
    if desde is not None or hasta is not None:
        if periodo or not isinstance(desde, date) or not isinstance(hasta, date):
            raise ValueError("Indica un periodo o las dos fechas del rango.")
        if desde > hasta:
            raise ValueError("Desde debe ser anterior o igual a hasta.")
        return f"cdr:1,cd_min:{desde:%m/%d/%Y},cd_max:{hasta:%m/%d/%Y}"
    if periodo is not None:
        if periodo not in PERIODOS:
            raise ValueError("Periodo inválido. Usa d, w, m o y.")
        return f"qdr:{periodo}"
    return ""


def argumentos_fecha(parser):
    parser.add_argument("--periodo", choices=PERIODOS)
    parser.add_argument("--desde", type=date.fromisoformat, metavar="AAAA-MM-DD")
    parser.add_argument("--hasta", type=date.fromisoformat, metavar="AAAA-MM-DD")


def consultas_activas():
    return ConsultaBusqueda.objects.filter(activa=True).filter(
        Q(medio__isnull=True) | Q(medio__activo=True)
    ).select_related("medio").order_by("ultima_ejecucion", "pk")


def acepta(medio, host, ruta):
    prefijo = unquote(medio.ruta).rstrip("/").lower()
    return pertenece(host, medio.dominio) and (
        not prefijo or ruta == prefijo or ruta.startswith(prefijo + "/")
    )


def preparar_enlaces(resultados, medios, resolver):
    contadores = dict.fromkeys((
        "urls_invalidas", "urls_fuera_de_medio", "urls_redireccion_resueltas", "urls_no_resueltas",
    ), 0)
    enlaces = []

    def medio_del_enlace(url, host):
        if host in HOSTS_GOOGLE:
            return None
        ruta = unquote(urlsplit(url).path).lower()
        return next((medio for medio in medios if acepta(medio, host, ruta)), None)

    def es_editorial(url):
        try:
            return medio_del_enlace(*url_publicable(url)) is not None
        except ValueError:
            return False

    for resultado in resultados:
        enlace = resultado.get("link") if isinstance(resultado, dict) else None
        if not isinstance(enlace, str):
            contadores["urls_invalidas"] += 1
            continue
        try:
            redireccion = es_redireccion_google(enlace)
            if redireccion:
                enlace = resolver.resolver(enlace, es_editorial)
                if not enlace:
                    contadores["urls_no_resueltas"] += 1
                    continue
            url, host = url_publicable(enlace)
        except ValueError:
            contadores["urls_invalidas"] += 1
            continue
        medio = medio_del_enlace(url, host)
        if not medio:
            contadores["urls_fuera_de_medio"] += 1
            continue
        if redireccion:
            contadores["urls_redireccion_resueltas"] += 1
        enlaces.append((url, medio))
    return enlaces, contadores


def pedir_pagina(sesion, consulta, tbs, pagina, medios, resumen, resolver):
    if not settings.SERPER_API_KEY:
        raise CommandError("Configura SERPER_API_KEY.")
    registro = RegistroBusqueda.objects.create(consulta=consulta, tbs=tbs, pagina=pagina)
    consulta.ultima_ejecucion = timezone.now()
    consulta.save(update_fields=["ultima_ejecucion"])
    resumen["consultas_serper"] += 1
    parametros = {"q": consulta.texto, "gl": "cl", "hl": "es", "num": RESULTADOS_POR_PAGINA,
                  "page": pagina}
    if tbs:
        parametros["tbs"] = tbs
    try:
        respuesta = sesion.post(
            "https://google.serper.dev/search", timeout=15, allow_redirects=False,
            headers={"X-API-KEY": settings.SERPER_API_KEY}, json=parametros,
        )
        if respuesta.status_code != 200:
            registro.estado_http = respuesta.status_code
            registro.save(update_fields=["estado_http"])
            resumen["errores_serper"] += 1
            return None
        resultados = respuesta.json().get("organic", [])
        if not isinstance(resultados, list):
            raise ValueError("Resultados inválidos.")
    except (requests.RequestException, ValueError, AttributeError):
        resumen["errores_serper"] += 1
        return None
    enlaces, contadores = preparar_enlaces(resultados, medios, resolver)
    with transaction.atomic():
        registro.resultados = len(resultados)
        for url, medio in enlaces:
            _, creado = Articulo.objects.get_or_create(
                url=url, defaults={"medio": medio, "titulo": "Nota de prensa"},
            )
            registro.nuevos += creado
        registro.resueltas = contadores["urls_redireccion_resueltas"]
        registro.no_resueltas = contadores["urls_no_resueltas"]
        registro.fuera_de_medio = contadores["urls_fuera_de_medio"]
        registro.estado_http = 200
        registro.save(update_fields=["resultados", "nuevos", "estado_http", "resueltas",
                                     "no_resueltas", "fuera_de_medio"])
    for clave, cantidad in contadores.items():
        resumen[clave] += cantidad
    resumen["articulos_nuevos"] += registro.nuevos
    return registro


def planificar_consultas(consultas, tbs, rotacion, resumen):
    if not rotacion:
        return [(consulta, tbs) for consulta in consultas]
    hoy = timezone.localdate()
    frecuencia = max(1, settings.FRECUENCIA_BUSQUEDA_DIAS)
    plan = []
    consultas = consultas.annotate(ultima_exitosa=Max(
        "registrobusqueda__fecha", filter=Q(registrobusqueda__estado_http=200),
    )).order_by("ultima_exitosa", "pk")
    for consulta in consultas:
        ultima = timezone.localdate(consulta.ultima_exitosa) if consulta.ultima_exitosa else None
        if ultima is None or (hoy - ultima).days >= frecuencia:
            desde = ultima - timedelta(days=2) if ultima else hoy - timedelta(days=30)
            plan.append((consulta, construir_tbs(desde=desde, hasta=hoy)))
    resumen["consultas_pendientes_hoy"] = len(plan)
    if not plan:
        resumen["mensaje"] = "No hay consultas programadas para hoy."
    return plan


def buscar(limite=None, periodo=None, desde=None, hasta=None, pagina=1, *,
           max_paginas=1, todas=False, rotacion=False, consulta_ids=None):
    try:
        tbs = construir_tbs(periodo, desde, hasta)
        if pagina < 1 or max_paginas < 1:
            raise ValueError("La página y el máximo de páginas deben ser positivos.")
    except ValueError as error:
        raise CommandError(str(error)) from error
    maximo = max(0, settings.MAX_BUSQUEDAS_POR_EJECUCION)
    if limite is not None:
        maximo = max(0, min(maximo, limite))
    resumen = {"consultas_serper": 0, "consultas_omitidas": 0, "articulos_nuevos": 0,
               "errores_serper": 0, "urls_invalidas": 0, "urls_fuera_de_medio": 0,
               "urls_redireccion_resueltas": 0, "urls_no_resueltas": 0}
    consultas = consultas_activas()
    if consulta_ids is not None:
        consultas = consultas.filter(pk__in=consulta_ids)
    if not consultas.exists():
        return {**resumen, "estado": "sin_consultas", "mensaje": SIN_CONSULTAS}
    plan = planificar_consultas(consultas, tbs, rotacion, resumen)
    medios = sorted(Medio.objects.filter(activo=True), key=lambda medio: -len(medio.dominio))
    with requests.Session() as sesion:
        resolver = ResolverGoogle(sesion)
        for consulta, tbs in plan:
            fuentes = [consulta.medio] if consulta.medio else medios
            for numero in range(pagina, pagina + max_paginas):
                previo = None
                if tbs.startswith("cdr:"):
                    previo = RegistroBusqueda.objects.filter(
                        consulta=consulta, tbs=tbs, pagina=numero, estado_http=200,
                    ).order_by("-pk").first()
                if previo:
                    resumen["consultas_omitidas"] += 1
                    registro = previo
                else:
                    if not todas and resumen["consultas_serper"] >= maximo:
                        return resumen
                    registro = pedir_pagina(sesion, consulta, tbs, numero, fuentes, resumen, resolver)
                if not registro or registro.resultados != RESULTADOS_POR_PAGINA or not registro.nuevos:
                    break
    return resumen
