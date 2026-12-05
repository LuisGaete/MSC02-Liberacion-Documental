"""
Pruebas de continuidad: estación local + incorporación central (RF17, HU-12, UI-08).

Se levanta un servidor HTTP real (LiveServerTestCase) y la estación se conecta a él
igual que lo haría desde la agencia.

CP-21 recepción local · CP-22 reenvío sin duplicar · CP-23 conflictos e integridad ·
CP-35 (reducido) agencia sin red durante horas.
"""
import json
import shutil
import sqlite3
import sys
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

import requests
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.test import LiveServerTestCase, TestCase
from django.utils import timezone

from atencion import servicios as A
from atencion.models import Decision, Entrega, Preparacion, ResultadoAduanas, ResultadoPDI
from clientes.models import Booking, Cliente
from continuidad.models import AdjuntoContingencia, SolicitudContingencia
from continuidad.servicios import crear_estacion, resolver_conflicto
from identidad import perfiles as P
from identidad.models import UsuarioReferencia
from pruebas_utiles import PDF, AlmacenTemporal, pdf, referencia
from reglas import servicios as R
from reglas.models import Alcance

sys.path.insert(0, str(Path(settings.BASE_DIR) / "estacion"))
from estacion import ErrorEstacion, Estacion  # noqa: E402

CLAVE = "clave-de-prueba"


class BaseEstacion(AlmacenTemporal, LiveServerTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="estacion-"))
        (self.tmp / "cedula.pdf").write_bytes(PDF)
        (self.tmp / "poder.pdf").write_bytes(PDF + b"poder")
        self.ana = referencia("doc.ana", P.DOCUMENTACION)
        self.carla = referencia("vent.carla", P.VENTANILLA)
        self.cliente = Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="Exportadora Andes")
        self.regla = R.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, autor=self.ana, activar=True,
                                   datos=R.DatosVersion(inicio=timezone.now() - timedelta(days=1),
                                                        termino=timezone.now() + timedelta(days=30),
                                                        motivo="VIP", solicitante_finanzas="Marta",
                                                        respaldo_archivo=pdf()))
        _, token = crear_estacion("agencia-valpo-01", "Agencia Valparaíso puesto 1")
        self.est = Estacion(self.tmp / "datos")
        self.est.configurar(self.live_server_url, "agencia-valpo-01", token)
        self.est.inscribir_operador("carla")
        self.est.abrir_turno("carla")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def recibir(self, **extra):
        datos = dict(sap="0100001", booking="BK-7781", operacion="EXPORTACION", representante="Juan Pérez",
                     rut_representante="12.345.678-5", identificacion=self.tmp / "cedula.pdf",
                     poder=self.tmp / "poder.pdf")
        datos.update(extra)
        return self.est.recibir(**datos)

    def sincronizar(self, **kw):
        return self.est.sincronizar("vent.carla", CLAVE, verificaciones=1, pausa=0, **kw)


class CP21RecepcionLocalTests(BaseEstacion):
    def test_cp21_recibe_sin_red_cifrado_y_con_recibo_pendiente(self):
        recibo = self.recibir()
        self.assertIn("NO autoriza el retiro", recibo["aviso"])
        # Los archivos y los datos quedan cifrados: el PDF original no aparece en disco.
        for archivo in (self.tmp / "datos" / "archivos").iterdir():
            self.assertNotIn(b"%PDF", archivo.read_bytes())
        con = sqlite3.connect(self.tmp / "datos" / "cola.sqlite3")
        crudo = con.execute("SELECT datos_cifrados FROM solicitud").fetchone()[0]
        self.assertNotIn(b"Juan", crudo)
        # Persiste al cerrar y reabrir la aplicación.
        reabierta = Estacion(self.tmp / "datos")
        self.assertEqual([f["estado"] for f in reabierta.solicitudes()], ["LOCAL_PENDIENTE"])
        # No decide nada: el centro no tiene decisiones ni entregas.
        self.assertFalse(Decision.objects.exists())

    def test_operador_no_inscrito_o_turno_vencido(self):
        with self.assertRaises(ErrorEstacion):
            self.est.abrir_turno("intruso")
        self.est.abrir_turno("carla", momento=timezone.now() - timedelta(hours=9))
        with self.assertRaises(ErrorEstacion):
            self.recibir()


