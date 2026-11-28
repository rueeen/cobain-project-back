import re

import requests
from django.db import transaction
from django.utils import timezone

from .articulos import ErrorArticulo
from .lectores import leer_pagina
from .models import Articulo, FuenteListado


def fuentes_activas(dominios=None):
    fuentes = FuenteListado.objects.filter(activa=True, medio__activo=True).select_related("medio")
    if dominios:
        fuentes = fuentes.filter(medio__dominio__in=dominios)
    return fuentes.order_by("pk")


def limite_paginas(fuente, historico):
    if fuente.tipo == FuenteListado.Tipo.RSS or (
        fuente.tipo == FuenteListado.Tipo.HTML and not fuente.patron_paginacion
    ):
        return 1
    return fuente.max_paginas_historico if historico else fuente.max_paginas_diario


def guardar_notas(fuente, notas):
    nuevos = 0
    ids = []
    for url, fecha in notas:
        articulo, creado = Articulo.objects.get_or_create(url=url, defaults={
            "medio": fuente.medio, "fecha_publicacion": fecha, "titulo": "Nota de prensa",
        })
        if fecha and articulo.fecha_publicacion is None:
            Articulo.objects.filter(pk=articulo.pk, fecha_publicacion__isnull=True).update(
                fecha_publicacion=fecha,
            )
        ids.append(articulo.pk)
        nuevos += creado
    return nuevos, ids


def fechar_notas(fuente, notas, descargador, desde, hasta, resumen, progreso=None):
    existentes = Articulo.objects.in_bulk((url for url, _ in notas), field_name="url")
    fechas = []
    por_fechar = sum(not (fecha or (url in existentes and existentes[url].fecha_publicacion))
                     for url, fecha in notas)
    descargas = 0
    seleccion = []
    preextraidos = {}
    for url, fecha in notas:
        articulo = existentes.get(url)
        fecha = fecha or (articulo.fecha_publicacion if articulo else None)
        if fecha is None:
            descargas += 1
            if progreso and (descargas == 1 or descargas % 10 == 0 or descargas == por_fechar):
                progreso(f"Descargando {descargas}/{por_fechar}… (buscando fecha)")
            try:
                texto, fecha = descargador.extraer(articulo or Articulo(url=url, medio=fuente.medio))
            except (OSError, ValueError, requests.RequestException):
                resumen["errores_descarga"] = resumen.get("errores_descarga", 0) + 1
            else:
                if fecha and desde <= fecha <= hasta:
                    preextraidos[url] = (texto, fecha)
        fechas.append(fecha)
        if fecha and desde <= fecha <= hasta:
            seleccion.append((url, fecha))
    anteriores = bool(fechas) and all(fecha and fecha < desde for fecha in fechas)
    return seleccion, preextraidos, anteriores


def guardar_avance(fuente, rango, pagina, completo):
    with transaction.atomic():
        actual = FuenteListado.objects.select_for_update().get(pk=fuente.pk)
        previo = actual.avance_historico.get(rango, {})
        if pagina >= previo.get("pagina", 0):
            actual.avance_historico[rango] = {
                "pagina": pagina, "completo": completo or previo.get("completo", False),
            }
            actual.save(update_fields=["avance_historico"])


def leer_listados(descargador, fuentes, resumen, *, desde=None, hasta=None, procesar=None, progreso=None):
    historico = desde is not None
    rango = f"{desde}:{hasta}" if historico else None
    for numero, fuente in enumerate(fuentes, 1):
        avance = fuente.avance_historico.get(rango, {}) if historico else {}
        if avance.get("completo"):
            continue
        tope = limite_paginas(fuente, historico)
        inicio = avance.get("pagina", 0) + 1
        if inicio > tope:
            continue
        estado = "ok"
        detalle = ""
        resumen["fuentes_leidas"] += 1
        try:
            for pagina in range(inicio, tope + 1):
                notas, _ = leer_pagina(descargador, fuente, pagina, desde=desde, hasta=hasta)
                resumen["paginas_leidas"] += 1
                seleccion, preextraidos, anteriores = notas, {}, False
                if historico:
                    seleccion, preextraidos, anteriores = fechar_notas(
                        fuente, notas, descargador, desde, hasta, resumen, progreso,
                    )
                nuevos, ids = guardar_notas(fuente, seleccion)
                resumen["urls_nuevas_listados"] += nuevos
                if progreso:
                    progreso(f"Fuente {numero}/{len(fuentes)} · {fuente.medio.nombre} · "
                             f"página {pagina} · {nuevos} notas nuevas")
                if historico:
                    if ids:
                        procesar(ids, preextraidos)
                    terminado = anteriores or not notas or pagina == tope
                    guardar_avance(fuente, rango, pagina, terminado)
                    if terminado:
                        break
                elif not nuevos:
                    break
        except (OSError, ValueError, requests.RequestException, re.error) as error:
            estado = error.codigo if isinstance(error, ErrorArticulo) else "error_lectura"
            if isinstance(error, ErrorArticulo):
                causa = f"HTTP {error.http}" if error.http else error.codigo
            else:
                causa = type(error).__name__
            detalle = f"p{pagina}: {causa}"[:200]
            resumen["errores_fuente"] += 1
        finally:
            FuenteListado.objects.filter(pk=fuente.pk).update(
                ultima_lectura=timezone.now(), ultimo_estado=estado, ultimo_error_detalle=detalle,
            )
