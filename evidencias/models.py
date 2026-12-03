import uuid

from django.db import models


class Evidencia(models.Model):
    """
    Documento de respaldo guardado en almacenamiento privado (EVA 2, diccionario).

    En la base solo queda la referencia, el hash SHA-256 y el tipo real del
    archivo; el contenido vive fuera de la carpeta pública y solo se entrega a
    través de una vista que verifica el perfil y registra la lectura.
    """

    class Tipo(models.TextChoices):
        FINANZAS = "FINANZAS", "Respaldo de Finanzas"
        IDENTIFICACION = "IDENTIFICACION", "Identificación del representante"
        PODER = "PODER", "Poder notarial"
        GESTION_EXTERNA = "GESTION_EXTERNA", "Constancia de gestión externa"

    evidencia_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    objeto_id = models.CharField(max_length=255, unique=True, help_text="Ruta relativa en el almacén privado")
    nombre_original = models.CharField(max_length=255)
    hash_sha256 = models.CharField(max_length=64, db_index=True)
    mime = models.CharField(max_length=60)
    bytes = models.PositiveIntegerField()
    recibida_en = models.DateTimeField(auto_now_add=True)
    retener_hasta = models.DateTimeField(null=True, blank=True)
    subida_por = models.ForeignKey("identidad.UsuarioReferencia", on_delete=models.PROTECT, related_name="+")

    class Meta:
        verbose_name_plural = "evidencias"

    def __str__(self) -> str:
        return f"{self.get_tipo_display()} · {self.nombre_original}"
