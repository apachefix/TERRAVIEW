from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('home', '0146_citacion_apertura_lote_planificacion'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.AddField('muestreo_patio', 'resultado', models.CharField(max_length=24, blank=True, default='')),
        migrations.AddField('muestreo_patio', 'observacion_resultado', models.TextField(blank=True, default='')),
        migrations.AddField('muestreo_patio', 'fecha_resultado', models.DateTimeField(null=True, blank=True)),
        migrations.AddField('muestreo_patio', 'usuario_resultado', models.ForeignKey(null=True, blank=True, related_name='+', on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
        migrations.CreateModel(name='INGRESO_SAP_SBH', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('clave', models.UUIDField(unique=True)),
            ('estado', models.CharField(max_length=24, default='NUEVO')),
            ('payload', models.JSONField(default=dict)),
            ('respuesta', models.JSONField(default=dict)),
            ('docentry', models.PositiveIntegerField(null=True, blank=True)),
            ('error', models.TextField(blank=True, default='')),
            ('actualizado', models.DateTimeField(auto_now=True)),
            ('CI_NID', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, to='home.citacion')),
        ]),
    ]
