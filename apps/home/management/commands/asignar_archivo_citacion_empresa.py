"""Administración auditada del permiso de archivo por usuario y empresa."""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.home.models import ARCHIVO_CITACION_USUARIO_EMPRESA, EMPRESA, SYSLOGGER, USERS_EMPRESA


class Command(BaseCommand):
    help = 'Asigna o revoca archivo de citaciones para un usuario en una empresa.'

    def add_arguments(self, parser):
        parser.add_argument('--actor-id', type=int, required=True)
        parser.add_argument('--usuario-id', type=int, required=True)
        parser.add_argument('--empresa-id', type=int, required=True)
        parser.add_argument('--revocar', action='store_true')
        parser.add_argument('--dry-run', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()
        actor = User.objects.filter(pk=options['actor_id'], is_active=True, is_superuser=True).first()
        usuario = User.objects.filter(pk=options['usuario_id'], is_active=True).first()
        empresa = EMPRESA.objects.filter(pk=options['empresa_id']).first()
        if not actor or not usuario or not empresa:
            raise CommandError('Indique un actor superusuario activo, usuario activo y empresa existentes.')
        if not USERS_EMPRESA.objects.filter(US_NID=usuario, EP_NID=empresa).exists():
            raise CommandError('El usuario debe pertenecer a la empresa indicada.')
        habilitado = not options['revocar']
        permiso, creado = ARCHIVO_CITACION_USUARIO_EMPRESA.objects.get_or_create(
            US_NID=usuario, EP_NID=empresa,
            defaults={'habilitado': habilitado, 'asignado_por': actor},
        )
        if creado or permiso.habilitado != habilitado:
            if not creado:
                permiso.habilitado = habilitado
                permiso.asignado_por = actor
                permiso.save(update_fields=['habilitado', 'asignado_por', 'actualizado_en'])
            SYSLOGGER.objects.create(
                US_NID=actor, EP_NID=empresa, LOG_FFECHAREGISTRO=timezone.now(),
                LOG_CMODULO='SEGURIDAD', LOG_COPERACION='PERMISO_ARCHIVO_EMPRESA',
                LOG_CDESCRIPCION=f'Archivo de citaciones usuario ID {usuario.pk}; habilitado={habilitado}.',
                LOG_CADD1=str(usuario.pk), LOG_CADD2=str(permiso.pk),
            )
        if options['dry_run']:
            transaction.set_rollback(True)
        self.stdout.write(
            f'{"DRY-RUN" if options["dry_run"] else "APLICADO"}: usuario {usuario.pk}, '
            f'empresa {empresa.pk}, habilitado={habilitado}.'
        )
