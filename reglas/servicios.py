"""
Casos de uso de reglas de exención (HU-01, HU-02, HU-03; RF01 a RF04).

Toda modificación sigue el mismo patrón de CONTROL OPTIMISTA (CP-04):
el formulario envía el número de versión que el analista estaba viendo
(base_numero). Si al guardar la última versión ya no es esa, otro analista
guardó antes y este recibe un ConflictoVersion: debe recargar, y nada se
sobrescribe. Además, la restricción UNIQUE(regla, numero) de la base impide
que dos versiones con el mismo número lleguen a existir aunque dos guardados
ocurran en el mismo instante.

Cada caso de uso corre en una transacción y registra su evento de auditoría
dentro de ella (outbox).
"""
from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from auditoria.servicios import registrar_evento
from evidencias.almacen import guardar_evidencia
from evidencias.models import Evidencia

from .models import Alcance, Regla, ReglaVersion

Estado = ReglaVersion.Estado


class ConflictoVersion(Exception):
    """Otro usuario guardó una versión más nueva mientras se editaba."""

    def __init__(self, numero_actual: int):
        self.numero_actual = numero_actual
        super().__init__(
            f"Otro usuario guardó la versión {numero_actual} mientras usted editaba. "
            "Recargue la regla para ver los cambios; nada fue sobrescrito."
        )


@dataclass
class DatosVersion:
    inicio: datetime
    termino: datetime
    motivo: str
    solicitante_finanzas: str = ""
    respaldo_archivo: object = None  # archivo subido, opcional
    comentario_cambio: str = ""


# --- Consultas -----------------------------------------------------------------

def alcances_que_cubren(operacion: str) -> list[str]:
    return [operacion, Alcance.AMBAS]


def version_vigente(cliente, operacion: str, momento=None) -> ReglaVersion | None:
    """
    Versión activa que exime de pago al cliente para una operación
    (IMPORTACION o EXPORTACION) en un momento dado (RF04, CP-05).
    Una regla vencida, futura, en borrador o desactivada no exime.
    """
    momento = momento or timezone.now()
    return (
        ReglaVersion.objects.select_related("regla")
        .filter(
            estado=Estado.ACTIVA,
            regla__cliente=cliente,
            regla__alcance__in=alcances_que_cubren(operacion),
            inicio__lte=momento,
            termino__gt=momento,
        )
        .order_by("termino")
        .first()
    )


# --- Validaciones ----------------------------------------------------------------

def _alcances_se_cruzan(a: str, b: str) -> bool:
    return a == b or Alcance.AMBAS in (a, b)


def _validar_para_activar(regla: Regla, version: ReglaVersion) -> None:
    errores = {}
    if not version.solicitante_finanzas.strip():
        errores["solicitante_finanzas"] = "Falta el solicitante de Finanzas: la regla sigue en borrador."
    if version.respaldo_id is None:
        errores["respaldo"] = "Falta el respaldo de Finanzas: la regla sigue en borrador."
    if version.inicio >= version.termino:
        errores["termino"] = "El término debe ser posterior al inicio."
    elif version.termino <= timezone.now():
        errores["termino"] = "La vigencia ya terminó: no se puede activar una regla vencida."
    if errores:
        raise ValidationError(errores)

    # Sin reglas activas solapadas para el mismo cliente y alcance (EVA 2, UI-02).
    otras = ReglaVersion.objects.select_related("regla").filter(
        estado=Estado.ACTIVA, regla__cliente=regla.cliente,
        inicio__lt=version.termino, termino__gt=version.inicio,
    ).exclude(regla=regla)
    for otra in otras:
        if _alcances_se_cruzan(otra.regla.alcance, regla.alcance):
            raise ValidationError({
                "inicio": (f"Se solapa con otra exención activa del mismo cliente "
                           f"({otra.regla.get_alcance_display()}, v{otra.numero}, "
                           f"hasta {timezone.localtime(otra.termino):%d-%m-%Y %H:%M}).")
            })


def _guardar_respaldo(datos: DatosVersion, autor) -> Evidencia | None:
    if datos.respaldo_archivo:
        return guardar_evidencia(datos.respaldo_archivo, tipo=Evidencia.Tipo.FINANZAS, subida_por=autor)
    return None


