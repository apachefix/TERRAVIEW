from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('home', '0149_camion_rut_transportista')]

    operations = [
        migrations.AlterField(
            model_name='citacion_documento',
            name='CD_CTIPO',
            field=models.CharField(
                verbose_name='Tipo documento',
                max_length=64,
                choices=[
                    ('GUIA', 'Guia'), ('TICKET_ORIGEN', 'Ticket origen'),
                    ('TICKET_ENT_MANUAL', 'Ticket COM_ENT manual'),
                    ('TICKET_SAL_MANUAL', 'Ticket COM_SAL manual'),
                    ('TICKET_MOP_MANUAL', 'Ticket MOP/Ejes manual'),
                    ('CALIDAD_MANUAL', 'Resultado Calidad manual'),
                    ('SERNAPESCA', 'Sernapesca'), ('IMAGEN_SELLO_DESPACHO', 'Imagen sello despacho'),
                    ('RECEPCION_SERVICIO', 'Recepcion Servicio'), ('TRASLADO_GUIA', 'Guía traslado'),
                    ('TRASLADO_FOTO', 'Foto traslado'), ('TRASLADO_ENTREGA', 'Documento de entrega traslado'),
                    ('TRASLADO_OTRO', 'Otro documento traslado'),
                ],
            ),
        ),
    ]
