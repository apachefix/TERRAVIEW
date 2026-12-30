import copy
import json
import tempfile
from contextlib import ExitStack
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import resolve, reverse
from django.utils import timezone
from requests import HTTPError, Response

from apps.home import views, transferencia_sbh as flujo, sap_transferencia_sbh as sap, transferencia_sbh_views as http
from apps.home.models import (
    CAMION_PATIO, CAMION_PATIO_TRANSFERENCIA_SBH, CITACION_TRANSFERENCIA_DETALLE,
    CONDUCTOR, CAMION_PATIO_ADJUNTO, DATO_OPERACION, OPERACION_PLANTA_LOG, SYSLOGGER,
    RESULTADO_CALIDAD_HISTORIAL,
)
from apps.home.services import calidad_service
from apps.home.tests import test_transferencia_sbh_peso_revision as fixture


def guia():
    return {'version': 2, 'folio': '32173', 'folio_prefix': 'GD', 'doc_entry': 37193,
            'doc_num': 30524, 'doc_date': '2026-10-07', 'tax_date': '2026-10-07',
            'from_warehouse': 'PROSE_T4', 'to_warehouse': 'Z_DESCAR', 'comments': 'SELLOS: 123',
            'warnings': [], 'lines': [{'line_num': 0, 'item_code': '800040',
                'description': 'ACEITE DE LINO', 'quantity': '27.33', 'unit': 'MT',
                'from_warehouse': 'PROSE_T4', 'to_warehouse': 'Z_DESCAR',
                'managed_batches': True, 'batch_quantity': '27.3300',
                'batches': [{'batch_number': 'LOTE-MP-800040-508-01', 'quantity': '18.0895'},
                            {'batch_number': 'LOTE-MP-800040-503-01', 'quantity': '9.2405'}]}]}


def filas_solicitud_confirmada(citacion):
    solicitud = sap.estado(citacion, 'solicitud')
    return [dict(
        docentry=solicitud.get('docentry'), docnum=solicitud.get('docnum'), line_num=indice,
        item_code=linea['ItemCode'], quantity=Decimal(str(linea['Quantity'])),
        open_quantity=Decimal(str(linea['Quantity'])), line_status='O',
        from_warehouse=linea['FromWarehouseCode'], warehouse=linea['WarehouseCode'],
    ) for indice, linea in enumerate(solicitud.get('payload', {}).get('StockTransferLines', []))]


@override_settings(BODEGA_VIRTUAL_PROSESA='Z_DESCAR')
class ConsultaGuiaTests(SimpleTestCase):
    def setUp(self):
        self.row = {'doc_entry': 37193, 'doc_num': 30524, 'folio': 32173, 'folio_prefix': 'GD',
                    'doc_date': '2026-10-07', 'tax_date': '2026-10-07', 'from_warehouse': 'PROSE_T4',
                    'to_warehouse': 'Z_DESCAR', 'comments': 'SELLOS', 'line_num': 0,
                    'line_from_warehouse': 'PROSE_T4', 'line_to_warehouse': 'Z_DESCAR',
                    'item_code': '800040', 'description': 'ACEITE DE LINO', 'quantity': Decimal('27.33'),
                    'unit': 'MT', 'managed_batches': 'Y'}

    def consultar(self, rows=None, batches=None, folio='32173'):
        if rows is None:
            rows = [self.row]
        if batches is None:
            batches = [{'line_num': 0, 'item_code': '800040', **b} for b in guia()['lines'][0]['batches']]
        with patch.object(sap, 'schema_sap', return_value='TEST'), patch.object(sap, '_rows', side_effect=[rows, batches]) as query:
            result = sap.consultar_guia(folio)
        return result, query

    def test_guia_lotes_estructurados_y_consulta_parametrizada(self):
        result, query = self.consultar()
        self.assertEqual(result['doc_entry'], 37193)
        self.assertEqual(result['lines'][0]['line_num'], 0)
        self.assertEqual(result['lines'][0]['batch_quantity'], '27.3300')
        self.assertEqual(len(result['lines'][0]['batches']), 2)
        self.assertEqual(query.call_args_list[0].args[1], [32173])
        self.assertNotIn('32173', query.call_args_list[0].args[0])
        self.assertIn('"LineNum"', query.call_args_list[0].args[0])

    def test_no_existe(self):
        with self.assertRaisesMessage(ValueError, 'No se encontró'):
            self.consultar(rows=[])

    def test_folio_manipulado_no_consulta(self):
        with patch.object(sap, '_rows') as query, self.assertRaises(ValueError):
            sap.consultar_guia("32173' OR 1=1")
        query.assert_not_called()

    def test_destino_incorrecto(self):
        with self.assertRaisesMessage(ValueError, 'bodega virtual'):
            self.consultar(rows=[dict(self.row, to_warehouse='TK10')])

    def test_lineas_multiples_preservan_identidad(self):
        result, _ = self.consultar(rows=[self.row, dict(self.row, line_num=1, item_code='800099', managed_batches='N')])
        self.assertEqual([l['line_num'] for l in result['lines']], [0, 1])
        self.assertEqual(result['lines'][1]['batches'], [])

    def test_folio_ambiguo_bloquea(self):
        with self.assertRaisesMessage(ValueError, 'varios documentos'):
            self.consultar(rows=[self.row, dict(self.row, doc_entry=999)])

    def test_suma_inconsistente_advierte_sin_inventar(self):
        result, _ = self.consultar(batches=[])
        self.assertTrue(result['warnings'])
        self.assertEqual(result['lines'][0]['batches'], [])


