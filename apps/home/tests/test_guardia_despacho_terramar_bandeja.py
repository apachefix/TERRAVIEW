import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.template import Context, Template
from django.test import SimpleTestCase

from apps.home.views import _accion_pendiente_guardia_bodega_externa


class GuardiaDespachoTerramarBandejaTests(SimpleTestCase):
    def setUp(self):
        self.citacion = SimpleNamespace(
            pk=38889, EP_NID_id=1, SC_NID_id=77, CI_CTIPO='DESPACHO',
            SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR_BODEGA_EXTERNA'),
            ETAPA_ACTUAL=SimpleNamespace(ET_CCODIGO='ENVIAR_A_ROMANA_INICIO_CICLO'),
        )

    @staticmethod
    def _fragmento_guardia():
        source = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        inicio = '{% elif request.user|es_guardia and object.53.es_guardia_bodega_externa and object.33 %}'
        fin = '{% elif request.user|es_guardia and object.21 %}'
        cuerpo = source.split(inicio, 1)[1].split(fin, 1)[0]
        cuerpo = re.sub(r'{% elif request.user\|es_guardia and ', '{% elif ', cuerpo)
        return Template('{% if object.53.es_guardia_bodega_externa and object.33 %}' + cuerpo + '{% endif %}')

    @staticmethod
    def _fila(*, especial=True, pendiente=True, enviado=False):
        fila = [''] * 54
        fila[0] = 38889
        fila[33] = enviado
        fila[34] = 'Guardia' if enviado else ''
        fila[35] = datetime(2026, 11, 9, 18, 0, tzinfo=timezone.utc) if enviado else None
        fila[39] = True  # Pendiente real del ingreso inicial, anterior al envio a Bodega.
        fila[40] = 'Guardia'
        fila[53] = {
            'es_guardia_bodega_externa': especial,
            'accion_guardia_bodega_externa': (
                {'destino': 'Guardia Portería', 'estado': 'Pendiente'} if pendiente else None
            ),
        }
        return fila

    @patch('apps.home.views.ETAPA_LOG.objects.filter')
    @patch('apps.home.views.SYSLOGGER.objects.filter')
    def test_etapa_actual_define_accion_sin_usar_evento_anterior(self, syslogger, etapa_log):
        syslogger.return_value.exists.return_value = False
        etapa_log.return_value.exists.return_value = False

        resultado = _accion_pendiente_guardia_bodega_externa(self.citacion)

        self.assertEqual(resultado, {'destino': 'Guardia Portería', 'estado': 'Pendiente'})
        self.assertEqual(len(syslogger.call_args_list), 1)
        self.assertEqual(syslogger.call_args.kwargs['LOG_COPERACION'], 'ENVIA_GUARDIA_PORTERIA')
        self.assertEqual(etapa_log.call_args.kwargs['EL_CACCION'], 'ENVIA_GUARDIA_PORTERIA')

    @patch('apps.home.views.ETAPA_LOG.objects.filter')
    @patch('apps.home.views.SYSLOGGER.objects.filter')
    def test_envio_porteria_realizado_quita_pendiente(self, syslogger, etapa_log):
        syslogger.return_value.exists.return_value = True
        self.assertIsNone(_accion_pendiente_guardia_bodega_externa(self.citacion))
        etapa_log.assert_not_called()

    @patch('apps.home.views.ETAPA_LOG.objects.filter')
    @patch('apps.home.views.SYSLOGGER.objects.filter')
    def test_etapa_log_respalda_envio_porteria_realizado(self, syslogger, etapa_log):
        syslogger.return_value.exists.return_value = False
        etapa_log.return_value.exists.return_value = True
        self.assertIsNone(_accion_pendiente_guardia_bodega_externa(self.citacion))

    @patch('apps.home.views.SYSLOGGER.objects.filter')
    def test_solo_secuencia_77_empresa_1_despacho_externo(self, syslogger):
        variantes = (
            {'SC_NID_id': 76},
            {'EP_NID_id': 2},
            {'CI_CTIPO': 'RECEPCION'},
            {'SC_NID': SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR')},
            {'ETAPA_ACTUAL': SimpleNamespace(ET_CCODIGO='INICIO_CARGA_BODEGA_EXTERNA')},
        )
        for cambios in variantes:
            with self.subTest(cambios=cambios):
                citacion = SimpleNamespace(**{**vars(self.citacion), **cambios})
                self.assertIsNone(_accion_pendiente_guardia_bodega_externa(citacion))
        syslogger.assert_not_called()

    def test_ingreso_guardia_existente_no_tapa_tarjeta_pendiente(self):
        html = self._fragmento_guardia().render(Context({'object': self._fila()}))
        self.assertIn('Pendiente de envío a Guardia Portería', html)
        self.assertIn('Estado: Pendiente', html)
        self.assertNotIn('Enviar a Asistente Recepción', html)
        self.assertNotIn('Enviado a Guardia', html)
        self.assertNotIn('Resumen de citación', html)
        self.assertIn('openRevisionAsistenteModal(38889)', html)
        self.assertNotIn('openCitationSummaryModal', html)

    def test_tras_envio_real_muestra_completado_antes_del_ingreso_anterior(self):
        html = self._fragmento_guardia().render(Context({
            'object': self._fila(pendiente=False, enviado=True),
        }))
        self.assertIn('Enviado a Guardia Portería', html)
        self.assertNotIn('Pendiente de envío', html)
        self.assertNotIn('Enviar a Asistente Recepción', html)

    def test_otros_flujos_conservan_ojo_y_tarjeta_existentes(self):
        html = self._fragmento_guardia().render(Context({
            'object': self._fila(especial=False, pendiente=False),
        }))
        self.assertIn('Enviar a Asistente Recepción', html)
        self.assertIn('openCitationSummaryModal(38889)', html)

    def test_ojo_y_ver_revision_comparten_handler_endpoint_y_modal(self):
        listado = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        base = Path('apps/templates/layouts/base.html').read_text(encoding='utf-8')
        self.assertIn('window.openRevisionAsistenteModal(citacionId)', base)
        self.assertIn('url: `/pla-citacion-revision-asistente/${citacionId}/`', listado)
        self.assertIn("$('#ModalRevisionAsistente').modal('show')", listado)
        self.assertIn("$('#revision_asistente_subtitulo').text('Identificación operativa')", listado)
        self.assertIn('url: `/pla-citacion-enviar-guardia-porteria/${revisionAsistenteCitacionId}/`', listado)
