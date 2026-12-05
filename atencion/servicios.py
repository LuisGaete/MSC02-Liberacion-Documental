"""
Casos de uso de la atención en ventanilla (Sprint 2).

Garantías que responden a las preguntas del docente (anexo técnico):

PARTE A · Dos ventanillas al mismo tiempo
  - Consultar nunca entrega: cada consulta crea su propia decisión con número
    único, leyendo una versión completa de la regla.
  - Confirmar sí: la confirmación bloquea la fila de la decisión
    (SELECT ... FOR UPDATE), verifica que siga sin desenlace y recién entonces
    inserta la entrega. Las restricciones UNIQUE de la base (decisión, folio,
    clave de idempotencia) son la última barrera aunque el código fallara.
  - Un doble clic o un reenvío por red lenta usa la misma clave de
    idempotencia y devuelve la misma entrega.

PARTE C · Revocación dentro de la ventana de 30 minutos
  - Si Finanzas revoca la exención, la misma transacción deja "superadas" las
    decisiones abiertas de esa regla. Confirmar una entrega con una decisión
    superada se bloquea en el servidor, aunque la pantalla no hubiera mostrado
    el aviso todavía.
"""
from dataclasses import dataclass, field
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from auditoria.servicios import registrar_evento
from clientes import rut as rut_util
from clientes.models import Booking, Cliente
from evidencias.almacen import guardar_evidencia
from evidencias.models import Evidencia
from reglas.servicios import version_vigente

from .models import (Decision, Entrega, Preparacion, Rechazo, ResultadoAduanas, ResultadoPDI,
                     SecuenciaDecision)

Estado = Decision.Estado
Resultado = Decision.Resultado


# --- Errores de negocio ----------------------------------------------------------

class ErrorAtencion(Exception):
    """Error que se muestra tal cual al funcionario."""


class DecisionYaResuelta(ErrorAtencion):
    pass


class DecisionSuperada(ErrorAtencion):
    pass


class DecisionExpirada(ErrorAtencion):
    pass


class FolioDuplicado(ErrorAtencion):
    pass


class EntregaIncompleta(ErrorAtencion):
    def __init__(self, faltantes: list[str]):
        self.faltantes = faltantes
        super().__init__("No se puede confirmar la entrega: " + "; ".join(faltantes) + ".")


# --- Búsqueda (RF05, HU-04) ------------------------------------------------------

@dataclass
class ResultadoBusqueda:
    texto: str
    booking: Booking | None = None
    clientes: list[Cliente] = field(default_factory=list)
    criterio: str = ""

    @property
    def unico(self) -> Cliente | None:
        if self.booking:
            return self.booking.cliente
        return self.clientes[0] if len(self.clientes) == 1 else None

    @property
    def ambiguo(self) -> bool:
        return self.booking is None and len(self.clientes) > 1


def buscar(texto: str) -> ResultadoBusqueda:
    """
    Busca por booking, código SAP, RUT o nombre, en ese orden. Las claves exactas
    devuelven un solo cliente; un nombre con varias coincidencias exige que el
    funcionario elija explícitamente (CP-06).
    """
    texto = (texto or "").strip()
    resultado = ResultadoBusqueda(texto=texto)
    if not texto:
        return resultado
    booking = Booking.objects.select_related("cliente").filter(codigo_booking__iexact=texto).first()
    if booking:
        resultado.booking, resultado.criterio = booking, "booking"
        return resultado
    por_sap = Cliente.objects.filter(codigo_sap=texto, activo=True)
    if por_sap:
        resultado.clientes, resultado.criterio = list(por_sap), "código SAP"
        return resultado
    rut_normal = rut_util.normalizar(texto)
    if rut_normal:
        por_rut = Cliente.objects.filter(rut=rut_normal, activo=True)
        if por_rut:
            resultado.clientes, resultado.criterio = list(por_rut), "RUT"
            return resultado
    resultado.clientes = list(Cliente.objects.filter(nombre__icontains=texto, activo=True)[:20])
    resultado.criterio = "nombre"
    return resultado


