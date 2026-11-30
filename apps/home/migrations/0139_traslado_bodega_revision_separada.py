import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('home', '0138_traslado_bodegas_insumo_terramar'),
    ]

    operations = [
        migrations.AddField(
            model_name='citacion_documento',
            name='CD_CETAPA',
            field=models.CharField(blank=True, default='', max_length=64, verbose_name='Etapa funcional'),
        ),
        migrations.AddField(
            model_name='citacion_documento',
            name='CD_CORIGEN',
            field=models.CharField(blank=True, default='', max_length=64, verbose_name='Origen funcional'),
        ),
        migrations.CreateModel(
            name='TRASLADO_BODEGA_COMENTARIO',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('TBC_CPASO', models.CharField(max_length=32, verbose_name='Paso operacional')),
                ('TBC_COBSERVACION', models.TextField(blank=True, verbose_name='Comentario')),
                ('TBC_FFECHACREACION', models.DateTimeField(auto_now_add=True)),
                ('TBC_FFECHAMODIFICACION', models.DateTimeField(auto_now=True)),
                ('CI_NID', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='comentarios_traslado_bodega', to='home.citacion')),
                ('EP_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='home.empresa')),
                ('TBD_NID', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='comentarios_operacionales', to='home.traslado_bodega_detalle')),
                ('US_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'TRASLADO_BODEGA_COMENTARIO',
                'indexes': [models.Index(fields=['CI_NID', 'TBC_CPASO'], name='TBC_CI_PASO_IDX')],
                'constraints': [models.UniqueConstraint(fields=('TBD_NID', 'TBC_CPASO'), name='uq_tb_comentario_detalle_paso')],
            },
        ),
    ]
