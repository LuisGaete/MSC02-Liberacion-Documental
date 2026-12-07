"""
Auditoría documental en MongoDB (EVA 2, sección 9).

El hecho de negocio y su evento se guardan juntos en PostgreSQL (outbox). Este módulo copia
cada evento a la colección `eventos_auditoria` con la estructura del §9:

    _id, schema_version, tipo, ocurrido_en, actor, agregado, correlacion, detalle, integridad

- La cuenta publicadora solo puede INSERTAR y leer: nunca actualiza ni borra (§9).
  Un reintento choca con la clave única `_id` y se toma como "ya publicado".
- `integridad` encadena los eventos de un mismo agregado: cada uno guarda el hash SHA-256 de
  su contenido canónico, el hash del anterior y su número de secuencia. Cambiar un documento
  rompe su hash y el enlace del siguiente; `verificar` lo detecta.
- El contenido de un documento se deriva solo del outbox, en orden: si MongoDB se pierde, se
  reconstruye idéntico desde SQL (`publicar_outbox --todos`).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone as tz

from django.conf import settings
from django.utils import timezone

from .models import OutboxEvento

SCHEMA_VERSION = 1


class ClaveDuplicada(Exception):
    """Lo que lanza la colección cuando el _id ya existe (en pymongo, DuplicateKeyError)."""


# --- Contenido del documento -----------------------------------------------------------
def _utc_ms(dt: datetime) -> datetime:
    """MongoDB guarda milisegundos y UTC: se normaliza igual al escribir y al verificar."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz.utc)
    dt = dt.astimezone(tz.utc)
    return dt.replace(microsecond=(dt.microsecond // 1000) * 1000, tzinfo=None)


def _canonico(valor):
    if isinstance(valor, datetime):
        return _utc_ms(valor).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    if isinstance(valor, dict):
        return {str(k): _canonico(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [_canonico(v) for v in valor]
    return valor


def calcular_hash(documento: dict) -> str:
    """Hash del contenido canónico: todo el documento salvo integridad.hash."""
    contenido = {k: v for k, v in documento.items() if k != "integridad"}
    integridad = documento.get("integridad", {})
    contenido["integridad"] = {"anterior": integridad.get("anterior"), "secuencia": integridad.get("secuencia")}
    texto = json.dumps(_canonico(contenido), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def _correlacion(ev: OutboxEvento) -> dict:
    """Identificadores para Q-01 (decision_id) y Q-02 (incidente_id) del §9."""
    from atencion.models import Entrega, Rechazo
    from continuidad.models import SolicitudContingencia
    from control.models import Imputacion

    c = {}
    t, i = ev.agregado_tipo, ev.agregado_id
    try:
        if t == "Decision":
            c["decision_id"] = i
        elif t == "Entrega":
            c["entrega_id"] = i
            c["decision_id"] = str(Entrega.objects.values_list("decision_id", flat=True).get(pk=i))
        elif t == "Rechazo":
            c["decision_id"] = str(Rechazo.objects.values_list("decision_id", flat=True).get(pk=i))
        elif t == "Imputacion":
            entrega_id, decision_id = Imputacion.objects.values_list("entrega_id", "entrega__decision_id").get(pk=i)
            c["entrega_id"], c["decision_id"] = str(entrega_id), str(decision_id)
        elif t == "SolicitudContingencia":
            c["incidente_id"] = str(SolicitudContingencia.objects.values_list("incidente_id", flat=True).get(pk=i))
            c["solicitud_id"] = i
    except Exception:  # el agregado no existe: se publica igual, sin esa correlación
        pass
    if ev.correlacion.startswith("DEC-"):
        c["numero_decision"] = ev.correlacion
    elif ev.correlacion:
        c["referencia"] = ev.correlacion
    return c


def _canal(ev: OutboxEvento) -> str:
    if ev.actor.startswith("api:"):
        return "API"
    if ev.tipo.startswith(("SOLICITUD_CONTINGENCIA", "CONFLICTO_CONTINGENCIA")):
        return "ESTACION"
    if ev.actor.startswith(("ti:", "sistema")):
        return "SISTEMA"
    return "WEB"


def documento(ev: OutboxEvento, anterior: str | None, secuencia: int) -> dict:
    doc = {
        "_id": str(ev.evento_id),
        "schema_version": SCHEMA_VERSION,
        "tipo": ev.tipo,
        "ocurrido_en": _utc_ms(ev.creado_en),
        "actor": {"subject": ev.actor, "canal": _canal(ev)},
        "agregado": {"tipo": ev.agregado_tipo, "id": ev.agregado_id},
        "correlacion": _correlacion(ev),
        "detalle": ev.payload or {},
        "integridad": {"algoritmo": "sha256", "anterior": anterior, "secuencia": secuencia},
    }
    doc["integridad"]["hash"] = calcular_hash(doc)
    return doc


# --- Publicación -----------------------------------------------------------------------
def _ultimo_de(coleccion, agregado_tipo: str, agregado_id: str):
    return coleccion.find_one({"agregado.tipo": agregado_tipo, "agregado.id": agregado_id},
                              sort=[("integridad.secuencia", -1)])


def publicar(coleccion, lote: int = 500, todos: bool = False) -> int:
    """Publica pendientes en orden. Devuelve cuántos documentos nuevos insertó.

    Si la colección falla a mitad, lo ya insertado queda marcado y el resto sigue pendiente en
    SQL: la próxima pasada continúa donde quedó, sin duplicar.
    """
    filtro = {} if todos else {"publicado_en__isnull": True}
    pendientes = OutboxEvento.objects.filter(**filtro).order_by("creado_en", "evento_id")
    if not todos:
        pendientes = pendientes[:lote]
    nuevos = 0
    for ev in pendientes:
        existente = coleccion.find_one({"_id": str(ev.evento_id)})
        if existente is None:
            previo = _ultimo_de(coleccion, ev.agregado_tipo, ev.agregado_id)
            anterior = previo["integridad"]["hash"] if previo else None
            secuencia = previo["integridad"]["secuencia"] + 1 if previo else 1
            try:
                coleccion.insert_one(documento(ev, anterior, secuencia))
                nuevos += 1
            except ClaveDuplicada:
                pass  # otro intento ya lo había insertado: se marca igual
            except Exception as error:
                if error.__class__.__name__ != "DuplicateKeyError":
                    raise
        if ev.publicado_en is None:
            ev.publicado_en = timezone.now()
            ev.save(update_fields=["publicado_en"])
    return nuevos


def estado_cola() -> dict:
    """Pendientes y antigüedad del más antiguo (alerta si supera 5 minutos, §9)."""
    pendientes = OutboxEvento.objects.filter(publicado_en__isnull=True)
    primero = pendientes.order_by("creado_en").values_list("creado_en", flat=True).first()
    minutos = round((timezone.now() - primero).total_seconds() / 60, 1) if primero else 0.0
    return {"pendientes": pendientes.count(), "mas_antiguo_min": minutos}


# --- Verificación de la cadena -----------------------------------------------------------
def verificar(coleccion, comparar_sql: bool = True) -> dict:
    """Recalcula cada hash, revisa los enlaces y compara con el outbox de SQL."""
    problemas, avisos = [], []
    revisados = 0
    ultimo_por_agregado: dict[tuple, dict] = {}
    for doc in coleccion.find({}, sort=[("agregado.tipo", 1), ("agregado.id", 1), ("integridad.secuencia", 1)]):
        revisados += 1
        clave = (doc["agregado"]["tipo"], doc["agregado"]["id"])
        integ = doc.get("integridad", {})
        if calcular_hash(doc) != integ.get("hash"):
            problemas.append(f"Contenido alterado: evento {doc['_id']} ({doc.get('tipo')})")
        previo = ultimo_por_agregado.get(clave)
        if previo is None:
            if integ.get("secuencia") != 1:
                avisos.append(f"La cadena de {clave[0]} {clave[1]} empieza en la secuencia "
                              f"{integ.get('secuencia')} (eventos anteriores retirados por retención)")
        else:
            if integ.get("secuencia") != previo["integridad"]["secuencia"] + 1:
                problemas.append(f"Falta un evento antes de {doc['_id']} en {clave[0]} {clave[1]}")
            if integ.get("anterior") != previo["integridad"]["hash"]:
                problemas.append(f"Enlace roto: {doc['_id']} no apunta al evento anterior de {clave[0]} {clave[1]}")
        ultimo_por_agregado[clave] = doc

    if comparar_sql:
        publicados = OutboxEvento.objects.filter(publicado_en__isnull=False)
        limite = timezone.now() - timedelta(days=getattr(settings, "MONGO_RETENCION_DIAS", 2190))
        ids_mongo = {d["_id"] for d in coleccion.find({}, projection={"_id": 1})}
        faltan = [str(e) for e in publicados.filter(creado_en__gte=limite).values_list("evento_id", flat=True)
                  if str(e) not in ids_mongo]
        if faltan:
            problemas.append(f"{len(faltan)} eventos publicados en SQL no están en MongoDB (p. ej. {faltan[0]})")
        for ev in publicados.filter(creado_en__gte=limite).iterator():
            doc = coleccion.find_one({"_id": str(ev.evento_id)})
            if doc and (doc.get("tipo") != ev.tipo or _canonico(doc.get("detalle")) != _canonico(ev.payload or {})):
                problemas.append(f"El evento {ev.evento_id} no coincide con su registro en SQL")
    return {"revisados": revisados, "agregados": len(ultimo_por_agregado), "problemas": problemas,
            "avisos": avisos, "aprobado": not problemas}


# --- Preparación de la base (una vez, con la cuenta de administración) -------------------
ESQUEMA = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "schema_version", "tipo", "ocurrido_en", "actor", "agregado",
                     "correlacion", "detalle", "integridad"],
        "properties": {
            "_id": {"bsonType": "string", "minLength": 36, "maxLength": 36},
            "schema_version": {"bsonType": "int", "minimum": 1},
            "tipo": {"bsonType": "string", "pattern": "^[A-Z_]+$"},
            "ocurrido_en": {"bsonType": "date"},
            "actor": {"bsonType": "object", "required": ["subject", "canal"],
                      "properties": {"subject": {"bsonType": "string"},
                                     "canal": {"enum": ["WEB", "API", "ESTACION", "SISTEMA"]}}},
            "agregado": {"bsonType": "object", "required": ["tipo", "id"]},
            "correlacion": {"bsonType": "object"},
            "detalle": {"bsonType": "object"},
            "integridad": {"bsonType": "object", "required": ["algoritmo", "hash", "secuencia"],
                           "properties": {"algoritmo": {"enum": ["sha256"]},
                                          "hash": {"bsonType": "string", "pattern": "^[0-9a-f]{64}$"},
                                          "anterior": {"bsonType": ["string", "null"]},
                                          "secuencia": {"bsonType": ["int", "long"], "minimum": 1}}},
        },
    }
}


def preparar(db, coleccion: str, retencion_dias: int) -> list[str]:
    """Crea la colección con validación, los índices de Q-01 y Q-02, la cadena y la retención."""
    hecho = []
    if coleccion in db.list_collection_names():
        db.command("collMod", coleccion, validator=ESQUEMA, validationLevel="strict", validationAction="error")
        hecho.append(f"Validación de esquema actualizada en {coleccion}")
    else:
        db.create_collection(coleccion, validator=ESQUEMA, validationLevel="strict", validationAction="error")
        hecho.append(f"Colección {coleccion} creada con validación de esquema")
    c = db[coleccion]
    c.create_index([("correlacion.decision_id", 1), ("ocurrido_en", 1)], name="q01_historial_decision")
    c.create_index([("correlacion.incidente_id", 1), ("tipo", 1), ("ocurrido_en", 1)],
                   name="q02_incidente_contingencia")
    c.create_index([("agregado.tipo", 1), ("agregado.id", 1), ("integridad.secuencia", 1)],
                   name="cadena_por_agregado", unique=True)
    nombre_ttl = "retencion"
    existentes = c.index_information()
    segundos = int(retencion_dias) * 86400
    if nombre_ttl in existentes:
        db.command("collMod", coleccion, index={"name": nombre_ttl, "expireAfterSeconds": segundos})
    else:
        c.create_index([("ocurrido_en", 1)], name=nombre_ttl, expireAfterSeconds=segundos)
    hecho.append("Índices: q01_historial_decision, q02_incidente_contingencia, cadena_por_agregado (único), "
                 f"retencion ({retencion_dias} días)")
    return hecho


def preparar_cuentas(db, coleccion: str, clave_publicador: str, clave_lector: str) -> list[str]:
    """Roles mínimos (§9): el publicador inserta y lee; el lector solo lee. Nadie actualiza ni borra."""
    hecho = []
    roles = {
        "msc02_publicador": ["find", "insert"],
        "msc02_lector": ["find"],
    }
    existentes = {r["role"] for r in db.command("rolesInfo", 1)["roles"]}
    for rol, acciones in roles.items():
        privilegios = [{"resource": {"db": db.name, "collection": coleccion}, "actions": acciones}]
        if rol in existentes:
            db.command("updateRole", rol, privileges=privilegios, roles=[])
        else:
            db.command("createRole", rol, privileges=privilegios, roles=[])
        hecho.append(f"Rol {rol}: {', '.join(acciones)} sobre {coleccion}")
    usuarios = {u["user"] for u in db.command("usersInfo")["users"]}
    for usuario, clave, rol in (("msc02_publicador", clave_publicador, "msc02_publicador"),
                                ("msc02_lector", clave_lector, "msc02_lector")):
        if usuario in usuarios:
            db.command("updateUser", usuario, pwd=clave, roles=[rol])
        else:
            db.command("createUser", usuario, pwd=clave, roles=[rol])
        hecho.append(f"Usuario {usuario} con rol {rol}")
    return hecho
