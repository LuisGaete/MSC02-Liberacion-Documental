import csv
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.contrib import messages
from django.db import IntegrityError
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render

from identidad import perfiles as P
from identidad.models import UsuarioReferencia
from identidad.permisos import perfil_requerido

from . import rut as rut_util
from . import servicios
from .importacion import analizar, importar
from .models import Cliente

CARPETA_IMPORTACION = "importaciones"
CLAVE_SESION = "importacion_clientes"


def _ruta_temporal(token: str):
    return settings.ALMACEN_PRIVADO / CARPETA_IMPORTACION / f"{token}.xlsx"


def _token_vigente(request) -> tuple[str, str] | None:
    datos = request.session.get(CLAVE_SESION)
    if not datos:
        return None
    token, nombre = datos["token"], datos["nombre"]
    try:
        uuid.UUID(token)
    except ValueError:
        return None
    if not _ruta_temporal(token).exists():
        return None
    return token, nombre


@perfil_requerido(P.DOCUMENTACION, P.CONSULTA, P.CONTROL_POSTERIOR)
def lista(request):
    texto = request.GET.get("q", "").strip()
    clientes = Cliente.objects.all()
    if texto:
        rut_normal = rut_util.normalizar(texto)
        filtro = Q(nombre__icontains=texto) | Q(codigo_sap=texto)
        if rut_normal:
            filtro |= Q(rut=rut_normal)
        clientes = clientes.filter(filtro)
    return render(request, "clientes/lista.html", {
        "clientes": clientes[:200], "total": clientes.count(), "q": texto,
    })


@perfil_requerido(P.DOCUMENTACION)
def nuevo(request):
    """Alta individual de un cliente, con las mismas reglas que la importación."""
    datos = servicios.DatosCliente(nombre="", rut="", codigo_sap="")
    errores = {}
    if request.method == "POST":
        datos = servicios.DatosCliente(nombre=request.POST.get("nombre", ""), rut=request.POST.get("rut", ""),
                                       codigo_sap=request.POST.get("codigo_sap", ""))
        try:
            actor = UsuarioReferencia.de(request.user).subject_rbac
            cliente = servicios.crear_cliente(datos, actor=actor)
        except ValidationError as e:
            errores = {campo: lista[0] for campo, lista in e.message_dict.items()}
        else:
            messages.success(request, f"Cliente {cliente.nombre} creado con código SAP {cliente.codigo_sap}.")
            otros = servicios.otros_sap_del_rut(cliente)
            if otros:
                messages.warning(request, f"Ese RUT ya tenía otros códigos SAP: {', '.join(otros)}. "
                                          "Revise que no sea un duplicado.")
            return redirect(f"{reverse('clientes:lista')}?q={cliente.codigo_sap}")
    return render(request, "clientes/nuevo.html", {"datos": datos, "errores": errores})


@perfil_requerido(P.DOCUMENTACION)
def importar_vista(request):
    """UI-01: validar, previsualizar e importar el maestro de clientes."""
    analisis = None
    nombre_archivo = ""

    if request.method == "POST" and request.POST.get("accion") == "validar":
        archivo = request.FILES.get("archivo")
        if not archivo:
            messages.error(request, "Seleccione un archivo .xlsx.")
        elif archivo.size > settings.IMPORTACION_MAX_BYTES:
            messages.error(request, "El archivo supera el máximo de 10 MB.")
        elif not archivo.name.lower().endswith(".xlsx"):
            messages.error(request, "El archivo debe ser .xlsx.")
        else:
            token = str(uuid.uuid4())
            destino = _ruta_temporal(token)
            destino.parent.mkdir(parents=True, exist_ok=True)
            with open(destino, "wb") as salida:
                for bloque in archivo.chunks():
                    salida.write(bloque)
            request.session[CLAVE_SESION] = {"token": token, "nombre": archivo.name}
            nombre_archivo = archivo.name
            analisis = analizar(destino)
            if analisis.error:
                messages.error(request, analisis.error)

    elif request.method == "POST" and request.POST.get("accion") == "importar":
        vigente = _token_vigente(request)
        if not vigente:
            messages.error(request, "Primero valide un archivo.")
            return redirect("clientes:importar")
        token, nombre_archivo = vigente
        actor = UsuarioReferencia.de(request.user).subject_rbac
        try:
            resultado = importar(_ruta_temporal(token), actor=actor, nombre_archivo=nombre_archivo)
        except IntegrityError:
            messages.error(request, "Otro usuario cargó clientes al mismo tiempo. Valide el archivo nuevamente.")
            return redirect("clientes:importar")
        if resultado.error:
            messages.error(request, resultado.error)
        else:
            messages.success(
                request,
                f"{len(resultado.nuevas)} clientes cargados, {len(resultado.sin_cambios)} ya existían "
                f"y {len(resultado.rechazadas)} filas rechazadas con motivo.",
            )
        return render(request, "clientes/importar.html", {
            "analisis": resultado, "nombre_archivo": nombre_archivo, "importado": True,
        })

    return render(request, "clientes/importar.html", {
        "analisis": analisis, "nombre_archivo": nombre_archivo,
    })


@perfil_requerido(P.DOCUMENTACION)
def observaciones_csv(request):
    """Descarga las filas rechazadas del último archivo validado."""
    vigente = _token_vigente(request)
    if not vigente:
        raise Http404("No hay un archivo validado.")
    token, nombre = vigente
    analisis = analizar(_ruta_temporal(token))
    respuesta = HttpResponse(content_type="text/csv; charset=utf-8")
    respuesta["Content-Disposition"] = 'attachment; filename="observaciones_importacion.csv"'
    respuesta.write("﻿")  # BOM para que Excel abra bien los acentos
    escritor = csv.writer(respuesta, delimiter=";")
    escritor.writerow(["Fila", "Nombre", "RUT", "Código SAP", "Motivo"])
    for f in analisis.rechazadas:
        escritor.writerow([f.fila, f.nombre, f.rut, f.sap, f.motivo])
    return respuesta
