"""Regresion P2: documentos sinteticos, HANA simulado y ninguna red real."""
import copy
import json
from pathlib import Path
from unittest.mock import Mock, patch

from django.test import SimpleTestCase
from apps.home import sap_transferencia_new_jersey_p3 as sap


class VerificacionOrigenP2Tests(SimpleTestCase):
    def setUp(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/new_jersey_p2_sintetico.json').read_text(encoding='utf-8'))
        self.source, self.p1, self.p2 = (copy.deepcopy(fixture[k]) for k in ('source', 'p1', 'p2'))
        self.client = Mock()
        def get(path, *args):
            if path == 'PurchaseDeliveryNotes(8101)': return copy.deepcopy(self.p1)
            if path == 'InventoryTransferRequests(8102)': return copy.deepcopy(self.p2)
            raise AssertionError('GET inesperado: ' + path)
        self.client.get_json.side_effect = get
        self.schema = self.enterContext(patch.object(sap, '_schema_sap', return_value='SBO_TEST_NJ'))
        self.rows = self.enterContext(patch.object(sap, '_rows', return_value=[{'docentry': 8102, 'canceled': 'N'}]))

    def verificar(self):
        return sap._verificar_documentos_origen(self.client, self.source)

    def test_documento_sintetico_sin_cancelled_reference1_docnum_pasa_sin_alterar_documentos(self):
        self.assertNotIn('Cancelled', self.p2)
        self.assertEqual(self.p2['Reference1'], '8202')
        self.assertEqual(self.p2['StockTransferLines'][0]['RemainingOpenQuantity'], 25)
        snapshot = copy.deepcopy((self.p1, self.p2, self.source))
        self.verificar()
        self.client.get_json.assert_any_call('InventoryTransferRequests(8102)', 'Solicitud P2 confirmada')
        self.client.post_stock_transfer.assert_not_called()
        self.assertEqual((self.p1, self.p2, self.source), snapshot)

    def test_hana_consulta_misma_sociedad_docentry_registrado_y_empresa2(self):
        self.verificar()
        query, params = self.rows.call_args.args
        self.assertIn('"SBO_TEST_NJ"."OWTQ"', query)
        self.assertIn('"CANCELED"', query)
        self.assertIn('WHERE "DocEntry" = ?', query)
        self.assertNotIn('DocNum', query)
        self.assertEqual(params, [8102])
        self.assertEqual(self.rows.call_args.kwargs, {'empresa_id': 2})

    def test_reference1_terraview_sigue_aceptada(self):
        self.p2.update(Reference1='TERRAVIEW', Cancelled='tNO')
        self.verificar()
        self.rows.assert_called_once()

    def test_reference1_no_toma_docnum_local_si_difiere_del_documento(self):
        self.source['solicitud_p2_docnum'] = 8204
        self.verificar()  # Reference1=8202 corresponde al DocNum real 8202, no al local 8204.
        self.p2['Reference1'] = '8204'
        with self.assertRaisesMessage(ValueError, 'Reference1'): self.verificar()

    def test_reference1_arbitraria_ausente_o_vacia_se_rechaza(self):
        for value in ('8204', 'OTRO', None, ''):
            with self.subTest(value=value):
                self.p2['Reference1'] = value
                with self.assertRaisesMessage(ValueError, 'Reference1'): self.verificar()

    def test_variante_numerica_exige_docnum_valido_del_propio_documento(self):
        for value in (None, 0, -1, True):
            with self.subTest(value=value):
                self.p2['DocNum'] = value
                with self.assertRaisesMessage(ValueError, 'Reference1'): self.verificar()

    def test_docentry_distinto_bloquea_antes_de_consultar_hana(self):
        self.p2['DocEntry'] = 8202
        with self.assertRaisesMessage(ValueError, "DocEntry: esperado '8102'; recibido '8202'"): self.verificar()
        self.rows.assert_not_called()

    def test_reference2_y_bodegas_cabecera_incorrectas_indican_campo(self):
        for key, value in (('Reference2', '7103'), ('FromWarehouse', 'OTRA'), ('ToWarehouse', 'TK08')):
            with self.subTest(key=key):
                original = self.p2[key];self.p2[key] = value
                with self.assertRaisesMessage(ValueError, key): self.verificar()
                self.p2[key] = original

    def test_articulo_y_bodegas_linea_incorrectos_indican_campo(self):
        line = self.p2['StockTransferLines'][0]
        for key, value in (('ItemCode', 'OTRO'), ('FromWarehouseCode', 'OTRA'), ('WarehouseCode', 'TK08')):
            with self.subTest(key=key):
                original = line[key];line[key] = value
                with self.assertRaisesMessage(ValueError, 'StockTransferLines[0].' + key): self.verificar()
                line[key] = original

    def test_cantidad_de_lineas_incorrecta_indica_campo(self):
        original = self.p2['StockTransferLines']
        for lines in ([], original * 2):
            with self.subTest(count=len(lines)):
                self.p2['StockTransferLines'] = lines
                with self.assertRaisesMessage(ValueError, 'numero de lineas'): self.verificar()

    def test_anulada_en_hana_con_cancelled_omitido_no_pasa(self):
        for status in ('Y', 'C'):
            with self.subTest(status=status):
                self.rows.return_value = [{'docentry': 8102, 'canceled': status}]
                with self.assertRaisesMessage(ValueError, 'esta anulada'): self.verificar()

    def test_anulada_en_ambas_fuentes_no_pasa(self):
        self.p2['Cancelled'] = 'tYES'
        self.rows.return_value = [{'docentry': 8102, 'canceled': 'Y'}]
        with self.assertRaisesMessage(ValueError, 'esta anulada'): self.verificar()

    def test_discrepancia_entre_sl_y_hana_en_ambos_sentidos_bloquea(self):
        for sl, hana in (('tNO', 'Y'), ('tYES', 'N')):
            with self.subTest(sl=sl, hana=hana):
                self.p2['Cancelled'] = sl
                self.rows.return_value = [{'docentry': 8102, 'canceled': hana}]
                with self.assertRaisesMessage(ValueError, 'estado de anulacion discrepante'): self.verificar()

    def test_estado_abierto_no_sustituye_fila_hana_ausente_o_ambigua(self):
        self.assertEqual(self.p2['DocumentStatus'], 'bost_Open')
        for rows in ([], None, [{'docentry':8102,'canceled':'N'}] * 2):
            with self.subTest(rows=rows):
                self.rows.return_value = rows
                with self.assertRaisesMessage(ValueError, 'exactamente un registro HANA'): self.verificar()

    def test_error_hana_no_autoriza_y_explica_docentry_sociedad_campo(self):
        self.rows.side_effect = TimeoutError('conexion simulada')
        with self.assertRaisesMessage(ValueError, 'OWTQ.CANCELED en SBO_TEST_NJ, DocEntry 8102') as ctx: self.verificar()
        self.assertIn('TimeoutError', str(ctx.exception))

    def test_estado_hana_no_reconocido_o_ausente_bloquea(self):
        for value in (None, '', 'X'):
            with self.subTest(value=value):
                self.rows.return_value = [{'docentry':8102,'canceled':value}]
                with self.assertRaisesMessage(ValueError, 'OWTQ.CANCELED no verificable'): self.verificar()

    def test_cancelled_presente_pero_no_verificable_no_se_asume_tno(self):
        for value in (None, '', 'N', False):
            with self.subTest(value=value):
                self.p2['Cancelled'] = value
                with self.assertRaisesMessage(ValueError, 'Cancelled no verificable'): self.verificar()
        self.rows.assert_not_called()

    def test_sociedad_hana_distinta_bloquea_sin_consultar_otro_schema(self):
        self.schema.return_value = 'SBO_SBH_USD'
        with self.assertRaisesMessage(ValueError, 'CompanyDB HANA'): self.verificar()
        self.rows.assert_not_called()

    def test_sociedad_no_verificable_bloquea(self):
        self.schema.side_effect = ValueError('configuracion simulada invalida')
        with self.assertRaisesMessage(ValueError, 'sociedad SAP configurada no verificable'): self.verificar()
        self.rows.assert_not_called()

    def test_respuesta_hana_de_otro_docentry_bloquea(self):
        self.rows.return_value = [{'docentry':8202,'canceled':'N'}]
        with self.assertRaisesMessage(ValueError, 'OWTQ.DocEntry'): self.verificar()

    def test_p1_y_lotes_siguen_verificados_antes_de_p2(self):
        original = copy.deepcopy(self.p1)
        for mutacion in ('docentry', 'cancelled', 'item', 'warehouse', 'quantity', 'batch'):
            with self.subTest(mutacion=mutacion):
                self.p1 = copy.deepcopy(original)
                if mutacion == 'docentry': self.p1['DocEntry'] = 1
                elif mutacion == 'cancelled': self.p1.pop('Cancelled')
                elif mutacion == 'item': self.p1['DocumentLines'][0]['ItemCode'] = 'OTRO'
                elif mutacion == 'warehouse': self.p1['DocumentLines'][0]['WarehouseCode'] = 'OTRA'
                elif mutacion == 'quantity': self.p1['DocumentLines'][0]['Quantity'] = 24
                else: self.p1['DocumentLines'][0]['BatchNumbers'][0]['Quantity'] = 4
                with self.assertRaisesMessage(ValueError, 'Los lotes efectivamente ingresados en SAP P1'): self.verificar()
        self.rows.assert_not_called()

    def test_variante_reference1_no_permite_citacion_distinta_en_transferencia(self):
        payload = {'Reference1':'TERRAVIEW', 'Reference2':'7103', 'FromWarehouse':'EPSBH', 'ToWarehouse':'TK11', 'Comments':'P3'}
        document = {**payload, 'DocEntry':900, 'DocNum':8202, 'Reference1':'8202', 'Reference2':'OTRA'}
        client = Mock();client.get_json.return_value = document
        with patch.object(sap,'_verificar_vigencia_transferencia_p3'), self.assertRaisesMessage(ValueError, 'Reference2'):
            sap._verificar_transferencia(client, 900, payload, company_db='SBO_TEST_NJ', intencion_original_guardada=True)