def _bloquear_y_verificar(regla: Regla, base_numero: int) -> ReglaVersion:
    """Bloquea la regla y comprueba que nadie haya guardado una versión más nueva."""
    Regla.objects.select_for_update().filter(pk=regla.pk).first()
    ultima = regla.versiones.order_by("-numero").first()
    if ultima.numero != base_numero:
        raise ConflictoVersion(ultima.numero)
    return ultima


def _publicar(regla: Regla, version: ReglaVersion, autor) -> None:
    """
    Deja `version` como la única activa de la regla.

    Si la nueva versión ya NO cubre el momento actual (por ejemplo, se adelantó
    el término a antes de ahora), es un cambio restrictivo: equivale a una
    revocación y deja superadas las decisiones abiertas (anexo, Parte C).
    Cualquier otro cambio respeta la ventana de las decisiones ya emitidas.
    """
    regla.versiones.filter(estado=Estado.ACTIVA).exclude(pk=version.pk).update(estado=Estado.REEMPLAZADA)
    version.estado = Estado.ACTIVA
    version.save(update_fields=["estado"])
    ahora = timezone.now()
    if not (version.inicio <= ahora < version.termino):
        _superar_decisiones(regla, version, autor)


def _superar_decisiones(regla: Regla, version: ReglaVersion, autor) -> None:
    from django.apps import apps
    if not apps.is_installed("atencion"):  # sin módulo de atención no hay decisiones que superar
        return
    from atencion.servicios import superar_decisiones_de_regla  # import diferido: evita ciclo

    superar_decisiones_de_regla(regla=regla, version_nueva=version, autor=autor)


def _snapshot(version: ReglaVersion) -> dict:
    return {
        "numero": version.numero,
        "estado": version.estado,
        "alcance": version.regla.alcance,
        "cliente_sap": version.regla.cliente.codigo_sap,
        "inicio": version.inicio.isoformat(),
        "termino": version.termino.isoformat(),
        "motivo": version.motivo,
        "solicitante_finanzas": version.solicitante_finanzas,
        "respaldo_hash": version.respaldo.hash_sha256 if version.respaldo_id else None,
    }


# --- Casos de uso ----------------------------------------------------------------

def crear_regla(*, cliente, alcance: str, datos: DatosVersion, autor, activar: bool = False) -> Regla:
    """HU-01: crea la regla con su versión 1 (borrador o activa)."""
    if alcance not in Alcance.values:
        raise ValidationError({"alcance": "Alcance inválido."})
    if datos.inicio >= datos.termino:
        raise ValidationError({"termino": "El término debe ser posterior al inicio."})
    with transaction.atomic():
        regla = Regla.objects.create(cliente=cliente, alcance=alcance, creada_por=autor)
        version = ReglaVersion.objects.create(
            regla=regla, numero=1, estado=Estado.BORRADOR,
            inicio=datos.inicio, termino=datos.termino, motivo=datos.motivo,
            solicitante_finanzas=datos.solicitante_finanzas.strip(),
            respaldo=_guardar_respaldo(datos, autor), autor=autor,
            comentario_cambio=datos.comentario_cambio or "Creación",
        )
        registrar_evento(tipo="REGLA_CREADA", agregado=regla, actor=autor.subject_rbac,
                         payload=_snapshot(version))
        if activar:
            _validar_para_activar(regla, version)
            _publicar(regla, version, autor)
            registrar_evento(tipo="REGLA_ACTIVADA", agregado=regla, actor=autor.subject_rbac,
                             payload=_snapshot(version))
    return regla


def editar_borrador(*, regla: Regla, base_numero: int, datos: DatosVersion, autor) -> ReglaVersion:
    """Corrige un borrador. Las versiones publicadas no se editan."""
    with transaction.atomic():
        ultima = _bloquear_y_verificar(regla, base_numero)
        if ultima.estado != Estado.BORRADOR:
            raise ValidationError("Solo se puede editar un borrador; para cambiar una regla publicada cree una nueva versión.")
        if datos.inicio >= datos.termino:
            raise ValidationError({"termino": "El término debe ser posterior al inicio."})
        ultima.inicio, ultima.termino, ultima.motivo = datos.inicio, datos.termino, datos.motivo
        ultima.solicitante_finanzas = datos.solicitante_finanzas.strip()
        nuevo_respaldo = _guardar_respaldo(datos, autor)
        if nuevo_respaldo:
            ultima.respaldo = nuevo_respaldo
        ultima.autor = autor
        ultima.save()
        registrar_evento(tipo="REGLA_BORRADOR_EDITADO", agregado=regla, actor=autor.subject_rbac,
                         payload=_snapshot(ultima))
    return ultima


