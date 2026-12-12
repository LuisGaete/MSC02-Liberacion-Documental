"""
Carga datos ficticios para la demo y las pruebas manuales.

    python manage.py cargar_demo

Crea:
- los cuatro perfiles de MSC-01 como grupos del simulador,
- usuarios de demo (contraseña común: msc02demo),
- datos_demo/clientes_demo.xlsx: 10 filas, 1 con RUT inválido y 1 sin SAP (CP-01),
- datos_demo/respaldo_finanzas_demo.pdf: respaldo ficticio para activar reglas,
- datos_demo/ejecutable_renombrado.pdf: archivo falso para probar el rechazo,
- una estación de contingencia inscrita (token en datos_demo/token_estacion_demo.txt),
- el escenario de prueba de `cargar_escenario` (clientes 0200001-0200004, reglas, bookings y una
  entrega), para ejecutar los casos del plan sin preparación. Use --sin-escenario para omitirlo.

Todos los datos son ficticios (condición transversal del curso).
"""
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand

from clientes.rut import digito_verificador
from identidad import perfiles as P
from identidad.models import UsuarioReferencia

CONTRASENA_DEMO = "msc02demo"

USUARIOS = [
    ("doc.ana", "Ana", "Rojas", P.DOCUMENTACION),
    ("doc.bruno", "Bruno", "Soto", P.DOCUMENTACION),
    ("vent.carla", "Carla", "Muñoz", P.VENTANILLA),
    ("vent.pedro", "Pedro", "Lagos", P.VENTANILLA),
    ("cons.diego", "Diego", "Fuentes", P.CONSULTA),
    ("fin.elena", "Elena", "Vidal", P.CONTROL_POSTERIOR),
]

PDF_MINIMO = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R"
    b"/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
    b"4 0 obj<</Length 92>>stream\nBT /F1 14 Tf 60 780 Td (Solicitud de exencion de pago - Finanzas - DOCUMENTO FICTICIO) Tj ET\n"
    b"endstream endobj\n5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF\n"
)


def rut_valido(cuerpo: int) -> str:
    return f"{cuerpo:,}".replace(",", ".") + "-" + digito_verificador(cuerpo)


class Command(BaseCommand):
    help = "Crea perfiles, usuarios y archivos de demo con datos ficticios."

    def add_arguments(self, parser):
        parser.add_argument("--clave", default=CONTRASENA_DEMO,
                            help="Contraseña común de los usuarios de demo. Obligatoria en un servidor (DEBUG=0).")
        parser.add_argument("--sin-escenario", action="store_true",
                            help="No cargar el escenario de prueba (clientes 0200001-0200004, reglas y una entrega).")

    def handle(self, *args, clave, sin_escenario=False, **opciones):
        from django.core.management.base import CommandError
        if not settings.DEBUG and clave == CONTRASENA_DEMO:
            raise CommandError("En un servidor público no se usa la contraseña de demo: "
                               "ejecute cargar_demo --clave <una-clave-propia>.")
        for nombre in P.TODOS:
            Group.objects.get_or_create(name=nombre)

        for usuario, nombre, apellido, perfil in USUARIOS:
            u, creado = User.objects.get_or_create(username=usuario, defaults={
                "first_name": nombre, "last_name": apellido})
            if creado:
                u.set_password(clave)
                u.save()
            u.groups.set([Group.objects.get(name=perfil)])
            UsuarioReferencia.de(u)

        if not User.objects.filter(username="ti.admin").exists():
            User.objects.create_superuser("ti.admin", "", clave)

        carpeta = Path(settings.BASE_DIR) / "datos_demo"
        carpeta.mkdir(exist_ok=True)
        self._excel_demo(carpeta / "clientes_demo.xlsx")
        (carpeta / "respaldo_finanzas_demo.pdf").write_bytes(PDF_MINIMO)
        (carpeta / "ejecutable_renombrado.pdf").write_bytes(b"MZ\x90\x00 esto no es un PDF")

        # La estación y las claves de API se crean solo si esos módulos ya existen en el repositorio.
        try:
            from continuidad.servicios import crear_estacion
        except ImportError:
            crear_estacion = None
        try:
            from integracion.servicios import crear_consumidor, emitir_credencial
        except ImportError:
            crear_consumidor = None

        if crear_estacion:
            _, token = crear_estacion("agencia-valpo-01", "Agencia Valparaíso puesto 1")
            (carpeta / "token_estacion_demo.txt").write_text(token, encoding="utf-8")

        if crear_consumidor:
            claves = []
            for nombre in ("Container Control System", "MSC 360", "MSC Go"):
                consumidor = crear_consumidor(nombre)
                if not consumidor.credenciales.exists():
                    _, clave_api = emitir_credencial(consumidor, actor="ti:demo")
                    claves.append(f"{nombre}: {clave_api}")
            if claves:
                (carpeta / "claves_api_demo.txt").write_text("\n".join(claves) + "\n", encoding="utf-8")

        if not sin_escenario:
            from django.core.management import call_command
            call_command("cargar_escenario", stdout=self.stdout)

        self.stdout.write(self.style.SUCCESS("Datos de demo listos."))
        if crear_consumidor:
            self.stdout.write("Claves de API de demo (CSS, MSC 360, MSC Go) en datos_demo/claves_api_demo.txt")
        if crear_estacion:
            self.stdout.write("Estación de contingencia 'agencia-valpo-01' inscrita; "
                              "su token quedó en datos_demo/token_estacion_demo.txt")
        self.stdout.write(f"Usuarios (contraseña {'la indicada en --clave' if clave != CONTRASENA_DEMO else clave}): " + ", ".join(u[0] for u in USUARIOS) + ", ti.admin")
        self.stdout.write(f"Archivos en: {carpeta}")

    def _excel_demo(self, ruta: Path) -> None:
        from openpyxl import Workbook

        libro = Workbook()
        hoja = libro.active
        hoja.title = "Clientes"
        hoja.append(["Nombre", "RUT", "Código SAP", "VIP", "Fecha", "Usuario"])
        filas = [
            ("Exportadora Andes Frutas SpA", rut_valido(76123456), "0100001", "SI", "2025-11-03", "finanzas1"),
            ("Agrícola Valle Central Ltda.", rut_valido(77234567), "0100002", "NO", "", ""),
            ("Frutícola Cordillera S.A.", rut_valido(78345678), "0100003", "SI", "2026-01-10", "finanzas2"),
            ("Importadora Pacífico Sur SpA", rut_valido(76456789), "0100004", "", "", ""),
            ("Comercial Puerto Claro Ltda.", "76.567.890-1", "0100005", "SI", "2026-02-01", "finanzas1"),  # RUT inválido
            ("Cerezas del Maule SpA", rut_valido(77678901), "0100006", "SI", "2026-03-15", "finanzas1"),
            ("Logística Bahía Norte S.A.", rut_valido(78789012), "", "NO", "", ""),  # sin SAP
            ("Viñedos Costa Azul Ltda.", rut_valido(76890123), "0100008", "NO", "", ""),
            ("Distribuidora Austral SpA", rut_valido(77901234), "0100009", "SI", "2026-04-20", "finanzas2"),
            ("Alimentos Río Bueno S.A.", rut_valido(78012345), "0100010", "", "", ""),
        ]
        for fila in filas:
            hoja.append(list(fila))
        for celda in hoja["C"]:
            celda.number_format = "@"  # SAP como texto: conserva ceros iniciales
        for col, ancho in zip("ABCDEF", (34, 16, 14, 6, 12, 12)):
            hoja.column_dimensions[col].width = ancho
        libro.save(ruta)
