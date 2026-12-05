"""
Pruebas de la atención en ventanilla (Sprint 2).

CP-06 búsqueda · CP-07 decisión estable y ventana · CP-08 adjuntos · CP-09 bloqueos ·
CP-10 doble confirmación y folio · CP-11 rechazo · CP-30 aviso de atención en curso ·
CP-31 dos ventanillas en paralelo (PostgreSQL) · CP-32 reenvío idempotente ·
CP-36 revocación en el minuto 12 (anexo técnico, Parte C).
"""
import threading
import unittest
import uuid
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from atencion import servicios as S
from atencion.models import Decision, Entrega, Rechazo, ResultadoAduanas, ResultadoPDI
from auditoria.models import OutboxEvento
from clientes.models import Booking, Cliente
from identidad import perfiles as P
from pruebas_utiles import AlmacenTemporal, pdf, referencia
from reglas import servicios as R
from reglas.models import Alcance

Estado = Decision.Estado


def regla_activa(cliente, autor, *, inicio=None, termino=None, alcance=Alcance.AMBAS):
    datos = R.DatosVersion(inicio=inicio or timezone.now() - timedelta(days=1),
                           termino=termino or timezone.now() + timedelta(days=30),
                           motivo="Cliente estratégico", solicitante_finanzas="Marta Pérez",
                           respaldo_archivo=pdf())
    return R.crear_regla(cliente=cliente, alcance=alcance, datos=datos, autor=autor, activar=True)


class Base(AlmacenTemporal, TestCase):
    def setUp(self):
        self.ana = referencia("doc.ana", P.DOCUMENTACION)
        self.carla = referencia("vent.carla", P.VENTANILLA)
        self.pedro = referencia("vent.pedro", P.VENTANILLA)
        self.cliente = Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="Exportadora Andes Frutas")
        self.booking = Booking.objects.create(codigo_booking="BK-1001", cliente=self.cliente, creado_por=self.carla)
        self.regla = regla_activa(self.cliente, self.ana)

    def decision(self, operador=None, ahora=None, booking=None):
        return S.emitir_decision(cliente=self.cliente, booking=booking or self.booking, operacion="EXPORTACION",
                                 actor=operador or self.carla, ahora=ahora)

    def preparar_completo(self, d, operador=None, ahora=None):
        return S.guardar_preparacion(
            decision=d, operador=operador or self.carla, representante_nombre="Juan Pérez",
            representante_rut="12.345.678-5", pdi=ResultadoPDI.SIN_OBSERVACION, aduanas=ResultadoAduanas.SIN_HALLAZGO,
            identificacion=pdf("cedula.pdf"), poder=pdf("poder.pdf"), ahora=ahora)


class CP06BusquedaTests(Base):
    def test_cp06_mismo_cliente_por_cada_clave(self):
        for texto in ("BK-1001", "bk-1001", "0100001", "76.123.456-0", "Andes"):
            self.assertEqual(S.buscar(texto).unico, self.cliente, texto)

    def test_cp06_nombre_ambiguo_exige_eleccion(self):
        Cliente.objects.create(codigo_sap="0100002", rut="77234567-0", nombre="Exportadora Andes Sur")
        r = S.buscar("Exportadora Andes")
        self.assertTrue(r.ambiguo)
        self.assertIsNone(r.unico)

    def test_cp06_booking_desconocido_se_asocia_sin_asumir_exencion(self):
        self.assertIsNone(S.buscar("BK-NUEVO").unico)
        b = S.asociar_booking(codigo="bk-nuevo", cliente=self.cliente, autor=self.carla)
        self.assertEqual(b.codigo_booking, "BK-NUEVO")
        otro = Cliente.objects.create(codigo_sap="0100002", rut="77234567-0", nombre="Otro")
        with self.assertRaises(ValidationError):
            S.asociar_booking(codigo="BK-NUEVO", cliente=otro, autor=self.carla)