def activar(*, regla: Regla, base_numero: int, autor) -> ReglaVersion:
    """HU-02 / RF02: activa el borrador solo si tiene solicitante y respaldo de Finanzas."""
    with transaction.atomic():
        ultima = _bloquear_y_verificar(regla, base_numero)
        if ultima.estado != Estado.BORRADOR:
            raise ValidationError("La última versión no es un borrador.")
        _validar_para_activar(regla, ultima)
        _publicar(regla, ultima, autor)
        registrar_evento(tipo="REGLA_ACTIVADA", agregado=regla, actor=autor.subject_rbac,
                         payload=_snapshot(ultima))
    return ultima


def nueva_version(*, regla: Regla, base_numero: int, datos: DatosVersion, autor,
                  activar_ahora: bool = True) -> ReglaVersion:
    """
    HU-03 / RF03: crea la versión siguiente sin tocar las anteriores.
    Si no se adjunta un respaldo nuevo, se conserva el de la versión anterior.
    """
    with transaction.atomic():
        ultima = _bloquear_y_verificar(regla, base_numero)
        if ultima.estado == Estado.BORRADOR:
            raise ValidationError("La regla tiene un borrador pendiente: edítelo o actívelo.")
        if datos.inicio >= datos.termino:
            raise ValidationError({"termino": "El término debe ser posterior al inicio."})
        try:
            with transaction.atomic():
                version = ReglaVersion.objects.create(
                    regla=regla, numero=ultima.numero + 1, estado=Estado.BORRADOR,
                    inicio=datos.inicio, termino=datos.termino, motivo=datos.motivo,
                    solicitante_finanzas=datos.solicitante_finanzas.strip(),
                    respaldo=_guardar_respaldo(datos, autor) or ultima.respaldo,
                    autor=autor, comentario_cambio=datos.comentario_cambio,
                )
        except IntegrityError:
            # Otro guardado insertó el mismo número en el mismo instante.
            raise ConflictoVersion(regla.versiones.order_by("-numero").first().numero)
        registrar_evento(tipo="REGLA_VERSION_CREADA", agregado=regla, actor=autor.subject_rbac,
                         payload=_snapshot(version) | {"version_anterior": ultima.numero})
        if activar_ahora:
            _validar_para_activar(regla, version)
            _publicar(regla, version, autor)
            registrar_evento(tipo="REGLA_ACTIVADA", agregado=regla, actor=autor.subject_rbac,
                             payload=_snapshot(version))
    return version


def desactivar(*, regla: Regla, base_numero: int, motivo: str, solicitante_finanzas: str, autor) -> ReglaVersion:
    """
    Desactivar también crea una versión (EVA 2, UI-02): la historia muestra
    quién retiró la exención, cuándo y por qué. Si la pide Finanzas, es una
    revocación: en ESTA MISMA transacción las decisiones abiertas de la regla
    quedan superadas y ya no permiten entregar con exención (anexo, Parte C).
    """
    if not motivo.strip():
        raise ValidationError({"motivo": "Indique el motivo de la desactivación."})
    with transaction.atomic():
        ultima = _bloquear_y_verificar(regla, base_numero)
        activa = regla.version_activa
        if activa is None:
            raise ValidationError("La regla no tiene una versión activa.")
        base = activa if ultima.estado == Estado.BORRADOR else ultima
        try:
            with transaction.atomic():
                version = ReglaVersion.objects.create(
                    regla=regla, numero=ultima.numero + 1, estado=Estado.DESACTIVADA,
                    inicio=base.inicio, termino=base.termino, motivo=motivo.strip(),
                    solicitante_finanzas=solicitante_finanzas.strip(), respaldo=base.respaldo,
                    autor=autor, comentario_cambio="Desactivación",
                )
        except IntegrityError:
            raise ConflictoVersion(regla.versiones.order_by("-numero").first().numero)
        regla.versiones.filter(estado=Estado.ACTIVA).update(estado=Estado.REEMPLAZADA)
        regla.versiones.filter(estado=Estado.BORRADOR).update(estado=Estado.REEMPLAZADA)
        _superar_decisiones(regla, version, autor)
        registrar_evento(tipo="REGLA_DESACTIVADA", agregado=regla, actor=autor.subject_rbac,
                         payload=_snapshot(version))
    return version
