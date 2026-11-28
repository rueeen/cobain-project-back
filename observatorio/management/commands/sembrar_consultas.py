from django.core.management.base import BaseCommand
from django.db import transaction

from observatorio.models import ConsultaBusqueda, Medio


MEDIOS = {
    "estrellaarica.cl": ("La Estrella de Arica", "local", ""),
    "soychile.cl": ("SoyChile (Arica)", "nacional", "/arica"),
    "elmorrocotudo.cl": ("El Morrocotudo", "local", ""),
    "radiopuertanorte.cl": ("Radio Puerta Norte", "local", ""),
    "g5noticias.cl": ("G5 Noticias", "nacional", ""),
    "biobiochile.cl": ("BioBioChile", "nacional", ""),
    "elmostrador.cl": ("El Mostrador – Aquí Arica", "nacional", "/aqui-arica"),
    "24horas.cl": ("24 Horas (Arica)", "nacional", ""),
    "latercera.com": ("La Tercera", "nacional", ""),
    "t13.cl": ("T13", "nacional", ""),
    "cooperativa.cl": ("Cooperativa", "nacional", ""),
    "radio.uchile.cl": ("Radio U. de Chile", "nacional", ""),
}
TERMINOS = ("suicidio", "se quitó la vida", "autoeliminación", "muerte autoinfligida")


class Command(BaseCommand):
    help = "Siembra los medios iniciales y una consulta por término y medio activo."

    @transaction.atomic
    def handle(self, *args, **options):
        for dominio, (nombre, tipo, ruta) in MEDIOS.items():
            medio, creado = Medio.objects.get_or_create(
                dominio=dominio, defaults={"nombre": nombre, "tipo": tipo, "ruta": ruta},
            )
            if not creado:
                cambios = {campo: valor for campo, valor in (("tipo", tipo), ("ruta", ruta))
                           if valor and not getattr(medio, campo)}
                Medio.objects.filter(pk=medio.pk).update(**cambios)

        total = 0
        for medio in Medio.objects.all():
            sitio = medio.dominio + medio.ruta.rstrip("/")
            textos = {}
            for termino in TERMINOS:
                frase = f'"{termino}"' if " " in termino else termino
                textos[termino] = f"{frase} Arica site:{sitio}"
            ConsultaBusqueda.objects.filter(
                texto__startswith="(", texto__contains=" OR ", texto__endswith=f" Arica site:{sitio}",
            ).update(activa=False, medio=medio)
            ConsultaBusqueda.objects.filter(
                medio=medio, texto__startswith="(", texto__contains=" OR ",
            ).update(activa=False)
            ConsultaBusqueda.objects.filter(
                medio=medio, termino__in=TERMINOS,
            ).exclude(texto__in=textos.values()).update(activa=False)
            if not medio.activo:
                continue
            for termino, texto in textos.items():
                # Conserva el historial al reactivar una consulta de la siembra anterior.
                variantes = {f"{termino} Arica site:{medio.dominio}", f"{termino} Arica site:{sitio}"}
                ConsultaBusqueda.objects.filter(texto__in=variantes).exclude(texto=texto).update(
                    activa=False, medio=medio, termino=termino,
                )
                consulta, creada = ConsultaBusqueda.objects.get_or_create(
                    texto=texto, defaults={"medio": medio, "termino": termino},
                )
                if not creada and (consulta.medio_id != medio.pk or consulta.termino != termino):
                    ConsultaBusqueda.objects.filter(pk=consulta.pk).update(
                        medio=medio, termino=termino, activa=True,
                    )
                total += creada
        self.stdout.write(f"Consultas creadas: {total}")
