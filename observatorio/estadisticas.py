from collections import Counter

from django.db.models import Count, Q, Sum

from .models import Articulo, resolver_alias


def oficiales_por_alias(oficiales, categorias):
    conteo = Counter()
    for fila in oficiales.values(
        "anio", "comuna_codigo", "sexo", "tramo_etario", "grupo_cie10", "preliminar",
    ).annotate(total=Sum("cantidad")):
        alias = resolver_alias(fila["grupo_cie10"], categorias)
        conteo[fila["anio"], fila["comuna_codigo"], fila["sexo"], fila["tramo_etario"], alias, fila["preliminar"]] += fila["total"]
    return [(*grupo[:-1], cantidad, grupo[-1]) for grupo, cantidad in sorted(conteo.items())]


def estadisticas(casos, oficiales, articulos, categorias):
    prensa = Counter()
    tramos = Counter()
    sexos = Counter()
    alias = Counter()
    tramo_sexo = Counter()
    for anio, tramo, sexo, grupo in casos.values_list("anio", "tramo_etario", "sexo", "grupo_cie10"):
        prensa[anio] += 1
        tramos[tramo] += 1
        sexos[sexo] += 1
        alias[resolver_alias(grupo, categorias)] += 1
        tramo_sexo[tramo, sexo] += 1
    deis = {
        fila["anio"]: fila["total"]
        for fila in oficiales.values("anio").annotate(total=Sum("cantidad"))
    }
    preliminares = set(oficiales.filter(preliminar=True).values_list("anio", flat=True))
    por_medio = []
    for fila in articulos.filter(estado=Articulo.Estado.ANALIZADO).values(
        "medio_id", "medio__nombre", "medio__tipo"
    ).annotate(
        notas=Count("pk"),
        evaluadas=Count("cumple_pautas_oms"),
        cumplen=Count("pk", filter=Q(cumple_pautas_oms=True)),
    ).order_by("medio__nombre", "medio_id"):
        evaluadas = fila["evaluadas"]
        por_medio.append({
            "medio": fila["medio__nombre"], "medio_id": fila["medio_id"], "tipo": fila["medio__tipo"],
            "notas": fila["notas"], "evaluadas": evaluadas, "cumplen": fila["cumplen"],
            "porcentaje_oms": round(100 * fila["cumplen"] / evaluadas, 2) if evaluadas else None,
        })
    return {
        "por_anio": [
            {"anio": anio, "prensa": prensa[anio], "deis": deis.get(anio), "deis_preliminar": anio in preliminares}
            for anio in sorted(prensa.keys() | deis.keys(), key=lambda anio: (anio is None, anio))
        ],
        "por_tramo": [{"tramo": tramo, "cantidad": n} for tramo, n in sorted(tramos.items())],
        "por_sexo": [{"sexo": sexo, "cantidad": n} for sexo, n in sorted(sexos.items())],
        "por_alias": [{"alias": nombre, "cantidad": n} for nombre, n in sorted(alias.items())],
        "por_tramo_sexo": [
            {"tramo": tramo, "sexo": sexo, "cantidad": n} for (tramo, sexo), n in sorted(tramo_sexo.items())
        ],
        "por_medio": por_medio,
    }
