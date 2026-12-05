"""
Incorporación al centro de las solicitudes recibidas en contingencia (RF17, HU-12).

Por qué la sincronización no duplica ni rompe nada (anexo técnico, Parte B):
- La estación local NUNCA escribe directo en la base central: cada solicitud
  entra por esta función, con las mismas validaciones que una atención normal.
- UNIQUE(estacion, uuid_local): reenviar la misma solicitud devuelve el
  registro existente (idempotencia).
- Cada solicitud es su propia transacción: si una falla, las demás no se
  deshacen; si la red se corta a mitad, la estación retoma desde la primera
  sin acuse.
- Los adjuntos llegan con su hash: si no coincide, no se acepta nada y la
  estación conserva su copia.
- Un folio que ya existe en el centro abre CONFLICTO: nunca se sobrescribe
  una entrega.
- Conciliada no es entregada: la entrega exige una nueva decisión central.
"""
import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from atencion.models import Entrega
from auditoria.servicios import registrar_evento
from clientes import rut as rut_util
from clientes.models import Booking, Cliente
from evidencias.almacen import detectar_tipo, guardar_evidencia
from evidencias.models import Evidencia

from .models import AdjuntoContingencia, EstacionContingencia, Incidente, SolicitudContingencia

TIPOS_ADJUNTO = {"identificacion": Evidencia.Tipo.IDENTIFICACION, "poder": Evidencia.Tipo.PODER}


class ErrorIntegridad(Exception):
    """Un adjunto no coincide con su hash o no es un tipo permitido: no se incorpora nada."""


# --- Estaciones --------------------------------------------------------------------

def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def crear_estacion(estacion_id: str, nombre: str) -> tuple[EstacionContingencia, str]:
    """Inscribe una estación y devuelve su token (se muestra una sola vez)."""
    token = secrets.token_urlsafe(32)
    estacion, _ = EstacionContingencia.objects.update_or_create(
        estacion_id=estacion_id, defaults={"nombre": nombre, "token_hash": _hash_token(token), "activa": True})
    return estacion, token


def autenticar_estacion(estacion_id: str, token: str) -> EstacionContingencia | None:
    estacion = EstacionContingencia.objects.filter(estacion_id=estacion_id, activa=True).first()
    if estacion and token and hmac.compare_digest(estacion.token_hash, _hash_token(token)):
        return estacion
    return None


# --- Recepción ---------------------------------------------------------------------

@dataclass
class Acuse:
    solicitud: SolicitudContingencia
    repetida: bool
    hashes_aceptados: list[str] = field(default_factory=list)

    def como_dict(self) -> dict:
        s = self.solicitud
        return {
            "solicitud_id": str(s.solicitud_id), "uuid_local": str(s.uuid_local), "estado": s.estado,
            "motivo_conflicto": s.motivo_conflicto, "repetida": self.repetida,
            "hashes_aceptados": self.hashes_aceptados,
        }


def _leer_y_verificar(archivo, hash_declarado: str) -> None:
    contenido = archivo.read()
    archivo.seek(0)
    if hashlib.sha256(contenido).hexdigest() != (hash_declarado or "").lower():
        raise ErrorIntegridad(f"El adjunto '{archivo.name}' no coincide con su hash: se conserva la copia local.")
    if detectar_tipo(contenido[:16]) is None:
        raise ErrorIntegridad(f"El adjunto '{archivo.name}' no es un PDF, JPG o PNG válido.")


def _conflicto(datos: dict, cliente: Cliente | None, uuid_local) -> str:
    folio = (datos.get("folio_pendiente") or "").strip().upper()
    if folio:
        if Entrega.objects.filter(folio_bl=folio).exists():
            return f"El folio {folio} ya está registrado en una entrega del centro."
        if SolicitudContingencia.objects.filter(folio_pendiente=folio).exclude(uuid_local=uuid_local).exists():
            return f"El folio {folio} aparece en otra solicitud de contingencia."
    if cliente is None:
        return "El cliente declarado no existe en el maestro central."
    booking = (datos.get("codigo_booking") or "").strip().upper()
    if booking:
        existente = Booking.objects.filter(codigo_booking=booking).exclude(cliente=cliente).first()
        if existente:
            return f"El booking {booking} pertenece a otro cliente en el centro."
    return ""


