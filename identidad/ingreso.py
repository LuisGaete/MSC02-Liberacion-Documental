"""
Límite de intentos de ingreso (RNF01; OWASP Authentication Cheat Sheet).

5 fallos seguidos con el mismo usuario lo bloquean 15 minutos. El bloqueo se cuenta por
usuario, no por dirección IP: detrás del proxy HTTPS del docente todos llegan con la misma IP.
Se aplica a la pantalla de ingreso y a la API de la estación de contingencia (HTTP Basic).
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import IntentoIngreso

MAX_FALLIDOS = 5
BLOQUEO = timedelta(minutes=15)
MENSAJE_BLOQUEO = "Demasiados intentos fallidos. Espere 15 minutos e intente de nuevo."

log = logging.getLogger("msc02.ingreso")


def _clave(usuario: str) -> str:
    return (usuario or "").strip().lower()[:150]


def esta_bloqueado(usuario: str, ahora=None) -> bool:
    ahora = ahora or timezone.now()
    intento = IntentoIngreso.objects.filter(usuario=_clave(usuario)).first()
    return bool(intento and intento.fallidos >= MAX_FALLIDOS and ahora - intento.ultimo_fallo < BLOQUEO)


def registrar_fallo(usuario: str, ahora=None) -> None:
    clave = _clave(usuario)
    if not clave:
        return
    ahora = ahora or timezone.now()
    with transaction.atomic():
        intento, creado = IntentoIngreso.objects.select_for_update().get_or_create(
            usuario=clave, defaults={"fallidos": 1, "ultimo_fallo": ahora})
        if not creado:
            # Pasado el bloqueo, la cuenta parte de nuevo.
            intento.fallidos = 1 if ahora - intento.ultimo_fallo >= BLOQUEO else intento.fallidos + 1
            intento.ultimo_fallo = ahora
            intento.save(update_fields=["fallidos", "ultimo_fallo"])
    if intento.fallidos == MAX_FALLIDOS:
        log.warning("Usuario %s bloqueado %s min por %s intentos fallidos", clave,
                    int(BLOQUEO.total_seconds() // 60), MAX_FALLIDOS)


def limpiar(usuario: str) -> None:
    IntentoIngreso.objects.filter(usuario=_clave(usuario)).delete()
