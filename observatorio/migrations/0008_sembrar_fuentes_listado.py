from django.db import migrations


FUENTES = (
    ("biobiochile.cl", "BioBioChile", "nacional", "", "html",
     "https://www.biobiochile.cl/lista/categorias/region-de-arica-y-parinacota", "",
     r"^https://www\.biobiochile\.cl/noticias/nacional/region-de-arica-y-parinacota/\d{4}/\d{2}/\d{2}/"),
    ("24horas.cl", "24 Horas (Arica)", "nacional", "", "html",
     "https://www.24horas.cl/regiones/zona-norte/arica",
     "https://www.24horas.cl/regiones/zona-norte/arica/p/{n}",
     r"^https://www\.24horas\.cl/regiones/zona-norte/arica/[a-z0-9-]+$"),
    ("soychile.cl", "SoyChile (Arica)", "nacional", "/arica", "html",
     "https://www.soychile.cl/arica/", "",
     r"^https://www\.soychile\.cl/arica/[a-z]+/\d{4}/\d{2}/\d{2}/\d+/"),
    ("radiopuertanorte.cl", "Radio Puerta Norte", "local", "", "wordpress_api",
     "https://radiopuertanorte.cl", "https://radiopuertanorte.cl/page/{n}/",
     r"^https://radiopuertanorte\.cl/\d{4}/\d{2}/\d{2}/"),
    ("elmostrador.cl", "El Mostrador – Aquí Arica", "nacional", "/aqui-arica", "html",
     "https://www.elmostrador.cl/categoria/aqui-arica/", "",
     r"^https://www\.elmostrador\.cl/aqui-arica/\d{4}/\d{2}/\d{2}/"),
)


def sembrar(apps, schema_editor):
    db = schema_editor.connection.alias
    medios = apps.get_model("observatorio", "Medio").objects.using(db)
    fuentes = apps.get_model("observatorio", "FuenteListado").objects.using(db)
    estrella, _ = medios.get_or_create(
        dominio="estrellaarica.cl", defaults={"nombre": "La Estrella de Arica", "activo": False},
    )
    medios.filter(pk=estrella.pk).update(activo=False)
    for dominio, nombre, tipo_medio, ruta, tipo, url, paginacion, patron in FUENTES:
        medio, _ = medios.get_or_create(
            dominio=dominio, defaults={"nombre": nombre, "tipo": tipo_medio, "ruta": ruta},
        )
        fuentes.get_or_create(medio=medio, url_listado=url, defaults={
            "tipo": tipo, "patron_paginacion": paginacion, "patron_articulo": patron,
        })


class Migration(migrations.Migration):
    dependencies = [("observatorio", "0007_fuentes_listado")]
    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
