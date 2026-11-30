import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('home', '0136_traslado_bodegas_terramar'),
    ]

    operations = [
        migrations.AlterField(
            model_name='traslado_bodega_detalle',
            name='TBU_ORIGEN_NID',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='traslados_origen',
                to='home.traslado_bodega_ubicacion',
            ),
        ),
        migrations.AlterField(
            model_name='traslado_bodega_detalle',
            name='TBU_DESTINO_NID',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='traslados_destino',
                to='home.traslado_bodega_ubicacion',
            ),
        ),
        migrations.AddField(
            model_name='traslado_bodega_detalle',
            name='TBD_CORIGEN',
            field=models.CharField(blank=True, default='', max_length=256, verbose_name='Bodega de origen'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='traslado_bodega_detalle',
            name='TBD_CDESTINO',
            field=models.CharField(blank=True, default='', max_length=256, verbose_name='Bodega de destino'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='traslado_bodega_detalle',
            name='TBD_CORIGEN_AMBITO',
            field=models.CharField(
                blank=True,
                choices=[('PLANTA', 'Dentro de Planta'), ('EXTERNO', 'Fuera de Planta')],
                default='',
                max_length=16,
                verbose_name='Ámbito origen',
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='traslado_bodega_detalle',
            name='TBD_CDESTINO_AMBITO',
            field=models.CharField(
                blank=True,
                choices=[('PLANTA', 'Dentro de Planta'), ('EXTERNO', 'Fuera de Planta')],
                default='',
                max_length=16,
                verbose_name='Ámbito destino',
            ),
            preserve_default=False,
        ),
    ]
