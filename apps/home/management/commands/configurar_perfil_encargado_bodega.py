from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from apps.home.models import PERFIL, USERS_EMPRESA
from apps.home.recepcion_servicio import PERFIL_ENCARGADO_BODEGA, NOMBRE_ENCARGADO_BODEGA


class Command(BaseCommand):
    help = 'Crea o verifica el perfil Encargado Bodega sin asignar usuarios ni permisos a otros flujos.'

    def add_arguments(self, parser):
        parser.add_argument('--actor-id', type=int, required=True)
        parser.add_argument('--dry-run', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        actor = get_user_model().objects.filter(pk=options['actor_id'], is_active=True).first()
        if not actor or not USERS_EMPRESA.objects.filter(US_NID=actor, EP_NID_id=1).exists():
            raise CommandError('El actor debe ser un usuario activo asignado a Empresa 1.')

        coincidencias = list(PERFIL.objects.select_for_update().filter(
            Q(PR_CCODIGO__iexact=PERFIL_ENCARGADO_BODEGA)
            | Q(PR_CNOMBRE__iexact=NOMBRE_ENCARGADO_BODEGA)
        ))
        if len(coincidencias) > 1:
            raise CommandError('Existen perfiles duplicados por código o nombre; se requiere revisión manual.')
        if coincidencias and coincidencias[0].PR_CCODIGO != PERFIL_ENCARGADO_BODEGA:
            raise CommandError('El nombre ya pertenece a otro código; no se modificará ese perfil.')

        creado = not coincidencias
        if creado:
            perfil = PERFIL.objects.create(
                US_NID=actor,
                PR_CCODIGO=PERFIL_ENCARGADO_BODEGA,
                PR_CNOMBRE=NOMBRE_ENCARGADO_BODEGA,
                PR_CDESCRIPCION='Responsable de Recepción Conforme de Recepción Servicio en Terramar Chile (Empresa 1).',
                PR_BHABILITADO=True,
            )
        else:
            perfil = coincidencias[0]
            campos = []
            if perfil.PR_CNOMBRE != NOMBRE_ENCARGADO_BODEGA:
                perfil.PR_CNOMBRE = NOMBRE_ENCARGADO_BODEGA
                campos.append('PR_CNOMBRE')
            if not perfil.PR_BHABILITADO:
                perfil.PR_BHABILITADO = True
                campos.append('PR_BHABILITADO')
            if campos:
                perfil.save(update_fields=campos)

        if options['dry_run']:
            transaction.set_rollback(True)
        self.stdout.write(
            f'{"DRY-RUN" if options["dry_run"] else "APLICADO"}: '
            f'{PERFIL_ENCARGADO_BODEGA} {"creado" if creado else "verificado"}; '
            f'ID {perfil.pk}. Sin asignaciones de usuarios.'
        )
