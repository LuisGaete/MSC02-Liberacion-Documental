import uuid

from django.db import models


class Imputacion(models.Model):
    """
    Anulación lógica de una liberación ya entregada (HU-08, RF11, RF12; UI-06).

    - La crea Control posterior (Finanzas) dentro de un año calendario desde la
      entrega, con la fecha límite incluida (no se aproxima a 365 días).
    - Quien registró la entrega no puede imputarla, aunque tenga ambos perfiles.
    - Es un hecho adicional: la decisión y la entrega originales no se modifican.
    - La imputación es LÓGICA (CAL-01, C-06): invalidar el BL físico se gestiona en
      el sistema externo (MSC Link) y aquí solo se registra su constancia.
    """

    class Gestion(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente en el sistema externo"
        CONFIRMADA = "CONFIRMADA", "Confirmada con constancia"

    imputacion_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    entrega = models.OneToOneField("atencion.Entrega", on_delete=models.PROTECT, related_name="imputacion")
    autor = models.ForeignKey("identidad.UsuarioReferencia", on_delete=models.PROTECT, related_name="+")
    motivo = models.CharField(max_length=300)
    comentario = models.TextField(blank=True)
    creada_en = models.DateTimeField()
    gestion_externa = models.CharField(max_length=10, choices=Gestion.choices, default=Gestion.PENDIENTE)
    referencia_externa = models.CharField(max_length=80, blank=True)
    constancia = models.ForeignKey("evidencias.Evidencia", null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="+")
    confirmada_en = models.DateTimeField(null=True, blank=True)
    confirmada_por = models.ForeignKey("identidad.UsuarioReferencia", null=True, blank=True,
                                       on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["-creada_en"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(gestion_externa="CONFIRMADA")
                | (models.Q(constancia__isnull=False) & ~models.Q(referencia_externa="")),
                name="ck_gestion_confirmada_con_constancia",
            ),
        ]

    def __str__(self) -> str:
        return f"Imputación de {self.entrega.folio_bl}"
