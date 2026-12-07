"""
Publicador del outbox hacia MongoDB (EVA 2, sección 9).

    python manage.py publicar_outbox             # una pasada
    python manage.py publicar_outbox --cada 30   # en bucle (lo usa el servicio msc02-outbox)
    python manage.py publicar_outbox --estado    # pendientes y antigüedad del más antiguo
    python manage.py publicar_outbox --todos     # reconstruye MongoDB desde SQL (tras una pérdida)

Inserta cada evento en `eventos_auditoria` con su hash encadenado. La cuenta publicadora solo
inserta y lee: un reintento choca con la clave única y no duplica nada. Si MongoDB falla, los
eventos siguen en el outbox de SQL y se publican en la siguiente pasada.
"""
import json
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from auditoria import mongo


def coleccion_mongo(uri: str | None = None):
    try:
        from pymongo import MongoClient
    except ImportError as e:
        raise CommandError("Falta pymongo: pip install -r requirements-mongo.txt") from e
    cliente = MongoClient(uri or settings.MONGO_URI, serverSelectionTimeoutMS=5000, tz_aware=False)
    return cliente[settings.MONGO_DB][settings.MONGO_COLECCION]


class Command(BaseCommand):
    help = "Publica en MongoDB los eventos de auditoría pendientes del outbox."

    def add_arguments(self, parser):
        parser.add_argument("--cada", type=int, default=0, help="Repetir cada N segundos.")
        parser.add_argument("--lote", type=int, default=500)
        parser.add_argument("--estado", action="store_true", help="Solo informar la cola pendiente (JSON).")
        parser.add_argument("--todos", action="store_true",
                            help="Recorrer todo el outbox e insertar lo que falte en MongoDB (reconstrucción).")

    def handle(self, *args, cada, lote, estado, todos, **opciones):
        if estado:
            self.stdout.write(json.dumps(mongo.estado_cola()))
            return
        if not settings.MONGO_URI:
            self.stdout.write(self.style.WARNING(
                "MONGO_URI no está configurado: la auditoría queda en la tabla outbox de SQL."))
            return
        coleccion = coleccion_mongo()
        while True:
            try:
                nuevos = mongo.publicar(coleccion, lote=lote, todos=todos)
                self.stdout.write(f"{nuevos} eventos publicados.")
            except Exception as error:  # MongoDB caído: se reintenta en la próxima vuelta
                if not cada:
                    raise CommandError(f"MongoDB no disponible: {error}") from error
                self.stderr.write(f"MongoDB no disponible, se reintenta en {cada} s: {error}")
            if not cada:
                break
            time.sleep(cada)
