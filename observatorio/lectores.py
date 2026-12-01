import json
import re
from datetime import date
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlsplit
from xml.etree import ElementTree

import requests

from .articulos import ErrorArticulo
from .fuentes import error_http, pertenece, url_publicable, url_y_dominio
from .models import FuenteListado


def extraer_fecha_de_url(url):
    coincidencia = re.search(r"/(\d{4})/(\d{2})/(\d{2})(?:/|$)", url_y_dominio(url)[0])
    if coincidencia:
        try:
            return date(*map(int, coincidencia.groups()))
        except ValueError:
            pass
    return None


class EnlacesHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.enlaces = []

    def handle_starttag(self, tag, attrs):
        for atributo, valor in attrs:
            if atributo == "href" and valor:
                self.enlaces.append((valor, None))


def leer_html(descargador, fuente, pagina, url=None):
    url = url or fuente.url_listado
    if pagina > 1:
        if not fuente.patron_paginacion:
            return [], url
        url = fuente.patron_paginacion.replace("{n}", str(pagina))
    estado, contenido, origen = descargador.leer(url, fuente.medio)
    if estado != 200:
        raise error_http(estado)
    parser = EnlacesHTML()
    parser.feed(contenido.decode("utf-8", errors="replace"))
    return parser.enlaces, origen


def leer_rss(descargador, fuente, pagina):
    if pagina > 1:
        return [], fuente.url_listado
    estado, contenido, origen = descargador.leer(fuente.url_listado, fuente.medio)
    if estado != 200:
        raise error_http(estado)
    try:
        raiz = ElementTree.fromstring(contenido)
    except ElementTree.ParseError as error:
        raise ErrorArticulo("rss_invalido") from error
    enlaces = []
    for item in raiz.findall(".//{*}item"):
        enlace = item.findtext("{*}link")
        fecha = None
        try:
            fecha = parsedate_to_datetime(item.findtext("{*}pubDate")).date()
        except (TypeError, ValueError):
            pass
        if enlace:
            enlaces.append((enlace.strip(), fecha))
    return enlaces, origen


def leer_wordpress(descargador, fuente, pagina, desde, hasta):
    parametros = {"per_page": 50, "page": pagina, "_fields": "link,date"}
    if desde is not None:
        parametros["after"] = f"{desde.isoformat()}T00:00:00"
        parametros["before"] = f"{hasta.isoformat()}T23:59:59"
    url = urljoin(fuente.url_listado, "/wp-json/wp/v2/posts") + "?" + urlencode(parametros)
    try:
        estado, contenido, origen = descargador.leer(url, fuente.medio)
    except requests.RequestException:
        return leer_html(descargador, fuente, pagina)
    if estado in {401, 403, 404, 405, 410} or 500 <= estado <= 599:
        return leer_html(descargador, fuente, pagina)
    if estado == 400 and pagina > 1:
        return [], origen
    if estado != 200:
        raise error_http(estado)
    try:
        entradas = json.loads(contenido)
    except (UnicodeError, ValueError):
        return leer_html(descargador, fuente, pagina)
    if not isinstance(entradas, list):
        raise ErrorArticulo("wordpress_invalido")
    enlaces = []
    for entrada in entradas:
        if isinstance(entrada, dict) and isinstance(entrada.get("link"), str):
            fecha = entrada.get("date")
            try:
                fecha = date.fromisoformat(fecha[:10]) if isinstance(fecha, str) else None
            except ValueError:
                fecha = None
            enlaces.append((entrada["link"], fecha))
    return enlaces, origen


def leer_pagina(descargador, fuente, pagina=1, *, desde=None, hasta=None):
    if fuente.tipo == FuenteListado.Tipo.WORDPRESS_API:
        enlaces, origen = leer_wordpress(descargador, fuente, pagina, desde, hasta)
    elif fuente.tipo == FuenteListado.Tipo.RSS:
        enlaces, origen = leer_rss(descargador, fuente, pagina)
    elif fuente.tipo == FuenteListado.Tipo.ID_SECUENCIAL:
        partes = urlsplit(fuente.url_listado)
        portada = partes._replace(path="/", query="", fragment="").geturl()
        enlaces, origen = leer_html(descargador, fuente, 1, url=portada)
    else:
        enlaces, origen = leer_html(descargador, fuente, pagina)

    patron = re.compile(fuente.patron_articulo)
    excluir = re.compile(fuente.patron_excluir) if fuente.patron_excluir else None
    conservar = fuente.parametros_url()
    notas = {}
    for enlace, fecha in enlaces:
        try:
            absoluta = urljoin(origen, enlace)
            url, host = url_publicable(absoluta, conservar)
        except ValueError:
            continue
        if not pertenece(host, fuente.medio.dominio):
            continue
        # Admite patrones editoriales escritos con o sin www.
        variante = url.replace("https://", "https://www.", 1)
        if excluir and (excluir.search(url) or excluir.search(variante)):
            continue
        if patron.search(url) or patron.search(variante):
            notas[url] = fecha or extraer_fecha_de_url(url) or notas.get(url)
    return list(notas.items()), len(enlaces)