class CP07DecisionEstableTests(Base):
    def test_numero_unico_y_correlativo(self):
        d1, d2 = self.decision(), self.decision()
        anio = timezone.localtime().year
        self.assertEqual(d1.numero, f"DEC-{anio}-00000001")
        self.assertEqual(d2.numero, f"DEC-{anio}-00000002")
        self.assertEqual(d1.resultado, Decision.Resultado.CON_EXENCION)
        self.assertEqual(d1.snapshot["version"], 1)

    def test_cp07_cambio_no_restrictivo_respeta_la_ventana(self):
        t0 = timezone.now()
        d = self.decision(ahora=t0)
        self.preparar_completo(d, ahora=t0)
        # Documentación alarga la vigencia (versión 2): cambio no restrictivo.
        R.nueva_version(regla=self.regla, base_numero=1, autor=self.ana, datos=R.DatosVersion(
            inicio=t0 - timedelta(days=1), termino=t0 + timedelta(days=90), motivo="Extensión",
            solicitante_finanzas="Marta Pérez"))
        d.refresh_from_db()
        self.assertEqual(d.estado, Estado.VIGENTE)
        entrega, _ = S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-001",
                                         clave_idempotencia=uuid.uuid4(), ahora=t0 + timedelta(minutes=15))
        self.assertEqual(entrega.decision.snapshot["version"], 1)  # usa la versión consultada

    def test_cp07_ventana_vencida_exige_nueva_consulta(self):
        t0 = timezone.now()
        d = self.decision(ahora=t0)
        self.preparar_completo(d, ahora=t0)
        with self.assertRaises(S.DecisionExpirada):
            S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-001",
                                clave_idempotencia=uuid.uuid4(), ahora=t0 + timedelta(minutes=31))

    def test_ventana_no_supera_el_termino_de_la_regla(self):
        cliente = Cliente.objects.create(codigo_sap="0100009", rut="77901234-4", nombre="Vence pronto")
        termino = timezone.now() + timedelta(minutes=10)
        regla_activa(cliente, self.ana, termino=termino)
        b = Booking.objects.create(codigo_booking="BK-9", cliente=cliente, creado_por=self.carla)
        d = S.emitir_decision(cliente=cliente, booking=b, operacion="IMPORTACION", actor=self.carla)
        self.assertEqual(d.expira_en, termino)

    def test_sin_regla_la_decision_es_sin_exencion_y_no_se_entrega(self):
        cliente = Cliente.objects.create(codigo_sap="0100005", rut="77678901-K", nombre="Sin VIP")
        b = Booking.objects.create(codigo_booking="BK-5", cliente=cliente, creado_por=self.carla)
        d = S.emitir_decision(cliente=cliente, booking=b, operacion="IMPORTACION", actor=self.carla)
        self.assertEqual(d.resultado, Decision.Resultado.SIN_EXENCION)
        with self.assertRaises(S.ErrorAtencion):
            S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-5", clave_idempotencia=uuid.uuid4())

    def test_booking_de_otro_cliente_no_se_acepta(self):
        otro = Cliente.objects.create(codigo_sap="0100002", rut="77234567-0", nombre="Otro")
        with self.assertRaises(ValidationError):
            S.emitir_decision(cliente=otro, booking=self.booking, operacion="IMPORTACION", actor=self.carla)


class CP08CP09BloqueosTests(Base):
    def test_cp09_sin_poder_ni_aduanas_no_se_confirma(self):
        d = self.decision()
        S.guardar_preparacion(decision=d, operador=self.carla, representante_nombre="Juan Pérez",
                              representante_rut="12.345.678-5", pdi=ResultadoPDI.CON_OBSERVACION,
                              aduanas=ResultadoAduanas.NO_VERIFICADO, identificacion=pdf())
        with self.assertRaises(S.EntregaIncompleta) as ctx:
            S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-1", clave_idempotencia=uuid.uuid4())
        texto = str(ctx.exception)
        self.assertIn("poder notarial", texto)
        self.assertIn("PDI", texto)
        self.assertIn("aduanas", texto)
        self.assertFalse(Entrega.objects.exists())
        d.refresh_from_db()
        self.assertEqual(d.estado, Estado.VIGENTE)

    def test_cp09_sin_preparacion_ni_folio(self):
        d = self.decision()
        with self.assertRaises(S.EntregaIncompleta):
            S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="", clave_idempotencia=uuid.uuid4())

    def test_cp08_ejecutable_renombrado_se_rechaza(self):
        d = self.decision()
        falso = SimpleUploadedFile("poder.pdf", b"MZ\x90\x00 ejecutable", content_type="application/pdf")
        with self.assertRaises(ValidationError):
            S.guardar_preparacion(decision=d, operador=self.carla, poder=falso)

    def test_la_base_impide_una_entrega_con_pdi_observado(self):
        d = self.decision()
        prep = self.preparar_completo(d)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Entrega.objects.create(decision=d, operador=self.carla, folio_bl="X", representante_nombre="x",
                                   representante_rut="1-9", identificacion=prep.identificacion, poder=prep.poder,
                                   pdi=ResultadoPDI.CON_OBSERVACION, aduanas=ResultadoAduanas.SIN_HALLAZGO,
                                   clave_idempotencia=uuid.uuid4(), entregada_en=timezone.now())

    def test_otro_funcionario_no_puede_usar_mi_decision(self):
        d = self.decision()
        with self.assertRaises(S.ErrorAtencion):
            self.preparar_completo(d, operador=self.pedro)


