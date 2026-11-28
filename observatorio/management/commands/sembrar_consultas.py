from django.core.management.base import BaseCommand

from observatorio.models import ConsultaBusqueda, Medio


MEDIOS = {
    "estrellaarica.cl": "Estrella de Arica",
    "soychile.cl": "SoyChile",
    "elmorrocotudo.cl": "El Morrocotudo",
    "biobiochile.cl": "BioBioChile",
}
TERMINOS = ("suicidio", "se quitó la vida", "autoeliminación", "muerte autoinfligida")


class Command(BaseCommand):
    help = "Siembra los medios iniciales y las consultas de los medios activos."

    def handle(self, *args, **options):
        for dominio, nombre in MEDIOS.items():
            Medio.objects.get_or_create(dominio=dominio, defaults={"nombre": nombre})
        total = 0
        for medio in Medio.objects.filter(activo=True):
            for termino in TERMINOS:
                _, creado = ConsultaBusqueda.objects.get_or_create(
                    texto=f"{termino} Arica site:{medio.dominio}"
                )
                total += creado
        self.stdout.write(f"Consultas creadas: {total}")
