from django.urls import path

from . import views

app_name = "continuidad"

urlpatterns = [
    path("", views.lista, name="lista"),
    path("<uuid:solicitud_id>/", views.detalle, name="detalle"),
    path("api/salud/", views.api_salud, name="api_salud"),
    path("api/catalogo/", views.api_catalogo, name="api_catalogo"),
    path("api/solicitudes/", views.api_solicitudes, name="api_solicitudes"),
]
