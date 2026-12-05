"""
Inscribe una estación de contingencia y muestra su token UNA sola vez.

    python manage.py crear_estacion agencia-valpo-01 "Agencia Valparaíso puesto 1"
"""
from django.core.management.base import BaseCommand

from continuidad.servicios import crear_estacion


class Command(BaseCommand):
    help = "Inscribe una estación de recepción local y entrega su credencial."

    def add_arguments(self, parser):
        parser.add_argument("estacion_id")
        parser.add_argument("nombre")

    def handle(self, *args, estacion_id, nombre, **opciones):
        estacion, token = crear_estacion(estacion_id, nombre)
        self.stdout.write(self.style.SUCCESS(f"Estación inscrita: {estacion}"))
        self.stdout.write("Token (guárdelo en la estación; no se vuelve a mostrar):")
        self.stdout.write(token)
