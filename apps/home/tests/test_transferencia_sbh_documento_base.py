import copy
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.home import sap_transferencia_sbh as sap
from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerClient


class DocumentoBaseTransferenciaTests(SimpleTestCase):
    def setUp(self):
        self.guia = [{'line_num': 3, 'item_code': '800040'}, {'line_num': 7, 'item_code': '800040'}]
        self.enviadas = [
            {'ItemCode': '800040', 'Quantity': 5.1, 'FromWarehouseCode': 'Z_DESCAR', 'WarehouseCode': 'TK04'},
            {'ItemCode': '800040', 'Quantity': 10.21, 'FromWarehouseCode': 'Z_DESCAR', 'WarehouseCode': 'TK04'},
        ]
        self.sap = [dict(
            docentry=465, docnum=15, line_num=indice, item_code='800040',
            quantity=Decimal(str(linea['Quantity'])), open_quantity=Decimal(str(linea['Quantity'])),
            line_status='O', from_warehouse='Z_DESCAR', warehouse='TK04',
        ) for indice, linea in enumerate(self.enviadas)]

    def resolver(self, filas=None):
        return sap.resolver_lineas_base_solicitud(self.guia, self.enviadas, self.sap if filas is None else filas, 465)

    def test_baseline_cero_y_varias_lineas_no_reutilizan_linenum_guia(self):
        resultado = self.resolver()
        self.assertEqual([l['base_line'] for l in resultado], [0, 1])
        self.assertEqual([l['linea_guia'] for l in resultado], [3, 7])

    def test_linenum_real_y_orden_respuesta_no_definen_orden_payload(self):
        self.sap[0]['line_num'] = 2
        self.sap[1]['line_num'] = 5
        resultado = self.resolver(list(reversed(self.sap)))
        self.assertEqual([l['base_line'] for l in resultado], [2, 5])

    def test_filas_identicas_se_distinguen_por_posicion_confirmada(self):
        self.enviadas[1]['Quantity'] = self.enviadas[0]['Quantity']
        self.sap[1]['quantity'] = self.sap[0]['quantity']
        self.assertEqual([l['base_line'] for l in self.resolver()], [0, 1])

    def test_ambiguedad_sin_correlacion_no_elige_primera_linea(self):
        self.enviadas[1]['Quantity'] = self.enviadas[0]['Quantity']
        self.sap[1]['quantity'] = self.sap[0]['quantity']
        self.sap[0]['line_num'], self.sap[1]['line_num'] = 2, 5
        with self.assertRaisesMessage(ValueError, 'línea única'):
            self.resolver()

    def test_fila_ausente_duplicada_o_de_otro_documento_bloquea(self):
        for filas in ([], self.sap[:1], [self.sap[0], self.sap[0]],
                      [self.sap[0], dict(self.sap[1], docentry=34862)]):
            with self.subTest(filas=filas), self.assertRaises(ValueError):
                self.resolver(filas)

    def test_item_cantidad_y_bodegas_deben_coincidir(self):
        for campo, valor in (
            ('item_code', 'OTRO'), ('quantity', Decimal('25')),
            ('from_warehouse', 'PROSE_T4'), ('warehouse', 'TK99'),
        ):
            filas = copy.deepcopy(self.sap)
            filas[0][campo] = valor
            with self.subTest(campo=campo), self.assertRaises(ValueError):
                self.resolver(filas)

    def test_linenum_invalido_no_se_convierte_en_cero(self):
        for valor in (None, '', -1, True, 'no-numero'):
            with self.subTest(valor=valor), self.assertRaises(ValueError):
                self.resolver([dict(self.sap[0], line_num=valor), self.sap[1]])

    def test_consulta_base_parametriza_docentry_y_solo_lee_owtq_wtq1(self):
        with patch.object(sap, '_rows', return_value=self.sap) as consulta:
            self.assertEqual(sap.consultar_lineas_solicitud_base('TEST', 465), self.sap)
        sql, parametros = consulta.call_args.args
        self.assertIn('"OWTQ"', sql)
        self.assertIn('"WTQ1"', sql)
        self.assertNotIn('"OWTR"', sql)
        self.assertIn('"LineNum"', sql)
        self.assertEqual(parametros, [465])
        with patch.object(sap, '_rows') as consulta:
            for valor in (None, '', 0, True, '465 OR 1=1'):
                with self.subTest(valor=valor), self.assertRaises(ValueError):
                    sap.consultar_lineas_solicitud_base('TEST', valor)
            consulta.assert_not_called()

    def test_cliente_stock_transfer_transmite_campos_base_sin_transformar(self):
        payload = {'StockTransferLines': [{
            'BaseType': 'InventoryTransferRequest', 'BaseEntry': 465, 'BaseLine': 0,
            'ItemCode': '800040', 'Quantity': 20.1,
            'FromWarehouseCode': 'Z_DESCAR', 'WarehouseCode': 'TK04',
            'BatchNumbers': [{'BatchNumber': 'LOTE-VERIFICADO', 'Quantity': 20.1}],
        }]}
        cliente = SapServiceLayerClient(SimpleNamespace())
        with patch.object(cliente, 'post_json', return_value={'status_code': 201}) as post:
            cliente.post_stock_transfer(payload)
        post.assert_called_once_with('StockTransfers', payload, diagnostic_context='POST StockTransfers')
