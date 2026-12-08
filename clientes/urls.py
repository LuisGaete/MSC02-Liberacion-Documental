from django.urls import path

from . import views

app_name = "clientes"

urlpatterns = [
    path("", views.lista, name="lista"),
    path("nuevo/", views.nuevo, name="nuevo"),
    path("importar/", views.importar_vista, name="importar"),
    path("importar/observaciones.csv", views.observaciones_csv, name="observaciones"),
]
