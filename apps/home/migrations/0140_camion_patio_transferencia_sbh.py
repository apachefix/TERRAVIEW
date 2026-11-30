from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('home', '0139_traslado_bodega_revision_separada'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [migrations.CreateModel(
        name='CAMION_PATIO_TRANSFERENCIA_SBH',
        fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('CTS_JSNAPSHOT', models.JSONField()),
            ('CTS_FFECHA', models.DateTimeField(auto_now_add=True)),
            ('CPA_NID', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='guia_transferencia_sbh', to='home.camion_patio')),
            ('US_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
        ],
        options={'db_table': 'CAMION_PATIO_TRANSFERENCIA_SBH'},
    )]
