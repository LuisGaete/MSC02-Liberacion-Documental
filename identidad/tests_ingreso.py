"""Límite de intentos de ingreso: 5 fallos bloquean al usuario 15 minutos (RNF01)."""
import base64
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from continuidad import servicios as cont
from identidad import ingreso
from identidad import perfiles as P
from identidad.models import IntentoIngreso
from pruebas_utiles import crear_usuario

URL = reverse("identidad:login")


class LimiteIngresoTests(TestCase):
    def setUp(self):
        crear_usuario("vent.carla", P.VENTANILLA)

    def _ingresar(self, clave, usuario="vent.carla"):
        return self.client.post(URL, {"username": usuario, "password": clave})

    def test_clave_correcta_ingresa(self):
        r = self._ingresar("clave-de-prueba")
        self.assertEqual(r.status_code, 302)

    def test_cinco_fallos_bloquean_incluso_con_la_clave_correcta(self):
        for _ in range(ingreso.MAX_FALLIDOS - 1):
            self.assertContains(self._ingresar("mala"), "Usuario o contraseña incorrectos")
        self.assertContains(self._ingresar("mala"), "Demasiados intentos fallidos")
        r = self._ingresar("clave-de-prueba")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Demasiados intentos fallidos")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_el_bloqueo_vence_a_los_15_minutos(self):
        for _ in range(ingreso.MAX_FALLIDOS):
            self._ingresar("mala")
        IntentoIngreso.objects.filter(usuario="vent.carla").update(
            ultimo_fallo=timezone.now() - ingreso.BLOQUEO - timedelta(seconds=1))
        self.assertEqual(self._ingresar("clave-de-prueba").status_code, 302)

    def test_un_ingreso_correcto_reinicia_la_cuenta(self):
        for _ in range(ingreso.MAX_FALLIDOS - 1):
            self._ingresar("mala")
        self.assertEqual(self._ingresar("clave-de-prueba").status_code, 302)
        self.assertFalse(IntentoIngreso.objects.filter(usuario="vent.carla").exists())

    def test_el_bloqueo_no_distingue_mayusculas(self):
        for _ in range(ingreso.MAX_FALLIDOS):
            self._ingresar("mala", usuario="VENT.Carla")
        self.assertTrue(ingreso.esta_bloqueado("vent.carla"))

    def test_bloquear_a_un_usuario_no_afecta_a_otro(self):
        crear_usuario("doc.ana", P.DOCUMENTACION)
        for _ in range(ingreso.MAX_FALLIDOS):
            self._ingresar("mala")
        self.assertEqual(self._ingresar("clave-de-prueba", usuario="doc.ana").status_code, 302)


class LimiteIngresoEstacionTests(TestCase):
    """La API de la estación usa HTTP Basic: el mismo límite evita probar claves por ahí."""

    def setUp(self):
        crear_usuario("vent.carla", P.VENTANILLA)
        _, self.token = cont.crear_estacion("agencia-prueba", "Agencia de prueba")

    def _catalogo(self, clave):
        basic = base64.b64encode(f"vent.carla:{clave}".encode()).decode()
        return self.client.get(reverse("continuidad:api_catalogo"), HTTP_X_ESTACION="agencia-prueba",
                               HTTP_X_ESTACION_TOKEN=self.token, HTTP_AUTHORIZATION=f"Basic {basic}")

    def test_cinco_fallos_bloquean_la_sincronizacion(self):
        for _ in range(ingreso.MAX_FALLIDOS):
            self.assertEqual(self._catalogo("mala").status_code, 401)
        r = self._catalogo("clave-de-prueba")
        self.assertEqual(r.status_code, 429)
        self.assertIn("Demasiados intentos", r.json()["error"])

    def test_clave_correcta_sincroniza(self):
        self.assertEqual(self._catalogo("clave-de-prueba").status_code, 200)
