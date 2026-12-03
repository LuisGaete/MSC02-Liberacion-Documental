from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Max
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from identidad import perfiles as P
from identidad.models import UsuarioReferencia
from identidad.permisos import perfil_requerido

from . import servicios
from .forms import DesactivarForm, ReglaNuevaForm, VersionForm
from .models import Alcance, Regla, ReglaVersion

Estado = ReglaVersion.Estado
VER_REGLAS = (P.DOCUMENTACION, P.CONSULTA, P.CONTROL_POSTERIOR)


def _datos(form) -> servicios.DatosVersion:
    d = form.cleaned_data
    return servicios.DatosVersion(
        inicio=d["inicio"], termino=d["termino"], motivo=d["motivo"],
        solicitante_finanzas=d.get("solicitante_finanzas", ""),
        respaldo_archivo=d.get("respaldo"), comentario_cambio=d.get("comentario_cambio", ""),
    )


def _volcar_errores(form, error: ValidationError) -> None:
    if hasattr(error, "error_dict"):
        for campo, lista in error.message_dict.items():
            form.add_error(campo if campo in form.fields else None, lista)
    else:
        form.add_error(None, error.messages)


def _activar_o_avisar(request, regla, numero, autor) -> bool:
    """Intenta activar. Si falta algo, la versión queda en borrador y se muestra por qué."""
    try:
        servicios.activar(regla=regla, base_numero=numero, autor=autor)
        messages.success(request, f"Versión {numero} activada.")
        return True
    except ValidationError as e:
        for texto in e.messages:
            messages.error(request, texto)
        messages.warning(request, f"La versión {numero} sigue en borrador.")
        return False


@perfil_requerido(*VER_REGLAS)
def lista(request):
    reglas = Regla.objects.select_related("cliente").annotate(ultima=Max("versiones__numero"))
    texto = request.GET.get("q", "").strip()
    if texto:
        reglas = reglas.filter(cliente__nombre__icontains=texto) | reglas.filter(cliente__codigo_sap=texto)
    ahora = timezone.now()
    filas = []
    for regla in reglas[:300]:
        actual, activa = regla.version_actual, regla.version_activa
        filas.append({
            "regla": regla, "actual": actual, "activa": activa,
            "vigente": bool(activa and activa.vigente_en(ahora)),
        })
    return render(request, "reglas/lista.html", {"filas": filas, "q": texto})


@perfil_requerido(P.DOCUMENTACION)
def crear(request):
    form = ReglaNuevaForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        autor = UsuarioReferencia.de(request.user)
        try:
            regla = servicios.crear_regla(cliente=form.cliente, alcance=form.cleaned_data["alcance"],
                                          datos=_datos(form), autor=autor)
        except ValidationError as e:
            _volcar_errores(form, e)
        else:
            if request.POST.get("accion") == "activar":
                _activar_o_avisar(request, regla, 1, autor)
            else:
                messages.info(request, "Borrador guardado. No produce exención hasta activarlo.")
            return redirect("reglas:detalle", regla_id=regla.pk)
    return render(request, "reglas/formulario.html", {
        "form": form, "titulo": "Nueva regla de exención", "es_nueva": True,
    })


@perfil_requerido(*VER_REGLAS)
def detalle(request, regla_id):
    regla = get_object_or_404(Regla.objects.select_related("cliente"), pk=regla_id)
    versiones = regla.versiones.select_related("autor", "respaldo")
    actual = versiones.first()
    activa = regla.version_activa
    return render(request, "reglas/detalle.html", {
        "regla": regla, "versiones": versiones, "actual": actual, "activa": activa,
        "vigente": bool(activa and activa.vigente_en(timezone.now())),
        "desactivar_form": DesactivarForm(initial={"base_numero": actual.numero}),
    })


