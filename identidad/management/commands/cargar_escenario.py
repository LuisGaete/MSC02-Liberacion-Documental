"""
Escenario de prueba listo para ejecutar los casos del plan sin preparación adicional.

    python manage.py cargar_escenario

Lo llama `cargar_demo` al final, y en un servidor ya montado se puede ejecutar solo: no toca
usuarios, contraseñas, el token de la estación ni las claves de API.

Crea, con los mismos servicios que usan las pantallas (validaciones, transacciones y auditoría):
- 4 clientes con códigos SAP 0200001 a 0200004, distintos de los de `clientes_demo.xlsx`, para que
  la importación de CP-01 siga mostrando 8 clientes nuevos;
- una regla ACTIVA (ambas operaciones, un año) para 0200001, una regla solo de EXPORTACIÓN para
  0200004 y un BORRADOR sin respaldo para 0200002 (CP-03); 0200003 queda sin exención;
- bookings BK-SEM-0001 a BK-SEM-0004;
- una entrega ya registrada por `vent.pedro` (folio BL-SEM-0001), para que Control posterior
  (`fin.elena`) pueda revisarla e imputarla, y las métricas del día no estén vacías.

Si el cliente 0200001 ya existe, no hace nada: se puede repetir sin duplicar.
Todos los datos son ficticios.
"""

import uuid
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from atencion import servicios as atencion
from atencion.models import Operacion, ResultadoAduanas, ResultadoPDI
from clientes.models import Cliente
from clientes.servicios import DatosCliente, crear_cliente
from identidad.management.commands.cargar_demo import PDF_MINIMO, rut_valido
from identidad.models import UsuarioReferencia
from reglas import servicios as reglas
from reglas.models import Alcance

CLIENTES = [
    # (código SAP, nombre, cuerpo del RUT)
    ("0200001", "Exportadora Los Andes Sur SpA", 76234561),
    ("0200002", "Agroexportadora Limarí Ltda.", 77345672),
    ("0200003", "Comercial Bío Bío S.A.", 78456783),
    ("0200004", "Frutas del Elqui SpA", 76567894),
]


def _pdf(nombre: str) -> SimpleUploadedFile:
    return SimpleUploadedFile(nombre, PDF_MINIMO, content_type="application/pdf")


def _ref(usuario: str) -> UsuarioReferencia:
    try:
        return UsuarioReferencia.de(User.objects.get(username=usuario))
    except User.DoesNotExist:
        raise CommandError(f"Falta el usuario {usuario}: ejecute primero cargar_demo.")


class Command(BaseCommand):
    help = "Carga clientes, reglas, bookings y una entrega de prueba para ejecutar los casos del plan."

    def handle(self, *args, **opciones):
        if Cliente.objects.filter(codigo_sap="0200001").exists():
            self.stdout.write("El escenario de prueba ya estaba cargado: no se cambió nada.")
            return

        ana, carla, pedro = _ref("doc.ana"), _ref("vent.carla"), _ref("vent.pedro")
        ahora = timezone.now()

        clientes = {}
        for sap, nombre, cuerpo in CLIENTES:
            clientes[sap] = crear_cliente(DatosCliente(nombre=nombre, rut=rut_valido(cuerpo), codigo_sap=sap),
                                          actor=ana.subject_rbac)

        un_anio = reglas.DatosVersion(
            inicio=ahora - timedelta(days=1), termino=ahora + timedelta(days=365),
            motivo="Convenio de exención de pago aprobado por Finanzas (escenario de prueba)",
            solicitante_finanzas="Marta Pérez (Finanzas)", respaldo_archivo=_pdf("respaldo_finanzas_0200001.pdf"))
        reglas.crear_regla(cliente=clientes["0200001"], alcance=Alcance.AMBAS, datos=un_anio, autor=ana, activar=True)

        solo_export = reglas.DatosVersion(
            inicio=ahora - timedelta(days=1), termino=ahora + timedelta(days=365),
            motivo="Exención solo para exportaciones (escenario de prueba)",
            solicitante_finanzas="Marta Pérez (Finanzas)", respaldo_archivo=_pdf("respaldo_finanzas_0200004.pdf"))
        reglas.crear_regla(cliente=clientes["0200004"], alcance=Alcance.EXPORTACION, datos=solo_export,
                           autor=ana, activar=True)

        borrador = reglas.DatosVersion(
            inicio=ahora - timedelta(days=1), termino=ahora + timedelta(days=60),
            motivo="Solicitud en revisión: falta el respaldo de Finanzas (escenario de prueba)",
            solicitante_finanzas="Marta Pérez (Finanzas)")
        reglas.crear_regla(cliente=clientes["0200002"], alcance=Alcance.AMBAS, datos=borrador, autor=ana,
                           activar=False)

        bookings = {
            "BK-SEM-0001": clientes["0200001"], "BK-SEM-0002": clientes["0200001"],
            "BK-SEM-0003": clientes["0200003"], "BK-SEM-0004": clientes["0200004"],
        }
        for codigo, cliente in bookings.items():
            atencion.asociar_booking(codigo=codigo, cliente=cliente, autor=carla)

        # Entrega completa hecha por vent.pedro: Control posterior la revisa (fin.elena puede imputarla).
        booking = clientes["0200001"].bookings.get(codigo_booking="BK-SEM-0001")
        decision = atencion.emitir_decision(cliente=clientes["0200001"], booking=booking,
                                            operacion=Operacion.EXPORTACION, actor=pedro)
        atencion.guardar_preparacion(
            decision=decision, operador=pedro, representante_nombre="Jorge Salinas Rivas",
            representante_rut=rut_valido(12345678), pdi=ResultadoPDI.SIN_OBSERVACION,
            aduanas=ResultadoAduanas.SIN_HALLAZGO, identificacion=_pdf("cedula_representante.pdf"),
            poder=_pdf("poder_notarial.pdf"))
        atencion.confirmar_entrega(decision_id=decision.pk, operador=pedro, folio_bl="BL-SEM-0001",
                                   clave_idempotencia=uuid.uuid4())

        self.stdout.write(self.style.SUCCESS(
            "Escenario de prueba listo: clientes 0200001 a 0200004, reglas, bookings BK-SEM-0001 a "
            "BK-SEM-0004 y la entrega BL-SEM-0001."))