class CP22SincronizacionTests(BaseEstacion):
    def test_cp22_envio_normal(self):
        self.recibir()
        resumen = self.sincronizar()
        self.assertEqual(resumen["conciliadas"], 1)
        s = SolicitudContingencia.objects.get()
        self.assertEqual(s.estado, SolicitudContingencia.Estado.CONCILIADA)
        self.assertEqual(s.cliente, self.cliente)
        self.assertEqual(s.adjuntos.count(), 2)
        self.assertEqual(s.operador_envio, self.carla)
        self.assertEqual([f["estado"] for f in self.est.solicitudes()], ["CONCILIADA"])
        self.assertFalse(Decision.objects.exists())  # conciliada no es entregada

    def test_cp22_se_corta_antes_del_acuse_y_se_reenvia_sin_duplicar(self):
        self.recibir()
        post_real = requests.Session.post

        def llega_pero_se_pierde_el_acuse(sesion, *args, **kwargs):
            post_real(sesion, *args, **kwargs)              # el centro SÍ la recibe...
            raise requests.ConnectionError("se cayó la red")  # ...pero el acuse no vuelve

        with mock.patch.object(requests.Session, "post", llega_pero_se_pierde_el_acuse):
            with self.assertRaises(ErrorEstacion):
                self.sincronizar()
        self.assertEqual(self.est.solicitudes()[0]["estado"], "LOCAL_PENDIENTE")
        self.assertEqual(SolicitudContingencia.objects.count(), 1)

        # Reenvío dos veces: el centro devuelve el mismo registro.
        self.assertEqual(self.sincronizar()["repetidas"], 1)
        self.assertEqual(SolicitudContingencia.objects.count(), 1)
        self.assertEqual(AdjuntoContingencia.objects.count(), 2)
        self.assertEqual(self.est.solicitudes()[0]["estado"], "CONCILIADA")

    def test_corte_a_mitad_de_la_sincronizacion_se_retoma(self):
        for i in range(3):
            self.recibir(booking=f"BK-{i}")
        primera = self.sincronizar(corte_despues_de=1)
        self.assertEqual((primera["conciliadas"], primera["pendientes"]), (1, 2))
        segunda = self.sincronizar()
        self.assertEqual(segunda["conciliadas"], 2)
        self.assertEqual(SolicitudContingencia.objects.count(), 3)
        self.assertEqual(len({s.uuid_local for s in SolicitudContingencia.objects.all()}), 3)

    def test_purga_solo_lo_que_tiene_acuse(self):
        self.recibir()
        self.sincronizar()
        self.recibir(booking="BK-SIN-ENVIAR")
        resultado = self.est.purgar(inmediato=True)
        self.assertEqual(resultado["purgadas"], 1)
        restantes = list((self.tmp / "datos" / "archivos").iterdir())
        self.assertEqual(len(restantes), 2)  # los dos adjuntos de la pendiente siguen ahí


