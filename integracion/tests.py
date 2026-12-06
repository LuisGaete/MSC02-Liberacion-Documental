"""
Pruebas de la API por código SAP.

CP-17 contrato (200/401/404/405/400/503, sin datos de representantes) ·
CP-18 límite 60/60 s con 429 y Retry-After, sin afectar a otro consumidor ·
CP-19 rotación y revocación independientes por sistema, registro sin secretos.
"""
import threading
import unittest
from datetime import timedelta
from unittest import mock

from django.db import DatabaseError, connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from atencion.models import Decision
from auditoria.models import OutboxEvento
from clientes.models import Cliente
from identidad import perfiles as P
from integracion import servicios as I
from integracion.models import UsoApi
from pruebas_utiles import AlmacenTemporal, pdf, referencia
from reglas import servicios as R
from reglas.models import Alcance

URL = "/api/v1/clientes/{}/exencion"


class Base(AlmacenTemporal, TestCase):
    def setUp(self):
        ana = referencia("doc.ana", P.DOCUMENTACION)
        self.vip = Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="VIP")
        self.normal = Cliente.objects.create(codigo_sap="0100002", rut="77234567-0", nombre="Normal")
        R.crear_regla(cliente=self.vip, alcance=Alcance.EXPORTACION, autor=ana, activar=True,
                      datos=R.DatosVersion(inicio=timezone.now() - timedelta(days=1),
                                           termino=timezone.now() + timedelta(days=30), motivo="VIP",
                                           solicitante_finanzas="Marta", respaldo_archivo=pdf()))
        self.css = I.crear_consumidor("Container Control System")
        self.go = I.crear_consumidor("MSC Go")
        self.cred_css, self.clave_css = I.emitir_credencial(self.css)
        _, self.clave_go = I.emitir_credencial(self.go)

    def get(self, sap, clave=None, **extra):
        if clave is not None:
            extra["HTTP_X_API_KEY"] = clave
        return self.client.get(URL.format(sap), **extra)


class CP17ContratoTests(Base):
    def test_cp17_cliente_vip(self):
        r = self.get("0100001", self.clave_css, HTTP_X_REQUEST_ID="req-123")
        self.assertEqual(r.status_code, 200)
        datos = r.json()
        self.assertTrue(datos["vip"])
        self.assertEqual(datos["alcances"], ["EXPORTACION"])
        self.assertTrue(datos["numero_decision"].startswith("DEC-"))
        self.assertEqual(r["X-Request-ID"], "req-123")
        for prohibido in ("representante", "rut", "nombre", "cedula", "poder", "pdi"):
            self.assertNotIn(prohibido, " ".join(datos.keys()))
        d = Decision.objects.get(numero=datos["numero_decision"])
        self.assertEqual((d.canal, d.estado, d.consumidor), ("API", "INFORMATIVA", self.css))

    def test_cp17_cliente_conocido_sin_regla_y_ceros_iniciales(self):
        r = self.get("0100002", self.clave_css)
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["vip"], r.json()["alcances"], r.json()["codigo_sap"]), (False, [], "0100002"))

    def test_cp17_inexistente_sin_clave_escritura_y_formato(self):
        self.assertEqual(self.get("9999999", self.clave_css).status_code, 404)
        self.assertEqual(self.get("0100001").status_code, 401)
        self.assertEqual(self.get("0100001", "msc02_deadbeef.clave-inventada-xxxxxxxxxxxx").status_code, 401)
        r = self.client.post(URL.format("0100001"), HTTP_X_API_KEY=self.clave_css)
        self.assertEqual(r.status_code, 405)
        self.assertEqual(r["Allow"], "GET")
        self.assertEqual(self.get("01 0001", self.clave_css).status_code, 400)

    def test_cp17_caida_de_la_base_da_503_y_no_un_vip_falso(self):
        with mock.patch("integracion.views.emitir_decision_api", side_effect=DatabaseError("caída")), \
                self.assertLogs("msc02.api", level="ERROR"), self.assertLogs("django.request", level="ERROR"):
            r = self.get("0100001", self.clave_css)
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("vip", r.json())
        self.assertIn("Retry-After", r)

    def test_la_api_no_sirve_para_entregar(self):
        from atencion import servicios as A
        import uuid
        numero = self.get("0100001", self.clave_css).json()["decision_id"]
        with self.assertRaises(A.ErrorAtencion):
            A.confirmar_entrega(decision_id=numero, operador=referencia("vent.x", P.VENTANILLA), folio_bl="BL",
                                clave_idempotencia=uuid.uuid4())


