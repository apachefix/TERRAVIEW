from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('home', '0140_camion_patio_transferencia_sbh'),
    ]

    operations = [
        migrations.AddField(
            model_name='camion_patio',
            name='CPA_CBODEGA',
            field=models.CharField(
                blank=True,
                max_length=128,
                null=True,
                verbose_name='Bodega operacional',
            ),
        ),
    ]
