import re
import time
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urljoin, urlsplit

import requests

from .fuentes import AGENTE, url_y_dominio

HOSTS_GOOGLE = {"google.com", "www.google.com"}
MAX_HTML = 256_000


def es_redireccion_google(url):
    _, host = url_y_dominio(url)
    return host in HOSTS_GOOGLE and urlsplit(url).path in {"/goto", "/url"}


class EnlacesHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.enlaces = []

    def handle_starttag(self, tag, attrs):
        atributos = dict(attrs)
        if atributos.get("href"):
            self.enlaces.append(atributos["href"])
        if tag == "meta":
            coincidencia = re.fullmatch(
                r"""\s*0\s*;\s*url\s*=\s*(.+)""", atributos.get("content") or "", re.IGNORECASE,
            )
            if coincidencia:
                self.enlaces.append(coincidencia[1].strip().strip("\"'"))


class ResolverGoogle:
    def __init__(self, sesion):
        self.sesion = sesion
        self.ultima_peticion = None

    def leer_destino(self, url, acepta):
        partes = urlsplit(url)
        destino_seguro = partes._replace(scheme="https", netloc=partes.hostname).geturl()
        if self.ultima_peticion is not None:
            time.sleep(max(0, 1 - (time.monotonic() - self.ultima_peticion)))
        self.ultima_peticion = time.monotonic()
        with self.sesion.get(
            destino_seguro, allow_redirects=False, timeout=10, headers={"User-Agent": AGENTE}, stream=True,
        ) as respuesta:
            ubicacion = respuesta.headers.get("Location")
            if ubicacion:
                return urljoin(destino_seguro, ubicacion)
            if "html" in respuesta.headers.get("Content-Type", "").lower():
                datos = bytearray()
                for bloque in respuesta.iter_content(8192):
                    datos.extend(bloque[:MAX_HTML - len(datos)])
                    if len(datos) >= MAX_HTML:
                        break
                parser = EnlacesHTML()
                parser.feed(datos.decode("utf-8", errors="replace"))
                for enlace in parser.enlaces:
                    destino = urljoin(destino_seguro, enlace)
                    if acepta(destino):
                        return destino
        return None

    def resolver(self, url, acepta):
        # Solo se visita Google. El destino editorial se valida sin solicitarlo aquí.
        try:
            for salto in range(4):
                if not url:
                    return None
                if not es_redireccion_google(url):
                    return url
                if salto == 3:
                    return None
                parametros = parse_qsl(urlsplit(url).query, max_num_fields=32)
                for clave, valor in parametros:
                    if clave in {"url", "q"}:
                        try:
                            url_y_dominio(valor)
                        except ValueError:
                            continue
                        url = valor
                        break
                else:
                    url = self.leer_destino(url, acepta)
        except (ValueError, requests.RequestException):
            return None
        return None
