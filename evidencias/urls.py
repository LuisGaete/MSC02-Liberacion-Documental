from django.urls import path

from . import views

app_name = "evidencias"

urlpatterns = [
    path("<uuid:evidencia_id>/", views.descargar, name="descargar"),
]