def asociar_booking(*, codigo: str, cliente: Cliente, autor) -> Booking:
    """
    Asocia manualmente un booking al cliente que reserva (EVA 2, sección 8).
    No se presume integración con otro sistema ni se asume exención.
    """
    codigo = codigo.strip().upper()
    if not codigo:
        raise ValidationError("Ingrese el código de booking.")
    with transaction.atomic():
        existente = Booking.objects.select_for_update().filter(codigo_booking=codigo).first()
        if existente:
            if existente.cliente_id != cliente.pk:
                raise ValidationError(f"El booking {codigo} ya está asociado a otro cliente ({existente.cliente}).")
            return existente
        booking = Booking.objects.create(codigo_booking=codigo, cliente=cliente, creado_por=autor)
        registrar_evento(tipo="BOOKING_ASOCIADO", agregado=booking, actor=autor.subject_rbac,
                         payload={"booking": codigo, "cliente_sap": cliente.codigo_sap})
    return booking


# --- Decisión (RF06, HU-04, HU-05) -----------------------------------------------

def _siguiente_numero(ahora) -> str:
    """DEC-AAAA-NNNNNNNN con secuencia central por año (C-03)."""
    anio = timezone.localtime(ahora).year
    SecuenciaDecision.objects.get_or_create(anio=anio)
    secuencia = SecuenciaDecision.objects.select_for_update().get(anio=anio)
    secuencia.ultimo += 1
    secuencia.save(update_fields=["ultimo"])
    return f"DEC-{anio}-{secuencia.ultimo:08d}"


def emitir_decision(*, cliente: Cliente, booking: Booking | None, operacion: str, actor,
                    canal: str = Decision.Canal.WEB, solicitud=None, ahora=None) -> Decision:
    """
    Lee la versión vigente y la COPIA en la decisión dentro de una transacción:
    nunca se construye una decisión con datos de versiones distintas (RNF05).
    """
    ahora = ahora or timezone.now()
    if booking is not None and booking.cliente_id != cliente.pk:
        raise ValidationError("El booking no pertenece al cliente seleccionado.")
    if canal == Decision.Canal.WEB and booking is None:
        raise ValidationError("Confirme el booking antes de consultar.")

    with transaction.atomic():
        version = version_vigente(cliente, operacion, ahora)
        ventana = ahora + timedelta(minutes=Decision.VENTANA_MINUTOS)
        expira = min(ventana, version.termino) if version else ventana
        snapshot = {"cliente_sap": cliente.codigo_sap, "cliente_rut": cliente.rut, "operacion": operacion}
        if version:
            snapshot |= {
                "regla_id": str(version.regla_id), "version": version.numero,
                "alcance": version.regla.alcance, "inicio": version.inicio.isoformat(),
                "termino": version.termino.isoformat(), "motivo": version.motivo,
                "solicitante_finanzas": version.solicitante_finanzas,
            }
        decision = Decision.objects.create(
            numero=_siguiente_numero(ahora), canal=canal, cliente=cliente, booking=booking,
            operacion=operacion, version=version, actor=actor,
            resultado=Resultado.CON_EXENCION if version else Resultado.SIN_EXENCION,
            estado=Estado.VIGENTE if canal == Decision.Canal.WEB else Estado.INFORMATIVA,
            emitida_en=ahora, expira_en=expira, snapshot=snapshot, solicitud_contingencia=solicitud,
        )
        registrar_evento(
            tipo="DECISION_EMITIDA", agregado=decision,
            actor=actor.subject_rbac if actor else "sistema", correlacion=decision.numero,
            payload={"numero": decision.numero, "resultado": decision.resultado, "canal": canal,
                     "booking": booking.codigo_booking if booking else None,
                     "version": version.numero if version else None, "expira_en": expira.isoformat()},
        )
        if solicitud is not None:
            solicitud.estado = solicitud.Estado.ATENDIDA
            solicitud.save(update_fields=["estado"])
    return decision


