import base64
import json

from django.contrib import messages
from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from clientes.models import Cliente
from identidad import ingreso
from identidad import perfiles as P
from identidad.models import UsuarioReferencia
from identidad.permisos import perfil_requerido

from . import servicios
from .models import Incidente, SolicitudContingencia

# --- API para la estación local --------------------------------------------------------
# Autenticación doble: la ESTACIÓN (encabezados X-Estacion y X-Estacion-Token) y el
# OPERADOR corporativo que sincroniza (HTTP Basic contra el simulador de MSC-01, perfil
# Ventanilla). Sin ambas, no se incorpora nada.


def _autenticar(request):
    estacion = servicios.autenticar_estacion(request.headers.get("X-Estacion", ""),
                                             request.headers.get("X-Estacion-Token", ""))
    if estacion is None:
        return None, None, JsonResponse({"error": "Estación no inscrita o credencial inválida."}, status=401)
    encabezado = request.headers.get("Authorization", "")
    usuario, nombre = None, ""
    if encabezado.startswith("Basic "):
        try:
            nombre, clave = base64.b64decode(encabezado[6:]).decode().split(":", 1)
        except (ValueError, UnicodeDecodeError):
            nombre = ""
        else:
            # Mismo límite de intentos que la pantalla de ingreso (5 fallos: 15 minutos).
            if ingreso.esta_bloqueado(nombre):
                return None, None, JsonResponse({"error": ingreso.MENSAJE_BLOQUEO}, status=429)
            usuario = authenticate(request, username=nombre, password=clave)
            if usuario is None:
                ingreso.registrar_fallo(nombre)
            else:
                ingreso.limpiar(nombre)
    if usuario is None:
        return None, None, JsonResponse({"error": "Reautentíquese con su cuenta corporativa."}, status=401)
    if not P.tiene_perfil(usuario, P.VENTANILLA):
        return None, None, JsonResponse({"error": "Su perfil no permite sincronizar solicitudes."}, status=403)
    return estacion, UsuarioReferencia.de(usuario), None


@require_GET
def api_salud(request):
    """Sin autenticación: la estación la usa para saber si la conexión es estable y su desfase,
    y el monitoreo del servidor para saber si el centro responde. Si la base no contesta, 503:
    un centro sin base no puede decidir exenciones (RNF06)."""
    from django.db import connection
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        return JsonResponse({"ok": False, "detalle": "base de datos no disponible"}, status=503)
    return JsonResponse({"ok": True, "hora": timezone.now().isoformat()})


@csrf_exempt
@require_GET
def api_catalogo(request):
    estacion, operador, error = _autenticar(request)
    if error:
        return error
    clientes = list(Cliente.objects.filter(activo=True).values("codigo_sap", "rut", "nombre"))
    return JsonResponse({"generado": timezone.now().isoformat(), "clientes": clientes})


@csrf_exempt
@require_POST
def api_solicitudes(request):
    estacion, operador, error = _autenticar(request)
    if error:
        return error
    try:
        datos = json.loads(request.POST.get("datos", "{}"))
    except json.JSONDecodeError:
        return JsonResponse({"error": "El campo 'datos' no es JSON válido."}, status=400)
    archivos = {nombre: request.FILES[nombre] for nombre in ("identificacion", "poder") if nombre in request.FILES}
    try:
        acuse = servicios.recibir_solicitud(estacion=estacion, operador=operador, datos=datos, archivos=archivos)
    except servicios.ErrorIntegridad as e:
        return JsonResponse({"error": str(e), "conservar_copia_local": True}, status=422)
    except ValidationError as e:
        return JsonResponse({"error": " ".join(e.messages)}, status=400)
    return JsonResponse(acuse.como_dict(), status=200 if acuse.repetida else 201)


# --- Pantallas -----------------------------------------------------------------------------

@perfil_requerido(P.DOCUMENTACION, P.VENTANILLA, P.CONSULTA)
def lista(request):
    estado = request.GET.get("estado", "")
    solicitudes = SolicitudContingencia.objects.select_related("estacion", "incidente", "cliente")
    if estado in SolicitudContingencia.Estado.values:
        solicitudes = solicitudes.filter(estado=estado)
    incidentes = [(i, servicios.resumen_incidente(i)) for i in Incidente.objects.order_by("-creado_en")[:10]]
    return render(request, "continuidad/lista.html", {
        "solicitudes": solicitudes[:300], "estado": estado, "estados": SolicitudContingencia.Estado.choices,
        "incidentes": incidentes,
    })


@perfil_requerido(P.DOCUMENTACION, P.VENTANILLA, P.CONSULTA)
def detalle(request, solicitud_id):
    s = get_object_or_404(SolicitudContingencia.objects.select_related("estacion", "incidente", "cliente"),
                          pk=solicitud_id)
    if request.method == "POST":
        if not P.tiene_perfil(request.user, P.DOCUMENTACION):
            messages.error(request, "Solo Documentación resuelve conflictos.")
        else:
            try:
                servicios.resolver_conflicto(solicitud=s, resolucion=request.POST.get("resolucion", ""),
                                             autor=UsuarioReferencia.de(request.user))
                messages.success(request, "Conflicto resuelto. La solicitud queda pendiente de atención en ventanilla.")
            except ValidationError as e:
                for texto in e.messages:
                    messages.error(request, texto)
        return redirect("continuidad:detalle", solicitud_id=s.pk)
    return render(request, "continuidad/detalle.html", {
        "s": s, "adjuntos": s.adjuntos.select_related("evidencia"), "decisiones": s.decisiones.all(),
    })
