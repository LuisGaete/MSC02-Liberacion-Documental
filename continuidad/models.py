import uuid

from django.db import models


class EstacionContingencia(models.Model):
    """
    Puesto de agencia inscrito para recibir solicitudes sin conexión (UI-08).
    Su credencial se guarda solo como hash: el secreto lo conoce la estación.
    """

    estacion_id = models.SlugField(max_length=60, primary_key=True)
    nombre = models.CharField(max_length=120)
    token_hash = models.CharField(max_length=64)
    activa = models.BooleanField(default=True)
    creada_en = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.nombre} ({self.estacion_id})"


class Incidente(models.Model):
    """Agrupa las solicitudes recibidas localmente durante una caída."""

    class Estado(models.TextChoices):
        ABIERTO = "ABIERTO", "Abierto"
        CERRADO = "CERRADO", "Cerrado"

    incidente_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    estacion = models.ForeignKey(EstacionContingencia, on_delete=models.PROTECT, related_name="incidentes")
    codigo_local = models.CharField(max_length=60, help_text="Identificador que generó la estación")
    inicio_declarado = models.DateTimeField()
    estado = models.CharField(max_length=8, choices=Estado.choices, default=Estado.ABIERTO)
    creado_en = models.DateTimeField(auto_now_add=True)
    cerrado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["estacion", "codigo_local"], name="uq_incidente_estacion")]

    def __str__(self) -> str:
        return f"Incidente {self.codigo_local} · {self.estacion_id}"


class SolicitudContingencia(models.Model):
    """
    Solicitud recibida en la estación local e incorporada al centro (RF17).

    UNIQUE(estacion, uuid_local) es la clave de idempotencia: si la estación
    reenvía la misma solicitud (porque se cortó la red antes del acuse), el
    centro devuelve el registro existente y no crea otro.

    Conciliada = incorporada al centro, NO entregada. La entrega exige una
    nueva decisión central con la regla vigente y repetir PDI y aduanas.
    """

    class Estado(models.TextChoices):
        CONCILIADA = "CONCILIADA", "Conciliada (pendiente de atención)"
        CONFLICTO = "CONFLICTO", "En conflicto (revisa Documentación)"
        ATENDIDA = "ATENDIDA", "Atención retomada"

    solicitud_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    estacion = models.ForeignKey(EstacionContingencia, on_delete=models.PROTECT, related_name="solicitudes")
    uuid_local = models.UUIDField()
    incidente = models.ForeignKey(Incidente, on_delete=models.PROTECT, related_name="solicitudes")
    operador_declarado = models.CharField(max_length=150, help_text="Operador del turno local")
    operador_envio = models.ForeignKey("identidad.UsuarioReferencia", on_delete=models.PROTECT, related_name="+",
                                       help_text="Usuario corporativo que sincronizó")
    hora_local = models.DateTimeField(help_text="Hora declarada por la estación")
    desfase_segundos = models.IntegerField(default=0, help_text="Último desfase conocido del reloj local")
    cliente_sap = models.CharField(max_length=30, blank=True)
    cliente_rut = models.CharField(max_length=12, blank=True)
    cliente = models.ForeignKey("clientes.Cliente", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    codigo_booking = models.CharField(max_length=40, blank=True)
    operacion = models.CharField(max_length=12, blank=True)
    representante_nombre = models.CharField(max_length=200, blank=True)
    representante_rut = models.CharField(max_length=12, blank=True)
    folio_pendiente = models.CharField(max_length=40, blank=True,
                                       help_text="Folio si el BL ya se había impreso antes de la caída")
    observacion = models.TextField(blank=True)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.CONCILIADA, db_index=True)
    motivo_conflicto = models.CharField(max_length=300, blank=True)
    resolucion = models.TextField(blank=True)
    resuelta_por = models.ForeignKey("identidad.UsuarioReferencia", null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+")
    recibida_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["hora_local"]
        constraints = [
            models.UniqueConstraint(fields=["estacion", "uuid_local"], name="uq_solicitud_estacion_uuid"),
        ]

    def __str__(self) -> str:
        return f"Solicitud local {self.uuid_local} · {self.estacion_id}"


class AdjuntoContingencia(models.Model):
    solicitud = models.ForeignKey(SolicitudContingencia, on_delete=models.PROTECT, related_name="adjuntos")
    evidencia = models.ForeignKey("evidencias.Evidencia", on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["solicitud", "evidencia"], name="uq_adjunto_solicitud")]