class CP23ConflictosEIntegridadTests(BaseEstacion):
    def test_cp23_credencial_de_estacion_invalida(self):
        self.recibir()
        config = json.loads(self.est.ruta_config.read_text())
        config["token"] = self.est.fernet.encrypt(b"token-falso").decode()
        self.est.ruta_config.write_text(json.dumps(config))
        with self.assertRaises(ErrorEstacion):
            self.sincronizar()
        self.assertFalse(SolicitudContingencia.objects.exists())

    def test_cp23_operador_sin_perfil_ventanilla(self):
        u = User.objects.create_user("cons.diego", password=CLAVE)
        u.groups.add(Group.objects.get_or_create(name=P.CONSULTA)[0])
        self.recibir()
        with self.assertRaises(ErrorEstacion):
            self.est.sincronizar("cons.diego", CLAVE, verificaciones=1, pausa=0)
        self.assertFalse(SolicitudContingencia.objects.exists())

    def test_cp23_archivo_alterado_no_se_acepta_y_se_conserva(self):
        self.recibir()
        fila = self.est.solicitudes()[0]
        meta = json.loads(fila["adjuntos"])["poder"]
        ruta = self.tmp / "datos" / "archivos" / meta["archivo"]
        ruta.write_bytes(self.est.fernet.encrypt(PDF + b"ALTERADO"))
        self.assertEqual(self.sincronizar()["errores"], 1)
        self.assertFalse(SolicitudContingencia.objects.exists())
        fila = self.est.solicitudes()[0]
        self.assertEqual(fila["estado"], "LOCAL_PENDIENTE")
        self.assertIn("422", fila["ultimo_error"])

    def test_cp23_folio_ya_registrado_abre_conflicto_sin_tocar_la_entrega(self):
        booking = Booking.objects.create(codigo_booking="BK-1", cliente=self.cliente, creado_por=self.carla)
        d = A.emitir_decision(cliente=self.cliente, booking=booking, operacion="EXPORTACION", actor=self.carla)
        A.guardar_preparacion(decision=d, operador=self.carla, representante_nombre="X", representante_rut="12.345.678-5",
                              pdi=ResultadoPDI.SIN_OBSERVACION, aduanas=ResultadoAduanas.SIN_HALLAZGO,
                              identificacion=pdf(), poder=pdf())
        entrega, _ = A.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-900",
                                         clave_idempotencia=uuid.uuid4())
        self.recibir(folio_pendiente="bl-900")
        self.assertEqual(self.sincronizar()["conflictos"], 1)
        s = SolicitudContingencia.objects.get()
        self.assertEqual(s.estado, SolicitudContingencia.Estado.CONFLICTO)
        self.assertIn("BL-900", s.motivo_conflicto)
        entrega.refresh_from_db()
        self.assertEqual(entrega.decision_id, d.pk)  # la entrega existente no cambió
        resolver_conflicto(solicitud=s, resolucion="Era el mismo BL ya entregado; se informa al cliente.", autor=self.ana)
        s.refresh_from_db()
        self.assertEqual(s.estado, SolicitudContingencia.Estado.CONCILIADA)

    def test_cliente_desconocido_queda_en_conflicto(self):
        self.recibir(sap="9999999")
        self.assertEqual(self.sincronizar()["conflictos"], 1)


class RetomarAtencionTests(BaseEstacion):
    def test_retomar_exige_nueva_decision_y_repetir_pdi_y_aduanas(self):
        self.recibir()
        self.sincronizar()
        s = SolicitudContingencia.objects.get()
        booking = A.asociar_booking(codigo=s.codigo_booking, cliente=s.cliente, autor=self.carla)
        d = A.emitir_decision(cliente=s.cliente, booking=booking, operacion=s.operacion, actor=self.carla, solicitud=s)
        from atencion.views import _precargar_desde_contingencia
        _precargar_desde_contingencia(d, s)
        s.refresh_from_db()
        self.assertEqual(s.estado, SolicitudContingencia.Estado.ATENDIDA)
        prep = Preparacion.objects.get(decision=d)
        self.assertEqual(prep.representante_nombre, "Juan Pérez")
        self.assertIsNotNone(prep.identificacion)
        self.assertIsNotNone(prep.poder)
        self.assertEqual(prep.pdi, ResultadoPDI.NO_CONSULTADO)        # se repite
        self.assertEqual(prep.aduanas, ResultadoAduanas.NO_VERIFICADO)  # se repite


