from django.db import migrations


CATEGORIAS = (
    ("Categoría A", "X60", "X69"),
    ("Categoría B", "X70", "X79"),
    ("Categoría C", "X80", "X84"),
)


def sembrar(apps, schema_editor):
    alias = apps.get_model("observatorio", "AliasCategoria")
    for nombre, desde, hasta in CATEGORIAS:
        alias.objects.using(schema_editor.connection.alias).get_or_create(
            alias=nombre, defaults={"grupo_cie10_desde": desde, "grupo_cie10_hasta": hasta},
        )


def revertir(apps, schema_editor):
    alias = apps.get_model("observatorio", "AliasCategoria")
    for nombre, desde, hasta in CATEGORIAS:
        alias.objects.using(schema_editor.connection.alias).filter(
            alias=nombre, grupo_cie10_desde=desde, grupo_cie10_hasta=hasta
        ).delete()


class Migration(migrations.Migration):
    dependencies = [("observatorio", "0001_initial")]
    operations = [migrations.RunPython(sembrar, revertir)]
