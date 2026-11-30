import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase, SimpleTestCase, override_settings

from apps.home import views, sap_recepcion_transferencia as transferencia
from apps.home.models import CITACION_TRANSFERENCIA_DETALLE, DATO_OPERACION, OPERACION_PLANTA_LOG, SYSLOGGER, ESTANQUE_RESERVA, NOTIFICACION
from apps.home.tests import test_transferencia_sbh_peso_revision as fixture
from apps.integrations.sap_b1 import sap_recepcion


class TransferenciaDraftTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixture.TransferenciaSbhPesoRevisionTests.setUpTestData.__func__(cls)
        cls.movimiento = CITACION_TRANSFERENCIA_DETALLE.objects.create(
            CI_NID=cls.citacion, EP_NID=cls.empresa, US_NID=cls.ar,
            CTD_CESTANQUE_ORIGEN='PROSE_T4', CTD_CCODIGO_SAP='800040',
            CTD_CINSUMO='ACEITE DE LINO', CTD_CCODIGO_PROPIETARIO='C76957638',
            CTD_CPROPIEDAD_PRODUCTO='ACEITES SBH SPA', CTD_NSTOCK_DISPONIBLE='93.7705',
            CTD_CUNIDAD_INVENTARIO='Toneladas Metricas', CTD_NCANTIDAD_A_MOVER='28', CTD_NORDEN=1,
        )
        cls.detalle.CDO_CESTANQUE_DESTINO = 'TK10'
        cls.detalle.CDO_CDOCENTRY = ''
        cls.detalle.CDO_CPEDIDO_SAP = ''
        cls.detalle.CDO_CPROVEEDOR_CODIGO = ''
        cls.detalle.CDO_CCODIGO_SAP = '800040'
        cls.detalle.CDO_CINSUMO = 'ACEITE DE LINO'
        cls.detalle.save()

    request = fixture.TransferenciaSbhPesoRevisionTests.request
    aprobar = fixture.TransferenciaSbhPesoRevisionTests.aprobar

    def setUp(self):
        red = patch('requests.sessions.Session.request', side_effect=AssertionError('Prohibida conexión SAP real en pruebas'))
        red.start()
        self.addCleanup(red.stop)
        self.assertEqual(self.aprobar('27330').status_code, 200)

    def preview(self):
        return sap_recepcion.build_goods_receipt_draft_preview_from_peso_guia(self.citacion)

    def endpoint_preview(self):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            return views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(self.cd, data={'preview_sap': '1'}), self.citacion.pk,
            )

    def test_caso_equivalente_38882_no_necesita_pedido_ni_proveedor(self):
        preview = self.preview()
        self.assertEqual(preview['errors'], [])
        self.assertTrue(preview['ready_for_post'])
        self.assertEqual(preview['endpoint'], '/StockTransferDrafts')
        line = preview['payload']['StockTransferLines'][0]
        self.assertEqual(line, {'ItemCode': '800040', 'Quantity': 27.33,
                                'FromWarehouseCode': 'PROSE_T4', 'WarehouseCode': 'TK10'})
        self.assertNotIn('CardCode', preview['payload'])
        for clave in ('BaseType', 'BaseEntry', 'BaseLine'):
            self.assertNotIn(clave, line)
        self.assertNotIn('Series', preview['payload'])  # No reutilizar serie de entrada de mercancía.

    def test_preview_no_sap_no_escrituras_y_flag_no_lo_oculta(self):
        antes = (DATO_OPERACION.objects.count(), OPERACION_PLANTA_LOG.objects.count(),
                 SYSLOGGER.objects.count(), ESTANQUE_RESERVA.objects.count())
        with patch.object(transferencia, 'SapServiceLayerClient') as client, override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False):
            response = self.endpoint_preview()
        self.assertEqual(response.status_code, 200, response.content)
        datos = json.loads(response.content)
        self.assertTrue(datos['read_only'])
        self.assertEqual(datos['preview']['payload'], self.preview()['payload'])
        client.assert_not_called()
        self.assertEqual(antes, (DATO_OPERACION.objects.count(), OPERACION_PLANTA_LOG.objects.count(),
                                SYSLOGGER.objects.count(), ESTANQUE_RESERVA.objects.count()))
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[2])

    def test_peso_persistido_no_se_reemplaza_por_argumento_o_post(self):
        preview = sap_recepcion.build_goods_receipt_draft_preview_from_peso_guia(self.citacion, '99999')
        self.assertEqual(preview['payload']['StockTransferLines'][0]['Quantity'], 27.33)

    def test_error_muestra_campo_fuente_y_valor(self):
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=transferencia.CAMPO_PESO).update(DO_CVALOR='NaN')
        response = self.endpoint_preview()
        self.assertEqual(response.status_code, 400)
        preview = json.loads(response.content)['preview']
        self.assertIn('peso informado', preview['errors'][0])
        self.assertEqual(preview['diagnostics'][0]['source'], 'DATO_OPERACION.SAP_PESO_INFORMADO_GUIA')
        self.assertEqual(preview['diagnostics'][0]['value'], 'NaN')

    def test_destino_invalido_rechazado_por_builder(self):
        self.detalle.CDO_CESTANQUE_DESTINO = 'TK99'
        self.detalle.save(update_fields=['CDO_CESTANQUE_DESTINO'])
        # Evitar el cache de la relación de la instancia del fixture.
        self.citacion._state.fields_cache.pop('detalle_operacional', None)
        preview = self.preview()
        self.assertFalse(preview['ready_for_post'])
        self.assertEqual(preview['diagnostics'][0]['value'], 'TK99')

    def test_envio_y_preview_comparten_builder_y_no_usan_drafts_de_recepcion(self):
        preview = self.preview()
        client = MagicMock()
        client.post_json.return_value = {'status_code': 201, 'data': {'DocEntry': 123, 'DocNum': 456}}
        with patch.object(transferencia, 'load_config', return_value=SimpleNamespace(company_db='TEST')), \
             patch.object(transferencia, 'SapServiceLayerClient', return_value=client):
            resultado = sap_recepcion.send_goods_receipt_draft_from_peso_guia_to_sap(self.citacion, self.cd)
            repetido = sap_recepcion.send_goods_receipt_draft_from_peso_guia_to_sap(self.citacion, self.cd, allow_duplicate=True)
        self.assertTrue(resultado['success'], resultado)
        client.post_json.assert_called_once_with('StockTransferDrafts', preview['payload'], diagnostic_context='POST StockTransferDrafts')
        client.post_draft.assert_not_called()
        client.post_stock_transfer.assert_not_called()
        self.assertFalse(repetido['success'])
        self.assertEqual(sap_recepcion.get_goods_receipt_draft_guide_status(self.citacion)['docentry'], 123)

    def test_envio_incierto_no_se_reintenta(self):
        client = MagicMock()
        client.post_json.side_effect = TimeoutError('timeout simulado')
        with patch.object(transferencia, 'load_config', return_value=SimpleNamespace(company_db='TEST')), \
             patch.object(transferencia, 'SapServiceLayerClient', return_value=client):
            primero = transferencia.send_stock_transfer_draft_to_sap(self.citacion, self.cd)
            segundo = transferencia.send_stock_transfer_draft_to_sap(self.citacion, self.cd)
        self.assertFalse(primero['success'])
        self.assertTrue(primero['status']['outcome_unknown'])
        self.assertFalse(segundo['success'])
        self.assertEqual(client.post_json.call_count, 1)

    def test_estanque_sbh_no_se_desvia_al_builder_de_traslado(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_ESTANQUE_SBH'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        self.citacion.SC_NID.refresh_from_db()
        with patch.object(sap_recepcion, 'load_config') as config, patch.object(transferencia, 'build_stock_transfer_draft_preview') as traslado:
            preview = self.preview()
        self.assertTrue(any('DocEntry' in e for e in preview['errors']))
        traslado.assert_not_called()

    def test_no_permite_patch_del_traslado_mediante_drafts_de_recepcion(self):
        with patch.object(sap_recepcion, 'SapServiceLayerClient') as client:
            resultado = sap_recepcion.send_goods_receipt_draft_update_to_sap(self.citacion, self.cd)
        self.assertFalse(resultado['success'])
        client.assert_not_called()

    def segundo_movimiento(self):
        return CITACION_TRANSFERENCIA_DETALLE.objects.create(
            CI_NID=self.citacion, EP_NID=self.empresa, US_NID=self.ar,
            CTD_CESTANQUE_ORIGEN='PROSE_G2', CTD_CCODIGO_SAP='800099', CTD_CINSUMO='ACEITE TEST',
            CTD_NSTOCK_DISPONIBLE='100', CTD_CUNIDAD_INVENTARIO='Toneladas Metricas',
            CTD_NCANTIDAD_A_MOVER='20', CTD_NORDEN=2,
        )

    def test_varios_movimientos_no_distribuyen_peso_sin_confirmacion(self):
        self.segundo_movimiento()
        preview = self.preview()
        self.assertFalse(preview['ready_for_post'])
        self.assertTrue(any('peso de guía confirmado' in e for e in preview['errors']))
        self.assertEqual(preview['payload'], {})

    def test_varios_movimientos_usan_pesos_confirmados_no_planificados(self):
        segundo = self.segundo_movimiento()
        raw = json.dumps([{'id': self.movimiento.pk, 'peso_kg': '15000'}, {'id': segundo.pk, 'peso_kg': '12330'}])
        pesos = transferencia.validar_pesos_movimientos(self.citacion, raw, transferencia._decimal('27330'))
        views.guardar_dato_operacion_codigo(self.citacion, transferencia.CAMPO_PESOS_MOVIMIENTOS, json.dumps(pesos), self.ar)
        preview = self.preview()
        self.assertTrue(preview['ready_for_post'], preview)
        self.assertEqual([l['Quantity'] for l in preview['payload']['StockTransferLines']], [15, 12.33])
        self.assertNotIn('FromWarehouse', preview['payload'])
        with self.assertRaises(ValueError):
            transferencia.validar_pesos_movimientos(self.citacion, raw, transferencia._decimal('28000'))


class TransferenciaDraftTemplateTests(SimpleTestCase):
    def test_preview_reutiliza_modal_sin_crear_draft(self):
        fuente = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        self.assertIn('PREVISUALIZAR JSON SAP', fuente)
        funcion = fuente.split('function previsualizarBorradorSapRecepcion()', 1)[1].split('function guardarDi', 1)[0]
        self.assertIn("data: {preview_sap: '1'}", funcion)
        self.assertNotIn('/enviar/', funcion)
        self.assertIn('Datos resueltos (proveedor/pedido: no aplican al traslado)', fuente)
        self.assertIn('revision-transferencia-peso', fuente)


class TransferenciaPesosMovimientosRevisionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixture.TransferenciaSbhPesoRevisionTests.setUpTestData.__func__(cls)
        cls.movimientos = [CITACION_TRANSFERENCIA_DETALLE.objects.create(
            CI_NID=cls.citacion, EP_NID=cls.empresa, US_NID=cls.ar,
            CTD_CESTANQUE_ORIGEN=origen, CTD_CCODIGO_SAP=codigo, CTD_CINSUMO='ACEITE TEST',
            CTD_NSTOCK_DISPONIBLE='100', CTD_CUNIDAD_INVENTARIO='Toneladas Metricas',
            CTD_NCANTIDAD_A_MOVER='28', CTD_NORDEN=orden,
        ) for orden, (origen, codigo) in enumerate((('PROSE_T4', '800040'), ('PROSE_G2', '800099')), 1)]

    request = fixture.TransferenciaSbhPesoRevisionTests.request

    def aprobar(self, pesos):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            return views.APROBAR_CAMION_ASISTENTE(self.request(self.ar, data={
                'peso_informado_guia': '27330', 'datos_validados': 'true',
                'pesos_movimientos': json.dumps(pesos),
            }), self.citacion.pk)

    def test_revision_muestra_todos_los_movimientos(self):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.PLANIFICACION_CITACION_REVISION_ASISTENTE(self.request(self.ar, 'get'), self.citacion.pk)
        self.assertEqual(response.status_code, 200)
        datos = json.loads(response.content)['transferencia_movimientos_revision']
        self.assertEqual([d['id'] for d in datos], [m.pk for m in self.movimientos])

    def test_sin_peso_por_movimiento_no_deriva_ni_notifica(self):
        for datos in ([], [{'id': self.movimientos[0].pk, 'peso_kg': '27330'}],
                      [{'id': m.pk, 'peso_kg': 'NaN'} for m in self.movimientos]):
            with self.subTest(datos=datos):
                response = self.aprobar(datos)
                self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[1])
        self.assertFalse(NOTIFICACION.objects.exists())
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=transferencia.CAMPO_PESO).exists())

    def test_confirmacion_persistida_por_ar_y_reutilizada_por_builder(self):
        pesos = [{'id': self.movimientos[0].pk, 'peso_kg': '15000'},
                 {'id': self.movimientos[1].pk, 'peso_kg': '12330'}]
        response = self.aprobar(pesos)
        self.assertEqual(response.status_code, 200, response.content)
        dato = DATO_OPERACION.objects.get(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=transferencia.CAMPO_PESOS_MOVIMIENTOS)
        self.assertEqual(dato.US_NID_id, self.ar.pk)
        self.assertIsNotNone(dato.DO_FFECHAREGISTRO)
        preview = sap_recepcion.build_goods_receipt_draft_preview_from_peso_guia(self.citacion)
        self.assertTrue(preview['ready_for_post'], preview)
        self.assertEqual([l['Quantity'] for l in preview['payload']['StockTransferLines']], [15, 12.33])
        self.assertTrue(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.cd).exists())

    def test_pesos_con_ids_ajenos_o_suma_distinta_se_rechazan(self):
        for datos in ([{'id': self.movimientos[0].pk, 'peso_kg': '15000'}, {'id': -1, 'peso_kg': '12330'}],
                      [{'id': m.pk, 'peso_kg': '10000'} for m in self.movimientos]):
            with self.subTest(datos=datos):
                self.assertEqual(self.aprobar(datos).status_code, 400)
        self.assertFalse(NOTIFICACION.objects.exists())
