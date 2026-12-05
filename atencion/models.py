import uuid

from django.db import models
from django.db.models import Q


class Operacion(models.TextChoices):
    IMPORTACION = "IMPORTACION", "Importación"
    EXPORTACION = "EXPORTACION", "Exportación"


class SecuenciaDecision(models.Model):
    """
    Contador central por año para el número visible DEC-AAAA-NNNNNNNN (C-03).
    Se incrementa bloqueando la fila dentro de la transacción de la decisión:
    dos ventanillas nunca obtienen el mismo número. No se reinicia dentro del
    año ni reutiliza valores (un salto por transacción cancelada es válido).
    """

    anio = models.PositiveIntegerField(primary_key=True)
    ultimo = models.PositiveBigIntegerField(default=0)


class Decision(models.Model):
    """
    Respuesta emitida a una consulta de exención (RF06, HU-04, HU-05).

    Copia la versión de la regla aplicada (snapshot) y NO se reescribe: lo que
    vio la ventanilla queda registrado tal cual. Lo único que cambia es su
    estado de desenlace (entregada / rechazada) o que quede superada por una
    revocación de Finanzas (anexo técnico, Parte C).
    """

    class Canal(models.TextChoices):
        WEB = "WEB", "Ventanilla"
        API = "API", "API (consumidor técnico)"

    class Resultado(models.TextChoices):
        CON_EXENCION = "CON_EXENCION", "Liberado: exento de pago"
        SIN_EXENCION = "SIN_EXENCION", "Sin exención: flujo normal de pago"

    class Estado(models.TextChoices):
        VIGENTE = "VIGENTE", "Vigente"
        ENTREGADA = "ENTREGADA", "Entregada"
        RECHAZADA = "RECHAZADA", "Rechazada"
        SUPERADA = "SUPERADA", "Superada por revocación"
        INFORMATIVA = "INFORMATIVA", "Informativa (API)"

    VENTANA_MINUTOS = 30  # propuesta del EVA 2; nunca excede el término de la regla

    decision_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    numero = models.CharField(max_length=20, unique=True)
    canal = models.CharField(max_length=4, choices=Canal.choices, default=Canal.WEB)
    cliente = models.ForeignKey("clientes.Cliente", on_delete=models.PROTECT, related_name="decisiones")
    booking = models.ForeignKey("clientes.Booking", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="decisiones")
    operacion = models.CharField(max_length=12, choices=Operacion.choices, blank=True,
                                 help_text="Vacía en decisiones de API: informan todos los alcances vigentes")
    version = models.ForeignKey("reglas.ReglaVersion", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="decisiones", help_text="Versión aplicada (si hubo exención)")
    actor = models.ForeignKey("identidad.UsuarioReferencia", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="+")
    consumidor = models.ForeignKey("integracion.SistemaConsumidor", null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="decisiones", help_text="Sistema que consultó por API")
    resultado = models.CharField(max_length=13, choices=Resultado.choices)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.VIGENTE, db_index=True)
    emitida_en = models.DateTimeField()
    expira_en = models.DateTimeField()
    snapshot = models.JSONField(default=dict)
    superada_en = models.DateTimeField(null=True, blank=True)
    superada_por = models.ForeignKey("reglas.ReglaVersion", null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+")
    solicitud_contingencia = models.ForeignKey("continuidad.SolicitudContingencia", null=True, blank=True,
                                               on_delete=models.PROTECT, related_name="decisiones")

    class Meta:
        ordering = ["-emitida_en"]
        indexes = [models.Index(fields=["booking", "estado"]), models.Index(fields=["cliente", "estado"])]
        constraints = [
            models.CheckConstraint(condition=Q(emitida_en__lt=models.F("expira_en")), name="ck_decision_ventana"),
            # Con exención siempre hay versión aplicada.
            models.CheckConstraint(condition=~Q(resultado="CON_EXENCION") | Q(version__isnull=False),
                                   name="ck_exencion_con_version"),
            # Un solo emisor según el canal: persona en ventanilla o sistema por API.
            models.CheckConstraint(
                condition=(Q(canal="WEB") & Q(consumidor__isnull=True)) | (Q(canal="API") & Q(actor__isnull=True)
                                                                           & Q(consumidor__isnull=False)),
                name="ck_decision_un_emisor"),
        ]

    def __str__(self) -> str:
        return self.numero

    def expirada(self, ahora) -> bool:
        return ahora >= self.expira_en

    @property
    def con_exencion(self) -> bool:
        return self.resultado == self.Resultado.CON_EXENCION


class ResultadoPDI(models.TextChoices):
    NO_CONSULTADO = "NO_CONSULTADO", "No consultado"
    SIN_OBSERVACION = "SIN_OBSERVACION", "Sin observación"
    CON_OBSERVACION = "CON_OBSERVACION", "Con observación"


class ResultadoAduanas(models.TextChoices):
    NO_VERIFICADO = "NO_VERIFICADO", "No verificado"
    SIN_HALLAZGO = "SIN_HALLAZGO", "Sin hallazgo"
    CON_HALLAZGO = "CON_HALLAZGO", "Con hallazgo"


class Preparacion(models.Model):
    """
    Atención en preparación (UI-04). Se guarda en el servidor antes de
    confirmar: si se corta la luz o la red, los respaldos ya subidos no se
    pierden. Guardar la preparación NO registra una entrega.
    PDI se registra solo como "con" o "sin" observación (EVA 1, sección 7.5).
    """

    decision = models.OneToOneField(Decision, on_delete=models.PROTECT, related_name="preparacion")
    representante_nombre = models.CharField(max_length=200, blank=True)
    representante_rut = models.CharField(max_length=12, blank=True)
    identificacion = models.ForeignKey("evidencias.Evidencia", null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="+")
    poder = models.ForeignKey("evidencias.Evidencia", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="+")
    pdi = models.CharField(max_length=16, choices=ResultadoPDI.choices, default=ResultadoPDI.NO_CONSULTADO)
    aduanas = models.CharField(max_length=14, choices=ResultadoAduanas.choices, default=ResultadoAduanas.NO_VERIFICADO)
    actualizada_en = models.DateTimeField(auto_now=True)


class Entrega(models.Model):
    """
    Liberación anticipada registrada (RF07, RF08). Restricciones que la base
    garantiza aunque el código fallara (anexo, Parte A):
    - UNIQUE(decision): una decisión produce como máximo una entrega,
    - UNIQUE(folio_bl): un folio de BL no se registra dos veces,
    - UNIQUE(clave_idempotencia): un reenvío devuelve la entrega existente.
    """

    entrega_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    decision = models.OneToOneField(Decision, on_delete=models.PROTECT, related_name="entrega")
    operador = models.ForeignKey("identidad.UsuarioReferencia", on_delete=models.PROTECT, related_name="+")
    folio_bl = models.CharField("folio del BL", max_length=40, unique=True)
    representante_nombre = models.CharField(max_length=200)
    representante_rut = models.CharField(max_length=12)
    identificacion = models.ForeignKey("evidencias.Evidencia", on_delete=models.PROTECT, related_name="+")
    poder = models.ForeignKey("evidencias.Evidencia", on_delete=models.PROTECT, related_name="+")
    pdi = models.CharField(max_length=16, choices=ResultadoPDI.choices)
    aduanas = models.CharField(max_length=14, choices=ResultadoAduanas.choices)
    clave_idempotencia = models.UUIDField(unique=True)
    entregada_en = models.DateTimeField()
    revocada_despues_en = models.DateTimeField(
        null=True, blank=True,
        help_text="Se marcó porque Finanzas revocó la exención después de esta entrega (control posterior)")

    class Meta:
        ordering = ["-entregada_en"]
        constraints = [
            models.CheckConstraint(condition=Q(pdi="SIN_OBSERVACION") & Q(aduanas="SIN_HALLAZGO"),
                                   name="ck_entrega_pdi_aduanas_ok"),
        ]

    def __str__(self) -> str:
        return f"Entrega {self.folio_bl} · {self.decision}"


class Rechazo(models.Model):
    """Desenlace negativo de una decisión, con motivo tipificado (RF10)."""

    class Motivo(models.TextChoices):
        PODER_INSUFICIENTE = "PODER_INSUFICIENTE", "Poder notarial insuficiente o vencido"
        IDENTIDAD_NO_VALIDA = "IDENTIDAD_NO_VALIDA", "Identidad del representante no válida"
        OBSERVACION_PDI = "OBSERVACION_PDI", "Representante con observación en PDI"
        HALLAZGO_ADUANAS = "HALLAZGO_ADUANAS", "Hallazgo de aduanas en la carga"
        SIN_EXENCION = "SIN_EXENCION", "Sin exención: debe pagar por el flujo normal"
        EXENCION_REVOCADA = "EXENCION_REVOCADA", "Exención revocada durante la atención"
        OTRO = "OTRO", "Otro (requiere comentario)"

    rechazo_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    decision = models.OneToOneField(Decision, on_delete=models.PROTECT, related_name="rechazo")
    operador = models.ForeignKey("identidad.UsuarioReferencia", on_delete=models.PROTECT, related_name="+")
    motivo = models.CharField(max_length=20, choices=Motivo.choices)
    comentario = models.TextField(blank=True)
    clave_idempotencia = models.UUIDField(unique=True)
    registrado_en = models.DateTimeField()

    class Meta:
        ordering = ["-registrado_en"]
        constraints = [
            models.CheckConstraint(condition=~Q(motivo="OTRO") | ~Q(comentario=""), name="ck_rechazo_otro_comentario"),
        ]
