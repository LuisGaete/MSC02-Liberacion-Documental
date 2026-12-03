"""
Procedimiento de TI para asignar o retirar perfiles (C-04, CAL-06, CP-20).

En producción los perfiles se administran en MSC-01 por ticket a IT Support. En el
simulador, TI usa este comando, que exige ticket y ejecutor y deja registro:

    python manage.py perfil vent.carla --retirar VENTANILLA --ticket TI-2210 --ejecutor ti.admin
    python manage.py perfil fin.elena --asignar CONTROL_POSTERIOR --ticket TI-2211 --ejecutor ti.admin

El cambio rige en la SIGUIENTE petición del usuario: MSC-02 verifica el perfil en cada una.
"""
from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from auditoria.servicios import registrar_evento
from identidad import perfiles as P


class Command(BaseCommand):
    help = "Asigna o retira un perfil de MSC-01 en el simulador, con ticket y registro."

    def add_arguments(self, parser):
        parser.add_argument("usuario")
        grupo = parser.add_mutually_exclusive_group(required=True)
        grupo.add_argument("--asignar", choices=P.TODOS)
        grupo.add_argument("--retirar", choices=P.TODOS)
        parser.add_argument("--ticket", required=True)
        parser.add_argument("--ejecutor", required=True)

    def handle(self, *args, usuario, asignar, retirar, ticket, ejecutor, **opciones):
        try:
            u = User.objects.get(username=usuario)
        except User.DoesNotExist:
            raise CommandError(f"No existe el usuario {usuario}.")
        perfil = asignar or retirar
        antes = sorted(P.perfiles_de(u))
        with transaction.atomic():
            grupo, _ = Group.objects.get_or_create(name=perfil)
            if asignar:
                u.groups.add(grupo)
            else:
                u.groups.remove(grupo)
            u.refresh_from_db()
            registrar_evento(
                tipo="PERFIL_ASIGNADO" if asignar else "PERFIL_RETIRADO", agregado_tipo="Usuario",
                agregado_id=usuario, actor=ejecutor, correlacion=ticket,
                payload={"perfil": perfil, "ticket": ticket, "antes": antes, "despues": sorted(P.perfiles_de(u))},
            )
        self.stdout.write(self.style.SUCCESS(
            f"{'Asignado' if asignar else 'Retirado'} {perfil} a {usuario} (ticket {ticket}). "
            f"Perfiles ahora: {', '.join(sorted(P.perfiles_de(u))) or 'ninguno'}"))
