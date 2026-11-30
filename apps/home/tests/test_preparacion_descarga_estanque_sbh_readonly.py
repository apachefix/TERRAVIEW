import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.template import Context, Template
from django.test import SimpleTestCase

from apps.home import views


class PreparacionDescargaEstanqueSbhTests(SimpleTestCase):
    def setUp(self):
        self.citacion = SimpleNamespace(
            id=38832,
            EP_NID_id=2,
            EP_NID=SimpleNamespace(id=2),
            PL_NID=SimpleNamespace(id=1326),
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH'),
            ETAPA_ACTUAL=None,
            CI_CTIPO='RECEPCION',
        )
        self.usuario = SimpleNamespace(id=7, username='calidad')

    def test_payload_muestra_estanque_confirmado_y_no_metadata_antigua(self):
        with patch.object(
            views, '_leer_metadata_preparacion_descarga',
            return_value={
                'sitio_descarga': 'Sitio 2', 'bomba_descarga': 'Bomba 3',
                'estanque_destino': 'TK99', 'usuario': 'historico',
            },
        ), patch.object(
            views, '_obtener_estanque_confirmado_recepcion_estanque_sbh',
            return_value='TK10',
        ), patch.object(
            views, '_observacion_etapa_visible', return_value='',
        ):
            payload = views._payload_preparacion_descarga(self.citacion)

        self.assertEqual(payload['estanque_destino'], 'TK10')
        self.assertTrue(payload['estanque_solo_lectura'])
        self.assertEqual(payload['sitio_descarga'], 'Sitio 2')
        self.assertEqual(payload['bomba_descarga'], 'Bomba 3')

    def test_fuente_autoritativa_es_eta3_estanque_sin_fallback_planificado(self):
        dato = SimpleNamespace(DO_CVALOR='  TK10  ')
        with patch.object(views, 'obtener_dato_estanque_operacional', return_value=dato):
            self.assertEqual(
                views._obtener_estanque_confirmado_recepcion_estanque_sbh(self.citacion),
                'TK10',
            )
        with patch.object(
            views, 'obtener_dato_estanque_operacional', return_value=None,
        ), patch.object(
            views, '_obtener_estanque_destino_operacion', return_value='TK-PLANIFICADO',
        ) as fallback, patch.object(
            views.SYSLOGGER.objects, 'filter',
        ) as envio:
            envio.return_value.exists.return_value = False
            self.assertEqual(
                views._obtener_estanque_confirmado_recepcion_estanque_sbh(self.citacion),
                '',
            )
        fallback.assert_not_called()

    def test_post_manipulado_ignora_tk99_y_persiste_sitio_bomba_observacion(self):
        campo = SimpleNamespace(id=20)
        dato = SimpleNamespace(id=30)
        logs = MagicMock()
        logs.order_by.return_value.first.return_value = None
        with patch.object(
            views, '_obtener_estanque_confirmado_recepcion_estanque_sbh',
            return_value='TK10',
        ), patch.object(
            views, '_obtener_campo_preparacion_descarga', return_value=campo,
        ), patch.object(
            views.OPERACION_PLANTA_LOG.objects, 'filter', return_value=logs,
        ), patch.object(
            views.DATO_OPERACION.objects, 'update_or_create', return_value=(dato, True),
        ) as guardar:
            metadata = views._registrar_preparacion_descarga(
                self.citacion, self.usuario,
                'Sitio 4', 'Bomba 5', 'TK99', 'Conexiones revisadas',
            )

        self.assertEqual(metadata['estanque_destino'], 'TK10')
        self.assertEqual(metadata['estanque_anterior'], 'TK10')
        self.assertFalse(metadata['estanque_modificado'])
        self.assertEqual(metadata['sitio_descarga'], 'Sitio 4')
        self.assertEqual(metadata['bomba_descarga'], 'Bomba 5')
        self.assertEqual(metadata['observaciones_descarga'], 'Conexiones revisadas')
        persistido = json.loads(guardar.call_args.kwargs['defaults']['DO_CVALOR'])
        self.assertEqual(persistido['estanque_destino'], 'TK10')
        self.assertEqual(persistido['sitio_descarga'], 'Sitio 4')
        self.assertEqual(persistido['bomba_descarga'], 'Bomba 5')

    def test_sin_eta3_confirmado_bloquea_preparacion(self):
        with patch.object(
            views, '_obtener_estanque_confirmado_recepcion_estanque_sbh',
            return_value='',
        ), patch.object(
            views, '_obtener_campo_preparacion_descarga',
        ) as obtener_campo:
            with self.assertRaisesMessage(
                ValueError,
                'No existe un estanque destino confirmado para esta recepciÃ³n.',
            ):
                views._registrar_preparacion_descarga(
                    self.citacion, self.usuario,
                    'Sitio 1', 'Bomba 1', 'TK99', '',
                )
        obtener_campo.assert_not_called()

    def test_otro_flujo_conserva_comportamiento_editable(self):
        self.citacion.SC_NID.SE_CCODIGO = 'RECEPCION_OTRA'
        with patch.object(
            views, '_leer_metadata_preparacion_descarga', return_value=None,
        ), patch.object(
            views, '_obtener_estanque_destino_operacion', return_value='TK-OTRO',
        ), patch.object(
            views, '_observacion_etapa_visible', return_value='',
        ):
            payload = views._payload_preparacion_descarga(self.citacion)
        self.assertEqual(payload['estanque_destino'], 'TK-OTRO')
        self.assertFalse(payload['estanque_solo_lectura'])

        campo = SimpleNamespace(id=21)
        dato = SimpleNamespace(id=31)
        logs = MagicMock()
        logs.order_by.return_value.first.return_value = None
        with patch.object(
            views, '_obtener_campo_preparacion_descarga', return_value=campo,
        ), patch.object(
            views, '_obtener_estanque_destino_operacion', return_value='TK-ANTERIOR',
        ), patch.object(
            views.OPERACION_PLANTA_LOG.objects, 'filter', return_value=logs,
        ), patch.object(
            views.DATO_OPERACION.objects, 'update_or_create', return_value=(dato, True),
        ):
            guardado = views._registrar_preparacion_descarga(
                self.citacion, self.usuario,
                'Sitio 2', 'Bomba 2', 'TK-NUEVO', '',
            )
        self.assertEqual(guardado['estanque_destino'], 'TK-NUEVO')
        self.assertTrue(guardado['estanque_modificado'])


class PreparacionDescargaEstanqueSbhTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.html = (
            Path(__file__).resolve().parents[3]
            / 'apps/templates/home/CITACION/operacion_planta.html'
        ).read_text(encoding='utf-8')

    def test_estanque_confirmado_renderiza_readonly_y_sitio_bomba_select(self):
        inicio = self.html.index('<div class="op-discharge-grid">')
        fin = self.html.index('<div class="op-discharge-observations">', inicio)
        bloque = Template(self.html[inicio:fin])
        resultado = bloque.render(Context({
            'paso': {
                'activo': True,
                'puede_editar': True,
                'preparacion_descarga': {
                    'estanque_solo_lectura': True,
                    'estanque_destino': 'TK10',
                    'usuario': '',
                },
                'sitios_descarga': ['Sitio 1'],
                'bombas_descarga': ['Bomba 1'],
            },
        }))
        self.assertIn('class="form-control prep-sitio-descarga"', resultado)
        self.assertIn('class="form-control prep-bomba-descarga"', resultado)
        self.assertIn('class="form-control prep-estanque-destino"', resultado)
        self.assertIn('value="TK10"', resultado)
        self.assertIn('readonly', resultado)
        self.assertNotIn('placeholder="Indique estanque destino"', resultado)

    def test_frontend_informa_falta_de_estanque_confirmado(self):
        self.assertIn(
            'No existe un estanque destino confirmado para esta recepci&oacute;n.',
            self.html,
        )
