import uuid

from django.conf import settings
from django.db import models


class UsuarioReferencia(models.Model):
    """
    Referencia nominativa al usuario de MSC-01 (EVA 2, diccionario de datos).

    Todas las FK de autoría apuntan aquí. No guarda contraseñas ni perfiles:
    solo el identificador corporativo (subject) para saber quién hizo qué.
    """

    usuario_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subject_rbac = models.CharField("subject MSC-01", max_length=150, unique=True)
    nombre_visible = models.CharField(max_length=200)
    activo = models.BooleanField(default=True)
    # Enlace al usuario del simulador de MSC-01 (en producción: el token corporativo).
    usuario_local = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="referencia",
    )

    class Meta:
        verbose_name = "usuario (referencia MSC-01)"
        verbose_name_plural = "usuarios (referencia MSC-01)"

    def __str__(self) -> str:
        return self.nombre_visible or self.subject_rbac

    @classmethod
    def de(cls, usuario) -> "UsuarioReferencia":
        """Obtiene o crea la referencia del usuario autenticado."""
        ref, _ = cls.objects.get_or_create(
            subject_rbac=usuario.get_username(),
            defaults={
                "nombre_visible": usuario.get_full_name() or usuario.get_username(),
                "usuario_local": usuario,
            },
        )
        return ref
