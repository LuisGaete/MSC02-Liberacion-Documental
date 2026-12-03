"""
Pruebas de reglas de exención.

CP-02 (RF01): regla con cliente que reserva, alcance, motivo y vigencia, activada con autor.
CP-03 (RF02): sin solicitante o sin respaldo de Finanzas no se activa y no exime.
CP-04 (RF03): dos analistas editan la misma versión; el segundo recibe conflicto.
CP-05 (RF04): sin exención antes del inicio y desde el término; con exención dentro.
"""
from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from auditoria.models import OutboxEvento
from clientes.models import Cliente
from identidad import perfiles as P
from pruebas_utiles import AlmacenTemporal, crear_usuario, pdf, referencia
from reglas import servicios
from reglas.models import Alcance, Regla, ReglaVersion

Estado = ReglaVersion.Estado
CHILE = timezone.get_default_timezone()


def hora(dia_offset=0, h=10, m=0):
    base = timezone.localtime().replace(hour=h, minute=m, second=0, microsecond=0)
    return base + timedelta(days=dia_offset)


def datos(inicio=None, termino=None, solicitante="Marta Pérez (Finanzas)", respaldo=True, motivo="Cliente estratégico"):
    return servicios.DatosVersion(
        inicio=inicio or timezone.now() - timedelta(hours=1),
        termino=termino or timezone.now() + timedelta(days=30),
        motivo=motivo, solicitante_finanzas=solicitante,
        respaldo_archivo=pdf() if respaldo else None,
    )


class BaseReglas(AlmacenTemporal, TestCase):
    def setUp(self):
        self.ana = referencia("doc.ana")
        self.bruno = referencia("doc.bruno")
        self.cliente = Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="Exportadora Andes")


class CP02CrearYActivarTests(BaseReglas):
    def test_cp02_regla_activa_con_autor_y_cliente_que_reserva(self):
        regla = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.EXPORTACION,
                                      datos=datos(), autor=self.ana, activar=True)
        v = regla.version_actual
        self.assertEqual(v.numero, 1)
        self.assertEqual(v.estado, Estado.ACTIVA)
        self.assertEqual(v.autor, self.ana)
        self.assertEqual(regla.cliente, self.cliente)
        self.assertIsNotNone(v.respaldo.hash_sha256)
        self.assertEqual(servicios.version_vigente(self.cliente, Alcance.EXPORTACION), v)
        # Una exención de exportación no exime una importación.
        self.assertIsNone(servicios.version_vigente(self.cliente, Alcance.IMPORTACION))
        tipos = list(OutboxEvento.objects.filter(agregado_id=str(regla.pk)).values_list("tipo", flat=True))
        self.assertCountEqual(tipos, ["REGLA_CREADA", "REGLA_ACTIVADA"])

    def test_alcance_ambas_cubre_importacion_y_exportacion(self):
        servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=datos(), autor=self.ana, activar=True)
        self.assertIsNotNone(servicios.version_vigente(self.cliente, Alcance.IMPORTACION))
        self.assertIsNotNone(servicios.version_vigente(self.cliente, Alcance.EXPORTACION))