class CP35AgenciaSinRedHorasTests(BaseEstacion):
    def test_cp35_cinco_horas_sin_red(self):
        """
        Reducido: 5 solicitudes a lo largo de 5 horas sin red. Mientras tanto, en el centro,
        Finanzas revoca la exención y otra agencia registra el folio de una de ellas.
        Al volver: se corta la red a mitad y se retoma. Resultado: 5 únicas, 1 conflicto,
        y retomar una atención ya responde sin exención.
        """
        inicio = timezone.now() - timedelta(hours=5)
        for h in range(5):
            self.est.recibir(sap="0100001", booking=f"BK-H{h}", operacion="EXPORTACION",
                             representante=f"Rep {h}", rut_representante="12.345.678-5",
                             folio_pendiente="BL-OTRA-AGENCIA" if h == 2 else "",
                             identificacion=self.tmp / "cedula.pdf", momento=inicio + timedelta(hours=h))

        # En el centro, durante el corte:
        R.desactivar(regla=self.regla, base_numero=1, motivo="Finanzas revoca", solicitante_finanzas="M", autor=self.ana)
        otra = referencia("vent.otra", P.VENTANILLA)
        b = Booking.objects.create(codigo_booking="BK-OTRA", cliente=self.cliente, creado_por=otra)
        cliente_vip = Cliente.objects.create(codigo_sap="0200000", rut="77234567-0", nombre="Otro VIP")
        R.crear_regla(cliente=cliente_vip, alcance=Alcance.AMBAS, autor=self.ana, activar=True,
                      datos=R.DatosVersion(inicio=timezone.now() - timedelta(days=1),
                                           termino=timezone.now() + timedelta(days=1), motivo="VIP",
                                           solicitante_finanzas="M", respaldo_archivo=pdf()))
        b2 = Booking.objects.create(codigo_booking="BK-VIP", cliente=cliente_vip, creado_por=otra)
        d_otra = A.emitir_decision(cliente=cliente_vip, booking=b2, operacion="EXPORTACION", actor=otra)
        A.guardar_preparacion(decision=d_otra, operador=otra, representante_nombre="Y", representante_rut="12.345.678-5",
                              pdi=ResultadoPDI.SIN_OBSERVACION, aduanas=ResultadoAduanas.SIN_HALLAZGO,
                              identificacion=pdf(), poder=pdf())
        A.confirmar_entrega(decision_id=d_otra.pk, operador=otra, folio_bl="BL-OTRA-AGENCIA", clave_idempotencia=uuid.uuid4())
        del b

        # Vuelve la red: se corta a mitad y se retoma.
        self.sincronizar(corte_despues_de=2)
        self.sincronizar()
        self.assertEqual(SolicitudContingencia.objects.count(), 5)
        self.assertEqual(SolicitudContingencia.objects.filter(estado="CONFLICTO").count(), 1)
        self.assertEqual(Entrega.objects.count(), 1)  # la de la otra agencia, intacta
        # Las horas locales se conservan en orden.
        horas = list(SolicitudContingencia.objects.order_by("hora_local").values_list("codigo_booking", flat=True))
        self.assertEqual(horas, [f"BK-H{h}" for h in range(5)])
        # Retomar una: la exención revocada ya no se aplica.
        s = SolicitudContingencia.objects.get(codigo_booking="BK-H0")
        bk = A.asociar_booking(codigo="BK-H0", cliente=s.cliente, autor=self.carla)
        d = A.emitir_decision(cliente=s.cliente, booking=bk, operacion="EXPORTACION", actor=self.carla, solicitud=s)
        self.assertEqual(d.resultado, Decision.Resultado.SIN_EXENCION)


class ApiDirectaTests(AlmacenTemporal, LiveServerTestCase):
    def test_salud_sin_autenticacion_y_catalogo_con_autenticacion(self):
        self.assertTrue(requests.get(f"{self.live_server_url}/continuidad/api/salud/").json()["ok"])
        self.assertEqual(requests.get(f"{self.live_server_url}/continuidad/api/catalogo/").status_code, 401)

    def test_catalogo_para_la_estacion(self):
        referencia("vent.carla", P.VENTANILLA)
        Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="Exportadora Andes")
        _, token = crear_estacion("est-1", "Puesto 1")
        tmp = Path(tempfile.mkdtemp())
        try:
            est = Estacion(tmp)
            est.configurar(self.live_server_url, "est-1", token)
            self.assertEqual(est.descargar_catalogo("vent.carla", CLAVE), 1)
            cliente, aviso = est.buscar_en_catalogo(sap="0100001")
            self.assertEqual(cliente["nombre"], "Exportadora Andes")
            self.assertEqual(aviso, "")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertTrue(UsuarioReferencia.objects.filter(subject_rbac="vent.carla").exists())


class SaludTests(TestCase):
    """La salud refleja la base: sin base, 503 (lo usan la estación y el monitoreo del servidor)."""

    def test_salud_ok_y_503_sin_base(self):
        from unittest import mock
        self.assertEqual(self.client.get("/continuidad/api/salud/").status_code, 200)
        with mock.patch("django.db.backends.base.base.BaseDatabaseWrapper.cursor", side_effect=Exception("caida")):
            r = self.client.get("/continuidad/api/salud/")
        self.assertEqual(r.status_code, 503)
        self.assertFalse(r.json()["ok"])
