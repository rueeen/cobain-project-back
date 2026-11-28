import xlsxwriter
from django.db.models import Count
from django.utils import timezone

from .estadisticas import estadisticas, oficiales_por_alias
from .models import SEXOS, TRAMOS, AliasCategoria, Articulo, Caso, DatoOficialDEIS, resolver_alias


def nombre_excel():
    return f"observatorio_arica_{timezone.localdate().isoformat()}.xlsx"


def tabla(libro, hoja, nombre, encabezados, filas):
    pagina = libro.add_worksheet(hoja)
    pagina.freeze_panes(1, 0)
    pagina.set_column(0, len(encabezados) - 1, 20)
    pagina.add_table(0, 0, max(1, len(filas)), len(encabezados) - 1, {
        "name": nombre, "columns": [{"header": campo} for campo in encabezados], "data": filas,
    })
    return pagina


def grafico(libro, hoja, posicion, titulo, tipo, encabezados, filas, col, porcentaje=False):
    hoja.write_row(0, col, encabezados)
    for i, fila in enumerate(filas, 1):
        hoja.write_row(i, col, fila)
    if not filas:
        hoja.write(1, col, "Sin datos")
        return
    opciones = {"type": tipo}
    if tipo == "bar":
        opciones["subtype"] = "stacked"
    chart = libro.add_chart(opciones)
    for j, encabezado in enumerate(encabezados[1:], 1):
        serie = {
            "name": encabezado,
            "categories": ["Resumen", 1, col, len(filas), col],
            "values": ["Resumen", 1, col + j, len(filas), col + j],
        }
        if porcentaje and j == 2:
            serie["y2_axis"] = True
        chart.add_series(serie)
    if porcentaje:
        chart.set_y2_axis({"min": 0, "max": 1, "num_format": "0%"})
        hoja.set_column(col + 2, col + 2, 20, libro.add_format({"num_format": "0.0%"}))
    chart.set_title({"name": titulo})
    hoja.insert_chart(posicion, chart)


def generar_excel(destino):
    casos = Caso.objects.annotate(n_fuentes=Count("articulos")).order_by("pk")
    articulos = Articulo.objects.exclude(
        estado=Articulo.Estado.SIN_COINCIDENCIA,
    ).select_related("medio").order_by("pk")
    oficiales = DatoOficialDEIS.objects.filter(comuna_codigo="15101")
    categorias = list(AliasCategoria.objects.all())
    with xlsxwriter.Workbook(destino, {
        "strings_to_formulas": False, "strings_to_urls": False,
    }) as libro:
        tabla(libro, "Casos", "TablaCasos", (
            "codigo", "anio", "mes", "sexo", "edad", "tramo_etario", "sector",
            "alias_categoria", "n_fuentes", "confianza",
        ), [
            (c.codigo, c.anio, c.mes, c.sexo, c.edad, c.tramo_etario, c.sector,
             resolver_alias(c.grupo_cie10, categorias), c.n_fuentes, c.confianza)
            for c in casos
        ])
        hoja = tabla(libro, "Articulos", "TablaArticulos", (
            "medio", "fecha", "titulo", "url", "tipo_nota",
            "cumple_pautas_oms", "incluye_linea_ayuda",
        ), [
            (a.medio.nombre, a.fecha_publicacion.isoformat() if a.fecha_publicacion else None,
             a.titulo, a.url, a.tipo_nota, a.cumple_pautas_oms, a.incluye_linea_ayuda)
            for a in articulos
        ])
        hoja.set_column("C:C", 30)
        hoja.set_column("D:D", 65)
        tabla(libro, "DEIS", "TablaDEIS", (
            "anio", "comuna_codigo", "sexo", "tramo_etario", "alias_categoria", "cantidad", "preliminar",
        ), oficiales_por_alias(oficiales, categorias))
        resumen = libro.add_worksheet("Resumen")
        resumen.set_column("A:N", 18)
        datos = estadisticas(casos, oficiales, articulos, categorias)
        grafico(libro, resumen, "A16", "Casos por año", "column", ("Año", "Prensa", "DEIS"), [
            (str(f["anio"] or "Sin dato"), f["prensa"], f["deis"]) for f in datos["por_anio"]
        ], 0)
        tramos = {(f["tramo"], f["sexo"]): f["cantidad"] for f in datos["por_tramo_sexo"]}
        grafico(libro, resumen, "A34", "Casos por tramo etario y sexo", "bar", ("Tramo", *SEXOS), [
            (tramo, *(tramos.get((tramo, sexo), 0) for sexo in SEXOS))
            for tramo in TRAMOS if any((tramo, sexo) in tramos for sexo in SEXOS)
        ], 4)
        grafico(libro, resumen, "I16", "Distribución por categoría", "pie", ("Alias", "Casos"), [
            (f["alias"], f["cantidad"]) for f in datos["por_alias"]
        ], 9)
        grafico(libro, resumen, "I34", "Notas por medio y cumplimiento OMS", "column", (
            "Medio", "Notas", "% pautas OMS",
        ), [
            (f["medio"], f["notas"], f["porcentaje_oms"] / 100 if f["porcentaje_oms"] is not None else None)
            for f in datos["por_medio"]
        ], 12, porcentaje=True)
        instrucciones = libro.add_worksheet("Instrucciones")
        instrucciones.set_column("A:A", 100)
        instrucciones.write_column("A1", (
            "En Excel, selecciona Insertar → Tabla dinámica.",
            "Elige TablaCasos como origen y confirma la ubicación.",
            "Tras modificar TablaCasos, usa Actualizar en la tabla dinámica.",
            "Las cifras DEIS marcadas como preliminares pueden cambiar en las próximas actualizaciones.",
            "Los datos de prensa subestiman los casos reales; la referencia oficial es el DEIS.",
        ))
