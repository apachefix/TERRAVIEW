from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


CODIGO_PERMISO = 'ARCHIVAR_CITACION_FORZADA'


def crear_vista_archivo_forzado(apps, schema_editor):
    User = apps.get_model(*settings.AUTH_USER_MODEL.split('.'))
    Vista = apps.get_model('home', 'VISTA')
    if Vista.objects.filter(VI_CCODIGO=CODIGO_PERMISO).exists():
        return
    propietario = (
        User.objects.filter(is_active=True, is_superuser=True).order_by('pk').first()
        or User.objects.filter(is_active=True).order_by('pk').first()
    )
    if propietario:
        Vista.objects.create(
            US_NID=propietario,
            VI_CCODIGO=CODIGO_PERMISO,
            VI_CNOMBRE=CODIGO_PERMISO,
            VI_CDESCRIPCION='Archivo administrativo de citaciones desde cualquier etapa.',
            VI_BHABILITADO=True,
        )


class Migration(migrations.Migration):
    dependencies = [
        ('home', '0132_alter_despacho_servicio_detalle_dsd_ctipo_servicio'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='CITACION_ARCHIVO',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('CAF_FFECHA', models.DateTimeField(default=django.utils.timezone.now)),
                ('CAF_CMOTIVO', models.TextField()),
                ('CAF_CESTADO_PREVIO', models.CharField(blank=True, max_length=128)),
                ('CAF_CETAPA_PREVIA', models.CharField(blank=True, max_length=128)),
                ('CAF_CPASO_PREVIO', models.CharField(blank=True, max_length=128)),
                ('CAF_CPATENTE', models.CharField(blank=True, max_length=32)),
                ('CAF_CAMIONES_IDS', models.JSONField(blank=True, default=list)),
                ('CAF_REFERENCIAS_SAP', models.JSONField(blank=True, default=dict)),
                ('CAF_CONFLICTOS', models.JSONField(blank=True, default=list)),
                ('CAF_CORIGEN', models.CharField(default='ARCHIVO_FORZADO', max_length=32)),
                ('CAF_CRESULTADO', models.CharField(default='ARCHIVADA', max_length=16)),
                ('CAF_FFECHA_REVERSION', models.DateTimeField(blank=True, null=True)),
                ('CAF_CMOTIVO_REVERSION', models.TextField(blank=True)),
                ('CI_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='archivos_forzados', to='home.citacion')),
                ('EP_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='home.empresa')),
                ('PL_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='home.planificacion')),
                ('CPA_NID', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='home.camion_patio')),
                ('US_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('US_REVIERTE_NID', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='archivos_revertidos', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'CITACION_ARCHIVO',
                'indexes': [models.Index(fields=['CI_NID', 'CAF_FFECHA'], name='CIT_ARCH_CI_FECHA_IDX')],
            },
        ),
        migrations.RunPython(crear_vista_archivo_forzado, migrations.RunPython.noop),
    ]
