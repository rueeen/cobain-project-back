from django.db import migrations

from observatorio.fuentes import normalizar_url


PRIORIDAD = {"error": 0, "pendiente": 1, "descargado": 2, "descartado": 3, "analizado": 4}
NACIONALES = (
    "soychile.cl", "g5noticias.cl", "biobiochile.cl", "elmostrador.cl", "24horas.cl",
    "latercera.com", "t13.cl", "cooperativa.cl", "radio.uchile.cl",
)


def normalizar(apps, schema_editor):
    db = schema_editor.connection.alias
    articulo = apps.get_model("observatorio", "Articulo")
    medio = apps.get_model("observatorio", "Medio")
    consulta = apps.get_model("observatorio", "ConsultaBusqueda")
    fuentes = apps.get_model("observatorio", "Caso").articulos.through.objects.using(db)
    articulos = articulo.objects.using(db)

    # Se reubican las fuentes antes de eliminar las variantes de una misma URL.
    grupos = {}
    for pk, url, estado in articulos.order_by("pk").values_list("pk", "url", "estado").iterator():
        try:
            destino = normalizar_url(url)
        except ValueError:
            continue
        grupos.setdefault(destino, []).append((pk, url, estado))
    for destino, grupo in grupos.items():
        ganador, original, _ = max(grupo, key=lambda fila: (PRIORIDAD.get(fila[2], -1), -fila[0]))
        for pk, _, _ in grupo:
            if pk != ganador:
                for caso_id in fuentes.filter(articulo_id=pk).values_list("caso_id", flat=True):
                    fuentes.get_or_create(caso_id=caso_id, articulo_id=ganador)
                articulos.filter(pk=pk).delete()
        if original != destino:
            articulos.filter(pk=ganador).update(url=destino)

    medios = medio.objects.using(db)
    medios.filter(dominio__in=NACIONALES).update(tipo="nacional")
    for dominio, ruta in {"soychile.cl": "/arica", "elmostrador.cl": "/aqui-arica"}.items():
        medios.filter(dominio=dominio, ruta="").update(ruta=ruta)
    for fuente in medios.all():
        consulta.objects.using(db).filter(
            medio__isnull=True, texto__in=[
                f"{termino} Arica site:{fuente.dominio}" for termino in (
                    "suicidio", "se quitó la vida", "autoeliminación", "muerte autoinfligida",
                )
            ]
        ).update(medio=fuente)


class Migration(migrations.Migration):
    dependencies = [("observatorio", "0003_ingesta")]
    operations = [migrations.RunPython(normalizar)]
