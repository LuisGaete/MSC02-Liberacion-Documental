"""
API de consulta por código SAP (HU-09, RF13, RNF10, RNF12, RNF13; CP-17, CP-18, CP-19).

Contrato (EVA 2): GET /api/v1/clientes/{codigo_sap}/exencion con encabezado X-API-Key.
La API es de SOLO LECTURA: crea una decisión informativa que no sirve para entregar.
"""
import hashlib
import hmac
import math
import re
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from auditoria.servicios import registrar_evento

from .models import CredencialTecnica, SistemaConsumidor, UsoApi

VENTANA_SEGUNDOS = 60
VIGENCIA_DIAS = 90         # rotación propuesta (RNF13)
SOLAPAMIENTO_HORAS = 24    # la credencial anterior sigue válida como máximo 24 h tras rotar
FORMATO_SAP = re.compile(r"^[0-9A-Za-z-]{1,30}$")


def _verificador(secreto: str) -> str:
    # El secreto es aleatorio de 256 bits: un SHA-256 basta como verificador (no es una contraseña humana).
    return hashlib.sha256(secreto.encode()).hexdigest()


# --- Ciclo de vida de credenciales (lo opera TI) -------------------------------------

def crear_consumidor(nombre: str, limite: int = 60) -> SistemaConsumidor:
    consumidor, _ = SistemaConsumidor.objects.get_or_create(nombre=nombre, defaults={"limite": limite})
    return consumidor


def emitir_credencial(consumidor: SistemaConsumidor, *, actor: str = "ti", ahora=None) -> tuple[CredencialTecnica, str]:
    """Devuelve (credencial, clave). La clave completa se muestra UNA vez y no se guarda."""
    ahora = ahora or timezone.now()
    prefijo = secrets.token_hex(4)
    secreto = secrets.token_urlsafe(32)
    with transaction.atomic():
        cred = CredencialTecnica.objects.create(
            consumidor=consumidor, prefijo=prefijo, hash_verificador=_verificador(secreto),
            emitida_en=ahora, vence_en=ahora + timedelta(days=VIGENCIA_DIAS))
        registrar_evento(tipo="CREDENCIAL_EMITIDA", agregado=cred, actor=actor,
                         payload={"consumidor": consumidor.nombre, "prefijo": prefijo,
                                  "vence_en": cred.vence_en.isoformat()})
    return cred, f"msc02_{prefijo}.{secreto}"


def rotar_credencial(consumidor: SistemaConsumidor, *, actor: str = "ti", ahora=None) -> tuple[CredencialTecnica, str]:
    """Emite una nueva y deja las anteriores vigentes como máximo 24 horas más."""
    ahora = ahora or timezone.now()
    limite = ahora + timedelta(hours=SOLAPAMIENTO_HORAS)
    with transaction.atomic():
        CredencialTecnica.objects.filter(consumidor=consumidor, revocada_en__isnull=True,
                                         vence_en__gt=limite).update(vence_en=limite)
        return emitir_credencial(consumidor, actor=actor, ahora=ahora)


def revocar_credencial(prefijo: str, *, motivo: str, actor: str = "ti") -> CredencialTecnica:
    with transaction.atomic():
        cred = CredencialTecnica.objects.select_for_update().get(prefijo=prefijo)
        cred.revocada_en = timezone.now()
        cred.motivo_revocacion = motivo[:200]
        cred.save(update_fields=["revocada_en", "motivo_revocacion"])
        registrar_evento(tipo="CREDENCIAL_REVOCADA", agregado=cred, actor=actor,
                         payload={"consumidor": cred.consumidor.nombre, "prefijo": prefijo, "motivo": motivo,
                                  "ultimo_uso_en": cred.ultimo_uso_en.isoformat() if cred.ultimo_uso_en else None})
    return cred


def autenticar(clave: str, ahora=None) -> CredencialTecnica | None:
    """Valida 'msc02_<prefijo>.<secreto>'. No revela si falló el prefijo o el secreto."""
    ahora = ahora or timezone.now()
    m = re.fullmatch(r"msc02_([0-9a-f]{8})\.([A-Za-z0-9_-]{20,})", clave or "")
    if not m:
        return None
    cred = CredencialTecnica.objects.select_related("consumidor").filter(prefijo=m.group(1)).first()
    if cred is None or not hmac.compare_digest(cred.hash_verificador, _verificador(m.group(2))):
        return None
    if not cred.vigente(ahora) or not cred.consumidor.activo:
        return None
    return cred


# --- Límite de tasa (RNF12) ------------------------------------------------------------

def reservar_cupo(consumidor: SistemaConsumidor, *, prefijo: str, request_id: str, sap: str,
                  ahora=None) -> tuple[UsoApi | None, int]:
    """
    Ventana móvil de 60 s por consumidor. Bloquea la fila del consumidor para que dos
    peticiones simultáneas no superen el límite. Devuelve (uso, 0) si hay cupo o
    (None, segundos_de_espera) si se excedió. Todos los intentos autenticados cuentan.
    """
    ahora = ahora or timezone.now()
    desde = ahora - timedelta(seconds=VENTANA_SEGUNDOS)
    with transaction.atomic():
        SistemaConsumidor.objects.select_for_update().filter(pk=consumidor.pk).first()
        en_ventana = UsoApi.objects.filter(consumidor=consumidor, creado_en__gt=desde).exclude(estado_http=429)
        if en_ventana.count() >= consumidor.limite:
            mas_antiguo = en_ventana.order_by("creado_en").first().creado_en
            espera = max(1, math.ceil((mas_antiguo + timedelta(seconds=VENTANA_SEGUNDOS) - ahora).total_seconds()))
            UsoApi.objects.create(consumidor=consumidor, prefijo=prefijo, request_id=request_id, codigo_sap=sap,
                                  metodo="GET", estado_http=429, creado_en=ahora)
            return None, espera
        uso = UsoApi.objects.create(consumidor=consumidor, prefijo=prefijo, request_id=request_id, codigo_sap=sap,
                                    metodo="GET", estado_http=0, creado_en=ahora)
    return uso, 0
