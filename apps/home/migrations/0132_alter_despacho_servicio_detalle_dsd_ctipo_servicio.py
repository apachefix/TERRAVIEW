from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('home', '0131_despacho_servicio_detalle'),
    ]

    operations = [
        migrations.AlterField(
            model_name='despacho_servicio_detalle',
            name='DSD_CTIPO_SERVICIO',
            field=models.CharField(
                choices=[
                    ('DESPUNTE', 'Despunte'),
                    ('MAXIS_INUTILIZADOS', 'Maxis Inutilizados'),
                    ('CARTONES', 'Cartones'),
                    ('TOLVA_BASURA', 'Tolva de basura'),
                    ('INSUMOS_DISPOSICION_FINAL', 'Insumos disposición final'),
                    ('RESPEL', 'Respel'),
                ],
                max_length=32,
                verbose_name='Tipo de servicio',
            ),
        ),
    ]
