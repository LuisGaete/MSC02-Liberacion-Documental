"""
Verifica la auditoría en MongoDB (EVA 2, sección 9):

    python manage.py verificar_auditoria
    python manage.py verificar_auditoria --uri "mongodb://msc02_lector:CLAVE@localhost:27017/msc02_auditoria"

Recalcula el hash de cada documento, revisa que cada uno apunte al anterior de su agregado,
que no falten eventos en la secuencia y que todo lo publicado en SQL esté en MongoDB con el
mismo contenido. Sale con código 1 si encuentra un problema.
"""
import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from auditoria import mongo
from auditoria.management.commands.publicar_outbox import coleccion_mongo


class Command(BaseCommand):
    help = "Verifica la cadena de hashes de la auditoría en MongoDB y la compara con SQL."

    def add_arguments(self, parser):
        parser.add_argument("--uri", default="", help="URI de lectura (por defecto MONGO_URI)")

    def handle(self, *args, uri, **opciones):
        if not (uri or settings.MONGO_URI):
            raise CommandError("Configure MONGO_URI o indique --uri.")
        informe = mongo.verificar(coleccion_mongo(uri or None))
        self.stdout.write(json.dumps(informe, indent=2, ensure_ascii=False))
        if not informe["aprobado"]:
            raise CommandError("La auditoría NO pasó la verificación: revise 'problemas'.")
