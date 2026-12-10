from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.http import HttpResponse
from django.template import Context, Template
from django.test import RequestFactory, TestCase

from apps.home import views
from apps.home.models import CITACION, DETALLE_SECUENCIA, ETAPA, ETAPA_LOG, SYSLOGGER
from apps.home.tests import test_limpieza_notificaciones_guardia as campana


class TarjetaGuardiaDespachoTerramarTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        campana.LimpiezaNotificacionesGuardiaTests.setUpTestData.__func__(cls)
        cls.usuario.username = 'AOPAZO'
        cls.usuario.save(update_fields=['username'])
        cls.ingreso = get_user_model().objects.create_user('MBARRA')
        cls.fecha_envio = datetime(2026, 12, 7, 7, 21, 43, tzinfo=ZoneInfo('America/Santiago'))
        cls.fecha_ingreso = cls.fecha_envio - timedelta(minutes=10)
        cls.etapa_envio = ETAPA.objects.create(
            id=266, US_NID=cls.usuario, EP_NID=cls.empresa,
            ET_CTIPO='OPERACION', ET_CCODIGO='ENVIAR_A_ROMANA_INICIO_CICLO',
            ET_CNOMBRE='Enviar a Romana Inicio Ciclo', ET_NCANTIDADMAXIMA=1,
            ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.filter(
            SC_NID=cls.despacho.SC_NID, SE_NPASO=4,
        ).update(ET_NID=cls.etapa_envio)
        ETAPA_LOG.objects.filter(CI_NID=cls.despacho).update(
            ET_NID=cls.etapa_envio, US_INICIO_ID=cls.usuario,
            EL_CACCION='ENVIA_BODEGA_GUARDIA', EL_FFECHAINICIO=cls.fecha_envio,
        )
        cls.log_envio = SYSLOGGER.objects.create(
            US_NID=cls.usuario, EP_NID=cls.empresa,
            LOG_COPERACION='ENVIA_BOD_GUARDIA', LOG_CADD1=str(cls.despacho.pk),
            LOG_FFECHAREGISTRO=cls.fecha_envio,
        )
        SYSLOGGER.objects.create(
            US_NID=cls.ingreso, EP_NID=cls.empresa,
            LOG_COPERACION='ING_CAMION', LOG_CADD1=str(cls.despacho.pk),
            LOG_FFECHAREGISTRO=cls.fecha_ingreso,
        )

    def fila_y_tarjeta(self, usuario=None):
        request = RequestFactory().get(
            f'/pla_listone/{self.despacho.PL_NID_id}?_empresa_id=1&tipo=DESPACHO',
        )
        request.user = usuario or self.guardia
        request.session = {'empresa_id': self.empresa.id}
        request._messages = FallbackStorage(request)
        with patch('apps.home.views.obtener_clientes_aceite', return_value=[]), \
             patch('apps.home.views.render', return_value=HttpResponse()) as render:
            response = views.PLANIFICACION_LISTONE(request, self.despacho.PL_NID_id)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(render.called)
        fila = render.call_args.args[2]['despachos'][0]
        source = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        inicio = source.index('{% if request.user|es_guardia_porteria and object.36 %}')
        fin = source.index('{% elif request.user|es_asistente_recepcion and object.24', inicio)
        template = Template('{% load permission_filters %}' + source[inicio:fin] + '{% endif %}')
        html = template.render(Context({'object': fila, 'request': request}))
        return fila, html

    def test_etapa_266_muestra_envio_guardia_y_usuario_correcto_sin_reenvio_recepcion(self):
        antes = list(ETAPA_LOG.objects.filter(CI_NID=self.despacho).values())
        fila, html = self.fila_y_tarjeta()

        self.assertFalse(fila[39])
        self.assertEqual(fila[40], 'MBARRA')
        self.assertEqual(fila[41], self.fecha_ingreso)
        self.assertIn('Enviado a Guardia · Pendiente de derivación a Portería', html)
        self.assertIn('Fecha: 07/12/2026 07:21', html)
        self.assertIn('Usuario: AOPAZO', html)
        self.assertNotIn('Usuario: 7', html)
        self.assertNotIn('Enviar a Asistente Recepción', html)
        self.assertIn(f'openRevisionAsistenteModal({self.despacho.pk})', html)
        self.assertNotIn('openCitationSummaryModal', html)
        self.assertEqual(antes, list(ETAPA_LOG.objects.filter(CI_NID=self.despacho).values()))

    def test_usuario_ingreso_no_activa_tarjeta_de_pendiente_inicial(self):
        SYSLOGGER.objects.filter(pk=self.log_envio.pk).delete()
        fila, html = self.fila_y_tarjeta()
        self.assertFalse(fila[39])
        self.assertTrue(fila[40])
        self.assertNotIn('Enviar a Asistente Recepción', html)
        self.assertNotIn('Enviado a Guardia · Pendiente de derivación a Portería', html)

    def test_ingreso_inicial_pendiente_muestra_nombre_y_fecha_en_sus_campos(self):
        ETAPA_LOG.objects.filter(CI_NID=self.despacho).update(
            ET_NID=self.etapa_bodega, EL_CACCION='INGRESO_CAMION',
        )
        DETALLE_SECUENCIA.objects.filter(
            SC_NID=self.despacho.SC_NID, ET_NID=self.etapa_bodega,
        ).update(SE_NPASO=1)
        SYSLOGGER.objects.filter(pk=self.log_envio.pk).delete()
        fila, html = self.fila_y_tarjeta()
        self.assertTrue(fila[39])
        self.assertIn('Usuario: MBARRA', html)
        self.assertIn('Ingreso: 07/12/2026 07:11', html)

    def test_derivada_muestra_usuario_y_fecha_de_envio_porteria(self):
        SYSLOGGER.objects.create(
            US_NID=self.guardia, EP_NID=self.empresa,
            LOG_COPERACION='ENVIA_GUARDIA_PORTERIA', LOG_CADD1=str(self.despacho.pk),
            LOG_FFECHAREGISTRO=self.fecha_envio + timedelta(minutes=1),
        )
        _, html = self.fila_y_tarjeta()
        self.assertIn('Enviado a Guardia_Porteria', html)
        self.assertIn(f'Usuario: {self.guardia.username}', html)
        self.assertIn('Fecha: 07/12/2026 07:22', html)
        self.assertNotIn('Pendiente de derivación a Portería', html)

    def test_porteria_autorizada_no_muestra_pendiente_ni_fecha_como_usuario(self):
        SYSLOGGER.objects.create(
            US_NID=self.guardia_porteria, EP_NID=self.empresa,
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(self.despacho.pk),
            LOG_FFECHAREGISTRO=self.fecha_envio + timedelta(minutes=2),
        )
        _, html = self.fila_y_tarjeta(self.guardia_porteria)
        self.assertIn('Ingreso a planta autorizado', html)
        self.assertIn(f'Usuario: {self.guardia_porteria.username}', html)
        self.assertIn('Fecha: 07/12/2026 07:23', html)
        self.assertNotIn('Pendiente de derivación a Portería', html)

    def test_etapa_cerrada_u_otra_accion_no_bastan_para_mostrar_envio_pendiente(self):
        for cambios in (
            {'EL_FFECHAFIN': self.fecha_envio},
            {'EL_FFECHAFIN': None, 'EL_CACCION': 'DEVUELVE_GUARDIA'},
        ):
            with self.subTest(cambios=cambios):
                ETAPA_LOG.objects.filter(CI_NID=self.despacho).update(**cambios)
                _, html = self.fila_y_tarjeta()
                self.assertNotIn('Enviado a Guardia · Pendiente de derivación a Portería', html)

    def test_recepcion_y_despacho_externo_conservan_su_presentacion(self):
        for tipo, codigo in (
            ('RECEPCION', 'RECEPCION_TERRAMAR'),
            ('DESPACHO', 'DESPACHO_TERRAMAR_BODEGA_EXTERNA'),
        ):
            with self.subTest(tipo=tipo, codigo=codigo):
                self.despacho.CI_CTIPO = tipo
                self.despacho.SC_NID.SE_CCODIGO = codigo
                self.assertIsNone(views._envio_guardia_pendiente_porteria_despacho_terramar(
                    self.despacho, self.etapa_envio, self.log_envio, False, False,
                ))

    def test_estado_terminal_no_muestra_envio_pendiente(self):
        CITACION.objects.filter(pk=self.despacho.pk).update(CI_CESTADO='TERMINADO')
        _, html = self.fila_y_tarjeta()
        self.assertNotIn('Enviado a Guardia · Pendiente de derivación a Portería', html)
