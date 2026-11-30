from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('home', '0134_recepcion_servicio_sidelifter'),
    ]

    operations = [
        migrations.AlterField(
            model_name='resultado_calidad_operacion',
            name='RCO_CORIGEN',
            field=models.CharField(
                choices=[
                    ('OPERACION_PLANTA', 'Operacion Planta'),
                    ('MANUAL_CALIDAD', 'Manual Calidad'),
                    ('EXCEL_CALIDAD', 'Excel Calidad'),
                    ('CORREO_CLIENTE', 'Correo cliente'),
                    ('REVISION_MANUAL', 'Revision manual'),
                    ('MANUAL_PRUEBA', 'Manual / prueba'),
                ],
                default='OPERACION_PLANTA', max_length=32,
                verbose_name='Origen actualizacion',
            ),
        ),
        migrations.AlterField(
            model_name='resultado_calidad_historial',
            name='RCH_CORIGEN',
            field=models.CharField(
                choices=[
                    ('OPERACION_PLANTA', 'Operacion Planta'),
                    ('MANUAL_CALIDAD', 'Manual Calidad'),
                    ('EXCEL_CALIDAD', 'Excel Calidad'),
                    ('CORREO_CLIENTE', 'Correo cliente'),
                    ('REVISION_MANUAL', 'Revision manual'),
                    ('MANUAL_PRUEBA', 'Manual / prueba'),
                ],
                max_length=32, verbose_name='Origen',
            ),
        ),
    ]
