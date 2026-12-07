from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.urls import include, path


@login_required
def inicio(request):
    return render(request, "inicio.html")


urlpatterns = [
    path("", inicio, name="inicio"),
    path("identidad/", include("identidad.urls")),
    path("clientes/", include("clientes.urls")),
    path("reglas/", include("reglas.urls")),
    path("atencion/", include("atencion.urls")),
    path("continuidad/", include("continuidad.urls")),
    path("control/", include("control.urls")),
    path("metricas/", include("metricas.urls")),
    path("api/", include("integracion.urls")),
    path("evidencias/", include("evidencias.urls")),
    path("auditoria/", include("auditoria.urls")),
    # Administración técnica (solo TI en el simulador; en producción los perfiles
    # se administran en MSC-01 mediante ticket, no aquí).
    path("ti/", admin.site.urls),
]