def _formulario_version(request, regla, *, modo: str):
    """Editar el borrador (modo='borrador') o crear la versión siguiente (modo='nueva')."""
    actual = regla.version_actual
    inicial = {
        "base_numero": actual.numero, "inicio": timezone.localtime(actual.inicio),
        "termino": timezone.localtime(actual.termino), "motivo": actual.motivo,
        "solicitante_finanzas": actual.solicitante_finanzas,
    }
    form = VersionForm(request.POST or None, request.FILES or None, initial=inicial)
    if request.method == "POST" and form.is_valid():
        autor = UsuarioReferencia.de(request.user)
        base = form.cleaned_data["base_numero"]
        try:
            if modo == "borrador":
                version = servicios.editar_borrador(regla=regla, base_numero=base, datos=_datos(form), autor=autor)
            else:
                version = servicios.nueva_version(regla=regla, base_numero=base, datos=_datos(form),
                                                  autor=autor, activar_ahora=False)
        except servicios.ConflictoVersion as e:
            messages.error(request, str(e))
            return redirect("reglas:detalle", regla_id=regla.pk)
        except ValidationError as e:
            _volcar_errores(form, e)
        else:
            if request.POST.get("accion") == "activar":
                _activar_o_avisar(request, regla, version.numero, autor)
            else:
                messages.info(request, f"Versión {version.numero} guardada como borrador.")
            return redirect("reglas:detalle", regla_id=regla.pk)
    titulo = (f"Editar borrador v{actual.numero}" if modo == "borrador"
              else f"Nueva versión (v{actual.numero + 1}) de la regla")
    return render(request, "reglas/formulario.html", {
        "form": form, "titulo": titulo, "regla": regla, "actual": actual, "modo": modo,
    })


@perfil_requerido(P.DOCUMENTACION)
def editar_borrador(request, regla_id):
    regla = get_object_or_404(Regla, pk=regla_id)
    if regla.version_actual.estado != Estado.BORRADOR:
        messages.error(request, "La última versión no es un borrador.")
        return redirect("reglas:detalle", regla_id=regla.pk)
    return _formulario_version(request, regla, modo="borrador")


@perfil_requerido(P.DOCUMENTACION)
def nueva_version(request, regla_id):
    regla = get_object_or_404(Regla, pk=regla_id)
    return _formulario_version(request, regla, modo="nueva")


@perfil_requerido(P.DOCUMENTACION)
def activar(request, regla_id):
    regla = get_object_or_404(Regla, pk=regla_id)
    if request.method == "POST":
        try:
            numero = int(request.POST.get("base_numero", "0"))
        except ValueError:
            numero = 0
        try:
            _activar_o_avisar(request, regla, numero, UsuarioReferencia.de(request.user))
        except servicios.ConflictoVersion as e:
            messages.error(request, str(e))
    return redirect("reglas:detalle", regla_id=regla.pk)


@perfil_requerido(P.DOCUMENTACION)
def desactivar(request, regla_id):
    regla = get_object_or_404(Regla, pk=regla_id)
    form = DesactivarForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            version = servicios.desactivar(
                regla=regla, base_numero=form.cleaned_data["base_numero"],
                motivo=form.cleaned_data["motivo"],
                solicitante_finanzas=form.cleaned_data["solicitante_finanzas"],
                autor=UsuarioReferencia.de(request.user),
            )
            messages.success(request, f"Regla desactivada (versión {version.numero}). Ya no produce exención.")
        except servicios.ConflictoVersion as e:
            messages.error(request, str(e))
        except ValidationError as e:
            for texto in e.messages:
                messages.error(request, texto)
    elif request.method == "POST":
        messages.error(request, "Indique el motivo de la desactivación.")
    return redirect("reglas:detalle", regla_id=regla.pk)


@perfil_requerido(*VER_REGLAS)
def probar_vigencia(request):
    """Herramienta de verificación de RF04 (CP-05): ¿el cliente está exento en tal momento?"""
    from clientes.models import Cliente

    resultado = None
    sap = request.GET.get("sap", "").strip()
    operacion = request.GET.get("operacion", Alcance.IMPORTACION)
    momento_txt = request.GET.get("momento", "")
    if sap:
        cliente = Cliente.objects.filter(codigo_sap=sap).first()
        momento = timezone.now()
        if momento_txt:
            try:
                from datetime import datetime
                momento = timezone.make_aware(datetime.strptime(momento_txt, "%Y-%m-%dT%H:%M"))
            except ValueError:
                messages.error(request, "Fecha inválida.")
        if cliente is None:
            messages.error(request, "No existe un cliente con ese código SAP.")
        else:
            version = servicios.version_vigente(cliente, operacion, momento)
            resultado = {"cliente": cliente, "momento": momento, "version": version}
    return render(request, "reglas/vigencia.html", {
        "resultado": resultado, "sap": sap, "operacion": operacion, "momento": momento_txt,
        "operaciones": [(Alcance.IMPORTACION, "Importación"), (Alcance.EXPORTACION, "Exportación")],
    })
