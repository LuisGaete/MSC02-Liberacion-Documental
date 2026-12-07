"""
Pruebas del seguimiento diario (CP-26) y del respaldo/restauración (CP-24),
administración de perfiles (CP-20) y controles de seguridad (CP-12).
"""
import json
import shutil
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.db import DatabaseError, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from atencion import servicios as A
from atencion.models import ResultadoAduanas, ResultadoPDI
from auditoria.models import OutboxEvento
from clientes.models import Booking, Cliente
from control import servicios as C
from identidad import perfiles as P
from metricas import servicios as M
from pruebas_utiles import AlmacenTemporal, pdf, referencia
from reglas import servicios as R
from reglas.models import Alcance

CHILE = timezone.get_default_timezone()


def a_las(dia, h, m=0):
    return timezone.make_aware(datetime(dia.year, dia.month, dia.day, h, m), CHILE)


class CP26SeguimientoDiarioTests(AlmacenTemporal, TestCase):
    def setUp(self):
        self.ana = referencia("doc.ana", P.DOCUMENTACION)
        self.carla = referencia("vent.carla", P.VENTANILLA)
        self.elena = referencia("fin.elena", P.CONTROL_POSTERIOR)
        self.c1 = Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="Exportadora Andes")
        self.c2 = Cliente.objects.create(codigo_sap="0100003", rut="78345678-4", nombre="Frutícola Cordillera")
        for c in (self.c1, self.c2):
            R.crear_regla(cliente=c, alcance=Alcance.AMBAS, autor=self.ana, activar=True, datos=R.DatosVersion(
                inicio=timezone.now() - timedelta(days=30), termino=timezone.now() + timedelta(days=30),
                motivo="VIP", solicitante_finanzas="M", respaldo_archivo=pdf()))
        self.n = 0

    def entrega(self, cliente, cuando):
        self.n += 1
        b = Booking.objects.create(codigo_booking=f"BK-{self.n}", cliente=cliente, creado_por=self.carla)
        d = A.emitir_decision(cliente=cliente, booking=b, operacion="EXPORTACION", actor=self.carla, ahora=cuando)
        A.guardar_preparacion(decision=d, operador=self.carla, representante_nombre="J", representante_rut="12.345.678-5",
                              pdi=ResultadoPDI.SIN_OBSERVACION, aduanas=ResultadoAduanas.SIN_HALLAZGO,
                              identificacion=pdf(), poder=pdf(), ahora=cuando)
        return A.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl=f"BL-{self.n}",
                                   clave_idempotencia=uuid.uuid4(), ahora=cuando)[0]

    def test_cp26_dia_con_3_entregas_1_rechazo_y_1_imputacion_de_ayer(self):
        dia = timezone.localdate() - timedelta(days=2)
        ayer = dia - timedelta(days=1)
        entrega_ayer = self.entrega(self.c1, a_las(ayer, 10))
        self.entrega(self.c1, a_las(dia, 9, 30))
        self.entrega(self.c1, a_las(dia, 11))
        self.entrega(self.c2, a_las(dia, 15))
        b = Booking.objects.create(codigo_booking="BK-R", cliente=self.c2, creado_por=self.carla)
        d = A.emitir_decision(cliente=self.c2, booking=b, operacion="EXPORTACION", actor=self.carla, ahora=a_las(dia, 12))
        A.registrar_rechazo(decision_id=d.pk, operador=self.carla, motivo="PODER_INSUFICIENTE", comentario="",
                            clave_idempotencia=uuid.uuid4(), ahora=a_las(dia, 12, 5))
        C.imputar(entrega_id=entrega_ayer.pk, autor=self.elena, motivo="x", ahora=a_las(dia, 14))

        r = M.resumen_dia(dia)
        self.assertEqual((r.entregas, r.rechazos, r.imputaciones), (3, 1, 1))
        self.assertEqual(dict(r.por_empresa), {"Exportadora Andes": 2, "Frutícola Cordillera": 1})
        self.assertEqual(dict(r.por_bloque), {"Mañana 09:00–13:00": 2, "Tarde 14:30–16:00": 1, "Fuera de bloque": 0})
        self.assertEqual(r.decisiones_con_exencion, 4)          # las consultas se cuentan aparte
        self.assertEqual(M.resumen_dia(ayer).entregas, 1)       # la imputación no borra la entrega de ayer

        self.client.force_login(referencia("cons.diego", P.CONSULTA).usuario_local)
        pagina = self.client.get(reverse("metricas:diario"), {"fecha": dia.isoformat()})
        self.assertContains(pagina, "<strong>3</strong>", html=False)
        self.assertContains(pagina, "Exportadora Andes")

    def test_dia_vacio_muestra_ceros(self):
        r = M.resumen_dia(timezone.localdate() - timedelta(days=100))
        self.assertEqual((r.entregas, r.rechazos, r.imputaciones), (0, 0, 0))

    def test_falla_de_datos_no_dibuja_ceros(self):
        self.client.force_login(self.ana.usuario_local)
        with mock.patch("metricas.views.servicios.serie", side_effect=DatabaseError("caída")), \
                self.assertLogs("msc02.metricas", level="ERROR"):
            r = self.client.get(reverse("metricas:diario"))
        self.assertContains(r, "Información no disponible")

    def test_ventanilla_no_ve_metricas(self):
        self.client.force_login(self.carla.usuario_local)
        self.assertEqual(self.client.get(reverse("metricas:diario")).status_code, 403)


