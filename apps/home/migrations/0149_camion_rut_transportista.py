from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('home', '0148_ingreso_sbh_preparacion')]
    operations = [migrations.AddField(model_name='camion_patio', name='CPA_CRUT_TRANSPORTISTA',
        field=models.CharField('RUT transportista del viaje', max_length=32, null=True, blank=True))]
