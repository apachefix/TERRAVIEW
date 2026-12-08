from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('home', '0145_item_trazabilidad_sernapesca')]

    operations = [
        migrations.AddField(
            model_name='citacion_detalle_operacional',
            name='CDO_BREQUIERE_APERTURA_LOTE',
            field=models.BooleanField(blank=True, default=None, null=True,
                                      verbose_name='Requiere apertura de lote en Planificación'),
        ),
    ]
