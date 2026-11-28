from collections import defaultdict

from django.db import transaction

from .models import Caso


@transaction.atomic
def deduplicar():
    casos = Caso.objects.select_for_update().filter(
        fecha_evento__isnull=False, edad__isnull=False
    ).exclude(sexo="Sin dato").exclude(sector="Sin dato").prefetch_related(
        "articulos"
    ).order_by("fecha_evento", "pk")
    grupos = defaultdict(list)
    for caso in casos:
        medios = {articulo.medio_id for articulo in caso.articulos.all()}
        if not medios:
            continue
        candidatos = grupos[caso.sexo, caso.sector]
        for grupo in reversed(candidatos):
            if (caso.fecha_evento - grupo[0][0].fecha_evento).days > 2:
                break
            if all(abs(caso.edad - otro.edad) <= 1 and medios.isdisjoint(fuentes)
                   for otro, fuentes in grupo):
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
            mejor = max((caso for caso, _ in grupo), key=lambda caso: (caso.confianza, -caso.pk))
            for caso, _ in grupo:
                if caso.pk != mejor.pk:
                    mejor.articulos.add(*caso.articulos.all())
                    caso.delete()
                    fusionados += 1
    return {"casos_fusionados": fusionados}
