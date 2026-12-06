import logging
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import DatabaseError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from atencion.servicios import emitir_decision_api
from clientes.models import Cliente
from identidad import perfiles as P
from identidad.permisos import perfil_requerido

from . import servicios
from .models import CredencialTecnica, SistemaConsumidor, UsoApi

log = logging.getLogger("msc02.api")


def _respuesta(datos: dict, estado: int, request_id: str, **encabezados) -> JsonResponse:
    r = JsonResponse(datos, status=estado, json_dumps_params={"ensure_ascii": False})
    r["X-Request-ID"] = request_id
    r["Cache-Control"] = "no-store"
    for k, v in encabezados.items():
        r[k.replace("_", "-")] = v
    return r


def _error(codigo: str, mensaje: str, estado: int, request_id: str, **encabezados) -> JsonResponse:
    return _respuesta({"error": {"codigo": codigo, "mensaje": mensaje}}, estado, request_id, **encabezados)


@csrf_exempt
def exencion(request, codigo_sap: str):
    """
    GET /api/v1/clientes/{codigo_sap}/exencion   (contrato del EVA 2, sección 10)

    200 cliente conocido (vip true/false) · 400 SAP mal formado · 401 credencial inválida ·
    404 cliente inexistente · 405 método de escritura · 429 límite excedido (Retry-After) ·
    503 sin decisión confiable. Nunca devuelve datos de representantes.
    """
    request_id = (request.headers.get("X-Request-ID") or str(uuid.uuid4()))[:64]
    if request.method != "GET":
        r = _error("METODO_NO_PERMITIDO", "La API es de solo lectura.", 405, request_id)
        r["Allow"] = "GET"
        return r
    try:
        cred = servicios.autenticar(request.headers.get("X-API-Key", ""))
        if cred is None:
            UsoApi.objects.create(metodo="GET", estado_http=401, request_id=request_id, creado_en=timezone.now())
            return _error("NO_AUTORIZADO", "Credencial ausente, incorrecta, vencida o revocada.", 401, request_id)

        uso, espera = servicios.reservar_cupo(cred.consumidor, prefijo=cred.prefijo, request_id=request_id,
                                              sap=codigo_sap[:30])
        if uso is None:
            return _error("LIMITE_EXCEDIDO", f"Supera {cred.consumidor.limite} consultas por minuto. "
                          f"Reintente en {espera} s.", 429, request_id, Retry_After=str(espera))
        CredencialTecnica.objects.filter(pk=cred.pk).update(ultimo_uso_en=timezone.now())

        if not servicios.FORMATO_SAP.fullmatch(codigo_sap):
            uso.estado_http = 400
            uso.save(update_fields=["estado_http"])
            return _error("SAP_INVALIDO", "El campo codigo_sap tiene un formato no permitido.", 400, request_id)

        cliente = Cliente.objects.filter(codigo_sap=codigo_sap, activo=True).first()
        if cliente is None:
            uso.estado_http = 404
            uso.save(update_fields=["estado_http"])
            return _error("CLIENTE_NO_EXISTE", "El cliente no existe en el maestro oficial.", 404, request_id)

        decision, alcances = emitir_decision_api(cliente=cliente, consumidor=cred.consumidor)
        uso.estado_http, uso.numero_decision = 200, decision.numero
        uso.save(update_fields=["estado_http", "numero_decision"])
        return _respuesta({
            "codigo_sap": cliente.codigo_sap,
            "vip": decision.con_exencion,
            "alcances": alcances,
            "decision_id": str(decision.decision_id),
            "numero_decision": decision.numero,
            "consultado_en": timezone.localtime(decision.emitida_en).isoformat(),
            "nota": "Informa exención de pago vigente. No certifica pago, aduanas ni entrega física.",
        }, 200, request_id)
    except DatabaseError:
        log.exception("API sin acceso confiable a la base de datos (request_id=%s)", request_id)
        # Nunca se transforma una falla técnica en una respuesta de negocio (no hay VIP falso).
        return _error("SERVICIO_NO_DISPONIBLE", "No se puede obtener una decisión confiable. Reintente.", 503,
                      request_id, Retry_After="30")


def openapi(request):
    """Contrato OpenAPI de la API (RNF10)."""
    ruta = Path(settings.BASE_DIR) / "docs" / "openapi.yaml"
    return HttpResponse(ruta.read_text(encoding="utf-8"), content_type="application/yaml; charset=utf-8")


@perfil_requerido(P.CONSULTA, P.DOCUMENTACION, P.CONTROL_POSTERIOR)
def consumidores(request):
    """Vista de solo lectura del estado de los consumidores y su uso (sin secretos)."""
    ahora = timezone.now()
    filas = []
    for c in SistemaConsumidor.objects.order_by("nombre"):
        creds = list(c.credenciales.all())
        filas.append({
            "c": c, "credenciales": creds,
            "vigentes": sum(1 for k in creds if k.vigente(ahora)),
            "usos_24h": c.usos.filter(creado_en__gte=ahora - timedelta(hours=24)).count(),
            "rechazos_429_24h": c.usos.filter(creado_en__gte=ahora - timedelta(hours=24),
                                             estado_http=429).count(),
        })
    return render(request, "integracion/consumidores.html", {
        "filas": filas, "ahora": ahora, "ultimos": UsoApi.objects.select_related("consumidor")[:30],
    })
