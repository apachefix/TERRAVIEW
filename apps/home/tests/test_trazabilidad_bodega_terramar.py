from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.home.views import _trazabilidad_aprobacion_bodega_terramar


class TrazabilidadBodegaTerramarTests(SimpleTestCase):
    def setUp(self):
        self.citacion = SimpleNamespace(pk=38888, EP_NID_id=1, SC_NID='secuencia')
        self.fecha = datetime(2026, 11, 8, 14, 35, tzinfo=timezone.utc)
        self.usuario = SimpleNamespace(username='despachador.real')

    @patch('apps.home.views.PERFIL_USUARIO.objects.filter')
    @patch('apps.home.views.ETAPA_LOG.objects.select_related')
    @patch('apps.home.views.SYSLOGGER.objects.select_related')
    @patch('apps.home.views.es_citacion_despacho_terramar', return_value=True)
    def test_envio_muestra_perfil_usuario_fecha_y_accion(self, flujo, syslogger, etapa_log, perfiles):
        syslogger.return_value.filter.return_value.order_by.return_value.first.return_value = SimpleNamespace(
            US_NID=self.usuario, LOG_FFECHAREGISTRO=self.fecha,
            LOG_COPERACION='ENVIA_ASIST_BODEGA',
        )
        etapa_log.return_value.filter.return_value.order_by.return_value.first.return_value = None
        perfiles.return_value.exists.return_value = True

        resultado = _trazabilidad_aprobacion_bodega_terramar(self.citacion)

        self.assertEqual(resultado, {
            'perfil': 'Asistente Despacho',
            'usuario': 'despachador.real',
            'fecha': self.fecha,
            'accion': 'ENVIA_ASIST_BODEGA',
        })
        self.assertEqual(syslogger.return_value.filter.call_args.kwargs['LOG_CADD1'], '38888')

    @patch('apps.home.views.PERFIL_USUARIO.objects.filter')
    @patch('apps.home.views.ETAPA_LOG.objects.select_related')
    @patch('apps.home.views.SYSLOGGER.objects.select_related')
    @patch('apps.home.views.es_citacion_despacho_terramar', return_value=True)
    def test_etapa_log_recupera_historico_sin_syslogger(self, flujo, syslogger, etapa_log, perfiles):
        syslogger.return_value.filter.return_value.order_by.return_value.first.return_value = None
        etapa_log.return_value.filter.return_value.order_by.return_value.first.return_value = SimpleNamespace(
            US_FIN_ID=self.usuario, EL_FFECHAFIN=self.fecha,
            EL_CACCION='ENVIA_ASISTENTE_BODEGA',
        )
        perfiles.return_value.exists.return_value = True

        resultado = _trazabilidad_aprobacion_bodega_terramar(self.citacion)

        self.assertEqual(resultado['usuario'], 'despachador.real')
        self.assertEqual(resultado['fecha'], self.fecha)
        self.assertEqual(resultado['accion'], 'ENVIA_ASISTENTE_BODEGA')

    @patch('apps.home.views.PERFIL_USUARIO.objects.filter')
    @patch('apps.home.views.ETAPA_LOG.objects.select_related')
    @patch('apps.home.views.SYSLOGGER.objects.select_related')
    @patch('apps.home.views.es_citacion_despacho_terramar', return_value=True)
    def test_otro_perfil_no_se_etiqueta_como_despacho_ni_recepcion(self, flujo, syslogger, etapa_log, perfiles):
        syslogger.return_value.filter.return_value.order_by.return_value.first.return_value = SimpleNamespace(
            US_NID=self.usuario, LOG_FFECHAREGISTRO=self.fecha,
            LOG_COPERACION='ENVIA_ASIST_BODEGA',
        )
        etapa_log.return_value.filter.return_value.order_by.return_value.first.return_value = None
        perfiles.return_value.exists.return_value = False

        resultado = _trazabilidad_aprobacion_bodega_terramar(self.citacion)

        self.assertEqual(resultado['perfil'], '')
        self.assertEqual(resultado['usuario'], 'despachador.real')

    @patch('apps.home.views.ETAPA_LOG.objects.select_related')
    @patch('apps.home.views.SYSLOGGER.objects.select_related')
    @patch('apps.home.views.es_citacion_despacho_terramar', return_value=True)
    def test_historico_sin_log_conserva_fallback(self, flujo, syslogger, etapa_log):
        syslogger.return_value.filter.return_value.order_by.return_value.first.return_value = None
        etapa_log.return_value.filter.return_value.order_by.return_value.first.return_value = None
        self.assertIsNone(_trazabilidad_aprobacion_bodega_terramar(self.citacion))

    @patch('apps.home.views.SYSLOGGER.objects.select_related')
    @patch('apps.home.views.es_citacion_despacho_terramar', return_value=False)
    def test_recepcion_y_otros_flujos_no_consultan_el_evento(self, flujo, syslogger):
        self.assertIsNone(_trazabilidad_aprobacion_bodega_terramar(self.citacion))
        syslogger.assert_not_called()

    def test_indicador_visual_usa_trazabilidad_y_conserva_fallback(self):
        template = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        self.assertIn('Aprobado{% if object.53.trazabilidad_bodega.perfil %} por {{ object.53.trazabilidad_bodega.perfil }}', template)
        self.assertIn("object.53.trazabilidad_bodega.fecha|date:'d/m/Y H:i'", template)
        self.assertIn("object.53.trazabilidad_bodega.usuario|default:'No registrado'", template)
        self.assertIn('Aprobado por recepción', template)
