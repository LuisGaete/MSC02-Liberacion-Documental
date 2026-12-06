from django.urls import path

from . import views

app_name = "control"

urlpatterns = [
    path("", views.lista, name="lista"),
    path("<uuid:entrega_id>/", views.detalle, name="detalle"),
    path("<uuid:entrega_id>/imputar/", views.imputar, name="imputar"),
    path("<uuid:entrega_id>/gestion-externa/", views.confirmar_externa, name="confirmar_externa"),
]
