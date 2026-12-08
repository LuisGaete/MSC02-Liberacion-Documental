"""
Pruebas de clientes e importación.

CP-01 (RF16): un Excel con 10 filas, una con RUT inválido y otra sin SAP, carga
8 clientes, informa las 2 rechazadas, el reintento no duplica y no crea reglas.
"""
from django.test import TestCase
from django.urls import reverse

from auditoria.models import OutboxEvento
from clientes import rut
from clientes.importacion import analizar, importar
from clientes.models import Cliente
from identidad import perfiles as P
from pruebas_utiles import AlmacenTemporal, crear_usuario, excel
from reglas.models import Regla


def rut_ok(cuerpo: int) -> str:
    return f"{cuerpo}-{rut.digito_verificador(cuerpo)}"


def diez_filas():
    filas = [[f"Cliente {i}", rut_ok(76000000 + i), f"01000{i:02d}", "SI"] for i in range(1, 11)]
    filas[4][1] = "76000005-0" if rut.digito_verificador(76000005) != "0" else "76000005-1"  # RUT inválido
    filas[6][2] = ""  # sin SAP
    return filas


class RutTests(TestCase):
    def test_normaliza_y_valida(self):
        self.assertEqual(rut.normalizar("12.345.678-5"), "12345678-5")
        self.assertTrue(rut.es_valido("12.345.678-5"))
        self.assertFalse(rut.es_valido("12.345.678-6"))
        self.assertTrue(rut.es_valido(f"9.876.543-{rut.digito_verificador(9876543)}"))
        self.assertFalse(rut.es_valido("abc"))
        self.assertEqual(rut.formatear("12345678-5"), "12.345.678-5")


class CP01ImportacionTests(AlmacenTemporal, TestCase):
    def test_cp01_carga_8_rechaza_2_y_reintento_no_duplica(self):
        archivo = excel(diez_filas())
        resultado = importar(archivo, actor="doc.ana")
        self.assertEqual(len(resultado.nuevas), 8)
        self.assertEqual(Cliente.objects.count(), 8)
        motivos = sorted(f.motivo for f in resultado.rechazadas)
        self.assertEqual(motivos, ["Código SAP vacío", "RUT inválido"])
        self.assertEqual(sorted(f.fila for f in resultado.rechazadas), [6, 8])

        # La columna VIP se ignora: no se crea ninguna regla de exención.
        self.assertIn("VIP", resultado.columnas_ignoradas)
        self.assertEqual(Regla.objects.count(), 0)

        # Reintento del mismo archivo: no duplica.
        archivo.seek(0)
        reintento = importar(archivo, actor="doc.ana")
        self.assertEqual(len(reintento.nuevas), 0)
        self.assertEqual(len(reintento.sin_cambios), 8)
        self.assertEqual(Cliente.objects.count(), 8)

    def test_conserva_ceros_iniciales_del_sap(self):
        importar(excel([["Cliente A", rut_ok(76111111), "0012345", ""]]), actor="t")
        self.assertTrue(Cliente.objects.filter(codigo_sap="0012345").exists())

    def test_sap_existente_con_otro_rut_se_rechaza_y_no_se_reasigna(self):
        importar(excel([["Cliente A", rut_ok(76111111), "0100001", ""]]), actor="t")
        resultado = importar(excel([["Otro", rut_ok(76222222), "0100001", ""]]), actor="t")
        self.assertEqual(resultado.rechazadas[0].motivo, "Código SAP ya asignado a otro RUT")
        self.assertEqual(Cliente.objects.get(codigo_sap="0100001").rut, rut_ok(76111111))

    def test_sap_repetido_dentro_del_archivo(self):
        resultado = analizar(excel([
            ["A", rut_ok(76111111), "0100001", ""],
            ["B", rut_ok(76222222), "0100001", ""],
        ]))
        self.assertEqual(len(resultado.validas), 1)
        self.assertIn("repetido en el archivo", resultado.rechazadas[0].motivo)

    def test_archivo_ilegible_no_carga_nada(self):
        import io
        basura = io.BytesIO(b"esto no es un excel")
        resultado = importar(basura, actor="t")
        self.assertTrue(resultado.error)
        self.assertEqual(Cliente.objects.count(), 0)

    def test_faltan_columnas_obligatorias(self):
        resultado = analizar(excel([["A", "x"]], encabezados=("Nombre", "Teléfono")))
        self.assertIn("Faltan columnas obligatorias", resultado.error)

    def test_importacion_queda_auditada(self):
        importar(excel(diez_filas()), actor="doc.ana")
        evento = OutboxEvento.objects.get(tipo="CLIENTES_IMPORTADOS")
        self.assertEqual(evento.payload["cargados"], 8)
        self.assertEqual(evento.payload["rechazados"], 2)
        self.assertEqual(evento.actor, "doc.ana")