class CP10CP32IdempotenciaTests(Base):
    def test_cp10_doble_confirmacion_con_la_misma_clave(self):
        d = self.decision()
        self.preparar_completo(d)
        clave = uuid.uuid4()
        e1, repetida1 = S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="bl-ej-001", clave_idempotencia=clave)
        e2, repetida2 = S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-EJ-001", clave_idempotencia=clave)
        self.assertEqual(e1.pk, e2.pk)
        self.assertEqual((repetida1, repetida2), (False, True))
        self.assertEqual(Entrega.objects.count(), 1)
        self.assertEqual(e1.folio_bl, "BL-EJ-001")
        self.assertEqual(OutboxEvento.objects.filter(tipo="ENTREGA_REGISTRADA").count(), 1)

    def test_cp10_segunda_clave_sobre_decision_ya_entregada(self):
        d = self.decision()
        self.preparar_completo(d)
        S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-1", clave_idempotencia=uuid.uuid4())
        with self.assertRaises(S.DecisionYaResuelta) as ctx:
            S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-1", clave_idempotencia=uuid.uuid4())
        self.assertIn("ya resuelta", str(ctx.exception))

    def test_cp10_folio_reutilizado_se_bloquea_y_alerta(self):
        d1 = self.decision()
        self.preparar_completo(d1)
        S.confirmar_entrega(decision_id=d1.pk, operador=self.carla, folio_bl="BL-EJ-001", clave_idempotencia=uuid.uuid4())
        d2 = self.decision(operador=self.pedro)
        self.preparar_completo(d2, operador=self.pedro)
        with self.assertRaises(S.FolioDuplicado):
            S.confirmar_entrega(decision_id=d2.pk, operador=self.pedro, folio_bl="BL-EJ-001", clave_idempotencia=uuid.uuid4())
        d2.refresh_from_db()
        self.assertEqual(d2.estado, Estado.VIGENTE)
        self.assertEqual(Entrega.objects.count(), 1)
        self.assertTrue(OutboxEvento.objects.filter(tipo="ALERTA_FOLIO_DUPLICADO").exists())


class CP11RechazoTests(Base):
    def test_cp11_rechazo_y_luego_no_se_entrega(self):
        d = self.decision()
        self.preparar_completo(d)
        with self.assertRaises(ValidationError):
            S.registrar_rechazo(decision_id=d.pk, operador=self.carla, motivo="OTRO", comentario="",
                                clave_idempotencia=uuid.uuid4())
        S.registrar_rechazo(decision_id=d.pk, operador=self.carla, motivo=Rechazo.Motivo.PODER_INSUFICIENTE,
                            comentario="", clave_idempotencia=uuid.uuid4())
        with self.assertRaises(S.DecisionYaResuelta):
            S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-1", clave_idempotencia=uuid.uuid4())
        d.refresh_from_db()
        self.assertEqual(d.estado, Estado.RECHAZADA)


class CP30AvisoEnCursoTests(Base):
    def test_cp30_segunda_ventanilla_ve_la_atencion_abierta(self):
        d_carla = self.decision(operador=self.carla)
        d_pedro = self.decision(operador=self.pedro)
        avisos = S.atenciones_en_curso(booking=self.booking, excluir=d_pedro)
        self.assertEqual(avisos, [d_carla])
        # Una vez resuelta, el aviso desaparece.
        S.registrar_rechazo(decision_id=d_carla.pk, operador=self.carla, motivo=Rechazo.Motivo.SIN_EXENCION,
                            comentario="", clave_idempotencia=uuid.uuid4())
        self.assertEqual(S.atenciones_en_curso(booking=self.booking, excluir=d_pedro), [])


