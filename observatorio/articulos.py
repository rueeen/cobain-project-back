from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .models import Articulo


ESPERAS = (1, 6, 24)


class ErrorArticulo(ValueError):
    def __init__(self, codigo, temporal=False, http=None):
        super().__init__(codigo)
        self.codigo = codigo
        self.temporal = temporal
        self.http = http


def registrar_error(articulo, filtro, codigo, temporal=False):
    proximo = None
    if temporal and articulo.intentos < len(ESPERAS):
        proximo = timezone.now() + timedelta(hours=ESPERAS[articulo.intentos])
    return filtro.update(
        estado=Articulo.Estado.ERROR, ultimo_error=codigo, proximo_intento=proximo,
    )


def reintentar_errores():
    return Articulo.objects.filter(
        estado=Articulo.Estado.ERROR, proximo_intento__lte=timezone.now()
    ).update(
        estado=Articulo.Estado.PENDIENTE, intentos=F("intentos") + 1, proximo_intento=None,
    )


@transaction.atomic
def marcar_duplicado(articulo, filtro, hash_texto, **campos):
    if not hash_texto:
        return False
    original = Articulo.objects.filter(
        hash_texto=hash_texto, estado__in=[Articulo.Estado.ANALIZADO, Articulo.Estado.DESCARTADO]
    ).exclude(pk=articulo.pk).order_by("estado", "pk").first()
    if original is None:
        return False
    actualizado = filtro.update(
        estado=Articulo.Estado.DUPLICADO, duplicado_de=original, hash_texto=hash_texto,
        titulo=original.titulo, es_relevante=original.es_relevante, tipo_nota=original.tipo_nota,
        cumple_pautas_oms=original.cumple_pautas_oms, incluye_linea_ayuda=original.incluye_linea_ayuda,
        ultimo_error="", proximo_intento=None, **campos,
    )
    if actualizado:
        articulo.casos.add(*original.casos.all())
    return bool(actualizado)