def emitir_decision_api(*, cliente: Cliente, consumidor, ahora=None) -> tuple[Decision, list[str]]:
    """
    Decisión INFORMATIVA para un sistema consumidor (RF13). Informa si el cliente
    tiene alguna exención vigente y para qué alcances. No permite confirmar
    entregas: su estado es INFORMATIVA y su canal API.
    """
    ahora = ahora or timezone.now()
    with transaction.atomic():
        versiones = [v for v in (version_vigente(cliente, op, ahora) for op in ("IMPORTACION", "EXPORTACION")) if v]
        unicas = {v.pk: v for v in versiones}.values()
        alcances = sorted({op for op in ("IMPORTACION", "EXPORTACION")
                           if any(v.regla.alcance in (op, "AMBAS") for v in unicas)})
        principal = next(iter(unicas), None)
        decision = Decision.objects.create(
            numero=_siguiente_numero(ahora), canal=Decision.Canal.API, cliente=cliente, operacion="",
            version=principal, consumidor=consumidor,
            resultado=Resultado.CON_EXENCION if principal else Resultado.SIN_EXENCION,
            estado=Estado.INFORMATIVA, emitida_en=ahora, expira_en=ahora + timedelta(seconds=1),
            snapshot={"cliente_sap": cliente.codigo_sap, "alcances": alcances,
                      "versiones": [{"regla_id": str(v.regla_id), "version": v.numero} for v in unicas]},
        )
        registrar_evento(tipo="DECISION_API_EMITIDA", agregado=decision, actor=f"api:{consumidor.nombre}",
                         correlacion=decision.numero,
                         payload={"numero": decision.numero, "vip": bool(principal), "alcances": alcances})
    return decision, alcances


def atenciones_en_curso(*, booking: Booking, excluir: Decision | None = None, ahora=None):
    """Aviso de atención en curso (CP-30): otra ventanilla tiene abierto este booking."""
    ahora = ahora or timezone.now()
    qs = Decision.objects.select_related("actor").filter(
        booking=booking, canal=Decision.Canal.WEB, estado=Estado.VIGENTE, expira_en__gt=ahora)
    if excluir is not None:
        qs = qs.exclude(pk=excluir.pk).exclude(actor=excluir.actor)
    return list(qs)


def estado_para_pantalla(decision: Decision, ahora=None) -> dict:
    """Lo que la pantalla consulta cada pocos segundos para mostrar avisos."""
    ahora = ahora or timezone.now()
    datos = {"numero": decision.numero, "estado": decision.estado,
             "expirada": decision.estado == Estado.VIGENTE and decision.expirada(ahora),
             "expira_en": timezone.localtime(decision.expira_en).strftime("%H:%M")}
    if decision.estado == Estado.SUPERADA and decision.superada_en:
        datos["aviso"] = (f"La exención de este cliente fue revocada por Finanzas a las "
                          f"{timezone.localtime(decision.superada_en):%H:%M}. Esta decisión ya no "
                          f"permite entregar con exención.")
    elif datos["expirada"]:
        datos["aviso"] = "La ventana de atención venció. Consulte nuevamente antes de entregar."
    return datos


# --- Preparación (UI-04) -----------------------------------------------------------

def _decision_abierta_del_operador(decision: Decision, operador, ahora) -> None:
    if decision.actor_id != operador.pk:
        raise ErrorAtencion("Esta decisión pertenece a la atención de otro funcionario.")
    if decision.estado == Estado.SUPERADA:
        raise DecisionSuperada(estado_para_pantalla(decision, ahora)["aviso"])
    if decision.estado != Estado.VIGENTE:
        raise DecisionYaResuelta(f"La decisión {decision.numero} ya está {decision.get_estado_display().lower()}.")


def guardar_preparacion(*, decision: Decision, operador, representante_nombre: str = "",
                        representante_rut: str = "", pdi: str = "", aduanas: str = "",
                        identificacion=None, poder=None, ahora=None) -> Preparacion:
    """Guarda lo avanzado de la atención. No registra una entrega."""
    ahora = ahora or timezone.now()
    _decision_abierta_del_operador(decision, operador, ahora)
    nueva_identificacion = guardar_evidencia(identificacion, tipo=Evidencia.Tipo.IDENTIFICACION,
                                             subida_por=operador) if identificacion else None
    nuevo_poder = guardar_evidencia(poder, tipo=Evidencia.Tipo.PODER, subida_por=operador) if poder else None
    with transaction.atomic():
        prep, _ = Preparacion.objects.select_for_update().get_or_create(decision=decision)
        if representante_nombre:
            prep.representante_nombre = representante_nombre.strip()
        if representante_rut:
            prep.representante_rut = rut_util.normalizar(representante_rut) or representante_rut.strip()
        if pdi in ResultadoPDI.values:
            prep.pdi = pdi
        if aduanas in ResultadoAduanas.values:
            prep.aduanas = aduanas
        if nueva_identificacion:
            prep.identificacion = nueva_identificacion
        if nuevo_poder:
            prep.poder = nuevo_poder
        prep.save()
        registrar_evento(tipo="PREPARACION_GUARDADA", agregado=decision, actor=operador.subject_rbac,
                         correlacion=decision.numero,
                         payload={"pdi": prep.pdi, "aduanas": prep.aduanas,
                                  "identificacion": bool(prep.identificacion_id), "poder": bool(prep.poder_id)})
    return prep


