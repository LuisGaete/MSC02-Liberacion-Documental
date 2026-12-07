"""
Prepara MongoDB para MSC-02 (una vez, con la cuenta de administración):

    python manage.py preparar_mongo --uri-admin "mongodb://admin:CLAVE@localhost:27017/?authSource=admin" \
        --clave-publicador CLAVE1 --clave-lector CLAVE2

Crea la colección `eventos_auditoria` con validación de esquema, los índices de las consultas
Q-01 y Q-02, el índice único de la cadena de hashes y el de retención, y las cuentas
msc02_publicador (insertar y leer) y msc02_lector (solo leer). Se puede repetir sin daño.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from auditoria import mongo


class Command(BaseCommand):
    help = "Crea colección, índices, roles y cuentas de MongoDB para la auditoría."

    def add_arguments(self, parser):
        parser.add_argument("--uri-admin", required=True, help="URI con la cuenta de administración")
        parser.add_argument("--clave-publicador", default="")
        parser.add_argument("--clave-lector", default="")
        parser.add_argument("--retencion-dias", type=int, default=settings.MONGO_RETENCION_DIAS)

    def handle(self, *args, uri_admin, clave_publicador, clave_lector, retencion_dias, **opciones):
        try:
            from pymongo import MongoClient
        except ImportError as e:
            raise CommandError("Falta pymongo: pip install -r requirements-mongo.txt") from e
        db = MongoClient(uri_admin, serverSelectionTimeoutMS=5000)[settings.MONGO_DB]
        for linea in mongo.preparar(db, settings.MONGO_COLECCION, retencion_dias):
            self.stdout.write(f"- {linea}")
        if clave_publicador and clave_lector:
            for linea in mongo.preparar_cuentas(db, settings.MONGO_COLECCION, clave_publicador, clave_lector):
                self.stdout.write(f"- {linea}")
        elif clave_publicador or clave_lector:
            raise CommandError("Indique las dos claves (publicador y lector) o ninguna.")
        self.stdout.write(self.style.SUCCESS("MongoDB listo."))
