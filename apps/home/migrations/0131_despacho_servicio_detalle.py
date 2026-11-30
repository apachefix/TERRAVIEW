import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def crear_perfiles_operativos(apps, schema_editor):
    User = apps.get_model(*settings.AUTH_USER_MODEL.split('.'))
    Perfil = apps.get_model('home', 'PERFIL')
    propietario_id = (
        User.objects.filter(is_active=True, is_superuser=True).order_by('pk').values_list('pk', flat=True).first()
        or User.objects.filter(is_active=True).order_by('pk').values_list('pk', flat=True).first()
    )
    if propietario_id is None:
        # En una instalación vacía aún no hay propietario posible; el catálogo
        # podrá configurarse cuando se creen usuarios, sin bloquear el esquema.
        return
    for codigo, nombre in (
    ('OPERADOR_ROMANA', 'Operador Romana'),
    ('GUARDIA_PORTERIA', 'Guardia Portería'),
):
        perfil = Perfil.objects.filter(PR_CCODIGO=codigo).order_by('pk').first()
        if perfil is None:
            Perfil.objects.create(
                PR_CCODIGO=codigo,
                US_NID_id=propietario_id,
                PR_CNOMBRE=nombre,
                PR_CDESCRIPCION='Responsable operacional de Despacho Servicio.',
                PR_BHABILITADO=True,
            )
        elif not perfil.PR_BHABILITADO:
            perfil.PR_BHABILITADO = True
            perfil.save(update_fields=['PR_BHABILITADO'])


class Migration(migrations.Migration):

    dependencies = [
        ('home', '0130_citacion_despacho_terramar_carga'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='DESPACHO_SERVICIO_DETALLE',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('DSD_CTIPO_SERVICIO', models.CharField(choices=[('GAS', 'Gas'), ('PALLET', 'Pallet'), ('MAXIS', 'Maxis'), ('PETROLEO', 'Petróleo'), ('NITROGENO', 'Nitrógeno')], max_length=20, verbose_name='Tipo de servicio')),
                ('DSD_CPATENTE', models.CharField(db_index=True, max_length=32, verbose_name='Patente')),
                ('DSD_CNOMBRE_CHOFER', models.CharField(max_length=256, verbose_name='Nombre chofer')),
                ('DSD_CTRANSPORTISTA', models.CharField(blank=True, max_length=128, verbose_name='Transportista')),
                ('DSD_COBSERVACION', models.TextField(blank=True, verbose_name='Observación')),
                ('DSD_FFECHACREACION', models.DateTimeField(auto_now_add=True)),
                ('DSD_CIDEMPOTENCIA', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ('CI_NID', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='detalle_despacho_servicio', to='home.citacion')),
                ('CLI_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='home.socionegocio')),
                ('EP_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='home.empresa')),
                ('US_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
            options={'db_table': 'DESPACHO_SERVICIO_DETALLE'},
        ),
        migrations.RunPython(crear_perfiles_operativos, migrations.RunPython.noop),
    ]