def faltantes_para_entregar(prep: Preparacion | None, folio: str) -> list[str]:
    """Bloqueos de RF09: respaldos y verificaciones faltantes o desfavorables."""
    if prep is None:
        return ["prepare la atención (representante, cédula, poder, PDI y aduanas)"]
    faltan = []
    if not prep.representante_nombre:
        faltan.append("falta el nombre del representante")
    if not rut_util.es_valido(prep.representante_rut):
        faltan.append("el RUT del representante no es válido")
    if not prep.identificacion_id:
        faltan.append("falta adjuntar la identificación")
    if not prep.poder_id:
        faltan.append("falta adjuntar el poder notarial")
    if prep.pdi != ResultadoPDI.SIN_OBSERVACION:
        faltan.append("PDI no consultado o con observación")
    if prep.aduanas != ResultadoAduanas.SIN_HALLAZGO:
        faltan.append("aduanas no verificadas o con hallazgo")
    if not (folio or "").strip():
        faltan.append("falta el folio del BL")
    return faltan


# --- Confirmar entrega (RF07, RF09; anexo Parte A) ----------------------------------

def confirmar_entrega(*, decision_id, operador, folio_bl: str, clave_idempotencia, ahora=None) -> tuple[Entrega, bool]:
    """
    Devuelve (entrega, repetida). `repetida` es True cuando la misma clave ya se
    había usado: un reenvío no crea otra entrega (A6, CP-10, CP-32).
    """
    folio = (folio_bl or "").strip().upper()

    # Paso 1: ¿esta clave ya se usó? (doble clic, reintento de red)
    previa = Entrega.objects.filter(clave_idempotencia=clave_idempotencia).first()
    if previa:
        if str(previa.decision_id) != str(decision_id):
            raise ErrorAtencion("La clave de confirmación ya se usó en otra atención. Recargue la pantalla.")
        return previa, True

    try:
        with transaction.atomic():
            # Paso 2: bloquear la decisión. Otra ventanilla que confirme la misma
            # decisión espera aquí a que esta transacción termine.
            decision = Decision.objects.select_for_update().get(pk=decision_id)
            ahora = ahora or timezone.now()

            # Paso 3: sigue sin desenlace, no está superada, no venció, es de este operador.
            if decision.estado == Estado.ENTREGADA:
                existente = decision.entrega
                if str(existente.clave_idempotencia) == str(clave_idempotencia):
                    return existente, True
                raise DecisionYaResuelta(
                    f"Decisión ya resuelta: {decision.numero} se entregó a las "
                    f"{timezone.localtime(existente.entregada_en):%H:%M} (folio {existente.folio_bl}).")
            if decision.canal != Decision.Canal.WEB or not decision.con_exencion:
                raise ErrorAtencion("Esta decisión no tiene exención: corresponde el flujo normal de pago.")
            _decision_abierta_del_operador(decision, operador, ahora)
            if decision.expirada(ahora):
                raise DecisionExpirada("La ventana de atención venció. Consulte nuevamente: la regla pudo cambiar.")

            # Paso 4: respaldos y verificaciones (RF09).
            prep = Preparacion.objects.filter(decision=decision).first()
            faltan = faltantes_para_entregar(prep, folio)
            if faltan:
                raise EntregaIncompleta(faltan)

            # Paso 5: insertar. Las UNIQUE de la base son la última barrera.
            try:
                with transaction.atomic():
                    entrega = Entrega.objects.create(
                        decision=decision, operador=operador, folio_bl=folio,
                        representante_nombre=prep.representante_nombre, representante_rut=prep.representante_rut,
                        identificacion=prep.identificacion, poder=prep.poder, pdi=prep.pdi, aduanas=prep.aduanas,
                        clave_idempotencia=clave_idempotencia, entregada_en=ahora,
                    )
            except IntegrityError:
                if Entrega.objects.filter(folio_bl=folio).exists():
                    raise FolioDuplicado(f"El folio {folio} ya está registrado en otra entrega.")
                raise

            # Paso 6: cerrar la decisión y auditar, en la misma transacción.
            decision.estado = Estado.ENTREGADA
            decision.save(update_fields=["estado"])
            registrar_evento(
                tipo="ENTREGA_REGISTRADA", agregado=entrega, actor=operador.subject_rbac,
                correlacion=decision.numero,
                payload={"decision": decision.numero, "folio": folio, "version": decision.snapshot.get("version"),
                         "identificacion_hash": prep.identificacion.hash_sha256,
                         "poder_hash": prep.poder.hash_sha256},
            )
            return entrega, False
    except FolioDuplicado:
        # Alerta al supervisor en su propia transacción (la de la entrega se revirtió).
        with transaction.atomic():
            registrar_evento(tipo="ALERTA_FOLIO_DUPLICADO", agregado_tipo="Decision", agregado_id=str(decision_id),
                             actor=operador.subject_rbac, payload={"folio": folio})
        raise


