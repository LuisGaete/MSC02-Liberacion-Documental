from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError

from . import ingreso


class FormIngreso(AuthenticationForm):
    """Ingreso con límite de intentos: 5 fallos bloquean al usuario 15 minutos."""

    bloqueado = False

    def clean(self):
        usuario = self.data.get("username", "")
        if ingreso.esta_bloqueado(usuario):
            self.bloqueado = True
            raise ValidationError(ingreso.MENSAJE_BLOQUEO, code="bloqueado")
        try:
            datos = super().clean()
        except ValidationError:
            ingreso.registrar_fallo(usuario)
            self.bloqueado = ingreso.esta_bloqueado(usuario)
            raise
        ingreso.limpiar(usuario)
        return datos


class Ingreso(auth_views.LoginView):
    template_name = "identidad/login.html"
    authentication_form = FormIngreso