class CP03SinRespaldoTests(BaseReglas):
    def _borrador(self, **kw):
        return servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=datos(**kw), autor=self.ana)

    def test_cp03_sin_solicitante_no_se_activa(self):
        regla = self._borrador(solicitante="")
        with self.assertRaises(ValidationError) as ctx:
            servicios.activar(regla=regla, base_numero=1, autor=self.ana)
        self.assertIn("solicitante_finanzas", ctx.exception.message_dict)
        self.assertEqual(regla.version_actual.estado, Estado.BORRADOR)
        self.assertIsNone(servicios.version_vigente(self.cliente, Alcance.IMPORTACION))

    def test_cp03_sin_respaldo_no_se_activa(self):
        regla = self._borrador(respaldo=False)
        with self.assertRaises(ValidationError) as ctx:
            servicios.activar(regla=regla, base_numero=1, autor=self.ana)
        self.assertIn("respaldo", ctx.exception.message_dict)
        self.assertEqual(regla.version_actual.estado, Estado.BORRADOR)
        self.assertIsNone(servicios.version_vigente(self.cliente, Alcance.IMPORTACION))
        self.assertFalse(OutboxEvento.objects.filter(tipo="REGLA_ACTIVADA").exists())

    def test_la_base_de_datos_tambien_impide_activa_sin_respaldo(self):
        """Segunda barrera: aunque el código fallara, la restricción CHECK lo impide."""
        regla = self._borrador(respaldo=False)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReglaVersion.objects.filter(regla=regla).update(estado=Estado.ACTIVA)

    def test_pantalla_muestra_que_sigue_en_borrador(self):
        self.client.force_login(self.ana.usuario_local)
        r = self.client.post(reverse("reglas:crear"), {
            "codigo_sap": "0100001", "alcance": Alcance.AMBAS,
            "inicio": hora(-1).strftime("%Y-%m-%dT%H:%M"), "termino": hora(30).strftime("%Y-%m-%dT%H:%M"),
            "motivo": "Cliente estratégico", "solicitante_finanzas": "Marta", "accion": "activar",
        }, follow=True)
        self.assertContains(r, "Falta el respaldo de Finanzas")
        self.assertContains(r, "sigue en borrador")

    def test_respaldo_que_no_es_pdf_real_se_rechaza(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        falso = SimpleUploadedFile("respaldo.pdf", b"MZ\x90\x00ejecutable", content_type="application/pdf")
        d = datos(respaldo=False)
        d.respaldo_archivo = falso
        with self.assertRaises(ValidationError):
            servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=d, autor=self.ana)
        self.assertEqual(Regla.objects.count(), 0)


class CP04ConcurrenciaTests(BaseReglas):
    def test_cp04_segundo_analista_recibe_conflicto_y_nada_se_sobrescribe(self):
        regla = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=datos(), autor=self.ana, activar=True)
        # Ana y Bruno abren la versión 1 al mismo tiempo (ambos ven base_numero=1).
        servicios.nueva_version(regla=regla, base_numero=1, autor=self.ana,
                                datos=datos(motivo="Ana extiende vigencia", termino=timezone.now() + timedelta(days=60)))
        with self.assertRaises(servicios.ConflictoVersion) as ctx:
            servicios.nueva_version(regla=regla, base_numero=1, autor=self.bruno,
                                    datos=datos(motivo="Bruno cambia motivo"))
        self.assertEqual(ctx.exception.numero_actual, 2)

        versiones = {v.numero: v for v in regla.versiones.all()}
        self.assertEqual(set(versiones), {1, 2})
        self.assertEqual(versiones[1].motivo, "Cliente estratégico")  # v1 intacta
        self.assertEqual(versiones[1].estado, Estado.REEMPLAZADA)
        self.assertEqual(versiones[2].motivo, "Ana extiende vigencia")
        self.assertEqual(versiones[2].estado, Estado.ACTIVA)
        self.assertFalse(regla.versiones.filter(motivo="Bruno cambia motivo").exists())

    def test_la_base_impide_dos_versiones_con_el_mismo_numero(self):
        regla = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=datos(), autor=self.ana)
        v1 = regla.version_actual
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReglaVersion.objects.create(regla=regla, numero=1, inicio=v1.inicio, termino=v1.termino,
                                        motivo="duplicada", autor=self.bruno)

    def test_conflicto_en_pantalla(self):
        regla = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=datos(), autor=self.ana, activar=True)
        servicios.nueva_version(regla=regla, base_numero=1, autor=self.ana, datos=datos(motivo="Ana"))
        self.client.force_login(self.bruno.usuario_local)
        r = self.client.post(reverse("reglas:nueva_version", args=[regla.pk]), {
            "base_numero": 1, "inicio": hora(-1).strftime("%Y-%m-%dT%H:%M"),
            "termino": hora(20).strftime("%Y-%m-%dT%H:%M"), "motivo": "Bruno", "solicitante_finanzas": "Marta",
            "accion": "activar",
        }, follow=True)
        self.assertContains(r, "Otro usuario guardó la versión 2")


