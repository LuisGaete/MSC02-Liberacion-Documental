"""
Procedimiento de TI para credenciales técnicas de la API (RNF13, CAL-03, C-04).

    python manage.py credencial_api crear "Container Control System"
    python manage.py credencial_api emitir "Container Control System" --ticket TI-1234
    python manage.py credencial_api rotar  "Container Control System" --ticket TI-1300
    python manage.py credencial_api revocar a1b2c3d4 --motivo "Sospecha de filtración" --ticket TI-1301
    python manage.py credencial_api listar

La clave completa se muestra UNA sola vez: entréguela por canal seguro y guárdela en
la bóveda corporativa del sistema consumidor. MSC-02 solo conserva prefijo y verificador.
"""
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from integracion import servicios
from integracion.models import CredencialTecnica, SistemaConsumidor


class Command(BaseCommand):
    help = "Crear consumidores y emitir, rotar o revocar credenciales técnicas de la API."

    def add_arguments(self, parser):
        parser.add_argument("accion", choices=["crear", "emitir", "rotar", "revocar", "listar"])
        parser.add_argument("objetivo", nargs="?", help="Nombre del consumidor, o prefijo al revocar")
        parser.add_argument("--ticket", default="", help="Ticket de TI que autoriza la acción")
        parser.add_argument("--motivo", default="")
        parser.add_argument("--limite", type=int, default=60)

    def handle(self, *args, accion, objetivo, ticket, motivo, limite, **opciones):
        actor = f"ti{':' + ticket if ticket else ''}"
        if accion == "listar":
            ahora = timezone.now()
            for c in SistemaConsumidor.objects.order_by("nombre"):
                self.stdout.write(f"{c.nombre} (límite {c.limite}/min, {'activo' if c.activo else 'inactivo'})")
                for k in c.credenciales.all():
                    estado = "vigente" if k.vigente(ahora) else ("revocada" if k.revocada_en else "vencida")
                    self.stdout.write(f"   {k.prefijo}  {estado:<9} vence {timezone.localtime(k.vence_en):%d-%m-%Y %H:%M}"
                                      f"  último uso {timezone.localtime(k.ultimo_uso_en):%d-%m %H:%M}" if k.ultimo_uso_en
                                      else f"   {k.prefijo}  {estado:<9} vence {timezone.localtime(k.vence_en):%d-%m-%Y %H:%M}")
            return
        if not objetivo:
            raise CommandError("Indique el consumidor (o el prefijo al revocar).")
        if accion == "crear":
            c = servicios.crear_consumidor(objetivo, limite)
            self.stdout.write(self.style.SUCCESS(f"Consumidor '{c.nombre}' listo (límite {c.limite}/min)."))
            return
        if accion == "revocar":
            if not motivo:
                raise CommandError("La revocación exige --motivo.")
            try:
                k = servicios.revocar_credencial(objetivo, motivo=motivo, actor=actor)
            except CredencialTecnica.DoesNotExist:
                raise CommandError("No existe una credencial con ese prefijo.")
            self.stdout.write(self.style.SUCCESS(f"Credencial {k.prefijo} de {k.consumidor} revocada."))
            return
        try:
            consumidor = SistemaConsumidor.objects.get(nombre=objetivo)
        except SistemaConsumidor.DoesNotExist:
            raise CommandError(f"No existe el consumidor '{objetivo}'. Créelo con: credencial_api crear \"{objetivo}\"")
        if accion == "emitir":
            cred, clave = servicios.emitir_credencial(consumidor, actor=actor)
        else:
            cred, clave = servicios.rotar_credencial(consumidor, actor=actor)
            self.stdout.write("Las credenciales anteriores quedan válidas como máximo 24 horas.")
        self.stdout.write(self.style.SUCCESS(f"Credencial {cred.prefijo} para {consumidor} "
                                             f"(vence {timezone.localtime(cred.vence_en):%d-%m-%Y})."))
        self.stdout.write("Clave (se muestra una sola vez):")
        self.stdout.write(clave)
