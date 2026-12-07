import logging
from datetime import datetime

from django.db import DatabaseError
from django.shortcuts import render
from django.utils import timezone

from identidad import perfiles as P
from identidad.permisos import perfil_requerido

from . import servicios

log = logging.getLogger("msc02.metricas")


@perfil_requerido(P.DOCUMENTACION, P.CONSULTA, P.CONTROL_POSTERIOR)
def diario(request):
    """UI-07: totales del día y tendencia de 14 días (RF14)."""
    try:
        dia = datetime.strptime(request.GET.get("fecha", ""), "%Y-%m-%d").date()
    except ValueError:
        dia = timezone.localdate()
    try:
        dias = servicios.serie(dia, 14)
        contexto = {"dia": dia, "r": dias[-1], "dias": dias, "g": servicios.grafico(dias, dia), "error": False}
    except DatabaseError:
        log.exception("No se pudieron leer las métricas")
        # Un fallo de datos NO se dibuja como ceros: se informa que no hay información.
        contexto = {"dia": dia, "error": True}
    return render(request, "metricas/diario.html", contexto)
