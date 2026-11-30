from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('home', '0141_camion_patio_bodega_operacional'),
    ]

    operations = [
        migrations.AddField(
            model_name='citacion_despacho_detalle',
            name='CDD_CGUIA',
            field=models.CharField(
                blank=True,
                max_length=128,
                null=True,
                verbose_name='Guia despacho',
            ),
        ),
    ]
