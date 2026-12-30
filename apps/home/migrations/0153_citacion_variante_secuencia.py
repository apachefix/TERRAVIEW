from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('home', '0152_control_carguio_despacho_sbh')]

    operations = [
        migrations.AddField(
            model_name='citacion',
            name='CI_CVARIANTE_SECUENCIA',
            field=models.CharField('Variante de secuencia', editable=False, max_length=64, null=True),
        ),
    ]
