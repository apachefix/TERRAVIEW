from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('home', '0143_despacho_servicio_transportista_manual'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='citacion', name='CI_BMUESTREO_PATIO',
            field=models.BooleanField(blank=True, default=None, null=True, verbose_name='Muestreo en patio de camiones'),
        ),
        migrations.CreateModel(
            name='MUESTREO_PATIO',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('patente', models.CharField(max_length=32)),
                ('inicio', models.DateTimeField(blank=True, null=True)),
                ('termino', models.DateTimeField(blank=True, null=True)),
                ('comentario', models.TextField(blank=True, default='')),
                ('aviso_calidad', models.DateTimeField(blank=True, null=True)),
                ('aviso_cd', models.DateTimeField(blank=True, null=True)),
                ('reconocido_planta', models.DateTimeField(blank=True, null=True)),
                ('EP_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='home.empresa')),
                ('CI_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='muestreos_patio', to='home.citacion')),
                ('CPA_NID', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='muestreos', to='home.camion_patio')),
                ('usuario_inicio', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('usuario_termino', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'MUESTREO_PATIO',
                'constraints': [
                    models.UniqueConstraint(fields=('CI_NID', 'CPA_NID', 'patente'), name='muestra_patio_vinculo_unico'),
                    models.CheckConstraint(check=models.Q(('termino__isnull', True), ('inicio__isnull', False), _connector='OR'), name='muestra_patio_fin_con_inicio'),
                ],
            },
        ),
    ]
