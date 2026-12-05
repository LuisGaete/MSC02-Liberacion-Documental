from django.urls import path

from . import views

app_name = "atencion"

urlpatterns = [
    path("", views.consulta, name="consulta"),
    path("emitir/", views.emitir, name="emitir"),
    path("hoy/", views.mis_atenciones, name="mis_atenciones"),
    path("<uuid:decision_id>/", views.atencion, name="atencion"),
    path("<uuid:decision_id>/preparar/", views.preparar, name="preparar"),
    path("<uuid:decision_id>/confirmar/", views.confirmar, name="confirmar"),
    path("<uuid:decision_id>/rechazar/", views.rechazar, name="rechazar"),
    path("<uuid:decision_id>/estado.json", views.estado_json, name="estado"),
]
