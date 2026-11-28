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
    help = "Siembra los medios iniciales y una consulta combinada por medio activo."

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

        terminos = " OR ".join(f'"{termino}"' if " " in termino else termino for termino in TERMINOS)
        total = 0
        anteriores = set(TERMINOS) | {
            "suicidio", "se quitó la vida", "autoeliminación", "muerte autoinfligida",
        }
        for medio in Medio.objects.all():
            ConsultaBusqueda.objects.filter(
                texto__in=[f"{termino} Arica site:{medio.dominio}" for termino in anteriores]
            ).update(activa=False, medio=medio)
            texto = f"({terminos}) Arica site:{medio.dominio}{medio.ruta.rstrip('/')}"
            ConsultaBusqueda.objects.filter(
                medio=medio, texto__startswith="(", texto__contains=") Arica site:"
            ).exclude(texto=texto).update(activa=False)
            if medio.activo:
                consulta, creada = ConsultaBusqueda.objects.get_or_create(texto=texto, defaults={"medio": medio})
                if consulta.medio_id != medio.pk:
                    consulta.medio = medio
                    consulta.save(update_fields=["medio"])
                total += creada
        self.stdout.write(f"Consultas creadas: {total}")
