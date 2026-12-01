from django.db import migrations


CHASQUIS = r"^https://(?:www\.)?chasquis\.cl/diario/page\.php\?id=\d+$"
FRONTERA = r"^https://(?:www\.)?fronteranorte\.cl/\d{4}/\d{2}/\d{2}/[a-z0-9-]+/?$"
EXCLUSION_WP = r"/(page|category|author|tag|wp-[a-z-]+|feed)(/|$)"


def sembrar(apps, schema_editor):
    db = schema_editor.connection.alias
    medios = apps.get_model("observatorio", "Medio").objects.using(db)
    fuentes = apps.get_model("observatorio", "FuenteListado").objects.using(db)
    morrocotudo, _ = medios.get_or_create(
        dominio="elmorrocotudo.cl", defaults={"nombre": "El Morrocotudo", "activo": False},
    )
    medios.filter(pk=morrocotudo.pk).update(activo=False)
    datos = (
        ("Arica al Día", "aricaldia.cl", "wordpress_api", "", "/page/{n}/",
         r"^https://(?:www\.)?aricaldia\.cl/[a-z0-9-]+/?$",
         r"/(page|category|author|tag|wp-[a-z-]+|feed|contacto|nosotros)(/|$)", "", {}),
        ("Arica365", "arica365.cl", "wordpress_api", "", "",
         r"^https://(?:www\.)?arica365\.cl/blog/\d{4}/\d{2}/\d{2}/[a-z0-9-]+/?$", "", "", {}),
        ("Arica Hoy", "aricahoy.cl", "wordpress_api", "", "/page/{n}/",
         r"^https://(?:www\.)?aricahoy\.cl/[a-z0-9-]+/?$", EXCLUSION_WP, "", {}),
        ("Chasquis", "chasquis.cl", "html", "/", "", CHASQUIS, "", "id", {}),
        ("Chasquis", "chasquis.cl", "id_secuencial", "/diario/page.php?id={id}", "",
         CHASQUIS, "", "id", {"activa": False}),
        ("Frontera Norte", "fronteranorte.cl", "wordpress_api", "", "/page/{n}/",
         FRONTERA, "", "", {"max_paginas_historico": 0}),
        ("Frontera Norte", "fronteranorte.cl", "html", "/category/policial/", "/category/policial/page/{n}/",
         FRONTERA, "", "", {"max_paginas_diario": 1, "max_paginas_historico": 100}),
    )
    for nombre, dominio, tipo, ruta, paginacion, patron, excluir, parametros, limites in datos:
        medio, _ = medios.get_or_create(dominio=dominio, defaults={
            "nombre": nombre, "tipo": "local", "activo": True, "parametros_conservados": parametros,
        })
        if parametros:
            medios.filter(pk=medio.pk, parametros_conservados="").update(parametros_conservados=parametros)
        base = f"https://www.{dominio}"
        fuentes.get_or_create(medio=medio, url_listado=base + ruta, defaults={
            "tipo": tipo, "patron_paginacion": base + paginacion if paginacion else "",
            "patron_articulo": patron, "patron_excluir": excluir,
            "parametros_conservados": parametros, **limites,
        })


class Migration(migrations.Migration):
    dependencies = [("observatorio", "0012_filtros_fuentes_ariquenas")]
    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
