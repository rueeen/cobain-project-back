from django.core.management.base import BaseCommand

from observatorio.articulos import reintentar_errores


class Command(BaseCommand):
    help = "Devuelve a pendientes los artículos cuyo reintento ya está disponible."

    def handle(self, *args, **options):
        self.stdout.write(f"Artículos reactivados: {reintentar_errores()}")
