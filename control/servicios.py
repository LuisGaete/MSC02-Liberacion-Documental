"""
Control posterior de Finanzas (HU-08, RF11, RF12; UI-06; CP-14, CP-15, CP-16).
"""
from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from atencion.models import Entrega
from auditoria.servicios import registrar_evento
from evidencias.almacen import guardar_evidencia
from evidencias.models import Evidencia

from .models import Imputacion


class ErrorImputacion(Exception):
    pass


def fecha_limite(entregada_en) -> date:
    """
    Un año CALENDARIO desde la fecha de entrega (hora de Chile), límite incluido.
    Una entrega del 29 de febrero vence el 28 de febrero del año siguiente.
    No se reemplaza por 365 días (CP-16).
    """
    d = timezone.localtime(entregada_en).date()
    try:
        return d.replace(year=d.year + 1)
    except ValueError:  # 29 de febrero
        return d.replace(year=d.year + 1, day=28)


def puede_imputar(entrega: Entrega, autor, ahora=None) -> str:
    """Devuelve '' si puede, o el motivo por el que no."""
    ahora = ahora or timezone.now()
    if entrega.operador_id == autor.pk:
        return "Quien registró la entrega no puede imputarla (segregación de funciones)."
    if timezone.localtime(ahora).date() > fecha_limite(entrega.entregada_en):
        return (f"El plazo para imputar venció el {fecha_limite(entrega.entregada_en):%d-%m-%Y} "
                f"(un año calendario desde la entrega).")
    if hasattr(entrega, "imputacion"):
        return "La entrega ya fue imputada."
    return ""


def imputar(*, entrega_id, autor, motivo: str, comentario: str = "", ahora=None) -> Imputacion:
    if not motivo.strip():
        raise ValidationError("Indique el motivo de la imputación.")
    ahora = ahora or timezone.now()
    try:
        with transaction.atomic():
            entrega = Entrega.objects.select_for_update().select_related("decision").get(pk=entrega_id)
            impedimento = puede_imputar(entrega, autor, ahora)
            if impedimento:
                raise ErrorImputacion(impedimento)
            imputacion = Imputacion.objects.create(entrega=entrega, autor=autor, motivo=motivo.strip(),
                                                   comentario=comentario.strip(), creada_en=ahora)
            registrar_evento(
                tipo="ENTREGA_IMPUTADA", agregado=imputacion, actor=autor.subject_rbac,
                correlacion=entrega.decision.numero,
                payload={"folio": entrega.folio_bl, "decision": entrega.decision.numero, "motivo": motivo.strip(),
                         "gestion_externa": Imputacion.Gestion.PENDIENTE},
            )
    except IntegrityError:
        raise ErrorImputacion("La entrega ya fue imputada.")
    return imputacion


def confirmar_gestion_externa(*, imputacion: Imputacion, referencia: str, constancia, autor) -> Imputacion:
    """Registra la constancia de invalidación del BL en el sistema externo (MSC Link)."""
    if not referencia.strip():
        raise ValidationError("Indique la referencia del sistema externo.")
    evidencia = guardar_evidencia(constancia, tipo=Evidencia.Tipo.GESTION_EXTERNA, subida_por=autor)
    with transaction.atomic():
        imp = Imputacion.objects.select_for_update().get(pk=imputacion.pk)
        if imp.gestion_externa == Imputacion.Gestion.CONFIRMADA:
            raise ErrorImputacion("La gestión externa ya estaba confirmada.")
        imp.gestion_externa = Imputacion.Gestion.CONFIRMADA
        imp.referencia_externa = referencia.strip()
        imp.constancia = evidencia
        imp.confirmada_en = timezone.now()
        imp.confirmada_por = autor
        imp.save()
        registrar_evento(tipo="GESTION_EXTERNA_CONFIRMADA", agregado=imp, actor=autor.subject_rbac,
                         payload={"folio": imp.entrega.folio_bl, "referencia": imp.referencia_externa,
                                  "constancia_hash": evidencia.hash_sha256})
    return imp
