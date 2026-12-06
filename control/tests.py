"""
Pruebas del control posterior (HU-08).

CP-14 imputación lógica y gestión externa · CP-15 segregación por identidad ·
CP-16 plazo de un año calendario, límite incluido.
"""
import uuid
from datetime import datetime, timedelta

from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from atencion import servicios as A
from atencion.models import Decision, Entrega, ResultadoAduanas, ResultadoPDI
from auditoria.models import OutboxEvento
from clientes.models import Booking, Cliente
from control import servicios as C
from control.models import Imputacion
from identidad import perfiles as P
from pruebas_utiles import AlmacenTemporal, pdf, referencia
from reglas import servicios as R
from reglas.models import Alcance

CHILE = timezone.get_default_timezone()


class Base(AlmacenTemporal, TestCase):
    def setUp(self):
        self.ana = referencia("doc.ana", P.DOCUMENTACION)
        self.carla = referencia("vent.carla", P.VENTANILLA)
        self.elena = referencia("fin.elena", P.CONTROL_POSTERIOR)
        self.cliente = Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="Exportadora Andes")
        self.booking = Booking.objects.create(codigo_booking="BK-1", cliente=self.cliente, creado_por=self.carla)
        R.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, autor=self.ana, activar=True,
                      datos=R.DatosVersion(inicio=timezone.now() - timedelta(days=1500),
                                           termino=timezone.now() + timedelta(days=30), motivo="VIP",
                                           solicitante_finanzas="Marta", respaldo_archivo=pdf()))

    def entrega(self, operador=None, cuando=None, folio="BL-1"):
        operador = operador or self.carla
        d = A.emitir_decision(cliente=self.cliente, booking=self.booking, operacion="EXPORTACION",
                              actor=operador, ahora=cuando)
        A.guardar_preparacion(decision=d, operador=operador, representante_nombre="Juan",
                              representante_rut="12.345.678-5", pdi=ResultadoPDI.SIN_OBSERVACION,
                              aduanas=ResultadoAduanas.SIN_HALLAZGO, identificacion=pdf(), poder=pdf(), ahora=cuando)
        e, _ = A.confirmar_entrega(decision_id=d.pk, operador=operador, folio_bl=folio,
                                   clave_idempotencia=uuid.uuid4(), ahora=cuando)
        return e


class CP14ImputacionTests(Base):
    def test_cp14_imputacion_logica_y_gestion_externa(self):
        e = self.entrega(cuando=timezone.now() - timedelta(days=90))
        imp = C.imputar(entrega_id=e.pk, autor=self.elena, motivo="Cliente no calificaba", comentario="Revisión mensual")
        self.assertEqual(imp.gestion_externa, Imputacion.Gestion.PENDIENTE)
        # La decisión y la entrega originales no cambian.
        e.refresh_from_db()
        self.assertEqual(e.decision.estado, Decision.Estado.ENTREGADA)
        self.assertEqual(Entrega.objects.count(), 1)
        with self.assertRaises(Exception):
            C.confirmar_gestion_externa(imputacion=imp, referencia="", constancia=pdf(), autor=self.elena)
        C.confirmar_gestion_externa(imputacion=imp, referencia="MSCLINK-778899", constancia=pdf("constancia.pdf"),
                                    autor=self.elena)
        imp.refresh_from_db()
        self.assertEqual(imp.gestion_externa, Imputacion.Gestion.CONFIRMADA)
        self.assertTrue(OutboxEvento.objects.filter(tipo="ENTREGA_IMPUTADA").exists())
        self.assertTrue(OutboxEvento.objects.filter(tipo="GESTION_EXTERNA_CONFIRMADA").exists())

    def test_no_se_imputa_dos_veces(self):
        e = self.entrega()
        C.imputar(entrega_id=e.pk, autor=self.elena, motivo="x")
        with self.assertRaises(C.ErrorImputacion):
            C.imputar(entrega_id=e.pk, autor=referencia("fin.otro", P.CONTROL_POSTERIOR), motivo="y")

    def test_la_base_exige_constancia_para_confirmar(self):
        e = self.entrega()
        imp = C.imputar(entrega_id=e.pk, autor=self.elena, motivo="x")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Imputacion.objects.filter(pk=imp.pk).update(gestion_externa="CONFIRMADA")


