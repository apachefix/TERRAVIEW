"""Asigna de forma explícita el poder especial a un usuario identificado por ID."""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.home.models import PERFIL, PERFIL_USUARIO, PERMISO, USERS_EMPRESA, VISTA
from apps.home.services.archivo_citacion import PERMISO_ARCHIVO_FORZADO


PERFIL_ARCHIVADOR = 'ARCHIVADOR_CITACION_FORZADA'


class Command(BaseCommand):
    help = 'Configura el permiso de archivo forzado y lo asigna al usuario indicado por ID.'

    def add_arguments(self, parser):
        parser.add_argument('--actor-id', type=int, required=True)
        parser.add_argument('--usuario-id', type=int, required=True)
        parser.add_argument('--dry-run', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()
        actor = User.objects.filter(pk=options['actor_id'], is_active=True, is_superuser=True).first()
        usuario = User.objects.filter(pk=options['usuario_id'], is_active=True).first()
        if not actor or not usuario:
            raise CommandError('Actor superusuario y usuario destino activos son obligatorios.')
        if not USERS_EMPRESA.objects.filter(US_NID=usuario).exists():
            raise CommandError('El usuario destino debe tener al menos una empresa asignada.')
        perfiles = PERFIL.objects.select_for_update().filter(PR_CCODIGO=PERFIL_ARCHIVADOR)
        if perfiles.count() > 1:
            raise CommandError('Perfil archivador duplicado; requiere revisión manual.')
        perfil = perfiles.first()
        if perfil and PERFIL_USUARIO.objects.filter(PR_NID=perfil, PE_BHABILITADO=True).exclude(US_NID=usuario).exists():
            raise CommandError('El perfil especial ya pertenece a otro usuario; requiere revisión manual.')
        if not perfil:
            perfil = PERFIL.objects.create(
                US_NID=actor, PR_CCODIGO=PERFIL_ARCHIVADOR,
                PR_CNOMBRE='Archivador de citaciones forzadas',
                PR_CDESCRIPCION='Poder administrativo para archivo auditado de citaciones.',
                PR_BHABILITADO=True,
            )
        elif not perfil.PR_BHABILITADO:
            perfil.PR_BHABILITADO = True
            perfil.save(update_fields=['PR_BHABILITADO'])
        vistas = VISTA.objects.select_for_update().filter(VI_CCODIGO=PERMISO_ARCHIVO_FORZADO)
        if vistas.count() > 1:
            raise CommandError('Vista del permiso duplicada; requiere revisión manual.')
        vista = vistas.first()
        if not vista:
            vista = VISTA.objects.create(
                US_NID=actor, VI_CCODIGO=PERMISO_ARCHIVO_FORZADO,
                VI_CNOMBRE=PERMISO_ARCHIVO_FORZADO,
                VI_CDESCRIPCION='Archivo administrativo de citaciones desde cualquier etapa.',
                VI_BHABILITADO=True,
            )
        elif not vista.VI_BHABILITADO:
            vista.VI_BHABILITADO = True
            vista.save(update_fields=['VI_BHABILITADO'])
        permiso, _ = PERMISO.objects.get_or_create(
            PR_NID=perfil, VI_NID=vista,
            defaults={'US_NID': actor, 'PE_BHABILITADO': True},
        )
        if not permiso.PE_BHABILITADO:
            permiso.PE_BHABILITADO = True
            permiso.save(update_fields=['PE_BHABILITADO'])
        relacion, _ = PERFIL_USUARIO.objects.get_or_create(
            US_NID=usuario, PR_NID=perfil,
            defaults={'PE_BHABILITADO': True},
        )
        if not relacion.PE_BHABILITADO:
            relacion.PE_BHABILITADO = True
            relacion.save(update_fields=['PE_BHABILITADO'])
        if options['dry_run']:
            transaction.set_rollback(True)
        self.stdout.write(
            f'{"DRY-RUN" if options["dry_run"] else "APLICADO"}: permiso {PERMISO_ARCHIVO_FORZADO} '
            f'para usuario ID {usuario.id}; actor ID {actor.id}.'
        )
