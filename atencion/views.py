import uuid

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from clientes.models import Cliente
from continuidad.models import AdjuntoContingencia, SolicitudContingencia
from evidencias.models import Evidencia
from identidad import perfiles as P
from identidad.models import UsuarioReferencia
from identidad.permisos import perfil_requerido

from . import servicios
from .forms import ConfirmarEntregaForm, ConsultaForm, PreparacionForm, RechazoForm
from .models import Decision, Preparacion


@perfil_requerido(P.VENTANILLA)
def consulta(request):
    """UI-03: buscar por RUT, nombre, SAP o booking y emitir una decisión."""
    texto = request.GET.get("q", "").strip()
    solicitud = None
    if request.GET.get("solicitud"):
        solicitud = get_object_or_404(SolicitudContingencia, pk=request.GET["solicitud"],
                                      estado=SolicitudContingencia.Estado.CONCILIADA)
        texto = texto or solicitud.codigo_booking or solicitud.cliente_sap
    resultado = servicios.buscar(texto) if texto else None

    elegido = None
    if request.GET.get("cliente"):
        elegido = get_object_or_404(Cliente, pk=request.GET["cliente"], activo=True)
    elif resultado and resultado.unico:
        elegido = resultado.unico

    form = None
    if elegido:
        inicial = {"cliente_id": elegido.pk}
        if resultado and resultado.booking:
            inicial["booking"] = resultado.booking.codigo_booking
        if solicitud:
            inicial |= {"booking": solicitud.codigo_booking, "solicitud_id": solicitud.pk,
                        "operacion": solicitud.operacion or None}
        form = ConsultaForm(initial=inicial)

    return render(request, "atencion/consulta.html", {
        "q": texto, "resultado": resultado, "elegido": elegido, "form": form, "solicitud": solicitud,
        "bookings": elegido.bookings.all()[:20] if elegido else [],
    })


@perfil_requerido(P.VENTANILLA)
def emitir(request):
    if request.method != "POST":
        return redirect("atencion:consulta")
    form = ConsultaForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Complete el booking y la operación.")
        return redirect("atencion:consulta")
    cliente = get_object_or_404(Cliente, pk=form.cleaned_data["cliente_id"], activo=True)
    operador = UsuarioReferencia.de(request.user)
    solicitud = None
    if form.cleaned_data.get("solicitud_id"):
        solicitud = get_object_or_404(SolicitudContingencia, pk=form.cleaned_data["solicitud_id"],
                                      estado=SolicitudContingencia.Estado.CONCILIADA)
    try:
        booking = servicios.asociar_booking(codigo=form.cleaned_data["booking"], cliente=cliente, autor=operador)
        decision = servicios.emitir_decision(cliente=cliente, booking=booking,
                                             operacion=form.cleaned_data["operacion"], actor=operador,
                                             solicitud=solicitud)
    except ValidationError as e:
        for texto in e.messages:
            messages.error(request, texto)
        return redirect(f"{reverse('atencion:consulta')}?cliente={cliente.pk}")
    if solicitud:
        _precargar_desde_contingencia(decision, solicitud)
    return redirect("atencion:atencion", decision_id=decision.pk)


def _precargar_desde_contingencia(decision: Decision, solicitud: SolicitudContingencia) -> None:
    """Retomar una solicitud local: se precargan representante y respaldos; PDI y aduanas se repiten."""
    adjuntos = {a.evidencia.tipo: a.evidencia for a in
                AdjuntoContingencia.objects.select_related("evidencia").filter(solicitud=solicitud)}
    Preparacion.objects.create(
        decision=decision, representante_nombre=solicitud.representante_nombre,
        representante_rut=solicitud.representante_rut,
        identificacion=adjuntos.get(Evidencia.Tipo.IDENTIFICACION), poder=adjuntos.get(Evidencia.Tipo.PODER),
    )


