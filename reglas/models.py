import uuid

from django.db import models
from django.db.models import F, Q


class Alcance(models.TextChoices):
    IMPORTACION = "IMPORTACION", "Importación"
    EXPORTACION = "EXPORTACION", "Exportación"
    AMBAS = "AMBAS", "Ambas"


class Regla(models.Model):
    """
    Regla de exención de pago para el cliente que reserva (booking client).
    La exención omite SOLO la validación de pago; aduanas se verifica siempre.

    La regla en sí no guarda fechas ni respaldo: eso vive en sus versiones,
    que nunca se sobrescriben (RF03).
    """

    regla_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cliente = models.ForeignKey("clientes.Cliente", on_delete=models.PROTECT, related_name="reglas",
                                help_text="Cliente que reserva (booking client)")
    alcance = models.CharField(max_length=12, choices=Alcance.choices)
    creada_en = models.DateTimeField(auto_now_add=True)
    creada_por = models.ForeignKey("identidad.UsuarioReferencia", on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["-creada_en"]

    def __str__(self) -> str:
        return f"Exención {self.get_alcance_display().lower()} · {self.cliente}"

    @property
    def version_actual(self) -> "ReglaVersion":
        return self.versiones.order_by("-numero").first()

    @property
    def version_activa(self) -> "ReglaVersion | None":
        return self.versiones.filter(estado=ReglaVersion.Estado.ACTIVA).first()


class ReglaVersion(models.Model):
    """
    Versión inmutable de una regla (RF03). Solo un BORRADOR se puede editar;
    una versión publicada (activa, reemplazada o desactivada) no cambia nunca.
    Cada cambio crea la versión siguiente.
    """

    class Estado(models.TextChoices):
        BORRADOR = "BORRADOR", "Borrador"
        ACTIVA = "ACTIVA", "Activa"
        REEMPLAZADA = "REEMPLAZADA", "Reemplazada"
        DESACTIVADA = "DESACTIVADA", "Desactivada"

    version_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    regla = models.ForeignKey(Regla, on_delete=models.PROTECT, related_name="versiones")
    numero = models.PositiveIntegerField()
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.BORRADOR)
    inicio = models.DateTimeField()
    termino = models.DateTimeField(help_text="Obligatorio: toda exención vence")
    motivo = models.TextField()
    solicitante_finanzas = models.CharField("solicitante de Finanzas", max_length=200, blank=True)
    respaldo = models.ForeignKey("evidencias.Evidencia", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+", help_text="Documento de la solicitud de Finanzas")
    autor = models.ForeignKey("identidad.UsuarioReferencia", on_delete=models.PROTECT, related_name="+")
    creada_en = models.DateTimeField(auto_now_add=True)
    comentario_cambio = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["regla", "-numero"]
        constraints = [
            # Dos analistas no pueden crear la misma versión: el segundo recibe conflicto (CP-04).
            models.UniqueConstraint(fields=["regla", "numero"], name="uq_regla_numero"),
            # Una regla tiene como máximo una versión activa a la vez.
            models.UniqueConstraint(fields=["regla"], condition=Q(estado="ACTIVA"), name="uq_una_activa_por_regla"),
            models.CheckConstraint(condition=Q(inicio__lt=F("termino")), name="ck_inicio_antes_termino"),
            # Una versión activa exige solicitante y respaldo de Finanzas (RF02).
            models.CheckConstraint(
                condition=~Q(estado="ACTIVA") | (Q(respaldo__isnull=False) & ~Q(solicitante_finanzas="")),
                name="ck_activa_con_respaldo",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.regla} · v{self.numero} ({self.get_estado_display()})"

    def vigente_en(self, momento) -> bool:
        """Vigencia semiabierta: incluye el inicio y excluye el término (CP-05)."""
        return self.estado == self.Estado.ACTIVA and self.inicio <= momento < self.termino
