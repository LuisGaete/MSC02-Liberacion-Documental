import uuid

from django.db import models


class SistemaConsumidor(models.Model):
    """
    Sistema que consulta la API (Container Control System, MSC 360, MSC Go).
    Una identidad técnica por sistema; el límite de consultas es por consumidor.
    """

    consumidor_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    nombre = models.CharField(max_length=80, unique=True)
    activo = models.BooleanField(default=True)
    limite = models.PositiveIntegerField(default=60, help_text="Consultas permitidas por ventana móvil de 60 s (RNF12)")
    creado_en = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.nombre


class CredencialTecnica(models.Model):
    """
    Credencial de un consumidor (RNF13, CAL-03). Se guarda solo el prefijo (público,
    sirve para identificarla en los registros) y un verificador del secreto, nunca el
    secreto en claro. Rotación con solapamiento máximo de 24 h y revocación inmediata.
    """

    credencial_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    consumidor = models.ForeignKey(SistemaConsumidor, on_delete=models.PROTECT, related_name="credenciales")
    prefijo = models.CharField(max_length=16, unique=True)
    hash_verificador = models.CharField(max_length=64)
    emitida_en = models.DateTimeField()
    vence_en = models.DateTimeField()
    revocada_en = models.DateTimeField(null=True, blank=True)
    motivo_revocacion = models.CharField(max_length=200, blank=True)
    ultimo_uso_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-emitida_en"]

    def __str__(self) -> str:
        return f"{self.consumidor} · {self.prefijo}"

    def vigente(self, ahora) -> bool:
        return self.revocada_en is None and self.emitida_en <= ahora < self.vence_en


class UsoApi(models.Model):
    """
    Registro de uso de la API (EVA 2, "Referencias de auditoría"): consumidor,
    prefijo de la credencial, correlación, hora y estado HTTP. Sin secretos ni
    datos personales. También es la base del límite de tasa por ventana móvil.
    """

    consumidor = models.ForeignKey(SistemaConsumidor, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="usos")
    prefijo = models.CharField(max_length=16, blank=True)
    request_id = models.CharField(max_length=64, blank=True)
    codigo_sap = models.CharField(max_length=30, blank=True)
    metodo = models.CharField(max_length=8)
    estado_http = models.PositiveSmallIntegerField()
    numero_decision = models.CharField(max_length=20, blank=True)
    creado_en = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["-creado_en"]
        indexes = [models.Index(fields=["consumidor", "creado_en"])]
