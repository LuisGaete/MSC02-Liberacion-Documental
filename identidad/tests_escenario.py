"""El escenario de prueba deja el sistema listo para los casos del plan, sin romper CP-01."""

from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from atencion.models import Decision, Entrega
from clientes.importacion import analizar
from clientes.models import Cliente
from pruebas_utiles import AlmacenTemporal
from reglas.models import ReglaVersion
from reglas.servicios import version_vigente


class EscenarioPruebaTests(AlmacenTemporal, TestCase):
    def setUp(self):
        call_command("cargar_demo", clave="clave-de-prueba-escenario", stdout=StringIO())

    def test_carga_clientes_reglas_y_una_entrega(self):
        self.assertEqual(Cliente.objects.filter(codigo_sap__startswith="02000").count(), 4)
        estados = dict(ReglaVersion.objects.values_list("regla__cliente__codigo_sap", "estado"))
        self.assertEqual(estados, {"0200001": "ACTIVA", "0200002": "BORRADOR", "0200004": "ACTIVA"})
        entrega = Entrega.objects.get(folio_bl="BL-SEM-0001")
        self.assertEqual(entrega.operador.subject_rbac, "vent.pedro")
        self.assertEqual(entrega.decision.estado, Decision.Estado.ENTREGADA)

    def test_exencion_vigente_segun_alcance(self):
        andes = Cliente.objects.get(codigo_sap="0200001")
        elqui = Cliente.objects.get(codigo_sap="0200004")
        bio_bio = Cliente.objects.get(codigo_sap="0200003")
        self.assertIsNotNone(version_vigente(andes, "IMPORTACION"))
        self.assertIsNotNone(version_vigente(elqui, "EXPORTACION"))
        self.assertIsNone(version_vigente(elqui, "IMPORTACION"))
        self.assertIsNone(version_vigente(bio_bio, "EXPORTACION"))

    def test_repetir_no_duplica(self):
        salida = StringIO()
        call_command("cargar_escenario", stdout=salida)
        self.assertIn("ya estaba cargado", salida.getvalue())
        self.assertEqual(Cliente.objects.count(), 4)
        self.assertEqual(Entrega.objects.count(), 1)

    def test_cp01_sigue_mostrando_8_clientes_nuevos(self):
        from django.conf import settings
        resultado = analizar(settings.BASE_DIR / "datos_demo" / "clientes_demo.xlsx")
        self.assertEqual(len(resultado.nuevas), 8)
        self.assertEqual(len(resultado.rechazadas), 2)
