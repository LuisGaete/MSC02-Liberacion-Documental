from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404

from auditoria.servicios import registrar_evento
from identidad import perfiles as P
from identidad.models import UsuarioReferencia
from identidad.permisos import perfil_requerido

from .almacen import ruta_de, verificar_integridad
from .models import Evidencia


def _puede_ver(usuario, evidencia: Evidencia) -> bool:
    """
    Acceso a respaldos según el EVA 2 (sección 10):
    - Respaldo de Finanzas: Documentación, Consulta y Control posterior.
    - Cédula y poder: Control posterior; Ventanilla solo los de SU atención.
      Consulta no recibe acceso masivo a documentos personales.
    - Constancia de gestión externa: Control posterior y Consulta.
    """
    perfiles = P.perfiles_de(usuario)
    if evidencia.tipo == Evidencia.Tipo.FINANZAS:
        return bool(perfiles & {P.DOCUMENTACION, P.CONSULTA, P.CONTROL_POSTERIOR})
    if evidencia.tipo == Evidencia.Tipo.GESTION_EXTERNA:
        return bool(perfiles & {P.CONSULTA, P.CONTROL_POSTERIOR})
    if P.CONTROL_POSTERIOR in perfiles:
        return True
    if P.VENTANILLA in perfiles:
        from atencion.models import Entrega, Preparacion
        ref = UsuarioReferencia.de(usuario)
        filtro = Q(identificacion=evidencia) | Q(poder=evidencia)
        return (Preparacion.objects.filter(filtro, decision__actor=ref).exists()
                or Entrega.objects.filter(filtro, operador=ref).exists())
    return False


@perfil_requerido(*P.TODOS)
def descargar(request, evidencia_id):
    """Entrega un respaldo privado. Cada visualización queda registrada (RNF02)."""
    evidencia = get_object_or_404(Evidencia, pk=evidencia_id)
    if not _puede_ver(request.user, evidencia):
        raise PermissionDenied("Su perfil no permite ver este documento.")
    if not verificar_integridad(evidencia):
        raise Http404("El documento no está disponible o no supera la verificación de integridad.")
    with transaction.atomic():
        registrar_evento(
            tipo="EVIDENCIA_VISUALIZADA", agregado=evidencia,
            actor=UsuarioReferencia.de(request.user).subject_rbac,
            payload={"tipo": evidencia.tipo, "hash": evidencia.hash_sha256},
        )
    return FileResponse(open(ruta_de(evidencia), "rb"), content_type=evidencia.mime,
                        filename=evidencia.nombre_original)