class CP05VigenciaTests(BaseReglas):
    def test_cp05_bordes_de_vigencia(self):
        inicio = timezone.make_aware(datetime(2030, 3, 1, 10, 0), CHILE)
        termino = timezone.make_aware(datetime(2030, 3, 1, 11, 0), CHILE)
        servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, autor=self.ana, activar=True,
                              datos=datos(inicio=inicio, termino=termino))
        op = Alcance.IMPORTACION
        self.assertIsNone(servicios.version_vigente(self.cliente, op, inicio - timedelta(minutes=1)))   # 09:59
        self.assertIsNotNone(servicios.version_vigente(self.cliente, op, inicio))                     # 10:00
        self.assertIsNotNone(servicios.version_vigente(self.cliente, op, termino - timedelta(seconds=1)))
        self.assertIsNone(servicios.version_vigente(self.cliente, op, termino))                       # 11:00
        # La versión histórica permanece.
        self.assertEqual(ReglaVersion.objects.count(), 1)

    def test_no_se_activa_una_regla_ya_vencida(self):
        regla = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, autor=self.ana,
                                      datos=datos(inicio=hora(-10), termino=hora(-5)))
        with self.assertRaises(ValidationError):
            servicios.activar(regla=regla, base_numero=1, autor=self.ana)

    def test_termino_debe_ser_posterior_al_inicio(self):
        with self.assertRaises(ValidationError):
            servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, autor=self.ana,
                                  datos=datos(inicio=hora(2), termino=hora(1)))


class SolapamientoYDesactivacionTests(BaseReglas):
    def test_no_se_permiten_dos_exenciones_activas_solapadas(self):
        servicios.crear_regla(cliente=self.cliente, alcance=Alcance.IMPORTACION, datos=datos(), autor=self.ana, activar=True)
        otra = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=datos(), autor=self.ana)
        with self.assertRaises(ValidationError) as ctx:
            servicios.activar(regla=otra, base_numero=1, autor=self.ana)
        self.assertIn("Se solapa", str(ctx.exception))

    def test_alcances_distintos_no_se_solapan(self):
        servicios.crear_regla(cliente=self.cliente, alcance=Alcance.IMPORTACION, datos=datos(), autor=self.ana, activar=True)
        otra = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.EXPORTACION, datos=datos(), autor=self.ana)
        servicios.activar(regla=otra, base_numero=1, autor=self.ana)

    def test_desactivar_crea_version_y_deja_de_eximir(self):
        regla = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=datos(), autor=self.ana, activar=True)
        v = servicios.desactivar(regla=regla, base_numero=1, motivo="Finanzas revoca la exención",
                                 solicitante_finanzas="Marta Pérez", autor=self.bruno)
        self.assertEqual(v.numero, 2)
        self.assertEqual(v.estado, Estado.DESACTIVADA)
        self.assertEqual(regla.versiones.get(numero=1).estado, Estado.REEMPLAZADA)
        self.assertIsNone(servicios.version_vigente(self.cliente, Alcance.IMPORTACION))
        self.assertTrue(OutboxEvento.objects.filter(tipo="REGLA_DESACTIVADA", actor="doc.bruno").exists())

    def test_version_publicada_no_se_edita(self):
        regla = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=datos(), autor=self.ana, activar=True)
        with self.assertRaises(ValidationError):
            servicios.editar_borrador(regla=regla, base_numero=1, datos=datos(motivo="cambio"), autor=self.ana)


