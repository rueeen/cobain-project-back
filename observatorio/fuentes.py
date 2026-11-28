import hashlib
import ipaddress
import socket
import time
from datetime import date
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
import trafilatura
from django.conf import settings

from .models import Articulo

AGENTE = "ObservatorioArica/1.0"
MAX_BYTES = 5_000_000


def url_y_dominio(url):
    partes = urlsplit(url)
    if (
        partes.scheme not in {"http", "https"} or not partes.hostname
        or partes.username is not None or partes.password is not None
        or partes.port not in (None, 443 if partes.scheme == "https" else 80)
    ):
        raise ValueError("URL no admitida.")
    limpia = partes._replace(query="", fragment="").geturl()
    if len(limpia) > 700:
        raise ValueError("URL demasiado larga.")
    return limpia, partes.hostname.lower().rstrip(".")


def url_publicable(url):
    limpia, host = url_y_dominio(url)
    partes = urlsplit(limpia)
    ruta = unquote(partes.path).strip("/")
    secciones_no_editoriales = {"tag", "tags", "buscar", "search", "categoria", "autor"}
    if secciones_no_editoriales.intersection(segmento.lower() for segmento in ruta.split("/")):
        raise ValueError("La ruta no corresponde a una noticia.")
    parametros = dict(parse_qsl(urlsplit(url).query, max_num_fields=32))
    identificador = parametros.get("p", "")
    if identificador.isascii() and identificador.isdecimal() and len(identificador) <= 7:
        limpia = partes._replace(query=f"p={identificador}").geturl()
    elif not ruta:
        raise ValueError("La ruta no identifica una nota.")
    if len(limpia) > 700:
        raise ValueError("URL demasiado larga.")
    return limpia, host


def pertenece(host, dominio):
    return host == dominio or host.endswith("." + dominio)


class Descargador:
    def __init__(self):
        self.robots = {}
        self.ultima_peticion = None

    def obtener(self, url, dominio):
        _, host = url_y_dominio(url)
        if not pertenece(host, dominio):
            raise ValueError("Dominio ajeno al medio.")
        direcciones = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        if not direcciones or any(
            not ipaddress.ip_address(direccion[4][0]).is_global for direccion in direcciones
        ):
            raise ValueError("Destino de red no público.")
        if self.ultima_peticion is not None:
            time.sleep(max(0, 2 - (time.monotonic() - self.ultima_peticion)))
        with requests.get(
            url, headers={"User-Agent": AGENTE}, timeout=15, allow_redirects=False, stream=True,
        ) as respuesta:
            self.ultima_peticion = time.monotonic()
            destino = respuesta.headers.get("Location")
            if respuesta.is_redirect and destino:
                return respuesta.status_code, urljoin(url, destino)
            if respuesta.status_code != 200:
                return respuesta.status_code, b""
            contenido = bytearray()
            for bloque in respuesta.iter_content(65536):
                contenido.extend(bloque)
                if len(contenido) > MAX_BYTES:
                    raise ValueError("Respuesta demasiado grande.")
            return 200, bytes(contenido)

    def permitido(self, url, dominio):
        partes = urlsplit(url)
        origen = partes._replace(path="/robots.txt", query="", fragment="").geturl()
        if origen not in self.robots:
            destino = origen
            for _ in range(6):
                estado, contenido = self.obtener(destino, dominio)
                if not isinstance(contenido, str):
                    break
                destino = contenido
            permiso = RobotFileParser()
            if estado == 200:
                permiso.parse(contenido.decode("utf-8", errors="replace").splitlines())
            elif estado in {404, 410}:
                permiso.parse([])
            else:
                permiso.disallow_all = True
            self.robots[origen] = permiso
        return self.robots[origen].can_fetch(AGENTE, url)

    def extraer(self, articulo):
        dominio = articulo.medio.dominio
        if not articulo.medio.activo:
            raise ValueError("Medio inactivo.")
        url = articulo.url
        for _ in range(6):
            if not self.permitido(url, dominio):
                raise ValueError("Acceso restringido por robots.txt.")
            estado, contenido = self.obtener(url, dominio)
            if isinstance(contenido, str):
                url = contenido
                continue
            if estado == 200:
                break
            raise ValueError("No se pudo descargar el artículo.")
        else:
            raise ValueError("Demasiadas redirecciones.")

        texto = trafilatura.extract(contenido, include_comments=False, include_tables=False)
        if not texto:
            raise ValueError("La extracción no produjo texto.")
        metadatos = trafilatura.extract_metadata(contenido)
        fecha = date.fromisoformat(metadatos.date) if metadatos and metadatos.date else None
        return texto, fecha


def huella(texto):
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def descargar(descargador, textos=None, limite=None):
    maximo = max(0, settings.MAX_ARTICULOS_POR_EJECUCION)
    if limite is not None:
        maximo = max(0, min(maximo, limite))
    pendientes = Articulo.objects.filter(estado=Articulo.Estado.PENDIENTE).select_related(
        "medio"
    ).order_by("pk")[:maximo]
    resumen = {"descargados": 0, "errores_descarga": 0}
    for articulo in pendientes.iterator():
        try:
            texto, fecha = descargador.extraer(articulo)
            valores = {"hash_texto": huella(texto), "fecha_publicacion": fecha,
                       "estado": Articulo.Estado.DESCARGADO}
        except (OSError, ValueError, requests.RequestException):
            valores = {"estado": Articulo.Estado.ERROR}
        actualizado = Articulo.objects.filter(
            pk=articulo.pk, estado=Articulo.Estado.PENDIENTE
        ).update(**valores)
        if actualizado and valores["estado"] == Articulo.Estado.DESCARGADO:
            if textos is not None:
                textos[articulo.pk] = texto
            resumen["descargados"] += 1
        elif actualizado:
            resumen["errores_descarga"] += 1
    return resumen
