import re
import time
from datetime import datetime, timedelta
from tempfile import TemporaryFile
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from .deis import guardar_deis, leer_deis
from .fuentes import AGENTE
from .models import ActualizacionDEIS


HOST = "repositoriodeis.minsal.cl"
MAX_BYTES = 500 * 1024 * 1024
TIPOS_ZIP = {"application/zip", "application/x-zip-compressed", "application/octet-stream"}


def validar_url(url):
    try:
        partes = urlsplit(url)
        if (partes.scheme == "https" and partes.hostname == HOST and partes.port in (None, 443)
                and partes.username is None and partes.password is None and len(url) <= 700):
            return
    except ValueError:
        pass
    raise CommandError(f"La URL DEIS debe usar HTTPS y pertenecer a {HOST}.")


def tipo_zip(respuesta):
    return respuesta.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() in TIPOS_ZIP


def buscar_url(sesion, dias_atras):
    hoy = timezone.localdate()
    for dias in range(dias_atras + 1):
        if dias:
            time.sleep(1)
        fecha = hoy - timedelta(days=dias)
        try:
            url = settings.DEIS_URL_PLANTILLA.format(
                desde=settings.DEIS_ANIO_DESDE, hasta=settings.DEIS_ANIO_HASTA, fecha=fecha.strftime("%d%m%Y"),
            )
        except (ValueError, KeyError, IndexError) as error:
            raise CommandError("La plantilla DEIS_URL_PLANTILLA es inválida.") from error
        validar_url(url)
        with sesion.head(url, timeout=60, allow_redirects=False) as respuesta:
            estado = respuesta.status_code
            if estado == 200 and tipo_zip(respuesta):
                return url, fecha
        if estado in {403, 405, 501}:
            with sesion.get(url, stream=True, timeout=60, allow_redirects=False) as respuesta:
                if respuesta.status_code == 200 and tipo_zip(respuesta):
                    return url, fecha
    raise CommandError(
        f"No se encontró la base DEIS en los últimos {dias_atras} días. "
        "Revisa la URL en la página de datos abiertos y usa --url."
    )


def fecha_de_url(url):
    coincidencia = re.search(r"_(\d{8})\.zip$", urlsplit(url).path, re.IGNORECASE)
    if coincidencia:
        try:
            return datetime.strptime(coincidencia[1], "%d%m%Y").date()
        except ValueError:
            pass
    return None


def descargar_zip(sesion, url, archivo):
    with sesion.get(url, stream=True, timeout=60, allow_redirects=False) as respuesta:
        if respuesta.status_code != 200:
            raise CommandError(f"No se pudo descargar la base DEIS (HTTP {respuesta.status_code}).")
        longitud = respuesta.headers.get("Content-Length", "")
        if longitud.isdecimal() and int(longitud) > MAX_BYTES:
            raise CommandError("La descarga DEIS supera 500 MB.")
        total = 0
        for bloque in respuesta.iter_content(1024 * 1024):
            total += len(bloque)
            if total > MAX_BYTES:
                raise CommandError("La descarga DEIS supera 500 MB.")
            archivo.write(bloque)
    archivo.seek(0)


def ultima_actualizacion():
    return ActualizacionDEIS.objects.filter(estado="ok").order_by("-fecha_descarga", "-pk").first()


def resumen_actualizacion(actualizacion):
    return {
        "estado": actualizacion.estado, "fecha_publicacion": actualizacion.fecha_publicacion.isoformat() if actualizacion.fecha_publicacion else None,
        "fecha_descarga": actualizacion.fecha_descarga.isoformat(), "anios": actualizacion.anios,
        "filas_leidas": actualizacion.filas_leidas,
        "defunciones_incluidas": actualizacion.defunciones_incluidas,
        "causa_x_no_reconocida": actualizacion.causa_x_no_reconocida,
        "diagnostico_por_anio": actualizacion.diagnostico_por_anio,
        "columnas_detectadas": actualizacion.columnas_detectadas, "preliminar": actualizacion.preliminar,
        "mensaje": actualizacion.mensaje,
    }


def actualizar_deis(url=None, dias_atras=21, solo_columnas=False, forzar=False):
    if not 0 <= dias_atras <= (timezone.localdate() - datetime(1900, 1, 1).date()).days:
        raise CommandError("--dias-atras está fuera del rango permitido.")
    if url:
        validar_url(url)
    fecha = fecha_de_url(url) if url else None
    try:
        with requests.Session() as sesion:
            sesion.headers["User-Agent"] = AGENTE
            if not url:
                url, fecha = buscar_url(sesion, dias_atras)
            if not (forzar or solo_columnas):
                previa = ActualizacionDEIS.objects.filter(url=url, estado="ok").order_by("-pk").first()
                if previa:
                    return {**resumen_actualizacion(previa), "estado": "sin_cambios",
                            "mensaje": f"Esta publicación DEIS ya fue importada. {previa.mensaje}".strip()}
            with TemporaryFile() as archivo:
                descargar_zip(sesion, url, archivo)
                datos = leer_deis(
                    archivo, urlsplit(url).path, exigir_zip=True, solo_columnas=solo_columnas,
                )
            if solo_columnas:
                return datos
            resumen, conteo = datos
            with transaction.atomic():
                guardar_deis(resumen, conteo, preliminar=True)
                actualizacion = ActualizacionDEIS.objects.create(
                    url=url, fecha_publicacion=fecha, estado="ok", preliminar=True,
                    mensaje=f'Publicación DEIS importada. {resumen["mensaje"]}'.strip(),
                    **{clave: valor for clave, valor in resumen.items() if clave not in {"grupos", "ejemplos_causa_x_no_reconocida", "mensaje"}},
                )
            resultado = resumen_actualizacion(actualizacion)
            if resumen["causa_x_no_reconocida"]:
                resultado["ejemplos_causa_x_no_reconocida"] = resumen["ejemplos_causa_x_no_reconocida"]
            return resultado
    except (CommandError, OSError, requests.RequestException) as error:
        mensaje = str(error) if isinstance(error, CommandError) else f"Error de red o archivo ({type(error).__name__})."
        if url and not solo_columnas:
            ActualizacionDEIS.objects.create(url=url, fecha_publicacion=fecha, estado="error", mensaje=mensaje)
        raise CommandError(mensaje) from None
