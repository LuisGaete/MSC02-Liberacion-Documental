from django.conf import settings

from . import perfiles as P

# Sección activa de la barra de pestañas según el prefijo de la ruta.
_SECCIONES = (
    ("/atencion/hoy/", "mis"),
    ("/atencion/", "consulta"),
    ("/clientes/", "clientes"),
    ("/reglas/", "reglas"),
    ("/control/", "control"),
    ("/metricas/", "metricas"),
    ("/continuidad/", "contingencia"),
    ("/auditoria/", "auditoria"),
)


def _seccion(path):
    for prefijo, nombre in _SECCIONES:
        if path.startswith(prefijo):
            return nombre
    return "inicio" if path == "/" else ""


def perfiles(request):
    actuales = P.perfiles_de(request.user)
    return {
        "perfiles_usuario": actuales,
        "perfiles_nombres": [P.NOMBRES[p] for p in P.TODOS if p in actuales],
        "perfiles_insignias": [(p, P.NOMBRES[p]) for p in P.TODOS if p in actuales],
        "es_documentacion": P.DOCUMENTACION in actuales,
        "es_ventanilla": P.VENTANILLA in actuales,
        "es_consulta": P.CONSULTA in actuales,
        "es_control_posterior": P.CONTROL_POSTERIOR in actuales,
        "seccion": _seccion(request.path),
        "zona_horaria": settings.TIME_ZONE,
    }
