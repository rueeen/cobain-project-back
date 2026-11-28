from urllib.parse import parse_qsl, urlsplit

from .fuentes import url_y_dominio

HOSTS_GOOGLE = {"google.com", "www.google.com"}


def es_redireccion_google(url):
    _, host = url_y_dominio(url)
    return host in HOSTS_GOOGLE and urlsplit(url).path in {"/goto", "/url"}


class ResolverGoogle:
    def resolver(self, url):
        # Solo se usan destinos legibles en el enlace. No se consulta Google.
        try:
            for _ in range(3):
                if not es_redireccion_google(url):
                    return url
                for clave, valor in parse_qsl(urlsplit(url).query, max_num_fields=32):
                    if clave not in {"url", "q"}:
                        continue
                    try:
                        url_y_dominio(valor)
                    except ValueError:
                        continue
                    url = valor
                    break
                else:
                    return None
            return None if es_redireccion_google(url) else url
        except ValueError:
            return None
