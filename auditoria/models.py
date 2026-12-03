import uuid

from django.core.exceptions import ValidationError
from django.db import models


class OutboxEvento(models.Model):
    """
    Evento de auditoría escrito en la MISMA transacción que el hecho de negocio
    (patrón outbox transaccional, EVA 2 secciones 8 y 9).

    - Si el hecho se revierte, el evento también: nunca hay auditoría de algo
      que no ocurrió, ni un hecho sin su evento.
    - Es de solo inserción (RNF03): no se edita ni se borra. Lo único que cambia
      es la marca publicado_en, cuando el publicador lo copia a MongoDB.
    - evento_id es la clave de deduplicación en MongoDB: publicar dos veces el
      mismo evento no lo duplica.
    """

    evento_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    agregado_tipo = models.CharField(max_length=60)
    agregado_id = models.CharField(max_length=64)
    tipo = models.CharField(max_length=80)
    actor = models.CharField(max_length=150, help_text="subject MSC-01 o sistema")
    correlacion = models.CharField(max_length=64, blank=True)
    payload = models.JSONField(default=dict)
    creado_en = models.DateTimeField(auto_now_add=True, db_index=True)
    publicado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-creado_en"]
        indexes = [models.Index(fields=["agregado_tipo", "agregado_id"])]
        verbose_name = "evento de auditoría"
        verbose_name_plural = "eventos de auditoría"

    def __str__(self) -> str:
        return f"{self.tipo} · {self.agregado_tipo} {self.agregado_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            # Solo se permite marcar la publicación; el contenido es inalterable.
            campos = set(kwargs.get("update_fields") or [])
            if campos != {"publicado_en"}:
                raise ValidationError("La auditoría es de solo inserción: no se puede modificar.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("La auditoría es de solo inserción: no se puede eliminar.")
