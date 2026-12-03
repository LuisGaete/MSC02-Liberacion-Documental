"""Control de acceso por perfil, verificado siempre en el servidor (RNF01)."""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .perfiles import tiene_perfil


def perfil_requerido(*perfiles: str):
    """Permite la vista solo a usuarios con alguno de los perfiles indicados."""

    def decorador(vista):
        @login_required
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            if not tiene_perfil(request.user, *perfiles):
                raise PermissionDenied("Su perfil no permite esta acción.")
            return vista(request, *args, **kwargs)

        return envoltura

    return decorador