class UI01PantallaTests(AlmacenTemporal, TestCase):
    def test_flujo_validar_e_importar_desde_la_pantalla(self):
        self.client.force_login(crear_usuario("doc", P.DOCUMENTACION))
        archivo = excel(diez_filas())
        r = self.client.post(reverse("clientes:importar"), {"accion": "validar", "archivo": archivo})
        self.assertContains(r, "Vista previa")
        self.assertEqual(Cliente.objects.count(), 0)  # validar no carga
        r = self.client.post(reverse("clientes:importar"), {"accion": "importar"})
        self.assertContains(r, "8 clientes cargados")
        self.assertEqual(Cliente.objects.count(), 8)
        r = self.client.get(reverse("clientes:observaciones"))
        self.assertIn("RUT inválido", r.content.decode("utf-8"))

    def test_ventanilla_no_puede_importar(self):
        self.client.force_login(crear_usuario("vent", P.VENTANILLA))
        r = self.client.get(reverse("clientes:importar"))
        self.assertEqual(r.status_code, 403)


class AltaIndividualTests(TestCase):
    """Alta de un cliente suelto: mismas reglas que la importación (RF16) y auditada."""

    def setUp(self):
        crear_usuario("doc.ana", P.DOCUMENTACION)
        self.client.login(username="doc.ana", password="clave-de-prueba")
        self.url = reverse("clientes:nuevo")

    def _crear(self, nombre="Exportadora Sur Ltda.", rut_txt=None, sap="0100123"):
        return self.client.post(self.url, {"nombre": nombre, "rut": rut_txt or rut_ok(76123456),
                                           "codigo_sap": sap})

    def test_crea_cliente_valido_con_ceros_y_auditado(self):
        r = self._crear()
        self.assertRedirects(r, reverse("clientes:lista") + "?q=0100123")
        c = Cliente.objects.get(codigo_sap="0100123")
        self.assertEqual(c.rut, rut_ok(76123456))
        ev = OutboxEvento.objects.get(tipo="CLIENTE_CREADO")
        self.assertEqual(ev.actor, "doc.ana")
        self.assertEqual(ev.payload["origen"], "alta individual")
        self.assertFalse(Regla.objects.exists())  # no crea exenciones

    def test_rut_con_puntos_se_normaliza(self):
        cuerpo = 76123456
        con_puntos = f"{cuerpo:,}".replace(",", ".") + "-" + rut_ok(cuerpo).split("-")[1]
        self._crear(rut_txt=con_puntos)
        self.assertEqual(Cliente.objects.get().rut, rut_ok(cuerpo))

    def test_rut_invalido_no_crea_nada(self):
        cuerpo, dv = rut_ok(76123456).split("-")
        malo = f"{cuerpo}-{'0' if dv != '0' else '1'}"
        r = self._crear(rut_txt=malo)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "RUT inválido")
        self.assertFalse(Cliente.objects.exists())
        self.assertFalse(OutboxEvento.objects.filter(tipo="CLIENTE_CREADO").exists())

    def test_sap_existente_se_rechaza(self):
        Cliente.objects.create(codigo_sap="0100123", rut=rut_ok(77000111), nombre="Otro cliente")
        r = self._crear()
        self.assertContains(r, "ya pertenece a Otro cliente")
        self.assertEqual(Cliente.objects.count(), 1)

    def test_campos_vacios_y_sap_con_espacios(self):
        r = self._crear(nombre="  ", sap="01 23")
        self.assertContains(r, "El nombre es obligatorio")
        self.assertContains(r, "no admite espacios")
        self.assertFalse(Cliente.objects.exists())

    def test_mismo_rut_con_otro_sap_avisa(self):
        Cliente.objects.create(codigo_sap="0100999", rut=rut_ok(76123456), nombre="Exportadora Sur")
        r = self.client.post(self.url, {"nombre": "Exportadora Sur Ltda.", "rut": rut_ok(76123456),
                                        "codigo_sap": "0100123"}, follow=True)
        self.assertContains(r, "Ese RUT ya tenía otros códigos SAP: 0100999")
        self.assertEqual(Cliente.objects.count(), 2)

    def test_solo_documentacion(self):
        for usuario, perfil in (("vent.zoe", P.VENTANILLA), ("cons.leo", P.CONSULTA),
                                ("fin.ivo", P.CONTROL_POSTERIOR)):
            crear_usuario(usuario, perfil)
            self.client.login(username=usuario, password="clave-de-prueba")
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.assertEqual(self._crear().status_code, 403)
        self.assertFalse(Cliente.objects.exists())