class CP20PerfilesTests(TestCase):
    def test_cp20_retirar_perfil_rige_en_la_siguiente_peticion_y_queda_registro(self):
        carla = referencia("vent.carla", P.VENTANILLA)
        self.client.force_login(carla.usuario_local)
        self.assertEqual(self.client.get(reverse("atencion:consulta")).status_code, 200)
        from io import StringIO
        call_command("perfil", "vent.carla", retirar=P.VENTANILLA, ticket="TI-2210", ejecutor="ti.admin",
                     stdout=StringIO())
        self.assertEqual(self.client.get(reverse("atencion:consulta")).status_code, 403)
        ev = OutboxEvento.objects.get(tipo="PERFIL_RETIRADO")
        self.assertEqual((ev.actor, ev.correlacion, ev.payload["perfil"]), ("ti.admin", "TI-2210", P.VENTANILLA))


class CP12SeguridadTests(AlmacenTemporal, TestCase):
    def test_cp12_url_directa_y_csrf(self):
        ventanilla = referencia("vent.carla", P.VENTANILLA)
        c = Client(enforce_csrf_checks=True)
        c.force_login(ventanilla.usuario_local)
        # Modificar reglas por URL directa: denegado.
        self.assertEqual(c.get(reverse("reglas:crear")).status_code, 403)
        # Acción sin token CSRF: rechazada.
        cliente = Cliente.objects.create(codigo_sap="1", rut="76123456-0", nombre="X")
        with self.assertLogs("django.security.csrf", level="WARNING"):
            r = c.post(reverse("atencion:emitir"), {"cliente_id": cliente.pk, "booking": "B", "operacion": "EXPORTACION"})
        self.assertEqual(r.status_code, 403)

    def test_texto_con_html_se_muestra_como_texto(self):
        ana = referencia("doc.ana", P.DOCUMENTACION)
        Cliente.objects.create(codigo_sap="2", rut="76123456-0", nombre="<script>alert(1)</script>")
        self.client.force_login(ana.usuario_local)
        r = self.client.get(reverse("clientes:lista"))
        self.assertNotContains(r, "<script>alert(1)</script>")
        self.assertContains(r, "&lt;script&gt;")


@override_settings()
class CP24RespaldoRestauracionTests(AlmacenTemporal, TransactionTestCase):
    """Usa SQLite real en archivo: respalda, altera un archivo y verifica que la restauración lo detecta."""

    def setUp(self):
        if connection.vendor != "sqlite":
            self.skipTest("La verificación automática de restauración se ejecuta sobre SQLite.")
        self.tmp = Path(tempfile.mkdtemp(prefix="respaldo-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cp24_restaurar_verifica_y_mide(self):
        ana = referencia("doc.ana", P.DOCUMENTACION)
        cliente = Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="X")
        R.crear_regla(cliente=cliente, alcance=Alcance.AMBAS, autor=ana, activar=True, datos=R.DatosVersion(
            inicio=timezone.now() - timedelta(days=1), termino=timezone.now() + timedelta(days=1), motivo="m",
            solicitante_finanzas="s", respaldo_archivo=pdf()))
        # La base de pruebas vive en memoria: se copia a un archivo para respaldar algo real.
        nombre_bd = self.tmp / "base_en_uso.sqlite3"
        import sqlite3
        destino = sqlite3.connect(nombre_bd)
        connection.ensure_connection()
        connection.connection.backup(destino)
        destino.close()
        from auditoria.management.commands.respaldo import Command
        cmd = Command()
        with override_settings(DATABASES={"default": {"NAME": nombre_bd}}):
            creado = cmd.crear(self.tmp / "respaldos")
        informe = cmd.restaurar(Path(creado["respaldo"]), self.tmp / "restaurado")
        self.assertTrue(informe["aprobado"], informe["problemas"])
        self.assertLess(informe["rto_observado_segundos"], 4 * 3600)

        # Un documento alterado en el respaldo se detecta: no se aprueba por solo "arrancar".
        documento = next((Path(creado["respaldo"]) / "almacen_privado").rglob("*.pdf"))
        documento.write_bytes(b"%PDF-alterado")
        informe = cmd.restaurar(Path(creado["respaldo"]), self.tmp / "restaurado2")
        self.assertFalse(informe["aprobado"])
        self.assertTrue(any("Hash distinto" in p for p in informe["problemas"]))
        self.assertTrue((self.tmp / "restaurado2" / "informe_restauracion.json").exists())
        json.loads((self.tmp / "restaurado2" / "informe_restauracion.json").read_text())
