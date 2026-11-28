from collections import defaultdict

from django.db import transaction

from .models import Caso


SIN_DATO = {None, "", "Sin dato"}
CAMPOS_COMPLETABLES = ("edad", "sector", "grupo_cie10")


def compatible(caso, otro):
    if caso.edad is not None and otro.edad is not None and abs(caso.edad - otro.edad) > 1:
        return False
    for campo in ("sector", "grupo_cie10"):
        valor, otro_valor = getattr(caso, campo), getattr(otro, campo)
        if valor not in SIN_DATO and otro_valor not in SIN_DATO and valor != otro_valor:
            return False
    return True


@transaction.atomic
def deduplicar():
    casos = Caso.objects.select_for_update().filter(
        fecha_evento__isnull=False
    ).exclude(sexo="Sin dato").prefetch_related("articulos").order_by("fecha_evento", "pk")
    grupos = defaultdict(list)
    for caso in casos:
        medios = {articulo.medio_id for articulo in caso.articulos.all()}
        if not medios:
            continue
        candidatos = grupos[caso.sexo]
        for grupo in reversed(candidatos):
            if (caso.fecha_evento - grupo[0][0].fecha_evento).days > 2:
                break
            if all(medios.isdisjoint(fuentes) and compatible(caso, otro) for otro, fuentes in grupo):
                grupo.append((caso, medios))
                break
        else:
            candidatos.append([(caso, medios)])
            continue
        if grupo[-1][0] is not caso:
            candidatos.append([(caso, medios)])

    fusionados = 0
    for candidatos in grupos.values():
        for grupo in candidatos:
            if len(grupo) < 2:
                continue
            ordenados = sorted((caso for caso, _ in grupo), key=lambda caso: (-caso.confianza, caso.pk))
            mejor, *otros = ordenados
            campos = set()
            for otro in otros:
                for campo in CAMPOS_COMPLETABLES:
                    valor = getattr(otro, campo)
                    if getattr(mejor, campo) in SIN_DATO and valor not in SIN_DATO:
                        setattr(mejor, campo, valor)
                        campos.add(campo)
                mejor.articulos.add(*otro.articulos.all())
                otro.delete()
                fusionados += 1
            if campos:
                mejor.save(update_fields=campos)
    return {"casos_fusionados": fusionados}
