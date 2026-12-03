"""Pruebas del almacén de evidencias (CP-08, S-03)."""
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from evidencias.almacen import guardar_evidencia
from evidencias.models import Evidencia
from pruebas_utiles import AlmacenTemporal, referencia


class CP08ArchivosTests(AlmacenTemporal, TestCase):
    def setUp(self):
        self.ana = referencia("vent.ana")

    def test_cp08_pdf_mayor_a_10_mb_se_rechaza(self):
        grande = SimpleUploadedFile("grande.pdf", b"%PDF-1.4\n" + b"0" * (10 * 1024 * 1024))
        with self.assertRaisesMessage(ValidationError, "10 MB"):
            guardar_evidencia(grande, tipo=Evidencia.Tipo.IDENTIFICACION, subida_por=self.ana)
        self.assertEqual(Evidencia.objects.count(), 0)

    def test_archivo_vacio_se_rechaza(self):
        with self.assertRaises(ValidationError):
            guardar_evidencia(SimpleUploadedFile("v.pdf", b""), tipo=Evidencia.Tipo.IDENTIFICACION,
                              subida_por=self.ana)

    def test_pdf_valido_queda_con_hash(self):
        ev = guardar_evidencia(SimpleUploadedFile("c.pdf", b"%PDF-1.4\nok\n%%EOF"),
                               tipo=Evidencia.Tipo.IDENTIFICACION, subida_por=self.ana)
        self.assertEqual(len(ev.hash_sha256), 64)
