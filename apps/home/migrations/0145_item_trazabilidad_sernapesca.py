from django.conf import settings
from django.db import migrations, models


def registrar_vista(apps, schema_editor):
    User = apps.get_model(*settings.AUTH_USER_MODEL.split('.'))
    Vista = apps.get_model('home', 'VISTA')
    Perfil = apps.get_model('home', 'PERFIL')
    Permiso = apps.get_model('home', 'PERMISO')
    propietario = User.objects.filter(is_active=True, is_superuser=True).order_by('pk').first()
    if propietario:
        vista = Vista.objects.filter(VI_CCODIGO='CONTROL_SERNAPESCA').first()
        if not vista:
            vista = Vista.objects.create(US_NID=propietario, VI_CCODIGO='CONTROL_SERNAPESCA',
                            VI_CNOMBRE='Control Sernapesca',
                            VI_CDESCRIPCION='Mantención de trazabilidad por SKU SBH',
                            VI_BHABILITADO=True)
        perfil = Perfil.objects.filter(PR_CCODIGO='ENCARGADO_SERNAPESCA').first()
        if not perfil:
            perfil = Perfil.objects.create(US_NID=propietario, PR_CCODIGO='ENCARGADO_SERNAPESCA',
                                           PR_CNOMBRE='Encargado Sernapesca', PR_BHABILITADO=True)
        Permiso.objects.get_or_create(PR_NID=perfil, VI_NID=vista,
                                      defaults={'US_NID': propietario, 'PE_BHABILITADO': True})


class Migration(migrations.Migration):
    dependencies = [
        ('home', '0144_muestreo_patio'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='item', name='IT_BTRAZABILIDAD_SERNAPESCA',
            field=models.BooleanField(blank=True, default=None, null=True,
                                      verbose_name='Requiere trazabilidad Sernapesca'),
        ),
        migrations.RunPython(registrar_vista, migrations.RunPython.noop),
    ]
