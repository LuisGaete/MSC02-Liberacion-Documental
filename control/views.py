from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from atencion.models import Entrega
from identidad import perfiles as P
from identidad.models import UsuarioReferencia
from identidad.permisos import perfil_requerido

from . import servicios
from .models import Imputacion

VER = (P.CONTROL_POSTERIOR, P.CONSULTA)


@perfil_requerido(*VER)
def lista(request):
    """UI-06: entregas para control posterior."""
    entregas = Entrega.objects.select_related("decision__cliente", "operador").order_by("-entregada_en")
    texto = request.GET.get("q", "").strip()
    if texto:
        entregas = entregas.filter(Q(folio_bl__icontains=texto) | Q(decision__cliente__nombre__icontains=texto)
                                   | Q(decision__cliente__codigo_sap=texto) | Q(decision__numero=texto))
    filtro = request.GET.get("filtro", "")
    if filtro == "revocadas":
        entregas = entregas.filter(revocada_despues_en__isnull=False)
    elif filtro == "imputadas":
        entregas = entregas.filter(imputacion__isnull=False)
    elif filtro == "pendientes_externas":
        entregas = entregas.filter(imputacion__gestion_externa=Imputacion.Gestion.PENDIENTE)
    return render(request, "control/lista.html", {"entregas": entregas[:300], "q": texto, "filtro": filtro})


@perfil_requerido(*VER)
def detalle(request, entrega_id):
    entrega = get_object_or_404(Entrega.objects.select_related(
        "decision__cliente", "decision__booking", "decision__version", "operador", "identificacion", "poder"),
        pk=entrega_id)
    autor = UsuarioReferencia.de(request.user)
    imputacion = Imputacion.objects.filter(entrega=entrega).select_related("autor", "constancia").first()
    return render(request, "control/detalle.html", {
        "e": entrega, "imputacion": imputacion,
        "impedimento": servicios.puede_imputar(entrega, autor) if not imputacion else "",
        "limite": servicios.fecha_limite(entrega.entregada_en),
        "es_control": P.tiene_perfil(request.user, P.CONTROL_POSTERIOR),
    })


@perfil_requerido(P.CONTROL_POSTERIOR)
def imputar(request, entrega_id):
    if request.method == "POST":
        try:
            servicios.imputar(entrega_id=entrega_id, autor=UsuarioReferencia.de(request.user),
                              motivo=request.POST.get("motivo", ""), comentario=request.POST.get("comentario", ""))
            messages.success(request, "Entrega imputada. Falta registrar la invalidación del BL en el sistema externo.")
        except (servicios.ErrorImputacion, ValidationError) as e:
            for texto in (e.messages if isinstance(e, ValidationError) else [str(e)]):
                messages.error(request, texto)
    return redirect("control:detalle", entrega_id=entrega_id)


@perfil_requerido(P.CONTROL_POSTERIOR)
def confirmar_externa(request, entrega_id):
    imputacion = get_object_or_404(Imputacion, entrega_id=entrega_id)
    if request.method == "POST":
        try:
            servicios.confirmar_gestion_externa(imputacion=imputacion, referencia=request.POST.get("referencia", ""),
                                                constancia=request.FILES.get("constancia"),
                                                autor=UsuarioReferencia.de(request.user))
            messages.success(request, "Invalidación externa registrada con su constancia.")
        except (servicios.ErrorImputacion, ValidationError) as e:
            for texto in (e.messages if isinstance(e, ValidationError) else [str(e)]):
                messages.error(request, texto)
    return redirect("control:detalle", entrega_id=entrega_id)