class PermisosTests(BaseReglas):
    def test_ventanilla_no_ve_ni_crea_reglas(self):
        self.client.force_login(crear_usuario("vent", P.VENTANILLA))
        self.assertEqual(self.client.get(reverse("reglas:lista")).status_code, 403)
        self.assertEqual(self.client.get(reverse("reglas:crear")).status_code, 403)

    def test_consulta_ve_pero_no_crea(self):
        self.client.force_login(crear_usuario("cons", P.CONSULTA))
        self.assertEqual(self.client.get(reverse("reglas:lista")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reglas:crear")).status_code, 403)

    def test_sin_sesion_redirige_al_ingreso(self):
        r = self.client.get(reverse("reglas:lista"))
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("identidad:login"), r["Location"])

    def test_usuario_sin_perfil_no_accede(self):
        self.client.force_login(crear_usuario("nadie", None))
        self.assertEqual(self.client.get(reverse("reglas:lista")).status_code, 403)


class EvidenciaTests(BaseReglas):
    def test_descarga_de_respaldo_queda_registrada(self):
        regla = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=datos(), autor=self.ana, activar=True)
        evidencia = regla.version_actual.respaldo
        self.client.force_login(crear_usuario("cons", P.CONSULTA))
        r = self.client.get(reverse("evidencias:descargar", args=[evidencia.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(OutboxEvento.objects.filter(tipo="EVIDENCIA_VISUALIZADA", actor="cons").exists())

    def test_ventanilla_no_descarga_respaldos_de_finanzas(self):
        regla = servicios.crear_regla(cliente=self.cliente, alcance=Alcance.AMBAS, datos=datos(), autor=self.ana, activar=True)
        self.client.force_login(crear_usuario("vent", P.VENTANILLA))
        r = self.client.get(reverse("evidencias:descargar", args=[regla.version_actual.respaldo.pk]))
        self.assertEqual(r.status_code, 403)


# --- Concurrencia real (solo PostgreSQL) -----------------------------------------
import threading
import unittest

from django.db import connection
from django.test import TransactionTestCase


@unittest.skipUnless(connection.vendor == "postgresql", "Requiere PostgreSQL: SQLite no ejecuta escrituras en paralelo.")
class CP04DosHilosEnParaleloTests(AlmacenTemporal, TransactionTestCase):
    """
    Dos analistas guardan EXACTAMENTE al mismo tiempo sobre la versión 1.
    Una barrera hace que ambos hilos lleguen juntos a la base de datos.
    Resultado esperado: una sola versión 2 y un conflicto, nunca dos versiones 2.
    """

    def test_cp04_en_paralelo_solo_uno_gana(self):
        ana, bruno = referencia("doc.ana"), referencia("doc.bruno")
        cliente = Cliente.objects.create(codigo_sap="0100001", rut="76123456-0", nombre="Exportadora Andes")
        regla = servicios.crear_regla(cliente=cliente, alcance=Alcance.AMBAS, datos=datos(), autor=ana, activar=True)

        barrera = threading.Barrier(2)
        resultados = []

        def guardar(autor, motivo):
            try:
                barrera.wait()
                servicios.nueva_version(regla=regla, base_numero=1, autor=autor, datos=datos(motivo=motivo))
                resultados.append("ok")
            except servicios.ConflictoVersion:
                resultados.append("conflicto")
            finally:
                connection.close()

        hilos = [threading.Thread(target=guardar, args=(ana, "Ana")),
                 threading.Thread(target=guardar, args=(bruno, "Bruno"))]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()

        self.assertCountEqual(resultados, ["ok", "conflicto"])
        self.assertEqual(regla.versiones.filter(numero=2).count(), 1)
        self.assertEqual(regla.versiones.filter(estado=Estado.ACTIVA).count(), 1)


class PaginaDeErrorTests(TestCase):
    """Defecto D-01: el 403 se mostraba como texto plano sin explicación."""

    def test_403_explica_y_no_cambia_datos(self):
        crear_usuario("vent.zoe", P.VENTANILLA)
        self.client.login(username="vent.zoe", password="clave-de-prueba")
        r = self.client.get(reverse("reglas:lista"))
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "No tiene permiso para esta acción", status_code=403)
        self.assertContains(r, "no cambió ningún dato", status_code=403)