def recibir_solicitud(*, estacion: EstacionContingencia, operador, datos: dict, archivos: dict) -> Acuse:
    """
    Incorpora una solicitud local. `archivos` = {"identificacion": archivo, "poder": archivo}.
    `datos["adjuntos"]` = {"identificacion": sha256, "poder": sha256}.
    """
    try:
        uuid_local = uuid.UUID(str(datos.get("uuid_local")))
        hora_local = datetime.fromisoformat(datos["hora_local"])
    except (KeyError, ValueError, TypeError):
        raise ValidationError("Solicitud mal formada: faltan uuid_local u hora_local válidos.")
    if timezone.is_naive(hora_local):
        hora_local = timezone.make_aware(hora_local)

    # Idempotencia: si ya se incorporó, se devuelve el mismo registro.
    existente = SolicitudContingencia.objects.filter(estacion=estacion, uuid_local=uuid_local).first()
    if existente:
        return Acuse(existente, True, [a.evidencia.hash_sha256 for a in existente.adjuntos.select_related("evidencia")])

    hashes = datos.get("adjuntos") or {}
    for nombre, archivo in archivos.items():
        if nombre not in TIPOS_ADJUNTO:
            raise ValidationError(f"Adjunto desconocido: {nombre}")
        _leer_y_verificar(archivo, hashes.get(nombre, ""))

    sap = (datos.get("cliente_sap") or "").strip()
    rut = rut_util.normalizar(datos.get("cliente_rut") or "")
    cliente = Cliente.objects.filter(codigo_sap=sap).first() if sap else None
    if cliente is None and rut:
        cliente = Cliente.objects.filter(rut=rut).first()
    motivo = _conflicto(datos, cliente, uuid_local)

    try:
        with transaction.atomic():
            incidente, _ = Incidente.objects.get_or_create(
                estacion=estacion, codigo_local=str(datos.get("incidente") or "sin-codigo")[:60],
                defaults={"inicio_declarado": hora_local})
            solicitud = SolicitudContingencia.objects.create(
                estacion=estacion, uuid_local=uuid_local, incidente=incidente,
                operador_declarado=str(datos.get("operador_turno", ""))[:150], operador_envio=operador,
                hora_local=hora_local, desfase_segundos=int(datos.get("desfase_segundos") or 0),
                cliente_sap=sap, cliente_rut=rut, cliente=cliente,
                codigo_booking=(datos.get("codigo_booking") or "").strip().upper()[:40],
                operacion=(datos.get("operacion") or "")[:12],
                representante_nombre=(datos.get("representante_nombre") or "")[:200],
                representante_rut=rut_util.normalizar(datos.get("representante_rut") or "")
                or (datos.get("representante_rut") or "")[:12],
                folio_pendiente=(datos.get("folio_pendiente") or "").strip().upper()[:40],
                observacion=(datos.get("observacion") or "")[:2000],
                estado=SolicitudContingencia.Estado.CONFLICTO if motivo else SolicitudContingencia.Estado.CONCILIADA,
                motivo_conflicto=motivo,
            )
            aceptados = []
            for nombre, archivo in archivos.items():
                evidencia = guardar_evidencia(archivo, tipo=TIPOS_ADJUNTO[nombre], subida_por=operador)
                AdjuntoContingencia.objects.create(solicitud=solicitud, evidencia=evidencia)
                aceptados.append(evidencia.hash_sha256)
            registrar_evento(
                tipo="SOLICITUD_CONTINGENCIA_INCORPORADA", agregado=solicitud, actor=operador.subject_rbac,
                correlacion=str(uuid_local),
                payload={"estacion": estacion.estacion_id, "incidente": incidente.codigo_local,
                         "estado": solicitud.estado, "motivo_conflicto": motivo,
                         "hora_local": hora_local.isoformat(), "adjuntos": aceptados},
            )
    except IntegrityError:
        # Dos envíos simultáneos del mismo UUID: gana uno y el otro devuelve el existente.
        existente = SolicitudContingencia.objects.get(estacion=estacion, uuid_local=uuid_local)
        return Acuse(existente, True, [a.evidencia.hash_sha256 for a in existente.adjuntos.select_related("evidencia")])
    return Acuse(solicitud, False, aceptados)


def resolver_conflicto(*, solicitud: SolicitudContingencia, resolucion: str, autor) -> SolicitudContingencia:
    """Documentación resuelve el conflicto; nunca se sobrescribe una entrega."""
    if not resolucion.strip():
        raise ValidationError("Describa cómo se resolvió el conflicto.")
    with transaction.atomic():
        s = SolicitudContingencia.objects.select_for_update().get(pk=solicitud.pk)
        if s.estado != SolicitudContingencia.Estado.CONFLICTO:
            raise ValidationError("La solicitud no está en conflicto.")
        s.estado = SolicitudContingencia.Estado.CONCILIADA
        s.resolucion = resolucion.strip()
        s.resuelta_por = autor
        if s.cliente is None and s.cliente_sap:
            s.cliente = Cliente.objects.filter(codigo_sap=s.cliente_sap).first()
        s.save()
        registrar_evento(tipo="CONFLICTO_CONTINGENCIA_RESUELTO", agregado=s, actor=autor.subject_rbac,
                         payload={"resolucion": s.resolucion, "motivo_original": s.motivo_conflicto})
    return s


def resumen_incidente(incidente: Incidente) -> dict:
    qs = incidente.solicitudes.all()
    return {e: qs.filter(estado=e).count() for e in SolicitudContingencia.Estado.values} | {"total": qs.count()}