class CP36RevocacionEnLaVentanaTests(Base):
    def test_cp36_revocacion_en_el_minuto_12(self):
        t0 = timezone.now() - timedelta(minutes=12)       # la consulta fue hace 12 minutos
        d = self.decision(ahora=t0)
        self.preparar_completo(d, ahora=t0)
        R.desactivar(regla=self.regla, base_numero=1, motivo="Finanzas revoca la exención",
                     solicitante_finanzas="Marta Pérez", autor=self.ana)   # minuto 12
        d.refresh_from_db()
        self.assertEqual(d.estado, Estado.SUPERADA)
        self.assertEqual(d.snapshot["version"], 1)        # lo que se respondió en el minuto 0 queda intacto
        self.assertIn("revocada por Finanzas", S.estado_para_pantalla(d)["aviso"])
        with self.assertRaises(S.DecisionSuperada):        # minuto 15
            S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-1",
                                clave_idempotencia=uuid.uuid4(), ahora=t0 + timedelta(minutes=15))
        self.assertFalse(Entrega.objects.exists())
        # El funcionario puede registrar el rechazo con el motivo correspondiente.
        rechazo, _ = S.registrar_rechazo(decision_id=d.pk, operador=self.carla,
                                         motivo=Rechazo.Motivo.EXENCION_REVOCADA, comentario="",
                                         clave_idempotencia=uuid.uuid4())
        self.assertEqual(rechazo.motivo, "EXENCION_REVOCADA")
        # Una nueva consulta ya responde sin exención.
        self.assertEqual(self.decision().resultado, Decision.Resultado.SIN_EXENCION)

    def test_entrega_confirmada_antes_de_la_revocacion_sigue_valida_y_queda_marcada(self):
        t0 = timezone.now() - timedelta(minutes=8)
        d = self.decision(ahora=t0)
        self.preparar_completo(d, ahora=t0)
        entrega, _ = S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-8",
                                         clave_idempotencia=uuid.uuid4(), ahora=t0)
        R.desactivar(regla=self.regla, base_numero=1, motivo="Revoca", solicitante_finanzas="Marta", autor=self.ana)
        entrega.refresh_from_db()
        d.refresh_from_db()
        self.assertEqual(d.estado, Estado.ENTREGADA)
        self.assertIsNotNone(entrega.revocada_despues_en)

    def test_adelantar_el_termino_a_antes_de_ahora_tambien_corta_la_ventana(self):
        d = self.decision()
        ahora = timezone.now()
        R.nueva_version(regla=self.regla, base_numero=1, autor=self.ana, datos=R.DatosVersion(
            inicio=ahora - timedelta(days=2), termino=ahora + timedelta(seconds=1), motivo="Se acorta",
            solicitante_finanzas="Marta"), activar_ahora=False)
        # La activación se hace cuando el nuevo término ya pasó: equivale a revocar.
        regla_v2 = self.regla.versiones.get(numero=2)
        regla_v2.termino = ahora - timedelta(seconds=1)
        regla_v2.inicio = ahora - timedelta(days=2)
        regla_v2.save()
        from reglas.servicios import _publicar
        with transaction.atomic():
            _publicar(self.regla, regla_v2, self.ana)
        d.refresh_from_db()
        self.assertEqual(d.estado, Estado.SUPERADA)


class PantallasAtencionTests(Base):
    def test_flujo_completo_por_pantalla_y_doble_envio(self):
        self.client.force_login(self.carla.usuario_local)
        r = self.client.get(reverse("atencion:consulta"), {"q": "BK-1001"})
        self.assertContains(r, "Consultar exención")
        r = self.client.post(reverse("atencion:emitir"), {"cliente_id": self.cliente.pk, "booking": "BK-1001",
                                                         "operacion": "EXPORTACION"})
        d = Decision.objects.get()
        self.assertRedirects(r, reverse("atencion:atencion", args=[d.pk]))
        self.assertContains(self.client.get(r["Location"]), "Liberado: exento de pago")
        self.client.post(reverse("atencion:preparar", args=[d.pk]), {
            "representante_nombre": "Juan Pérez", "representante_rut": "12.345.678-5",
            "pdi": "SIN_OBSERVACION", "aduanas": "SIN_HALLAZGO",
            "identificacion": pdf("cedula.pdf"), "poder": pdf("poder.pdf")})
        clave = str(uuid.uuid4())
        r1 = self.client.post(reverse("atencion:confirmar", args=[d.pk]), {"clave": clave, "folio_bl": "BL-77"}, follow=True)
        self.assertContains(r1, "Entrega registrada")
        r2 = self.client.post(reverse("atencion:confirmar", args=[d.pk]), {"clave": clave, "folio_bl": "BL-77"}, follow=True)
        self.assertContains(r2, "No se duplicó")
        self.assertEqual(Entrega.objects.count(), 1)
        self.assertEqual(self.client.get(reverse("atencion:estado", args=[d.pk])).json()["estado"], "ENTREGADA")

    def test_documentacion_no_atiende_en_ventanilla(self):
        self.client.force_login(self.ana.usuario_local)
        self.assertEqual(self.client.get(reverse("atencion:consulta")).status_code, 403)


