import uuid

from django.db import models

from . import rut as rut_util


class Cliente(models.Model):
    """
    Maestro de clientes (HU-11, RF16). Se importa desde Excel: solo nombre, RUT
    y código SAP. La condición VIP NUNCA se importa: las exenciones se crean
    como reglas con respaldo de Finanzas (CAL-04).
    """

    cliente_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    codigo_sap = models.CharField("código SAP", max_length=30, unique=True,
                                  help_text="Texto: conserva ceros iniciales")
    rut = models.CharField("RUT", max_length=12, db_index=True, help_text="Normalizado: 12345678-5")
    nombre = models.CharField(max_length=200, db_index=True)
    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nombre"]

    def __str__(self) -> str:
        return f"{self.nombre} (SAP {self.codigo_sap})"

    @property
    def rut_formateado(self) -> str:
        return rut_util.formatear(self.rut)


class Booking(models.Model):
    """
    Reserva asociada al cliente que reserva (booking client). La asociación
    inicial es manual (EVA 2, sección 8); se usa en la consulta del Sprint 2.
    """

    booking_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    codigo_booking = models.CharField(max_length=40, unique=True)
    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name="bookings")
    creado_por = models.ForeignKey("identidad.UsuarioReferencia", on_delete=models.PROTECT, related_name="+")
    creado_en = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.codigo_booking