# --- Rechazo (RF10, HU-07) ------------------------------------------------------------

def registrar_rechazo(*, decision_id, operador, motivo: str, comentario: str, clave_idempotencia,
                      ahora=None) -> tuple[Rechazo, bool]:
    if motivo not in Rechazo.Motivo.values:
        raise ValidationError("Seleccione un motivo de la lista.")
    if motivo == Rechazo.Motivo.OTRO and not comentario.strip():
        raise ValidationError("El motivo 'Otro' exige un comentario.")
    previo = Rechazo.objects.filter(clave_idempotencia=clave_idempotencia).first()
    if previo:
        return previo, True
    with transaction.atomic():
        decision = Decision.objects.select_for_update().get(pk=decision_id)
        ahora = ahora or timezone.now()
        if decision.actor_id != operador.pk:
            raise ErrorAtencion("Esta decisión pertenece a la atención de otro funcionario.")
        if decision.estado in (Estado.ENTREGADA, Estado.RECHAZADA):
            raise DecisionYaResuelta(f"La decisión {decision.numero} ya está {decision.get_estado_display().lower()}.")
        rechazo = Rechazo.objects.create(decision=decision, operador=operador, motivo=motivo,
                                         comentario=comentario.strip(), clave_idempotencia=clave_idempotencia,
                                         registrado_en=ahora)
        estaba_superada = decision.estado == Estado.SUPERADA
        decision.estado = Estado.RECHAZADA
        decision.save(update_fields=["estado"])
        registrar_evento(tipo="RECHAZO_REGISTRADO", agregado=rechazo, actor=operador.subject_rbac,
                         correlacion=decision.numero,
                         payload={"decision": decision.numero, "motivo": motivo, "estaba_superada": estaba_superada})
    return rechazo, False


# --- Revocación dentro de la ventana (anexo Parte C) ----------------------------------

def superar_decisiones_de_regla(*, regla, version_nueva, autor, ahora=None) -> dict:
    """
    Llamada DENTRO de la transacción que desactiva o restringe una regla.
    - Decisiones abiertas con exención de esa regla → SUPERADA.
    - Entregas cuya ventana seguía abierta → marcadas para control posterior.
    La decisión original no se borra: queda como prueba de lo que se respondió.
    """
    ahora = ahora or timezone.now()
    abiertas = Decision.objects.select_for_update().filter(
        version__regla=regla, resultado=Resultado.CON_EXENCION, estado=Estado.VIGENTE, canal=Decision.Canal.WEB)
    numeros = list(abiertas.values_list("numero", flat=True))
    superadas = abiertas.update(estado=Estado.SUPERADA, superada_en=ahora, superada_por=version_nueva)
    marcadas = Entrega.objects.filter(
        decision__version__regla=regla, decision__expira_en__gt=ahora, revocada_despues_en__isnull=True,
    ).update(revocada_despues_en=ahora)
    if superadas or marcadas:
        registrar_evento(tipo="DECISIONES_SUPERADAS", agregado=regla, actor=autor.subject_rbac,
                         payload={"superadas": numeros, "entregas_marcadas": marcadas,
                                  "por_version": version_nueva.numero})
    return {"superadas": superadas, "entregas_marcadas": marcadas}


def decisiones_abiertas(ahora=None):
    ahora = ahora or timezone.now()
    return Decision.objects.filter(Q(estado=Estado.VIGENTE) & Q(expira_en__gt=ahora), canal=Decision.Canal.WEB)
