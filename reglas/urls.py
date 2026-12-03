from django.urls import path

from . import views

app_name = "reglas"

urlpatterns = [
    path("", views.lista, name="lista"),
    path("nueva/", views.crear, name="crear"),
    path("vigencia/", views.probar_vigencia, name="vigencia"),
    path("<uuid:regla_id>/", views.detalle, name="detalle"),
    path("<uuid:regla_id>/borrador/", views.editar_borrador, name="editar_borrador"),
    path("<uuid:regla_id>/nueva-version/", views.nueva_version, name="nueva_version"),
    path("<uuid:regla_id>/activar/", views.activar, name="activar"),
    path("<uuid:regla_id>/desactivar/", views.desactivar, name="desactivar"),
]