# --- Concurrencia real: dos ventanillas al mismo tiempo (solo PostgreSQL) -------------------------

def en_paralelo(*funciones):
    barrera = threading.Barrier(len(funciones))
    resultados = [None] * len(funciones)

    def correr(i, f):
        try:
            barrera.wait()
            resultados[i] = ("ok", f())
        except Exception as e:  # noqa: BLE001 - se reporta el tipo
            resultados[i] = ("error", e)
        finally:
            connection.close()

    hilos = [threading.Thread(target=correr, args=(i, f)) for i, f in enumerate(funciones)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    return resultados


@unittest.skipUnless(connection.vendor == "postgresql", "Requiere PostgreSQL: SQLite no ejecuta escrituras en paralelo.")
class CP31DosVentanillasEnParaleloTests(AlmacenTemporal, TransactionTestCase):
    def setUp(self):
        self.ana = referencia("doc.ana", P.DOCUMENTACION)
        self.carla = referencia("vent.carla", P.VENTANILLA)
        self.pedro = referencia("vent.pedro", P.VENTANILLA)
        self.cliente = Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="Exportadora Andes")
        self.booking = Booking.objects.create(codigo_booking="BK-1001", cliente=self.cliente, creado_por=self.carla)
        self.regla = regla_activa(self.cliente, self.ana)

    def _preparada(self, operador):
        d = S.emitir_decision(cliente=self.cliente, booking=self.booking, operacion="EXPORTACION", actor=operador)
        S.guardar_preparacion(decision=d, operador=operador, representante_nombre="Juan Pérez",
                              representante_rut="12.345.678-5", pdi=ResultadoPDI.SIN_OBSERVACION,
                              aduanas=ResultadoAduanas.SIN_HALLAZGO, identificacion=pdf(), poder=pdf())
        return d

    def test_cp31_misma_decision_confirmada_dos_veces_a_la_vez(self):
        d = self._preparada(self.carla)
        r = en_paralelo(
            lambda: S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-1", clave_idempotencia=uuid.uuid4()),
            lambda: S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-1", clave_idempotencia=uuid.uuid4()),
        )
        tipos = sorted(estado if estado == "ok" else type(v).__name__ for estado, v in r)
        self.assertEqual(tipos, ["DecisionYaResuelta", "ok"])
        self.assertEqual(Entrega.objects.count(), 1)

    def test_cp31_dos_ventanillas_mismo_bl_mismo_folio(self):
        d1, d2 = self._preparada(self.carla), self._preparada(self.pedro)
        r = en_paralelo(
            lambda: S.confirmar_entrega(decision_id=d1.pk, operador=self.carla, folio_bl="BL-55", clave_idempotencia=uuid.uuid4()),
            lambda: S.confirmar_entrega(decision_id=d2.pk, operador=self.pedro, folio_bl="BL-55", clave_idempotencia=uuid.uuid4()),
        )
        tipos = sorted(estado if estado == "ok" else type(v).__name__ for estado, v in r)
        self.assertEqual(tipos, ["FolioDuplicado", "ok"])
        self.assertEqual(Entrega.objects.filter(folio_bl="BL-55").count(), 1)

    def test_cp31_entrega_y_rechazo_a_la_vez(self):
        d = self._preparada(self.carla)
        r = en_paralelo(
            lambda: S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-2", clave_idempotencia=uuid.uuid4()),
            lambda: S.registrar_rechazo(decision_id=d.pk, operador=self.carla, motivo="PODER_INSUFICIENTE",
                                        comentario="", clave_idempotencia=uuid.uuid4()),
        )
        self.assertEqual(sum(1 for estado, _ in r if estado == "ok"), 1)
        self.assertEqual(Entrega.objects.count() + Rechazo.objects.count(), 1)

    def test_cp36_revocacion_y_confirmacion_en_el_mismo_instante(self):
        d = self._preparada(self.carla)
        en_paralelo(
            lambda: S.confirmar_entrega(decision_id=d.pk, operador=self.carla, folio_bl="BL-3", clave_idempotencia=uuid.uuid4()),
            lambda: R.desactivar(regla=self.regla, base_numero=1, motivo="Revoca", solicitante_finanzas="M", autor=self.ana),
        )
        d.refresh_from_db()
        if d.estado == Estado.ENTREGADA:     # ganó la confirmación: entrega válida y marcada
            self.assertIsNotNone(Entrega.objects.get().revocada_despues_en)
        else:                                # ganó la revocación: no hay entrega
            self.assertEqual(d.estado, Estado.SUPERADA)
            self.assertFalse(Entrega.objects.exists())
