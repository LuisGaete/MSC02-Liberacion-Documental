"""Utilidades compartidas por las pruebas automatizadas."""
import io
import shutil
import tempfile

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from identidad import perfiles as P
from identidad.models import UsuarioReferencia

PDF = b"%PDF-1.4\n% documento ficticio de prueba\n%%EOF\n"


def crear_usuario(username: str, perfil: str | None) -> User:
    usuario = User.objects.create_user(username, password="clave-de-prueba")
    if perfil:
        grupo, _ = Group.objects.get_or_create(name=perfil)
        usuario.groups.add(grupo)
    return usuario


def referencia(username: str, perfil: str = P.DOCUMENTACION) -> UsuarioReferencia:
    return UsuarioReferencia.de(crear_usuario(username, perfil))


def pdf(nombre: str = "respaldo.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(nombre, PDF, content_type="application/pdf")


def excel(filas: list[list], encabezados=("Nombre", "RUT", "Código SAP", "VIP")) -> io.BytesIO:
    from openpyxl import Workbook

    libro = Workbook()
    hoja = libro.active
    hoja.append(list(encabezados))
    for fila in filas:
        hoja.append(fila)
    for celda in hoja["C"]:
        celda.number_format = "@"
    buffer = io.BytesIO()
    libro.save(buffer)
    buffer.seek(0)
    buffer.name = "clientes.xlsx"
    return buffer


class AlmacenTemporal:
    """Mezcla para pruebas: usa una carpeta temporal como almacén privado."""

    @classmethod
    def setUpClass(cls):
        cls._carpeta = tempfile.mkdtemp(prefix="msc02-pruebas-")
        cls._override = override_settings(ALMACEN_PRIVADO=__import__("pathlib").Path(cls._carpeta))
        cls._override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._override.disable()
        shutil.rmtree(cls._carpeta, ignore_errors=True)