class CP18LimiteTests(Base):
    def test_cp18_la_61_recibe_429_y_no_afecta_a_otro_consumidor(self):
        self.css.limite = 60
        self.css.save()
        for i in range(60):
            self.assertEqual(self.get("0100001", self.clave_css).status_code, 200, i)
        r = self.get("0100001", self.clave_css)
        self.assertEqual(r.status_code, 429)
        self.assertGreaterEqual(int(r["Retry-After"]), 1)
        self.assertLessEqual(int(r["Retry-After"]), 60)
        self.assertEqual(r.json()["error"]["codigo"], "LIMITE_EXCEDIDO")
        self.assertEqual(self.get("0100001", self.clave_go).status_code, 200)   # otro consumidor sigue

    def test_cp18_tras_la_espera_se_libera_cupo(self):
        self.css.limite = 3
        self.css.save()
        antes = timezone.now() - timedelta(seconds=61)
        UsoApi.objects.bulk_create([UsoApi(consumidor=self.css, prefijo="x", metodo="GET", estado_http=200,
                                           creado_en=antes) for _ in range(3)])
        self.assertEqual(self.get("0100001", self.clave_css).status_code, 200)  # los antiguos salieron de la ventana


class CP19CredencialesTests(Base):
    def test_cp19_rotacion_y_revocacion_independientes(self):
        nueva, clave_nueva = I.rotar_credencial(self.css)
        self.cred_css.refresh_from_db()
        self.assertLessEqual(self.cred_css.vence_en, timezone.now() + timedelta(hours=24, minutes=1))
        self.assertEqual(self.get("0100001", clave_nueva).status_code, 200)
        self.assertEqual(self.get("0100001", self.clave_css).status_code, 200)   # solapamiento de 24 h
        I.revocar_credencial(self.cred_css.prefijo, motivo="Rotación completada")
        self.assertEqual(self.get("0100001", self.clave_css).status_code, 401)   # la antigua ya no sirve
        self.assertEqual(self.get("0100001", clave_nueva).status_code, 200)
        self.assertEqual(self.get("0100001", self.clave_go).status_code, 200)    # MSC Go no se afecta

    def test_cp19_no_se_guarda_el_secreto(self):
        secreto = self.clave_css.split(".", 1)[1]
        self.assertNotIn(secreto, self.cred_css.hash_verificador)
        for ev in OutboxEvento.objects.filter(tipo__startswith="CREDENCIAL"):
            self.assertNotIn(secreto, str(ev.payload))
        self.get("0100001", self.clave_css)
        uso = UsoApi.objects.filter(estado_http=200).first()
        self.assertEqual(uso.prefijo, self.cred_css.prefijo)

    def test_credencial_vencida(self):
        self.cred_css.vence_en = timezone.now() - timedelta(seconds=1)
        self.cred_css.save()
        self.assertEqual(self.get("0100001", self.clave_css).status_code, 401)

    def test_contrato_openapi_disponible(self):
        r = self.client.get("/api/v1/openapi.yaml")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"/v1/clientes/{codigo_sap}/exencion", r.content)


@unittest.skipUnless(connection.vendor == "postgresql", "Requiere PostgreSQL para peticiones en paralelo.")
class CP18LimiteEnParaleloTests(AlmacenTemporal, TransactionTestCase):
    def test_cp18_veinte_peticiones_simultaneas_con_limite_10(self):
        Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="VIP")
        css = I.crear_consumidor("CSS", limite=10)
        _, clave = I.emitir_credencial(css)
        from django.test import Client
        barrera, estados = threading.Barrier(20), []

        def pedir():
            barrera.wait()
            estados.append(Client().get(URL.format("0100001"), HTTP_X_API_KEY=clave).status_code)
            connection.close()

        hilos = [threading.Thread(target=pedir) for _ in range(20)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
        self.assertEqual(estados.count(200), 10)
        self.assertEqual(estados.count(429), 10)