@perfil_requerido(P.VENTANILLA)
def atencion(request, decision_id):
    """UI-04 y UI-05: decisión estable, preparación, entrega o rechazo."""
    decision = get_object_or_404(Decision.objects.select_related("cliente", "booking", "version", "actor"),
                                 pk=decision_id, canal=Decision.Canal.WEB)
    operador = UsuarioReferencia.de(request.user)
    if decision.actor_id != operador.pk:
        messages.error(request, "Esta atención pertenece a otro funcionario.")
        return redirect("atencion:consulta")
    prep = Preparacion.objects.filter(decision=decision).select_related("identificacion", "poder").first()
    ahora = timezone.now()
    en_curso = servicios.atenciones_en_curso(booking=decision.booking, excluir=decision) if decision.booking else []
    inicial_prep = {}
    if prep:
        inicial_prep = {"representante_nombre": prep.representante_nombre, "representante_rut": prep.representante_rut,
                        "pdi": prep.pdi, "aduanas": prep.aduanas}
    return render(request, "atencion/atencion.html", {
        "d": decision, "prep": prep, "en_curso": en_curso,
        "estado": servicios.estado_para_pantalla(decision, ahora),
        "abierta": decision.estado == Decision.Estado.VIGENTE and not decision.expirada(ahora),
        "faltantes": servicios.faltantes_para_entregar(prep, "-") if decision.con_exencion else [],
        "prep_form": PreparacionForm(initial=inicial_prep),
        # Clave nueva cada vez que se dibuja la pantalla: un doble clic reenvía la MISMA clave.
        "entrega_form": ConfirmarEntregaForm(initial={"clave": uuid.uuid4()}),
        "rechazo_form": RechazoForm(initial={"clave": uuid.uuid4()}),
    })


@perfil_requerido(P.VENTANILLA)
def preparar(request, decision_id):
    decision = get_object_or_404(Decision, pk=decision_id)
    form = PreparacionForm(request.POST, request.FILES)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            servicios.guardar_preparacion(
                decision=decision, operador=UsuarioReferencia.de(request.user),
                representante_nombre=d["representante_nombre"], representante_rut=d["representante_rut"],
                pdi=d["pdi"], aduanas=d["aduanas"], identificacion=d.get("identificacion"), poder=d.get("poder"),
            )
            messages.success(request, "Preparación guardada. Todavía no es una entrega.")
        except (servicios.ErrorAtencion, ValidationError) as e:
            for texto in (e.messages if isinstance(e, ValidationError) else [str(e)]):
                messages.error(request, texto)
    return redirect("atencion:atencion", decision_id=decision.pk)


@perfil_requerido(P.VENTANILLA)
def confirmar(request, decision_id):
    form = ConfirmarEntregaForm(request.POST)
    if request.method != "POST" or not form.is_valid():
        messages.error(request, "Ingrese el folio del BL.")
        return redirect("atencion:atencion", decision_id=decision_id)
    try:
        entrega, repetida = servicios.confirmar_entrega(
            decision_id=decision_id, operador=UsuarioReferencia.de(request.user),
            folio_bl=form.cleaned_data["folio_bl"], clave_idempotencia=form.cleaned_data["clave"],
        )
        if repetida:
            messages.info(request, f"La entrega ya estaba registrada (folio {entrega.folio_bl}). No se duplicó.")
        else:
            messages.success(request, f"Entrega registrada: folio {entrega.folio_bl}. Ya puede entregar el BL.")
    except servicios.ErrorAtencion as e:
        messages.error(request, str(e))
    return redirect("atencion:atencion", decision_id=decision_id)


@perfil_requerido(P.VENTANILLA)
def rechazar(request, decision_id):
    form = RechazoForm(request.POST)
    if request.method != "POST" or not form.is_valid():
        messages.error(request, "Seleccione el motivo del rechazo.")
        return redirect("atencion:atencion", decision_id=decision_id)
    try:
        rechazo, repetido = servicios.registrar_rechazo(
            decision_id=decision_id, operador=UsuarioReferencia.de(request.user),
            motivo=form.cleaned_data["motivo"], comentario=form.cleaned_data["comentario"],
            clave_idempotencia=form.cleaned_data["clave"],
        )
        messages.success(request, f"Rechazo registrado: {rechazo.get_motivo_display()}.")
    except (servicios.ErrorAtencion, ValidationError) as e:
        for texto in (e.messages if isinstance(e, ValidationError) else [str(e)]):
            messages.error(request, texto)
    return redirect("atencion:atencion", decision_id=decision_id)


@perfil_requerido(P.VENTANILLA)
def estado_json(request, decision_id):
    """La pantalla lo consulta cada pocos segundos para mostrar una revocación (Parte C)."""
    decision = get_object_or_404(Decision, pk=decision_id)
    return JsonResponse(servicios.estado_para_pantalla(decision))


@perfil_requerido(P.VENTANILLA)
def mis_atenciones(request):
    operador = UsuarioReferencia.de(request.user)
    hoy = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    decisiones = Decision.objects.select_related("cliente", "booking").filter(
        actor=operador, canal=Decision.Canal.WEB, emitida_en__gte=hoy)
    return render(request, "atencion/mis_atenciones.html", {"decisiones": decisiones, "ahora": timezone.now()})
