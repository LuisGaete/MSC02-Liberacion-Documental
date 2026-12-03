from django.core.paginator import Paginator
from django.shortcuts import render

from identidad import perfiles as P
from identidad.permisos import perfil_requerido

from .models import OutboxEvento


@perfil_requerido(P.DOCUMENTACION, P.CONSULTA, P.CONTROL_POSTERIOR)
def historial(request):
    eventos = OutboxEvento.objects.all()
    tipo = request.GET.get("tipo", "").strip()
    agregado = request.GET.get("agregado", "").strip()
    if tipo:
        eventos = eventos.filter(tipo=tipo)
    if agregado:
        eventos = eventos.filter(agregado_id=agregado)
    pagina = Paginator(eventos, 50).get_page(request.GET.get("p"))
    tipos = OutboxEvento.objects.values_list("tipo", flat=True).distinct().order_by("tipo")
    return render(request, "auditoria/historial.html", {
        "pagina": pagina, "tipos": tipos, "tipo": tipo, "agregado": agregado,
    })
