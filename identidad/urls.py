from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = "identidad"

urlpatterns = [
    path("ingresar/", views.Ingreso.as_view(), name="login"),
    path("salir/", auth_views.LogoutView.as_view(), name="logout"),
]
