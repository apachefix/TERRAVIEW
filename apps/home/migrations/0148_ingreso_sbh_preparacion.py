from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('home', '0147_resultado_patio_ingreso_sbh')]
    operations = [migrations.AddField('ingreso_sap_sbh', 'preparacion', models.JSONField(default=dict))]