@override_settings(BODEGA_VIRTUAL_PROSESA='Z_DESCAR', SAP_RECEPCION_PREVIEW_ENABLED=True)
class TransferenciaV2Tests(TestCase):
    request = fixture.TransferenciaSbhPesoRevisionTests.request
    aprobar = fixture.TransferenciaSbhPesoRevisionTests.aprobar
    @classmethod
    def setUpTestData(cls):
        fixture.TransferenciaSbhPesoRevisionTests.setUpTestData.__func__(cls)
        from apps.home.models import PERFIL, PERFIL_USUARIO, USERS_EMPRESA
        cls.qa = get_user_model().objects.create_user('transferencia_calidad')
        perfil = PERFIL.objects.create(US_NID=cls.ar, PR_CCODIGO='CALIDAD', PR_CNOMBRE='Calidad', PR_BHABILITADO=True)
        PERFIL_USUARIO.objects.create(US_NID=cls.qa, PR_NID=perfil)
        USERS_EMPRESA.objects.create(US_NID=cls.qa, EP_NID=cls.empresa)
        cls.detalle.CDO_CCODIGO_SAP = '800040'
        cls.detalle.CDO_CESTANQUE_DESTINO = 'TK10'
        cls.detalle.save()
        CITACION_TRANSFERENCIA_DETALLE.objects.create(
            CI_NID=cls.citacion, EP_NID=cls.empresa, US_NID=cls.ar,
            CTD_CESTANQUE_ORIGEN='PROSE_T4', CTD_CCODIGO_SAP='800040', CTD_CINSUMO='ACEITE DE LINO',
            CTD_CCODIGO_PROPIETARIO='C1', CTD_CPROPIEDAD_PRODUCTO='SBH',
            CTD_NSTOCK_DISPONIBLE='30', CTD_CUNIDAD_INVENTARIO='MT', CTD_NCANTIDAD_A_MOVER='28', CTD_NORDEN=1,
        )

    def setUp(self):
        self.factory = RequestFactory()
        self.red = patch('requests.sessions.Session.request', side_effect=AssertionError('No SAP real'))
        self.red.start()
        self.addCleanup(self.red.stop)
        flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, guia())
        self.calidad, _ = calidad_service.asegurar_calidad_iniciada(self.citacion, self.ar)
        self.calidad.RCO_CESTADO = 'APROBADO'
        self.calidad.save(update_fields=['RCO_CESTADO'])
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name, value in (
            ('consultar_guia', guia()), ('schema_sap', 'TEST'),
            ('_articulo_y_bodegas', {'unidad': 'MT'}), ('obtener_fecha_sistema_sap', '2026-10-30'),
            ('buscar_existente', None),
            ('get_exit_weight_from_citation', Decimal(27330)),
            ('consultar_stock_lote_transferencia', {'stock': Decimal(100), 'committed': Decimal(0), 'available': Decimal(100)}),
        ):
            self.stack.enter_context(patch.object(sap, name, return_value=value))
        self.stack.enter_context(patch.object(views, 'citacion_habilitada_operacion', return_value=True))
        self.stack.enter_context(patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True))
        self.stack.enter_context(patch.object(sap, 'load_config', return_value=SimpleNamespace(company_db='TEST')))
        self.stack.enter_context(patch.object(sap, 'consultar_lineas_solicitud_base',
            side_effect=lambda schema, docentry: filas_solicitud_confirmada(self.citacion)))

    def log(self, tipo, estado='CONFIRMADO', payload=None, docentry=123, docnum=44):
        if tipo == 'final' and payload is None:
            payload = sap.estado(self.citacion, 'solicitud').get('payload')
        return OPERACION_PLANTA_LOG.objects.create(
            CI_NID=self.citacion, EP_NID=self.empresa, PL_NID=self.citacion.PL_NID, US_NID=self.ar,
            OPL_CPASO=sap.DOCUMENTOS[tipo][1], OPL_CPERFIL_RESPONSABLE='CALIDAD',
            OPL_CESTADO='COMPLETADO' if estado == 'CONFIRMADO' else 'PENDIENTE',
            OPL_COBSERVACION=json.dumps({'estado': estado, 'response': {'DocEntry': docentry, 'DocNum': docnum}, 'payload': payload or {}}),
        )

    def solicitud(self, docentry=123, docnum=44):
        payload = sap.build_documento(self.citacion, 'solicitud')['payload']
        self.log('solicitud', payload=payload, docentry=docentry, docnum=docnum)
        return payload

    def enviar_solicitud(self):
        # Las pruebas unitarias usan TestCase (atomic exterior del runner).
        # La frontera real sin atomic se verifica en TransactionTestCase aparte.
        self.calidad.RCO_CESTADO = 'PENDIENTE'
        self.calidad.save()
        with patch.object(sap, '_transaccion_abierta', return_value=False), patch.object(
                views, 'obtener_paso_activo_operacion', return_value=(views.PASO_ANALISIS_CALIDAD, ['CALIDAD'], set())):
            return sap.enviar_documento(self.citacion, self.qa, 'solicitud', origen_envio='AUTO_CALIDAD')

    def final(self):
        with patch.object(views, 'obtener_paso_activo_operacion', return_value=('Autorizar Salida', ['ASISTENTE RECEPCION'], {'Pesaje Salida'})):
            return sap.build_documento(self.citacion, 'final')

    def preparar_guia_31312(self):
        snapshot = guia()
        snapshot.update(folio='31312', doc_entry=34862)
        snapshot['lines'][0].update(quantity='20.42', batch_quantity='20.42', batches=[
            {'batch_number': 'LOTE-MP-800040-471-01', 'quantity': '5.10'},
            {'batch_number': 'LOTE-MP-800040-472-01', 'quantity': '10.21'},
            {'batch_number': 'LOTE-MP-800040-473-01', 'quantity': '5.11'},
        ])
        flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, snapshot)
        self.detalle.CDO_CESTANQUE_DESTINO = 'TK04'
        self.detalle.save(update_fields=['CDO_CESTANQUE_DESTINO'])
        self.citacion._state.fields_cache.pop('detalle_operacional', None)
        self.stack.enter_context(patch.object(sap, 'consultar_guia', return_value=snapshot))
        self.solicitud(docentry=465, docnum=15)
        return snapshot

    def test_solicitud_usa_guia_no_planificado_ni_origen_anterior(self):
        result = sap.build_documento(self.citacion, 'solicitud')
        self.assertTrue(result['ready_for_post'], result)
        self.assertEqual(result['payload']['FromWarehouse'], 'Z_DESCAR')
        self.assertEqual(result['payload']['ToWarehouse'], 'TK10')
        self.assertEqual(result['payload']['StockTransferLines'][0]['Quantity'], 27.33)
        self.assertNotIn('BatchNumbers', result['payload']['StockTransferLines'][0])

    def test_solicitud_sin_calidad_no_llama_sap(self):
        for value in ('PENDIENTE', 'RECHAZADO'):
            with self.subTest(value=value):
                self.calidad.RCO_CESTADO = value
                self.calidad.save()
                with patch.object(sap, 'SapServiceLayerClient') as client:
                    result = sap.enviar_documento(self.citacion, self.ar, 'solicitud')
                self.assertFalse(result['success'])
                client.assert_not_called()

    def test_solicitud_calidad_aprobada_envia_una_vez(self):
        client = MagicMock()
        client.post_inventory_transfer_request.return_value = {'data': {'DocEntry': 500, 'DocNum': 55}, 'status_code': 201}
        with patch.object(sap, 'SapServiceLayerClient', return_value=client):
            result = self.enviar_solicitud()
            repeat = self.enviar_solicitud()
        self.assertTrue(result['success'])
        self.assertTrue(repeat['reused'])
        client.post_inventory_transfer_request.assert_called_once()
        client.post_stock_transfer.assert_not_called()
        self.assertTrue(DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=sap.DOCUMENTOS['solicitud'][1]).exists())

    def test_timeout_es_incierto_y_no_reenvia(self):
        client = MagicMock()
        client.post_inventory_transfer_request.side_effect = TimeoutError('timeout')
        with patch.object(sap, 'SapServiceLayerClient', return_value=client):
            self.assertFalse(self.enviar_solicitud()['success'])
            self.assertFalse(self.enviar_solicitud()['success'])
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'INCIERTO')
        client.post_inventory_transfer_request.assert_called_once()

    def test_rechazo_http_es_reintentable(self):
        response = Response()
        response.status_code = 400
        client = MagicMock()
        client.post_inventory_transfer_request.side_effect = HTTPError('400', response=response)
        with patch.object(sap, 'SapServiceLayerClient', return_value=client):
            self.enviar_solicitud()
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'RECHAZADO')
        self.assertFalse(sap.estado(self.citacion, 'solicitud')['blocked'])

    def test_existente_en_sap_no_se_reenvia(self):
        with patch.object(sap, 'buscar_existente', return_value={'DocEntry': 999}), patch.object(sap, 'SapServiceLayerClient') as client:
            self.assertFalse(self.enviar_solicitud()['success'])
        client.assert_not_called()

    def test_guia_modificada_bloquea(self):
        changed = guia()
        changed['lines'][0]['quantity'] = '25'
        with patch.object(sap, 'consultar_guia', return_value=changed):
            self.assertFalse(sap.build_documento(self.citacion, 'solicitud')['ready_for_post'])

    def test_final_sin_solicitud_bloquea(self):
        self.assertIn(sap.MENSAJE_SIN_SOLICITUD_BASE, self.final()['errors'])

    def test_solicitud_sin_docentry_valido_bloquea_base(self):
        self.solicitud()
        log = OPERACION_PLANTA_LOG.objects.get(CI_NID=self.citacion, OPL_CPASO=sap.DOCUMENTOS['solicitud'][1])
        audit = json.loads(log.OPL_COBSERVACION)
        for valor in (None, '', 0, True):
            audit['response']['DocEntry'] = valor
            log.OPL_COBSERVACION = json.dumps(audit)
            log.save(update_fields=['OPL_COBSERVACION'])
            with self.subTest(docentry=valor):
                result = self.final()
                self.assertFalse(result['ready_for_post'])
                self.assertIn(sap.MENSAJE_SIN_SOLICITUD_BASE, result['errors'])

    def test_varias_lineas_mismo_item_mapean_baseline_real_por_linea(self):
        snapshot = guia()
        primera = snapshot['lines'][0]
        primera.update(line_num=3, quantity='5.10', batches=[{'batch_number': 'LOTE-A', 'quantity': '5.10'}])
        segunda = copy.deepcopy(primera)
        segunda.update(line_num=7, quantity='10.21', batches=[{'batch_number': 'LOTE-B', 'quantity': '10.21'}])
        snapshot['lines'] = [primera, segunda]
        flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, snapshot)
        with patch.object(sap, 'consultar_guia', return_value=snapshot), patch.object(
                sap, 'get_exit_weight_from_citation', return_value=Decimal(15310)):
            self.solicitud()
            filas = list(reversed(filas_solicitud_confirmada(self.citacion)))
            with patch.object(sap, 'consultar_lineas_solicitud_base', return_value=filas):
                result = self.final()
        self.assertTrue(result['ready_for_post'], result)
        lineas = result['payload']['StockTransferLines']
        self.assertEqual([linea['BaseLine'] for linea in lineas], [0, 1])
        self.assertEqual([linea['BaseEntry'] for linea in lineas], [123, 123])
        self.assertEqual([linea['Quantity'] for linea in lineas], [5.1, 10.21])
        self.assertEqual([linea['BatchNumbers'] for linea in lineas], [
            [{'BatchNumber': 'LOTE-A', 'Quantity': 5.1}],
            [{'BatchNumber': 'LOTE-B', 'Quantity': 10.21}],
        ])
        self.assertEqual([linea['linea_guia'] for linea in result['source_data']['lineas_base']], [3, 7])

    def test_final_usa_solicitud_confirmada_como_base(self):
        self.solicitud()
        result = self.final()
        self.assertTrue(result['ready_for_post'], result)
        self.assertEqual(result['payload']['FromWarehouse'], 'Z_DESCAR')
        line = result['payload']['StockTransferLines'][0]
        self.assertEqual(line['Quantity'], 27.33)
        self.assertEqual(sum(Decimal(str(b['Quantity'])) for b in line['BatchNumbers']), Decimal('27.33'))
        self.assertEqual((line['BaseType'], line['BaseEntry'], line['BaseLine']), ('InventoryTransferRequest', 123, 0))

    def test_tk_distinto_a_solicitud_bloquea(self):
        self.solicitud()
        self.detalle.CDO_CESTANQUE_DESTINO = 'TK08'
        self.detalle.save()
        self.citacion._state.fields_cache.pop('detalle_operacional', None)
        self.assertIn('difieren', ' '.join(self.final()['errors']))

    def test_menor_con_varios_lotes_no_requiere_distribucion_manual(self):
        self.solicitud()
        with patch.object(sap, 'get_exit_weight_from_citation', return_value=Decimal(20000)):
            result = self.final()
        self.assertTrue(result['ready_for_post'], result)
        self.assertEqual(result['payload']['StockTransferLines'][0]['Quantity'], 20)
        self.assertEqual(result['payload']['StockTransferLines'][0]['BatchNumbers'], [
            {'BatchNumber': 'LOTE-MP-800040-508-01', 'Quantity': 18.0895},
            {'BatchNumber': 'LOTE-MP-800040-503-01', 'Quantity': 1.9105},
        ])
        self.assertEqual(flujo.guia_citacion(self.citacion), guia())

    def test_guia_31312_peso_igual_y_reducido_usan_base_465_y_batchnumbers(self):
        snapshot = self.preparar_guia_31312()
        for kg in ('20420', '20100', '12000', '5100', '4500'):
            with self.subTest(kg=kg), patch.object(
                    sap, 'get_exit_weight_from_citation', return_value=Decimal(kg)):
                result = self.final()
                self.assertTrue(result['ready_for_post'], result)
                line = result['payload']['StockTransferLines'][0]
                self.assertEqual((line['BaseType'], line['BaseEntry'], line['BaseLine']), ('InventoryTransferRequest', 465, 0))
                self.assertNotEqual(line['BaseEntry'], snapshot['doc_entry'])
                self.assertEqual(sum(Decimal(str(b['Quantity'])) for b in line['BatchNumbers']), Decimal(kg) / 1000)
                self.assertTrue({b['BatchNumber'] for b in line['BatchNumbers']} <=
                    {b['batch_number'] for b in snapshot['lines'][0]['batches']})
                self.assertEqual(line['Quantity'], float(Decimal(kg) / 1000))
                self.assertEqual(result['source_data']['guia'], snapshot)
                self.assertEqual(result['source_data']['tratamiento_lotes'], 'LOTES_GUIA_VERIFICADOS_EN_ORIGEN')
        self.assertEqual(flujo.guia_citacion(self.citacion), snapshot)

    def test_guia_31312_peso_superior_sigue_bloqueado(self):
        self.preparar_guia_31312()
        with patch.object(sap, 'get_exit_weight_from_citation', return_value=Decimal(20430)):
            result = self.final()
        self.assertFalse(result['ready_for_post'])
        self.assertEqual(result['payload'], {})
        self.assertIn('supera la cantidad autorizada', ' '.join(result['errors']))

    def test_guia_31312_cantidad_abierta_insuficiente_bloquea(self):
        self.preparar_guia_31312()
        filas = filas_solicitud_confirmada(self.citacion)
        filas[0]['open_quantity'] = Decimal('20.09')
        with patch.object(sap, 'get_exit_weight_from_citation', return_value=Decimal(20100)), patch.object(
                sap, 'consultar_lineas_solicitud_base', return_value=filas):
            result = self.final()
        self.assertFalse(result['ready_for_post'])
        self.assertEqual(result['payload'], {})
        error = ' '.join(result['errors'])
        for detalle in ('línea 0', 'Requerido: 20.1 MT', 'Abierto: 20.09 MT'):
            self.assertIn(detalle, error)

    @override_settings(QA_PESAJE=True, QA_PESAJE_SBH=True)
    def test_guia_31312_preview_qa_y_envio_comparten_payload_y_auditoria(self):
        snapshot = self.preparar_guia_31312()
        request = self.factory.post('/', {'_empresa_id': '2'})
        request.user = self.ar
        cliente = MagicMock()
        cliente.post_stock_transfer.return_value = {'status_code': 201, 'data': {'DocEntry': 602, 'DocNum': 89}}
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
                views, 'obtener_paso_activo_operacion', return_value=('Autorizar Salida', [], set())), patch.object(
                sap, '_transaccion_abierta', return_value=False), patch.object(
                sap, 'SapServiceLayerClient', return_value=cliente):
            sap.guardar_peso_qa_final(self.citacion, self.ar, '20100')
            antes = (OPERACION_PLANTA_LOG.objects.count(), DATO_OPERACION.objects.count())
            preview = http.documento(request, self.citacion.pk, 'final', 'preview')
            self.assertEqual(preview.status_code, 200, preview.content)
            respuesta = json.loads(preview.content)
            self.assertTrue(respuesta['success'], respuesta)
            self.assertTrue(respuesta['read_only'])
            payload = respuesta['preview']['payload']
            cliente.post_stock_transfer.assert_not_called()
            self.assertEqual((OPERACION_PLANTA_LOG.objects.count(), DATO_OPERACION.objects.count()), antes)
            self.assertEqual(sap.estado(self.citacion, 'final')['estado'], 'NO_CREADO')
            self.assertEqual(payload['FromWarehouse'], 'Z_DESCAR')
            self.assertEqual(payload['ToWarehouse'], 'TK04')
            self.assertEqual(payload['StockTransferLines'], [{
                'ItemCode': '800040', 'Quantity': 20.1,
                'FromWarehouseCode': 'Z_DESCAR', 'WarehouseCode': 'TK04',
                'BaseType': 'InventoryTransferRequest', 'BaseEntry': 465, 'BaseLine': 0,
                'BatchNumbers': [
                    {'BatchNumber': 'LOTE-MP-800040-471-01', 'Quantity': 5.1},
                    {'BatchNumber': 'LOTE-MP-800040-472-01', 'Quantity': 10.21},
                    {'BatchNumber': 'LOTE-MP-800040-473-01', 'Quantity': 4.79},
                ],
            }])
            envio = http.documento(request, self.citacion.pk, 'final', 'crear')
            self.assertEqual(envio.status_code, 200, envio.content)
        cliente.post_stock_transfer.assert_called_once_with(payload)
        audit = json.loads(OPERACION_PLANTA_LOG.objects.get(
            CI_NID=self.citacion, OPL_CPASO=sap.DOCUMENTOS['final'][1],
        ).OPL_COBSERVACION)
        for campo, valor in {'base_type': 1250000001, 'base_entry': 465, 'base_line': 0,
                             'solicitud_docentry': 465, 'solicitud_docnum': 15}.items():
            self.assertEqual(audit[campo], valor)
            self.assertEqual(audit['source'][campo], valor)
        self.assertEqual(audit['source']['guia'], snapshot)
        self.assertEqual(audit['base_type_service_layer'], 'InventoryTransferRequest')
        self.assertNotIn('lotes_transferidos', audit['source'])
        self.assertEqual(audit['source']['cantidad_guia_sap_mt'], '20.42')
        self.assertEqual(Decimal(audit['source']['cantidad_final_mt']), Decimal('20.10'))
        self.assertEqual(audit['peso_real_kg'], '27330')
        self.assertEqual(audit['peso_utilizado_sap_kg'], '20100')
        self.assertEqual(flujo.guia_citacion(self.citacion), snapshot)

    def test_peso_final_mayor_a_solicitud_bloquea_con_cantidades(self):
        self.solicitud()
        with patch.object(sap, 'get_exit_weight_from_citation', return_value=Decimal(30000)):
            error = ' '.join(self.final()['errors'])
        self.assertIn('supera la cantidad autorizada', error)
        self.assertIn('30 MT', error)
        self.assertIn('27.33 MT', error)

    def test_peso_menor_con_lote_unico_usa_cantidad_exacta(self):
        self.solicitud()
        guia_un_lote = guia()
        guia_un_lote['lines'][0]['batches'] = [{'batch_number': 'LOTE-UNICO', 'quantity': '27.33'}]
        flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, guia_un_lote)
        with patch.object(sap, 'consultar_guia', return_value=guia_un_lote), patch.object(
                sap, 'get_exit_weight_from_citation', return_value=Decimal(20100)):
            result = self.final()
        self.assertTrue(result['ready_for_post'], result)
        line = result['payload']['StockTransferLines'][0]
        self.assertEqual(line['Quantity'], 20.1)
        self.assertEqual(line['BatchNumbers'], [{'BatchNumber': 'LOTE-UNICO', 'Quantity': 20.1}])
        self.assertEqual(line['BaseEntry'], 123)

    @override_settings(QA_PESAJE=True, QA_PESAJE_SBH=True)
    def test_peso_qa_persiste_separado_del_ticket_y_flag_false_lo_ignora(self):
        self.solicitud()
        with patch.object(views, 'obtener_paso_activo_operacion', return_value=('Autorizar Salida', [], set())):
            with self.assertRaisesMessage(ValueError, 'supera la cantidad autorizada'):
                sap.guardar_peso_qa_final(self.citacion, self.ar, '28000')
            resumen = sap.guardar_peso_qa_final(self.citacion, self.ar, '20400')
        self.assertEqual(resumen['peso_real_kg'], '27330')
        self.assertEqual(resumen['peso_utilizado_sap_kg'], '20400')
        self.assertTrue(resumen['peso_qa_modificado'])
        self.assertEqual(resumen['usuario_modificacion'], self.ar.pk)
        self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO=sap.CAMPO_PESO_QA_FINAL,
        ).exists())
        with override_settings(QA_PESAJE=False):
            self.assertEqual(sap.resumen_peso_final(self.citacion)['peso_utilizado_sap_kg'], '27330')
            with self.assertRaises(PermissionError):
                sap.guardar_peso_qa_final(self.citacion, self.ar, '20000')

    def test_preview_final_no_crea_documento_y_flag_false_bloquea_solo_pruebas(self):
        self.solicitud()
        request = self.factory.post('/', {'_empresa_id': '2'})
        request.user = self.ar
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
                views, 'obtener_paso_activo_operacion', return_value=('Autorizar Salida', [], set())), patch.object(
                sap, 'SapServiceLayerClient') as client:
            response = http.documento(request, self.citacion.pk, 'final', 'preview')
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(json.loads(response.content)['preview']['payload'], self.final()['payload'])
            self.assertFalse(sap.estado(self.citacion, 'final')['created'])
            client.assert_not_called()
            with override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False):
                for accion in ('preview', 'peso-qa'):
                    self.assertEqual(http.documento(request, self.citacion.pk, 'final', accion).status_code, 403)

    def test_ui_flag_false_oculta_pruebas_y_conserva_accion_final(self):
        html = render_to_string('home/CITACION/_transferencia_sbh_final.html', {
            'transferencia_sbh_v2': True, 'citacion': self.citacion,
            'transferencia_sbh_puede_final': True, 'transferencia_sbh_preview_enabled': False,
            'transferencia_sbh_final': {'estado': 'NO_CREADO'},
        })
        self.assertNotIn('Previsualizar transferencia SAP', html)
        self.assertIn('COMPLETAR TRANSFERENCIA SAP', html)
        self.assertNotIn('Guardar peso QA', html)

    def test_solicitud_base_no_disponible_en_sap_bloquea(self):
        self.solicitud()
        with patch.object(sap, 'consultar_lineas_solicitud_base', return_value=[]):
            self.assertFalse(self.final()['ready_for_post'])

    def test_final_timeout_y_doble_click(self):
        self.solicitud()
        client = MagicMock()
        client.post_stock_transfer.side_effect = TimeoutError('timeout')
        with patch.object(views, 'obtener_paso_activo_operacion', return_value=('Autorizar Salida', [], set())), patch.object(sap, 'SapServiceLayerClient', return_value=client), patch.object(sap, '_transaccion_abierta', return_value=False):
            self.assertFalse(sap.enviar_documento(self.citacion, self.ar, 'final')['success'])
            self.assertFalse(sap.enviar_documento(self.citacion, self.ar, 'final')['success'])
        self.assertEqual(sap.estado(self.citacion, 'final')['estado'], 'INCIERTO')
        client.post_stock_transfer.assert_called_once()

    def test_final_envio_confirmado_es_idempotente(self):
        self.solicitud()
        client = MagicMock()
        client.post_stock_transfer.return_value = {'data': {'DocEntry': 600}, 'status_code': 201}
        with patch.object(views, 'obtener_paso_activo_operacion', return_value=('Autorizar Salida', [], set())), patch.object(sap, 'SapServiceLayerClient', return_value=client), patch.object(sap, '_transaccion_abierta', return_value=False):
            self.assertTrue(sap.enviar_documento(self.citacion, self.ar, 'final')['success'])
            self.assertTrue(sap.enviar_documento(self.citacion, self.ar, 'final')['reused'])
        client.post_stock_transfer.assert_called_once()

    def test_stock_transfer_owtr_existente_no_post_y_conserva_auditoria(self):
        self.solicitud()
        with patch.object(views, 'obtener_paso_activo_operacion', return_value=('Autorizar Salida', [], set())), patch.object(
                sap, '_transaccion_abierta', return_value=False), patch.object(
                sap, 'buscar_existente', return_value={'DocEntry': 987, 'DocNum': 65}), patch.object(
                sap, 'SapServiceLayerClient') as client:
            result = sap.enviar_documento(self.citacion, self.ar, 'final')
        self.assertFalse(result['success'])
        self.assertEqual(sap.estado(self.citacion, 'final')['estado'], 'PENDIENTE_CONCILIACION')
        client.assert_not_called()
        audit = json.loads(OPERACION_PLANTA_LOG.objects.get(
            CI_NID=self.citacion, OPL_CPASO=sap.DOCUMENTOS['final'][1],
        ).OPL_COBSERVACION)
        self.assertEqual(audit['response']['DocEntry'], 987)

    def test_stock_transfer_http400_es_rechazado_y_reintentable(self):
        self.solicitud()
        response = Response()
        response.status_code = 400
        client = MagicMock()
        client.post_stock_transfer.side_effect = HTTPError('SAP 400', response=response)
        with patch.object(views, 'obtener_paso_activo_operacion', return_value=('Autorizar Salida', [], set())), patch.object(
                sap, '_transaccion_abierta', return_value=False), patch.object(
                sap, 'SapServiceLayerClient', return_value=client):
            result = sap.enviar_documento(self.citacion, self.ar, 'final')
        self.assertFalse(result['success'])
        self.assertEqual(sap.estado(self.citacion, 'final')['estado'], 'RECHAZADO')
        self.assertFalse(sap.estado(self.citacion, 'final')['blocked'])
        client.post_stock_transfer.assert_called_once()

    def test_calidad_no_aprueba_sin_confirmacion_sap(self):
        self.calidad.RCO_CESTADO = 'PENDIENTE'
        self.calidad.save()
        with patch.object(sap, 'solicitud_post_calidad') as evento, self.captureOnCommitCallbacks(execute=True):
            with self.assertRaisesMessage(ValueError, 'antes de aprobar Calidad'):
                calidad_service.procesar_resultado_calidad(self.citacion, 'APROBADO', 'MANUAL_CALIDAD', usuario=self.qa,
                    responsable_sistema='MANUAL_CALIDAD', enviar_draft_post_commit=False)
            self.calidad.refresh_from_db()
            self.assertEqual(self.calidad.RCO_CESTADO, 'PENDIENTE')
            evento.assert_not_called()
        evento.assert_not_called()

    def test_aprobacion_envia_payload_preview_antes_de_guardar_calidad(self):
        self.calidad.RCO_CESTADO = 'PENDIENTE'
        self.calidad.save()
        payload = sap.build_documento(self.citacion, 'solicitud')['payload']
        self.assertTrue(payload)
        client = MagicMock()
        client.post_inventory_transfer_request.return_value = {'data': {'DocEntry': 500}, 'status_code': 201}
        with patch.object(sap, 'SapServiceLayerClient', return_value=client), \
                patch.object(sap, '_transaccion_abierta', return_value=False), \
                patch.object(views, 'obtener_paso_activo_operacion', return_value=(views.PASO_ANALISIS_CALIDAD, ['CALIDAD'], set())), \
                patch.object(sap, 'solicitud_post_calidad') as evento:
            with self.captureOnCommitCallbacks(execute=True):
                result = sap.aprobar_calidad(self.citacion, self.qa, 'conforme')
                self.assertTrue(result['success'], result)
            client.post_inventory_transfer_request.assert_called_once_with(payload)
            evento.assert_not_called()
        client.post_stock_transfer.assert_not_called()
        self.assertTrue(sap.estado(self.citacion, 'solicitud')['created'])
        self.calidad.refresh_from_db()
        self.assertEqual(self.calidad.RCO_CESTADO, 'APROBADO')

    def test_rollback_calidad_no_dispara_solicitud(self):
        self.solicitud()
        self.calidad.RCO_CESTADO = 'PENDIENTE'
        self.calidad.save()
        with patch.object(sap, 'solicitud_post_calidad') as evento, self.captureOnCommitCallbacks(execute=True):
            with self.assertRaisesMessage(ValueError, 'rollback'), transaction.atomic():
                calidad_service.procesar_resultado_calidad(self.citacion, 'APROBADO', 'MANUAL_CALIDAD', usuario=self.ar,
                    responsable_sistema='MANUAL_CALIDAD', enviar_draft_post_commit=False)
                raise ValueError('rollback')
        evento.assert_not_called()
        self.calidad.refresh_from_db()
        self.assertEqual(self.calidad.RCO_CESTADO, 'PENDIENTE')

    def test_calidad_rechazada_no_agenda_solicitud(self):
        self.calidad.RCO_CESTADO = 'PENDIENTE'
        self.calidad.save()
        with patch.object(sap, 'solicitud_post_calidad') as evento, self.captureOnCommitCallbacks(execute=True):
            calidad_service.procesar_resultado_calidad(self.citacion, 'RECHAZADO', 'MANUAL_CALIDAD', observacion='rechazo', usuario=self.ar,
                responsable_sistema='MANUAL_CALIDAD', enviar_draft_post_commit=False)
        evento.assert_not_called()

    def test_pasos_son_los_efectivos_de_estanque(self):
        expected = [(n,p) for n,p in views.FLUJOS_OPERACION_PLANTA['RECEPCION ESTANQUE SBH'] if n != views.PASO_BORRADOR_SAP]
        nombre, steps = views.obtener_pasos_operacion_citacion(self.citacion)
        self.assertEqual(steps, expected)
        self.assertEqual(nombre, 'RECEPCION TRANSFERENCIA SBH')
        self.assertFalse(views.requiere_borrador_sap_recepcion_para_avanzar(self.citacion))

    def test_etapa_tecnica_no_salta_pasos(self):
        with patch.object(views, 'obtener_boton_operacional_desde_etapa_tecnica', return_value='Ciclo Descarga'):
            self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], 'Pesaje Entrada')

    def test_estado_preoperacional_no_ofrece_operacion_planta(self):
        with patch.object(views, 'citacion_habilitada_operacion', return_value=False):
            result = views._estado_camion_payload(self.citacion)
        self.assertNotIn('operacion-planta', result['accion_url'])
        self.assertEqual(result['responsable_actual'], 'ASISTENTE RECEPCION')

    def test_preparacion_no_puede_modificar_tk(self):
        with patch.object(views, '_obtener_estanque_confirmado_recepcion_estanque_sbh', return_value='TK10'), patch.object(views, '_obtener_campo_preparacion_descarga') as campo:
            campo.return_value = DATO_OPERACION.objects.filter(CI_NID=self.citacion).first().CAMP_NID
            metadata = views._registrar_preparacion_descarga(self.citacion, self.cd, 'Sitio 1', 'Bomba 2', 'TK99', 'ok')
        self.assertEqual(metadata['estanque_destino'], 'TK10')

    def test_cierre_exige_documento_final(self):
        self.solicitud()
        with self.assertRaisesMessage(ValueError, 'completar la transferencia'):
            sap.validar_continuacion(self.citacion, final=True)
        self.log('final')
        sap.validar_continuacion(self.citacion, final=True)

    def test_autorizar_salida_v2_exige_stock_transfer_y_conforme_si(self):
        self.solicitud()
        def autorizar(data):
            request = self.factory.post('/', {'_empresa_id': '2', **data})
            request.user = self.ar
            with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
                    views, 'aplica_timbraje_recepcion', return_value=False), patch.object(
                    views, 'obtener_paso_activo_operacion', return_value=(
                        views.PASO_AUTORIZAR_SALIDA, ['ASISTENTE RECEPCION'], set())):
                return views.ajax_operacion_planta_autorizar_salida(request, self.citacion.pk)
        self.assertEqual(autorizar({'accion': 'guardar_conformidad', 'recepcion_conforme': 'SI'}).status_code, 409)
        self.assertEqual(autorizar({'recepcion_conforme': 'SI'}).status_code, 409)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO=views.PASO_AUTORIZAR_SALIDA,
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        ).exists())
        self.log('final')
        self.assertEqual(autorizar({'recepcion_conforme': 'NO'}).status_code, 409)
        respuesta = autorizar({'recepcion_conforme': 'SI', 'observacion_descarga': 'conforme'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO=views.PASO_AUTORIZAR_SALIDA,
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        ).exists())

    def test_historico_sin_marca_conserva_draft_y_fallback(self):
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=flujo.CAMPO_GUIA).delete()
        self.assertEqual(views.obtener_pasos_operacion_citacion(self.citacion)[0], 'RECEPCION BODEGA EXTERNA')
        self.assertTrue(views.requiere_borrador_sap_recepcion_para_avanzar(self.citacion))

    def test_asociacion_compatible_snapshot_e_incompatible_bloqueado(self):
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).delete()
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=flujo.CAMPO_GUIA).delete()
        camion = CAMION_PATIO.objects.get(CI_NID=self.citacion)
        camion.CPA_CNUMERO_GUIA = '32173'
        camion.CPA_CTIPO_RECEPCION = 'TRANSFERENCIA'
        camion.save(update_fields=['CPA_CNUMERO_GUIA', 'CPA_CTIPO_RECEPCION'])
        CAMION_PATIO_TRANSFERENCIA_SBH.objects.create(CPA_NID=camion, CTS_JSNAPSHOT=guia(), US_NID=self.ar)
        flujo.asociar_snapshot(camion, self.citacion, self.ar)
        self.assertTrue(flujo.es_nuevo(self.citacion))
        bad = guia()
        bad['lines'][0]['item_code'] = 'OTRO'
        with self.assertRaisesMessage(ValueError, 'incompatible'):
            flujo.validar_compatibilidad(camion, self.citacion, bad)

    def test_post_manipulado_y_empresa_incorrecta(self):
        request = self.factory.post('/', {'tk_destino':'TK99'})
        request.user = self.ar
        with patch.object(views, 'Verificar_empresa', return_value=2):
            result = http.documento(request, self.citacion.pk, 'final', 'crear')
        self.assertEqual(result.status_code, 409)
        with patch.object(views, 'Verificar_empresa', return_value=1):
            self.assertEqual(http.documento(request, self.citacion.pk, 'final', 'crear').status_code, 403)

    def test_ui_muestra_boton_final_y_tk_readonly(self):
        html = render_to_string('home/CITACION/_transferencia_sbh_final.html', {
            'transferencia_sbh_v2': True, 'citacion': self.citacion,
            'transferencia_sbh_puede_final': True, 'transferencia_sbh_tk': 'TK10',
            'transferencia_sbh_origen': 'Z_DESCAR', 'transferencia_sbh_preview_enabled': True,
            'transferencia_sbh_peso': {'peso_real_kg': '27330', 'peso_utilizado_sap_kg': '27330',
                'cantidad_solicitada_mt': '27.33', 'cantidad_transferida_mt': '27.33'},
            'transferencia_sbh_final': {'estado': 'NO_CREADO', 'created': False, 'blocked': False},
        })
        self.assertIn('COMPLETAR TRANSFERENCIA SAP', html)
        self.assertIn('Previsualizar transferencia SAP', html)
        self.assertIn('TK10', html)
        self.assertEqual(html.count('op-transferencia-sbh-final-card'), 1)
        self.assertIn('op-transferencia-sbh-final-details', html)
        self.assertNotIn('op-field-summary-card', html)
        self.assertNotIn('btn-autorizar-salida-operacion', html)
        self.assertNotIn('<select', html)

    def registrar(self, documento=True, fallo_adjunto=False):
        conductor = CONDUCTOR.objects.create(EP_NID=self.empresa, US_NID=self.ar,
            CON_CNOMBRE='Conductor', CON_CAPELLIDO='Prueba', CON_CRUT='19455116-9')
        data = {'_empresa_id': '2', 'es_despacho': 'TRANSFERENCIA', 'numero_guia': '32173',
                'transporte_a_cargo': 'CLIENTE', 'conductor': 'Conductor', 'conductor_id': conductor.pk,
                'transportista': 'Transporte', 'transportista_id': '77', 'patente': 'AAAA14',
                'rut_conductor': '19455116-9', 'telefono_codigo_pais': '+56', 'telefono_conductor': '912345678'}
        if documento:
            data['archivos_documentos'] = SimpleUploadedFile('guia.pdf', b'%PDF-test', content_type='application/pdf')
        request = self.factory.post('/camiones-patio/registrar/', data)
        request.user = self.ar
        transportistas = MagicMock()
        transportistas.filter.return_value.first.return_value = SimpleNamespace(SN_CRAZONSOCIAL='Transportista SBH')
        with tempfile.TemporaryDirectory() as root, override_settings(MEDIA_ROOT=root), ExitStack() as stack:
            stack.enter_context(patch.object(views, 'Verificar_empresa', return_value=2))
            stack.enter_context(patch.object(views, 'queryset_transportistas_validos_ingreso_camion', return_value=transportistas))
            stack.enter_context(patch.object(views.messages, 'success'))
            stack.enter_context(patch.object(views.messages, 'error'))
            from django.http import HttpResponse
            stack.enter_context(patch.object(views, '_render_camiones_patio_registrar', return_value=HttpResponse(status=400)))
            if fallo_adjunto:
                stack.enter_context(patch.object(CAMION_PATIO_ADJUNTO.objects, 'create', side_effect=OSError('almacenamiento falló')))
            return views.CAMIONES_PATIO_REGISTRAR(request)

    def test_registro_guarda_snapshot_transporte_y_no_asocia(self):
        response = self.registrar()
        self.assertEqual(response.status_code, 302)
        camion = CAMION_PATIO.objects.get(CPA_CPATENTE='AAAA14')
        self.assertIsNone(camion.CI_NID_id)
        self.assertEqual(camion.CPA_CESTADO, CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION)
        self.assertEqual(camion.transporte_a_cargo, 'TERRAMAR')
        self.assertEqual(camion.CPA_CINSUMO_DECLARADO_GUIA, 'ACEITE DE LINO')
        self.assertEqual(flujo.guia_camion(camion)['doc_entry'], 37193)

    def test_registro_sin_adjuntos_no_crea_camion_ni_snapshot(self):
        antes = (CAMION_PATIO.objects.count(), CAMION_PATIO_TRANSFERENCIA_SBH.objects.count(), SYSLOGGER.objects.count())
        self.assertEqual(self.registrar(documento=False).status_code, 400)
        self.assertEqual(antes, (CAMION_PATIO.objects.count(), CAMION_PATIO_TRANSFERENCIA_SBH.objects.count(), SYSLOGGER.objects.count()))

    def test_fallo_adjunto_rollback_ingreso_y_guia(self):
        antes = (CAMION_PATIO.objects.count(), CAMION_PATIO_TRANSFERENCIA_SBH.objects.count())
        with self.assertRaises(OSError):
            self.registrar(fallo_adjunto=True)
        self.assertEqual(antes, (CAMION_PATIO.objects.count(), CAMION_PATIO_TRANSFERENCIA_SBH.objects.count()))

    def test_asociacion_endpoint_comun_conserva_camion_y_version(self):
        self.registrar()
        camion = CAMION_PATIO.objects.get(CPA_CPATENTE='AAAA14')
        CAMION_PATIO.objects.filter(CI_NID=self.citacion).update(CI_NID=None, CPA_CESTADO=CAMION_PATIO.ESTADO_CANCELADO)
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=flujo.CAMPO_GUIA).delete()
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).delete()
        self.citacion.CI_CESTADO = 'PENDIENTE'
        self.citacion.save(update_fields=['CI_CESTADO'])
        with patch.object(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True):
            views._asociar_camion_patio_a_citacion(camion=camion, citacion=self.citacion, usuario=self.ar,
                empresa=self.empresa, origen='ASOCIACION_MANUAL')
        camion.refresh_from_db()
        self.assertEqual(camion.CI_NID_id, self.citacion.pk)
        self.assertEqual(camion.CPA_CESTADO, CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        self.assertTrue(flujo.es_nuevo(self.citacion))
        self.assertEqual(flujo.guia_citacion(self.citacion)['camion_patio_id'], camion.pk)

    def test_guia_no_acepta_citacion_otra_empresa(self):
        camion = CAMION_PATIO.objects.get(CI_NID=self.citacion)
        otra = copy.copy(self.citacion)
        otra.EP_NID_id = 1
        with self.assertRaisesMessage(ValueError, 'Empresa 2'):
            flujo.validar_compatibilidad(camion, otra, guia())

    def test_historico_con_log_no_se_migra_al_asociar(self):
        camion = CAMION_PATIO.objects.get(CI_NID=self.citacion)
        camion.CPA_CNUMERO_GUIA = '32173'
        with self.assertRaisesMessage(ValueError, 'histórico'):
            flujo.validar_compatibilidad(camion, self.citacion, guia())

    def test_preview_http_no_escribe(self):
        request = self.factory.post('/', {'_empresa_id': '2'})
        request.user = self.ar
        payloads = []
        for estado in ('PENDIENTE', 'RECHAZADO', 'APROBADO'):
            with self.subTest(calidad=estado):
                self.calidad.RCO_CESTADO = estado
                self.calidad.save()
                antes = (DATO_OPERACION.objects.count(), OPERACION_PLANTA_LOG.objects.count(), SYSLOGGER.objects.count())
                with patch.object(views, 'Verificar_empresa', return_value=2), \
                        patch.object(sap, 'enviar_documento') as sender, \
                        patch.object(sap, 'SapServiceLayerClient') as client, CaptureQueriesContext(connection) as queries:
                    response = http.documento(request, self.citacion.pk, 'solicitud', 'preview')
                self.assertEqual(response.status_code, 200)
                data = json.loads(response.content)
                self.assertTrue(data['read_only'])
                self.assertTrue(data['success'], data)
                payloads.append(data['preview']['payload'])
                self.assertEqual(data['preview']['endpoint'], '/InventoryTransferRequests')
                self.assertEqual(data['preview']['status']['estado'], 'NO_CREADO')
                sender.assert_not_called()
                client.assert_not_called()
                client.return_value.post_inventory_transfer_request.assert_not_called()
                client.return_value.post_stock_transfer.assert_not_called()
                self.assertFalse(any(q['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for q in queries))
                self.assertEqual(antes, (DATO_OPERACION.objects.count(), OPERACION_PLANTA_LOG.objects.count(), SYSLOGGER.objects.count()))
                self.calidad.refresh_from_db()
                self.assertEqual(self.calidad.RCO_CESTADO, estado)
                self.detalle.refresh_from_db()
                self.assertEqual(self.detalle.CDO_CESTANQUE_DESTINO, 'TK10')
                self.citacion.refresh_from_db()
                self.assertEqual(self.citacion.CI_CESTADO, 'EN PROCESO')
        self.assertTrue(payloads[0])
        self.assertEqual(payloads[0], payloads[1])
        self.assertEqual(payloads[0], payloads[2])

    def test_preview_sin_resultado_calidad_tambien_construye(self):
        self.calidad.delete()
        with patch.object(sap, 'SapServiceLayerClient') as client:
            result = sap.build_documento(self.citacion, 'solicitud')
        self.assertTrue(result['ready_for_post'], result)
        self.assertTrue(result['payload'])
        client.assert_not_called()

    def test_crear_http_sin_calidad_rechaza_sin_reservar_envio(self):
        self.calidad.RCO_CESTADO = 'PENDIENTE'
        self.calidad.save()
        request = self.factory.post('/', {'_empresa_id': '2'})
        request.user = self.ar
        with patch.object(views, 'Verificar_empresa', return_value=2), \
                patch.object(sap, 'build_documento') as builder, \
                patch.object(sap, '_transaccion_abierta', return_value=False), \
                patch.object(sap, 'SapServiceLayerClient') as client, CaptureQueriesContext(connection) as queries:
            response = http.documento(request, self.citacion.pk, 'solicitud', 'crear')
        self.assertEqual(response.status_code, 409)
        self.assertIn('RECHAZADA', json.loads(response.content)['message'])
        builder.assert_not_called()
        client.assert_not_called()
        self.assertFalse(any(q['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for q in queries))

    def test_preview_error_controlado_no_envia(self):
        request = self.factory.post('/', {'_empresa_id': '2'})
        request.user = self.ar
        for error, detalle in ((ValueError('La guía SAP cambió.'), 'La guía SAP cambió.'),
                               (RuntimeError('SECRET-TECHNICAL-DETAIL'), 'No fue posible validar datos SAP. Contacte a TI.')):
            with self.subTest(error=type(error).__name__), patch.object(views, 'Verificar_empresa', return_value=2), \
                    patch.object(sap, 'consultar_guia', side_effect=error), \
                    patch.object(sap, 'SapServiceLayerClient') as client:
                response = http.documento(request, self.citacion.pk, 'solicitud', 'preview')
                data = json.loads(response.content)
                self.assertFalse(data['success'])
                self.assertTrue(data['read_only'])
                self.assertEqual(data['message'], 'No fue posible construir la previsualización: ' + detalle)
                self.assertNotIn('SECRET-TECHNICAL-DETAIL', response.content.decode())
                client.assert_not_called()

    def test_preview_ui_oculta_json_vacio_o_fallido(self):
        html = render_to_string('home/CITACION/_transferencia_sbh_sap.html', {
            'citacion': self.citacion, 'transferencia_sbh_v2': True,
            'transferencia_sbh_puede_solicitud': True,
            'transferencia_sbh_solicitud': sap.estado(self.citacion, 'solicitud'),
        })
        self.assertIn('id="transferencia-sbh-json"', html)
        self.assertIn('class="mt-3 d-none transferencia-sbh-json"', html)
        self.assertIn('response.ok && data.success && payload', html)
        self.assertIn('Object.keys(payload).length > 0', html)
        self.assertIn('if (previewValido)', html)
        self.assertIn("salida.classList.add('d-none')", html)
        self.assertIn('JSON.stringify(payload, null, 2)', html)
        self.assertIn('No fue posible construir la previsualización', html)

    def test_post_final_sin_perfil_no_llama_sender(self):
        request = self.factory.post('/', {'_empresa_id': '2'})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(sap, 'enviar_documento') as sender:
            self.assertEqual(http.documento(request, self.citacion.pk, 'final', 'crear').status_code, 403)
        sender.assert_not_called()

    def test_no_se_ofrece_draft_para_ingreso_nuevo(self):
        from apps.home import sap_recepcion_transferencia as historico
        self.assertFalse(historico.build_stock_transfer_draft_preview(self.citacion)['ready_for_post'])
        self.assertFalse(views.crear_borrador_sap_recepcion_interno(self.citacion, self.ar)['success'])

    def test_confirmar_salida_cierra_camion_sin_archivar_plan(self):
        from apps.home.models import PERFIL, PERFIL_USUARIO, USERS_EMPRESA
        guardia = get_user_model().objects.create_user('porteria_transferencia')
        perfil = PERFIL.objects.create(US_NID=self.ar, PR_CCODIGO='GUARDIA_PORTERIA', PR_CNOMBRE='GUARDIA_PORTERIA', PR_BHABILITADO=True)
        PERFIL_USUARIO.objects.create(US_NID=guardia, PR_NID=perfil)
        USERS_EMPRESA.objects.create(US_NID=guardia, EP_NID=self.empresa)
        self.solicitud()
        self.log('final')
        _, pasos = views.obtener_pasos_operacion_citacion(self.citacion)
        for nombre, responsables in pasos:
            if nombre != 'Confirmar Salida':
                OPERACION_PLANTA_LOG.objects.create(CI_NID=self.citacion, EP_NID=self.empresa,
                    PL_NID=self.citacion.PL_NID, US_NID=self.ar, OPL_CPASO=nombre,
                    OPL_CPERFIL_RESPONSABLE=' / '.join(responsables), OPL_CESTADO='COMPLETADO')
        request = self.factory.post('/', {'_empresa_id':'2','paso':'Confirmar Salida'})
        request.user = self.ar
        with patch.object(views, 'Verificar_empresa', return_value=2):
            self.assertEqual(views.OPERACION_PLANTA_GUARDAR_PASO(request, self.citacion.pk).status_code, 403)
        request.user = guardia
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.OPERACION_PLANTA_GUARDAR_PASO(request, self.citacion.pk)
        self.assertEqual(response.status_code, 200, response.content)
        self.citacion.refresh_from_db()
        self.assertEqual(self.citacion.CI_CESTADO, 'TERMINADO')
        self.assertIsNotNone(self.citacion.CI_FFECHATERMINO)
        self.assertEqual(CAMION_PATIO.objects.get(CI_NID=self.citacion).CPA_CESTADO, CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA)
        self.citacion.PL_NID.refresh_from_db()
        self.assertFalse(self.citacion.PL_NID.PL_BARCHIVADO)

    def test_detalle_operacion_renderiza_flujo_y_panel_nuevo(self):
        request = self.request(self.ar, 'get')
        request.session = {'empresa_id':2}
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.OPERACION_PLANTA_CITACION(request, self.citacion.pk)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Transferencia SBH — trazabilidad SAP')
        self.assertContains(response, 'RECEPCION TRANSFERENCIA SBH')

    def invocar_cd(self, endpoint, estanque='TK10', method='post'):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            data = {'almacen':'SBH','estanque':estanque,'documentos_revisados':'1'} if method == 'post' else {}
            return endpoint(self.request(self.cd, method, data), self.citacion.pk)

    def test_cd_avanza_heredado_sin_guardar_ni_draft(self):
        self.assertEqual(self.aprobar('27330').status_code, 200)
        with patch.object(views, 'send_goods_receipt_draft_from_peso_guia_to_sap') as draft:
            response = self.invocar_cd(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA)
        self.assertEqual(response.status_code, 200, response.content)
        draft.assert_not_called()
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO='ETA3_ESTANQUE').exists())

    def test_cd_modificacion_sin_guardar_bloquea(self):
        self.assertEqual(self.aprobar('27330').status_code, 200)
        response = self.invocar_cd(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA, 'TK03')
        self.assertEqual(response.status_code, 409, response.content)
        self.detalle.refresh_from_db()
        self.assertEqual(self.detalle.CDO_CESTANQUE_DESTINO, 'TK10')

    def test_cd_puede_guardar_nuevo_tk_antes_de_solicitud(self):
        self.assertEqual(self.aprobar('27330').status_code, 200)
        response = self.invocar_cd(views.PLANIFICACION_CITACION_ESTANQUE, 'TK03')
        self.assertEqual(response.status_code, 200, response.content)
        self.detalle.refresh_from_db()
        self.assertEqual(self.detalle.CDO_CESTANQUE_DESTINO, 'TK03')

    def test_cd_no_modifica_tk_despues_de_solicitud(self):
        self.solicitud()
        self.assertEqual(self.aprobar('27330').status_code, 200)
        response = self.invocar_cd(views.PLANIFICACION_CITACION_ESTANQUE, 'TK03')
        self.assertEqual(response.status_code, 409, response.content)

    def test_reserva_ajena_informa_sin_bloquear_heredado(self):
        from apps.home.models import CITACION, ESTANQUE_RESERVA
        self.assertEqual(self.aprobar('27330').status_code, 200)
        reserva, _ = views.reservar_estanque_citacion(self.citacion, 'SBH', 'TK10', self.ar)
        otra = CITACION.objects.get(pk=self.citacion.pk)
        otra.pk = None
        otra.CI_NCUPO = 2
        otra.save()
        ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).update(CI_NID=otra)
        antes = ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).values().get()
        response = self.invocar_cd(views.PLANIFICACION_CITACION_ESTANQUE, method='get')
        self.assertEqual(response.status_code, 200, response.content)
        data = json.loads(response.content)
        self.assertTrue(data['estanque_persistido_valido'])
        self.assertTrue(data['es_flujo_recepcion_estanque_sbh'])
        self.assertFalse(data['sap_recepcion_preview_enabled'])
        self.assertEqual(data['advertencia_reserva_estanque']['citacion_id'], otra.pk)
        response = self.invocar_cd(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(antes, ESTANQUE_RESERVA.objects.filter(pk=reserva.pk).values().get())


@override_settings(BODEGA_VIRTUAL_PROSESA='Z_DESCAR', SAP_RECEPCION_PREVIEW_ENABLED=True)
class TransferenciaSagaTests(TransactionTestCase):
    """Transacciones reales de prueba; ningún cliente SAP real está permitido."""

    def setUp(self):
        TransferenciaV2Tests.setUpTestData.__func__(type(self))
        TransferenciaV2Tests.setUp(self)
        self.calidad.RCO_CESTADO = 'PENDIENTE'
        self.calidad.save()
        self.stack.enter_context(patch.object(views, 'Verificar_empresa', return_value=2))
        self.stack.enter_context(patch.object(views, 'obtener_paso_activo_operacion',
            return_value=(views.PASO_ANALISIS_CALIDAD, ['CALIDAD'], set())))
        self.client_sap = MagicMock()
        self.client_sap.post_inventory_transfer_request.return_value = {'status_code': 201, 'data': {'DocEntry': 500, 'DocNum': 55}}
        self.stack.enter_context(patch.object(sap, 'SapServiceLayerClient', return_value=self.client_sap))

    def decidir(self):
        request = self.factory.post('/', {'_empresa_id': '2', 'resultado_calidad': 'APROBADO', 'comentario': 'conforme'})
        request.user = self.qa
        return views.ajax_operacion_planta_registrar_resultado_calidad(request, self.citacion.pk)

    def reenviar(self, usuario=None, data=None, accion='reenviar'):
        request = self.factory.post('/', data or {'_empresa_id': '2'})
        request.user = usuario or self.qa
        return http.documento(request, self.citacion.pk, 'solicitud', accion)

    def assert_pendiente(self):
        self.calidad.refresh_from_db()
        self.assertEqual(self.calidad.RCO_CESTADO, 'PENDIENTE')
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion,
            OPL_CPASO=views.PASO_ANALISIS_CALIDAD, OPL_CESTADO='COMPLETADO').exists())

    def rechazo(self, detalle="Update the exchange rate, 'CLP'"):
        response = Response()
        response.status_code = 400
        response._content = json.dumps({'error': {'message': {'value': detalle}}}).encode()
        self.client_sap.post_inventory_transfer_request.side_effect = HTTPError('HTTP 400', response=response)
        return self.decidir()

    def test_aprobar_envia_folio_numerico_de_la_guia_de_origen(self):
        snapshot = guia()
        snapshot.update(folio='56', doc_entry=34892, doc_num=29091)
        linea = snapshot['lines'][0]
        linea.update(quantity='20.42', batch_quantity='20.4200', batches=[
            {'batch_number': 'LOTE-MP-800040-472-01', 'quantity': '10.2405'},
            {'batch_number': 'LOTE-MP-800040-473-01', 'quantity': '10.1795'},
        ])
        flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, snapshot)
        self.detalle.CDO_CESTANQUE_DESTINO = 'TK07'
        self.detalle.save(update_fields=['CDO_CESTANQUE_DESTINO'])
        self.citacion.refresh_from_db()
        with patch.object(sap, 'consultar_guia', return_value=snapshot):
            respuesta = self.decidir()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.client_sap.post_inventory_transfer_request.assert_called_once()
        enviado = self.client_sap.post_inventory_transfer_request.call_args.args[0]
        self.assertIs(type(enviado['FolioNumber']), int)
        self.assertEqual(enviado['FolioNumber'], 56)
        self.assertEqual(enviado['Reference2'], str(self.citacion.pk))
        self.assertEqual((enviado['FromWarehouse'], enviado['ToWarehouse']), ('Z_DESCAR', 'TK07'))
        self.assertEqual(enviado['StockTransferLines'], [{
            'ItemCode': '800040', 'Quantity': 20.42,
            'FromWarehouseCode': 'Z_DESCAR', 'WarehouseCode': 'TK07',
        }])
        self.assertNotIn('Printed', enviado)
        self.assertNotIn('FolioPrefixString', enviado)
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['payload'], enviado)

    def test_folio_invalido_bloquea_aprobacion_antes_del_envio(self):
        for folio in (None, '', '  ', '0', '-1', '56.5', 'GD56', '2147483648'):
            with self.subTest(folio=folio):
                flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, dict(guia(), folio=folio))
                respuesta = self.decidir()
                self.assertEqual(respuesta.status_code, 409, respuesta.content)
                self.assertIn('folio', json.loads(respuesta.content)['message'].lower())
                self.assert_pendiente()
        self.client_sap.login.assert_not_called()
        self.client_sap.post_inventory_transfer_request.assert_not_called()

    def test_folio_distinto_en_relectura_no_envia_ni_aprueba(self):
        with patch.object(sap, 'consultar_guia', return_value=dict(guia(), folio='99')):
            respuesta = self.decidir()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('folio', json.loads(respuesta.content)['message'].lower())
        self.assert_pendiente()
        self.client_sap.post_inventory_transfer_request.assert_not_called()

    def test_exito_confirma_sap_antes_de_aprobar_sin_transaccion_remota(self):
        payload = sap.build_documento(self.citacion, 'solicitud')['payload']
        def post(data):
            self.assertFalse(connection.in_atomic_block)
            self.assert_pendiente()
            self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'ENVIANDO')
            return {'status_code': 201, 'data': {'DocEntry': 500, 'DocNum': 55}}
        self.client_sap.post_inventory_transfer_request.side_effect = post
        with patch.object(sap, 'solicitud_post_calidad') as evento:
            response = self.decidir()
        self.assertEqual(response.status_code, 200, response.content)
        self.calidad.refresh_from_db()
        self.assertEqual(self.calidad.RCO_CESTADO, 'APROBADO')
        self.assertTrue(sap.estado(self.citacion, 'solicitud')['created'])
        self.client_sap.post_inventory_transfer_request.assert_called_once_with(payload)
        self.client_sap.post_stock_transfer.assert_not_called()
        evento.assert_not_called()
        audit = json.loads(OPERACION_PLANTA_LOG.objects.get(OPL_CPASO=sap.DOCUMENTOS['solicitud'][1]).OPL_COBSERVACION)
        self.assertEqual(audit['origen_envio'], 'AUTO_CALIDAD')
        for key in ('estado', 'endpoint', 'payload', 'source', 'usuario', 'fecha_intento', 'fecha_resultado', 'status_code', 'response', 'error'):
            self.assertIn(key, audit)

    def test_stock_transfer_final_por_url_sin_atomic_y_con_auditoria_peso(self):
        payload_solicitud = sap.build_documento(self.citacion, 'solicitud')['payload']
        TransferenciaV2Tests.log(self, 'solicitud', payload=payload_solicitud)
        self.calidad.RCO_CESTADO = 'APROBADO'
        self.calidad.save(update_fields=['RCO_CESTADO'])
        self.client.force_login(self.ar)
        url = reverse('transferencia_sbh_documento', args=[self.citacion.pk, 'final', 'crear'])
        def post(payload):
            self.assertFalse(connection.in_atomic_block)
            self.assertEqual(sap.estado(self.citacion, 'final')['estado'], 'ENVIANDO')
            return {'status_code': 201, 'data': {'DocEntry': 601, 'DocNum': 88}}
        self.client_sap.post_stock_transfer.side_effect = post
        with patch.object(views, 'obtener_paso_activo_operacion', return_value=('Autorizar Salida', ['ASISTENTE RECEPCION'], set())), patch.dict(
                connection.settings_dict, {'ATOMIC_REQUESTS': True}):
            response = self.client.post(url, {'_empresa_id': '2'})
            repetido = self.client.post(url, {'_empresa_id': '2'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(repetido.status_code, 200, repetido.content)
        self.client_sap.post_stock_transfer.assert_called_once()
        self.assertNotIn('FolioNumber', self.client_sap.post_stock_transfer.call_args.args[0])
        estado_final = sap.estado(self.citacion, 'final')
        self.assertEqual(estado_final['docentry'], 601)
        audit = json.loads(OPERACION_PLANTA_LOG.objects.get(
            CI_NID=self.citacion, OPL_CPASO=sap.DOCUMENTOS['final'][1],
        ).OPL_COBSERVACION)
        self.assertEqual(audit['peso_real_kg'], '27330')
        self.assertEqual(audit['peso_utilizado_sap_kg'], '27330')
        self.assertFalse(audit['peso_qa_modificado'])

    @override_settings(QA_PESAJE=True, QA_PESAJE_SBH=True)
    def test_stock_transfer_final_qa_audita_peso_real_y_modificado(self):
        payload_solicitud = sap.build_documento(self.citacion, 'solicitud')['payload']
        TransferenciaV2Tests.log(self, 'solicitud', payload=payload_solicitud)
        self.calidad.RCO_CESTADO = 'APROBADO'
        self.calidad.save(update_fields=['RCO_CESTADO'])
        guia_un_lote = guia()
        guia_un_lote['lines'][0]['batches'] = [{'batch_number': 'LOTE-UNICO', 'quantity': '27.33'}]
        flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, guia_un_lote)
        self.client_sap.post_stock_transfer.return_value = {
            'status_code': 201, 'data': {'DocEntry': 602, 'DocNum': 89},
        }
        self.client.force_login(self.ar)
        url = reverse('transferencia_sbh_documento', args=[self.citacion.pk, 'final', 'crear'])
        with patch.object(sap, 'consultar_guia', return_value=guia_un_lote), patch.object(
                views, 'obtener_paso_activo_operacion', return_value=('Autorizar Salida', ['ASISTENTE RECEPCION'], set())):
            sap.guardar_peso_qa_final(self.citacion, self.ar, '20100')
            response = self.client.post(url, {'_empresa_id': '2'})
        self.assertEqual(response.status_code, 200, response.content)
        payload = self.client_sap.post_stock_transfer.call_args.args[0]
        self.assertEqual(payload['StockTransferLines'][0]['Quantity'], 20.1)
        audit = json.loads(OPERACION_PLANTA_LOG.objects.get(
            CI_NID=self.citacion, OPL_CPASO=sap.DOCUMENTOS['final'][1],
        ).OPL_COBSERVACION)
        self.assertEqual(audit['peso_real_kg'], '27330')
        self.assertEqual(audit['peso_utilizado_sap_kg'], '20100')
        self.assertEqual(audit['cantidad_solicitada_mt'], '27.33')
        self.assertEqual(audit['cantidad_transferida_mt'], '20.1')
        self.assertTrue(audit['peso_qa_modificado'])
        self.assertEqual(audit['usuario_modificacion'], self.ar.pk)

    def test_http_400_conserva_calidad_y_historial_muestra_detalle(self):
        antes = RESULTADO_CALIDAD_HISTORIAL.objects.count()
        response = self.rechazo()
        self.assertEqual(response.status_code, 409)
        self.assert_pendiente()
        self.assertEqual(RESULTADO_CALIDAD_HISTORIAL.objects.count(), antes)
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'RECHAZADO')
        data = json.loads(response.content)
        self.assertIn("Update the exchange rate, 'CLP'", data['message'])
        self.assertIn('reenviar la solicitud en modo QA', data['message'])
        # APROBAR no puede convertirse en otro botón de reenvío sin el flag.
        self.assertEqual(self.decidir().status_code, 409)
        self.client_sap.post_inventory_transfer_request.assert_called_once()

    def test_timeout_incierto_bloquea_ambos_caminos(self):
        self.client_sap.post_inventory_transfer_request.side_effect = TimeoutError('secreto técnico')
        response = self.decidir()
        self.assertEqual(response.status_code, 409)
        self.assert_pendiente()
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'INCIERTO')
        self.assertIn('No vuelva a enviar', json.loads(response.content)['message'])
        self.assertNotIn('secreto técnico', response.content.decode())
        self.assertEqual(self.reenviar().status_code, 409)
        self.assertEqual(self.decidir().status_code, 409)
        self.client_sap.post_inventory_transfer_request.assert_called_once()

    def test_5xx_y_conexion_interrumpida_son_inciertos(self):
        response = Response()
        response.status_code = 500
        for error in (ConnectionError('red interrumpida'), HTTPError('SAP 500', response=response)):
            with self.subTest(error=type(error).__name__):
                OPERACION_PLANTA_LOG.objects.filter(OPL_CPASO=sap.DOCUMENTOS['solicitud'][1]).delete()
                self.client_sap.post_inventory_transfer_request.side_effect = error
                self.assertEqual(self.decidir().status_code, 409)
                self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'INCIERTO')
                self.assert_pendiente()
                self.assertEqual(self.reenviar().status_code, 409)

    def test_respuesta_sin_docentry_valido_es_incierta(self):
        for value in (None, 0, -1, True, 'error'):
            with self.subTest(value=value):
                OPERACION_PLANTA_LOG.objects.filter(OPL_CPASO=sap.DOCUMENTOS['solicitud'][1]).delete()
                self.client_sap.post_inventory_transfer_request.return_value = {'status_code': 201, 'data': {'DocEntry': value}}
                self.assertEqual(self.decidir().status_code, 409)
                self.assert_pendiente()
                self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'INCIERTO')

    def test_reenvio_confirma_sap_pero_requiere_nueva_decision_calidad(self):
        payload = sap.build_documento(self.citacion, 'solicitud')['payload']
        self.rechazo()
        self.client_sap.post_inventory_transfer_request.side_effect = None
        response = self.reenviar(usuario=self.ar)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn('Vuelva a aprobar Calidad', json.loads(response.content)['message'])
        self.assert_pendiente()
        self.assertTrue(sap.estado(self.citacion, 'solicitud')['created'])
        self.assertEqual(self.client_sap.post_inventory_transfer_request.call_count, 2)
        self.assertEqual(self.client_sap.post_inventory_transfer_request.call_args.args[0], payload)
        audit = json.loads(OPERACION_PLANTA_LOG.objects.filter(OPL_CPASO=sap.DOCUMENTOS['solicitud'][1]).latest('id').OPL_COBSERVACION)
        self.assertEqual(audit['origen_envio'], 'REINTENTO_MANUAL')
        self.assertEqual(self.decidir().status_code, 200)
        self.assertEqual(self.client_sap.post_inventory_transfer_request.call_count, 2)
        self.calidad.refresh_from_db()
        self.assertEqual(self.calidad.RCO_CESTADO, 'APROBADO')

    def test_reenvio_por_url_real_fuera_de_atomic_request(self):
        """La URL publicada, no solo la vista directa, deja el POST fuera de PG."""
        self.rechazo()
        self.client.force_login(self.qa)
        url = reverse('transferencia_sbh_documento', args=[self.citacion.pk, 'solicitud', 'reenviar'])
        self.assertIn('default', resolve(url).func._non_atomic_requests)

        def post(payload):
            self.assertFalse(connection.in_atomic_block)
            self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'ENVIANDO')
            return {'status_code': 201, 'data': {'DocEntry': 501, 'DocNum': 56}}

        self.client_sap.post_inventory_transfer_request.side_effect = post
        # Reproduce instalaciones que activan ATOMIC_REQUESTS sin tocar settings productivos.
        self.assertFalse(connection.in_atomic_block)
        with patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': True}):
            response = self.client.post(url, {'_empresa_id': '2'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.client_sap.post_inventory_transfer_request.call_count, 2)
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'CONFIRMADO')

    def test_reenvio_http400_conserva_rechazado_y_nueva_auditoria(self):
        self.rechazo()
        respuesta = self.reenviar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'RECHAZADO')
        logs = list(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO=sap.DOCUMENTOS['solicitud'][1],
        ).order_by('id'))
        self.assertEqual(len(logs), 2)
        self.assertEqual(json.loads(logs[0].OPL_COBSERVACION)['origen_envio'], 'AUTO_CALIDAD')
        self.assertEqual(json.loads(logs[1].OPL_COBSERVACION)['origen_envio'], 'REINTENTO_MANUAL')
        self.assertEqual(self.client_sap.post_inventory_transfer_request.call_count, 2)

    def test_reenvio_timeout_y_owtq_existente_no_duplican_solicitud(self):
        self.rechazo()
        with patch.object(sap, 'buscar_existente', return_value={'DocEntry': 999, 'DocNum': 100}):
            self.assertEqual(self.reenviar().status_code, 409)
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'PENDIENTE_CONCILIACION')
        self.assertEqual(self.reenviar().status_code, 409)
        self.client_sap.post_inventory_transfer_request.assert_called_once()

        OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO=sap.DOCUMENTOS['solicitud'][1],
        ).delete()
        self.rechazo()
        self.client_sap.post_inventory_transfer_request.side_effect = TimeoutError('sin respuesta')
        self.assertEqual(self.reenviar().status_code, 409)
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'INCIERTO')
        antes = self.client_sap.post_inventory_transfer_request.call_count
        self.assertEqual(self.reenviar().status_code, 409)
        self.assertEqual(self.client_sap.post_inventory_transfer_request.call_count, antes)

    def test_doble_click_reenvio_solo_un_post_adicional(self):
        self.rechazo()
        def post(payload):
            self.assertFalse(connection.in_atomic_block)
            self.assertEqual(self.reenviar().status_code, 409)
            return {'status_code': 201, 'data': {'DocEntry': 503}}
        self.client_sap.post_inventory_transfer_request.side_effect = post
        self.assertEqual(self.reenviar().status_code, 200)
        self.assertEqual(self.client_sap.post_inventory_transfer_request.call_count, 2)

    def test_aprobacion_por_url_real_sap_fuera_de_atomic_request(self):
        self.client.force_login(self.qa)
        url = reverse('ajax_operacion_planta_registrar_resultado_calidad', args=[self.citacion.pk])
        def post(payload):
            self.assertFalse(connection.in_atomic_block)
            self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'ENVIANDO')
            return {'status_code': 201, 'data': {'DocEntry': 502, 'DocNum': 57}}
        self.client_sap.post_inventory_transfer_request.side_effect = post
        with override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False), patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': True}):
            response = self.client.post(url, {
                '_empresa_id': '2', 'resultado_calidad': 'APROBADO', 'comentario': 'conforme',
            })
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'CONFIRMADO')
        self.calidad.refresh_from_db()
        self.assertEqual(self.calidad.RCO_CESTADO, 'APROBADO')
        self.client_sap.post_inventory_transfer_request.assert_called_once()
        enviado = self.client_sap.post_inventory_transfer_request.call_args.args[0]
        self.assertEqual(enviado['FolioNumber'], int(guia()['folio']))

    def test_url_real_flag_false_bloquea_preview_conserva_reenvio_y_archivo_protegido(self):
        self.rechazo()
        self.client.force_login(self.qa)
        base = lambda accion: reverse('transferencia_sbh_documento', args=[self.citacion.pk, 'solicitud', accion])
        self.client_sap.post_inventory_transfer_request.side_effect = None
        self.client_sap.post_inventory_transfer_request.return_value = {'status_code': 201, 'data': {'DocEntry': 502, 'DocNum': 57}}
        with override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False), patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': True}):
            response = self.client.post(base('preview'), {'_empresa_id': '2'})
            self.assertEqual(response.status_code, 403, response.content)
            response = self.client.post(base('reenviar'), {'_empresa_id': '2'})
            self.assertEqual(response.status_code, 200, response.content)
            response = self.client.post(base('crear'), {'_empresa_id': '2'})
            self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(self.client_sap.post_inventory_transfer_request.call_count, 2)
        self.citacion.CI_BARCHIVADO = True
        self.citacion.save(update_fields=['CI_BARCHIVADO'])
        with patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': True}):
            response = self.client.post(base('reenviar'), {'_empresa_id': '2'})
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(self.client_sap.post_inventory_transfer_request.call_count, 2)

    def test_flag_false_bloquea_preview_y_permite_reenvio_operativo_sin_duplicados(self):
        with override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False):
            self.assertEqual(self.reenviar(accion='preview').status_code, 403)
            self.assertEqual(self.decidir().status_code, 200)
        OPERACION_PLANTA_LOG.objects.filter(OPL_CPASO=sap.DOCUMENTOS['solicitud'][1]).delete()
        self.calidad.RCO_CESTADO = 'PENDIENTE'
        self.calidad.save()
        self.rechazo()
        antes = self.client_sap.post_inventory_transfer_request.call_count
        self.client_sap.post_inventory_transfer_request.side_effect = None
        self.client_sap.post_inventory_transfer_request.return_value = {'status_code': 201, 'data': {'DocEntry': 502, 'DocNum': 57}}
        with override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False):
            self.assertEqual(self.reenviar().status_code, 200)
            self.assertEqual(self.reenviar(accion='crear').status_code, 409)
        self.assertEqual(self.client_sap.post_inventory_transfer_request.call_count, antes + 1)

    def test_visibilidad_exacta_del_boton_y_detalle_escapado(self):
        for flag in (False, True):
            for estado in ('NO_CREADO', 'PENDIENTE', 'ENVIANDO', 'RECHAZADO', 'CONFIRMADO', 'INCIERTO', 'PENDIENTE_CONCILIACION'):
                with self.subTest(flag=flag, estado=estado):
                    status = {'estado': estado, 'created': estado == 'CONFIRMADO',
                              'blocked': estado not in {'NO_CREADO', 'PENDIENTE', 'RECHAZADO'},
                              'docentry': 50 if estado == 'CONFIRMADO' else None, 'message': '<script>malo</script>'}
                    html = render_to_string('home/CITACION/_transferencia_sbh_sap.html', {
                        'citacion': self.citacion, 'transferencia_sbh_v2': True,
                        'transferencia_sbh_puede_solicitud': True, 'transferencia_sbh_preview_enabled': flag,
                        'transferencia_sbh_solicitud': status})
                    self.assertEqual('>Reenviar solicitud a SAP</button>' in html, estado == 'RECHAZADO')
                    self.assertEqual('>Previsualizar solicitud SAP</button>' in html, flag and estado != 'CONFIRMADO')
                    self.assertNotIn('<script>malo</script>', html)

    def test_no_creado_confirmado_e_incierto_no_admiten_reenvio(self):
        self.assertEqual(self.reenviar().status_code, 409)
        self.assertEqual(self.decidir().status_code, 200)
        self.assertEqual(self.reenviar().status_code, 409)
        self.client_sap.post_inventory_transfer_request.assert_called_once()

    def test_owtq_existente_pasa_a_conciliacion_sin_post(self):
        with patch.object(sap, 'buscar_existente', return_value={'DocEntry': 999, 'DocNum': 100}):
            self.assertEqual(self.decidir().status_code, 409)
        self.assert_pendiente()
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'PENDIENTE_CONCILIACION')
        self.assertEqual(self.reenviar().status_code, 409)
        self.client_sap.post_inventory_transfer_request.assert_not_called()

    def test_doble_click_reentrante_no_envia_dos_veces(self):
        def post(data):
            self.assertEqual(self.decidir().status_code, 409)
            self.assertEqual(self.reenviar().status_code, 409)
            return {'status_code': 201, 'data': {'DocEntry': 500}}
        self.client_sap.post_inventory_transfer_request.side_effect = post
        self.assertEqual(self.decidir().status_code, 200)
        self.client_sap.post_inventory_transfer_request.assert_called_once()

    def test_dos_peticiones_concurrentes_reservan_un_solo_post(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import close_old_connections
        from apps.home.models import CITACION
        barrera = Barrier(2)
        builder = sap.build_documento
        def build(*args):
            result = builder(*args)
            barrera.wait(timeout=10)
            return result
        def enviar():
            close_old_connections()
            try:
                c = CITACION.objects.select_related('SC_NID', 'detalle_operacional').get(pk=self.citacion.pk)
                u = get_user_model().objects.get(pk=self.qa.pk)
                return sap.enviar_documento(c, u, 'solicitud', origen_envio='AUTO_CALIDAD')
            finally:
                close_old_connections()
        with patch.object(sap, 'build_documento', side_effect=build), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: enviar(), range(2)))
        self.assertTrue(any(r.get('success') for r in results), results)
        self.client_sap.post_inventory_transfer_request.assert_called_once()

    def test_cierre_local_fallido_conserva_docentry_y_reaprobacion_no_reenvia(self):
        with patch.object(calidad_service, 'procesar_resultado_calidad', side_effect=RuntimeError('fallo local')):
            self.assertEqual(self.decidir().status_code, 409)
        self.assert_pendiente()
        self.assertTrue(sap.estado(self.citacion, 'solicitud')['created'])
        confirmado = sap.estado(self.citacion, 'solicitud')
        self.assertEqual(confirmado['payload']['FolioNumber'], int(guia()['folio']))
        self.assertEqual(self.decidir().status_code, 200)
        self.client_sap.post_inventory_transfer_request.assert_called_once()
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['docentry'], confirmado['docentry'])

    def test_fallo_persistiendo_respuesta_mantiene_reserva_y_bloquea_reenvio(self):
        with patch.object(flujo, 'guardar_dato', side_effect=RuntimeError('DB caída')):
            response = self.decidir()
        self.assertEqual(response.status_code, 409)
        self.assertIn('No vuelva a enviar', json.loads(response.content)['message'])
        self.assert_pendiente()
        self.assertEqual(sap.estado(self.citacion, 'solicitud')['estado'], 'ENVIANDO')
        self.assertEqual(self.reenviar().status_code, 409)
        self.client_sap.post_inventory_transfer_request.assert_called_once()
        self.client_sap.logout.assert_called_once()

    def test_reenvio_valida_perfil_empresa_y_payload_backend(self):
        self.rechazo()
        with patch.object(views, 'Verificar_empresa', return_value=1):
            self.assertEqual(self.reenviar().status_code, 403)
        self.assertEqual(self.reenviar(usuario=self.cd).status_code, 403)
        from apps.home.models import USERS_EMPRESA
        USERS_EMPRESA.objects.filter(US_NID=self.qa).delete()
        self.assertEqual(self.reenviar().status_code, 403)
        self.assertEqual(self.reenviar(usuario=self.ar, data={'_empresa_id': '2', 'payload': '{}'}).status_code, 409)
        self.client_sap.post_inventory_transfer_request.assert_called_once()

    def test_detalle_sap_no_expone_credenciales_ni_traces(self):
        for detalle in ('password=SECRETO token=ABC', 'Authorization: Bearer ABC', 'B1SESSION=ABC',
                        'Traceback: SECRET', 'SELECT SECRET FROM TABLE'):
            with self.subTest(detalle=detalle):
                safe = sap.detalle_sap_seguro(detalle)
                self.assertNotIn('SECRETO', safe)
                self.assertNotIn('SECRET', safe)
                self.assertNotIn('ABC', safe)
        self.assertEqual(sap.detalle_sap_seguro("Update the exchange rate, 'CLP'"), "Update the exchange rate, 'CLP'")
