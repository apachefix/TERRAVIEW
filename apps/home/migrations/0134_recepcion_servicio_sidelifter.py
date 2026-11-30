from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('home', '0133_citacion_archivo_forzado'),
    ]

    operations = [
        migrations.AlterField(
            model_name='recepcion_servicio_detalle',
            name='RSD_CTIPO_SERVICIO',
            field=models.CharField(
                'Tipo de servicio',
                max_length=20,
                choices=[
                    ('GAS', 'Gas'),
                    ('PALLET', 'Pallet'),
                    ('MAXIS', 'Maxis'),
                    ('PETROLEO', 'Petróleo'),
                    ('NITROGENO', 'Nitrógeno'),
                    ('SIDELIFTER', 'Sidelifter'),
                ],
            ),
        ),
    ]
