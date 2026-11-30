from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('home', '0142_citacion_despacho_detalle_guia'),
    ]

    operations = [
        migrations.AddField(
            model_name='despacho_servicio_detalle',
            name='DSD_CTIPO_TRANSPORTISTA',
            field=models.CharField(
                blank=True,
                choices=[('MAESTRO', 'Maestro'), ('MANUAL', 'Externo / Manual')],
                max_length=16,
                null=True,
                verbose_name='Tipo de transportista',
            ),
        ),
        migrations.AddField(
            model_name='despacho_servicio_detalle',
            name='DSD_TRANSPORTISTA_NID',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='+',
                to='home.socionegocio',
                verbose_name='Transportista maestro',
            ),
        ),
        migrations.AddField(
            model_name='despacho_servicio_detalle',
            name='DSD_CRUT_TRANSPORTISTA',
            field=models.CharField(
                blank=True,
                max_length=32,
                null=True,
                verbose_name='RUT transportista declarado',
            ),
        ),
    ]