class CP15SegregacionTests(Base):
    def test_cp15_autor_con_ambos_perfiles_no_puede_imputar_su_entrega(self):
        self.carla.usuario_local.groups.add(Group.objects.get_or_create(name=P.CONTROL_POSTERIOR)[0])
        e = self.entrega(operador=self.carla)
        with self.assertRaises(C.ErrorImputacion) as ctx:
            C.imputar(entrega_id=e.pk, autor=self.carla, motivo="autoimputación")
        self.assertIn("segregación", str(ctx.exception))
        C.imputar(entrega_id=e.pk, autor=self.elena, motivo="revisión")   # otro usuario sí puede

    def test_pantalla_bloquea_y_ventanilla_no_entra(self):
        e = self.entrega()
        self.client.force_login(self.carla.usuario_local)
        self.assertEqual(self.client.get(reverse("control:lista")).status_code, 403)
        self.client.force_login(self.elena.usuario_local)
        r = self.client.post(reverse("control:imputar", args=[e.pk]), {"motivo": "No calificaba"}, follow=True)
        self.assertContains(r, "Entrega imputada")
        self.assertContains(r, "Pendiente en el sistema externo")


class CP16PlazoTests(Base):
    def test_cp16_un_anio_calendario_limite_incluido(self):
        entregada = timezone.make_aware(datetime(2025, 3, 10, 15, 30), CHILE)
        e = self.entrega(cuando=entregada)
        limite_ok = timezone.make_aware(datetime(2026, 3, 10, 23, 59), CHILE)
        vencido = timezone.make_aware(datetime(2026, 3, 11, 0, 0), CHILE)
        self.assertEqual(C.puede_imputar(e, self.elena, limite_ok), "")
        self.assertIn("venció", C.puede_imputar(e, self.elena, vencido))
        with self.assertRaises(C.ErrorImputacion):
            C.imputar(entrega_id=e.pk, autor=self.elena, motivo="tarde", ahora=vencido)
        C.imputar(entrega_id=e.pk, autor=self.elena, motivo="a tiempo", ahora=limite_ok)

    def test_29_de_febrero_y_no_365_dias(self):
        from datetime import date
        bisiesto = timezone.make_aware(datetime(2028, 2, 29, 12, 0), CHILE)
        self.assertEqual(C.fecha_limite(bisiesto), date(2029, 2, 28))
        # 2028 es bisiesto: un año calendario desde el 01-03-2027 es el 01-03-2028 (366 días después).
        self.assertEqual(C.fecha_limite(timezone.make_aware(datetime(2027, 3, 1, 9, 0), CHILE)), date(2028, 3, 1))


class EvidenciasAccesoTests(Base):
    def test_control_posterior_ve_cedula_y_consulta_no(self):
        e = self.entrega()
        self.client.force_login(self.elena.usuario_local)
        self.assertEqual(self.client.get(reverse("evidencias:descargar", args=[e.identificacion.pk])).status_code, 200)
        self.client.force_login(referencia("cons.diego", P.CONSULTA).usuario_local)
        self.assertEqual(self.client.get(reverse("evidencias:descargar", args=[e.identificacion.pk])).status_code, 403)

    def test_ventanilla_ve_solo_su_atencion(self):
        e = self.entrega(operador=self.carla)
        self.client.force_login(self.carla.usuario_local)
        self.assertEqual(self.client.get(reverse("evidencias:descargar", args=[e.poder.pk])).status_code, 200)
        self.client.force_login(referencia("vent.pedro", P.VENTANILLA).usuario_local)
        self.assertEqual(self.client.get(reverse("evidencias:descargar", args=[e.poder.pk])).status_code, 403)
