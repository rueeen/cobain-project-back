import hashlib
import ipaddress
import socket
import time
import unicodedata
from datetime import date
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
import trafilatura
from django.conf import settings

from .articulos import ErrorArticulo, marcar_duplicado, registrar_error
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
    return limpia, partes.hostname.lower().rstrip(".")


def normalizar_url(url, conservar=("p",)):
    limpia, host = url_y_dominio(url)
    partes = urlsplit(limpia)
    ruta = partes.path.rstrip("/")
    if ruta.lower().endswith(("/amp", ".amp")):
        ruta = ruta[:-4].rstrip("/")
    parametros = dict(parse_qsl(urlsplit(url).query, max_num_fields=32))
    query = urlencode(sorted(
        (clave, valor) for clave, valor in parametros.items()
        if clave in conservar and valor.isascii() and valor.isdecimal()
    ))
    netloc = host.removeprefix("www.")
    if ":" in netloc:
        netloc = f"[{netloc}]"
    limpia = partes._replace(scheme="https", netloc=netloc, path=ruta, query=query).geturl()
    if len(limpia) > 700:
        raise ValueError("URL demasiado larga.")
    return limpia


def url_publicable(url, conservar=("p",)):
    limpia = normalizar_url(url, conservar)
    partes = urlsplit(limpia)
    ruta = unquote(partes.path).strip("/")
    secciones_no_editoriales = {"tag", "tags", "buscar", "search", "categoria", "autor"}
    if secciones_no_editoriales.intersection(segmento.lower() for segmento in ruta.split("/")):
        raise ValueError("La ruta no corresponde a una noticia.")
    if not ruta and not partes.query:
        raise ValueError("La ruta no identifica una nota.")
    return limpia, partes.hostname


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
            if 500 <= estado < 600:
                raise error_http(estado)
            permiso = RobotFileParser()
            if estado == 200:
                permiso.parse(contenido.decode("utf-8", errors="replace").splitlines())
            elif estado in {404, 410}:
                permiso.parse([])
            else:
                permiso.disallow_all = True
            self.robots[origen] = permiso
        return self.robots[origen].can_fetch(AGENTE, url)

    def leer(self, url, medio):
        dominio = medio.dominio
        if not medio.activo:
            raise ErrorArticulo("medio_inactivo")
        for _ in range(6):
            if not self.permitido(url, dominio):
                raise ErrorArticulo("robots")
            estado, contenido = self.obtener(url, dominio)
            if isinstance(contenido, str):
                url = contenido
                continue
            return estado, contenido, url
        raise ErrorArticulo("redirecciones")

    def extraer(self, articulo):
        estado, contenido, _ = self.leer(articulo.url, articulo.medio)
        if estado != 200:
            raise error_http(estado)

        texto = trafilatura.extract(contenido, include_comments=False, include_tables=False)
        if not texto:
            raise ErrorArticulo("sin_texto")
        metadatos = trafilatura.extract_metadata(contenido)
        try:
            fecha = date.fromisoformat(metadatos.date) if metadatos and metadatos.date else None
        except ValueError:
            fecha = None
        return texto, fecha


def error_http(estado):
    if 500 <= estado < 600:
        return ErrorArticulo("http_5xx", temporal=True, http=estado)
    if 400 <= estado < 500:
        return ErrorArticulo("http_4xx", http=estado)
    return ErrorArticulo("http_inesperado", http=estado)


def normalizar_texto(texto):
    return "".join(
        letra for letra in unicodedata.normalize("NFD", texto.casefold()) if not unicodedata.combining(letra)
    )


def coincide(texto):
    texto = " ".join(normalizar_texto(texto).split())
    return any(normalizar_texto(termino.strip()) in texto
               for termino in settings.TERMINOS_FILTRO if termino.strip())


def huella(texto):
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def descargar(descargador, textos=None, limite=None, *, ids=None, preextraidos=None, progreso=None):
    maximo = max(0, settings.MAX_ARTICULOS_POR_EJECUCION)
    if limite is not None:
        maximo = max(0, min(maximo, limite))
    pendientes = Articulo.objects.filter(estado=Articulo.Estado.PENDIENTE).select_related("medio")
    if ids is not None:
        pendientes = pendientes.filter(pk__in=ids)
    pendientes = pendientes.order_by("pk")[:maximo]
    resumen = {"descargados": 0, "duplicados": 0, "errores_descarga": 0, "sin_coincidencia": 0}
    pendientes = list(pendientes)
    for numero, articulo in enumerate(pendientes, 1):
        if progreso and (numero == 1 or numero % 10 == 0 or numero == len(pendientes)):
            progreso(f"Descargando {numero}/{len(pendientes)}…")
        filtro = Articulo.objects.filter(pk=articulo.pk, estado=Articulo.Estado.PENDIENTE)
        try:
            datos = preextraidos.pop(articulo.url, None) if preextraidos is not None else None
            texto, fecha = datos if datos is not None else descargador.extraer(articulo)
            fecha = articulo.fecha_publicacion or fecha
        except ErrorArticulo as error:
            resumen["errores_descarga"] += registrar_error(articulo, filtro, error.codigo, error.temporal)
            continue
        except (requests.Timeout, requests.ConnectionError, OSError) as error:
            codigo = "timeout" if isinstance(error, requests.Timeout) else "red"
            resumen["errores_descarga"] += registrar_error(articulo, filtro, codigo, temporal=True)
            continue
        except (ValueError, requests.RequestException):
            resumen["errores_descarga"] += registrar_error(articulo, filtro, "descarga_invalida")
            continue

        hash_texto = huella(texto)
        if not coincide(texto):
            resumen["sin_coincidencia"] += filtro.update(
                hash_texto=hash_texto, fecha_publicacion=fecha,
                estado=Articulo.Estado.SIN_COINCIDENCIA, ultimo_error="", proximo_intento=None,
            )
        elif marcar_duplicado(articulo, filtro, hash_texto, fecha_publicacion=fecha):
            resumen["duplicados"] += 1
        elif filtro.update(
            hash_texto=hash_texto, fecha_publicacion=fecha, estado=Articulo.Estado.DESCARGADO,
            ultimo_error="", proximo_intento=None,
        ):
            if textos is not None:
                textos[articulo.pk] = texto
            resumen["descargados"] += 1
    return resumen
