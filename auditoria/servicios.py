"""Registro de eventos de auditoría (RF15)."""
from django.db import transaction

from .models import OutboxEvento


def registrar_evento(*, tipo: str, actor: str, agregado=None, agregado_tipo: str = "",
                     agregado_id: str = "", payload: dict | None = None,
                     correlacion: str = "") -> OutboxEvento:
    """
    Inserta un evento en el outbox. Debe llamarse DENTRO de la transacción del
    hecho de negocio, para que ambos se confirmen o se reviertan juntos.

    Se indica el agregado como objeto (agregado=regla) o explícitamente
    (agregado_tipo="Importacion", agregado_id="...").
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("registrar_evento debe llamarse dentro de transaction.atomic()")
    if agregado is not None:
        agregado_tipo = agregado.__class__.__name__
        agregado_id = str(agregado.pk)
    return OutboxEvento.objects.create(
        tipo=tipo,
        agregado_tipo=agregado_tipo,
        agregado_id=agregado_id,
        actor=actor,
        correlacion=correlacion,
        payload=payload or {},
    )
