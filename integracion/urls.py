from django.urls import path

from . import views

app_name = "integracion"

urlpatterns = [
    path("v1/clientes/<str:codigo_sap>/exencion", views.exencion, name="exencion"),
    path("v1/openapi.yaml", views.openapi, name="openapi"),
    path("consumidores/", views.consumidores, name="consumidores"),
]
