import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('home', '0137_traslado_bodegas_ubicaciones_libres'),
    ]

    operations = [
        migrations.AddField(
            model_name='traslado_bodega_detalle',
            name='IT_NID',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='traslados_bodega',
                to='home.item',
            ),
        ),
        migrations.AddField(
            model_name='traslado_bodega_detalle',
            name='TBD_CITEM_CODE',
            field=models.CharField(
                blank=True,
                max_length=128,
                verbose_name='Código SAP insumo',
            ),
        ),
    ]
