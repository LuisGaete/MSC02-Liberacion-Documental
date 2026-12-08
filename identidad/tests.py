"""Navegación por perfil: todo enlace visible en el inicio debe abrir (defecto D-05)."""
import re

from django.test import TestCase

from identidad import perfiles as P
from pruebas_utiles import AlmacenTemporal, crear_usuario


class NavegacionPorPerfilTests(AlmacenTemporal, TestCase):
    def test_cada_enlace_del_inicio_abre_para_su_perfil(self):
        for usuario, perfil in (("doc.n", P.DOCUMENTACION), ("vent.n", P.VENTANILLA),
                                ("cons.n", P.CONSULTA), ("fin.n", P.CONTROL_POSTERIOR)):
            with self.subTest(perfil=perfil):
                crear_usuario(usuario, perfil)
                self.client.login(username=usuario, password="clave-de-prueba")
                inicio = self.client.get("/")
                self.assertEqual(inicio.status_code, 200)
                enlaces = set(re.findall(r'href="(/[^"#?]*)', inicio.content.decode())) - {"/"}
                self.assertTrue(enlaces)
                for enlace in sorted(e for e in enlaces if not e.startswith("/static")):
                    self.assertEqual(self.client.get(enlace).status_code, 200,
                                     f"{perfil} ve el enlace {enlace} pero no puede abrirlo")
                self.client.logout()
