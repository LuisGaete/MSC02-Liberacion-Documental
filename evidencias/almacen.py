"""
Almacenamiento privado de evidencias (EVA 2: objetos privados; OWASP File Upload).

Validaciones al recibir un archivo:
- tamaño máximo (10 MB),
- tipo REAL por su contenido (firma de bytes), no por la extensión: un
  ejecutable renombrado a .pdf se rechaza (CP-08),
- hash SHA-256 para verificar integridad después.

En producción este módulo se reemplaza por Azure Blob privado con cifrado y el
antivirus corporativo; la interfaz (guardar / abrir) se mantiene igual.
"""
import hashlib
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Evidencia

# Firmas de los formatos aceptados (PDF, PNG, JPG).
FIRMAS = (
    (b"%PDF-", "application/pdf", ".pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
)


def detectar_tipo(cabecera: bytes) -> tuple[str, str] | None:
    for firma, mime, extension in FIRMAS:
        if cabecera.startswith(firma):
            return mime, extension
    return None


def guardar_evidencia(archivo, *, tipo: str, subida_por) -> Evidencia:
    """Valida y guarda un archivo subido. Lanza ValidationError si no es aceptable."""
    if archivo is None:
        raise ValidationError("Debe adjuntar un documento.")
    if archivo.size > settings.EVIDENCIA_MAX_BYTES:
        raise ValidationError("El archivo supera el máximo de 10 MB.")
    if archivo.size == 0:
        raise ValidationError("El archivo está vacío.")

    cabecera = archivo.read(16)
    archivo.seek(0)
    detectado = detectar_tipo(cabecera)
    if detectado is None:
        raise ValidationError("Formato no permitido: solo se aceptan PDF, JPG o PNG verificados por su contenido.")
    mime, extension = detectado

    ahora = timezone.now()
    relativo = Path(f"{ahora:%Y}") / f"{ahora:%m}" / f"{uuid.uuid4()}{extension}"
    destino = settings.ALMACEN_PRIVADO / relativo
    destino.parent.mkdir(parents=True, exist_ok=True)

    hasher = hashlib.sha256()
    with open(destino, "wb") as salida:
        for bloque in archivo.chunks():
            hasher.update(bloque)
            salida.write(bloque)

    return Evidencia.objects.create(
        tipo=tipo,
        objeto_id=relativo.as_posix(),
        nombre_original=Path(archivo.name).name[:255],
        hash_sha256=hasher.hexdigest(),
        mime=mime,
        bytes=archivo.size,
        subida_por=subida_por,
    )


def ruta_de(evidencia: Evidencia) -> Path:
    return settings.ALMACEN_PRIVADO / evidencia.objeto_id


def verificar_integridad(evidencia: Evidencia) -> bool:
    """Recalcula el hash del archivo guardado y lo compara con el registrado."""
    ruta = ruta_de(evidencia)
    if not ruta.exists():
        return False
    hasher = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(65536), b""):
            hasher.update(bloque)
    return hasher.hexdigest() == evidencia.hash_sha256
