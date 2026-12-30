"""Bodega de la línea de compra y estanque de recepción se controlan por separado."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from apps.home.services.recuperacion_sbh import CASOS, validar_draft, validar_pedido


class BodegasRecuperacionSBHTests(SimpleTestCase):
    def pedido(self, ci, bodega):
        _, _, _, base, contenedor, *_ = CASOS[ci]
        return {
            'DocEntry': 7657, 'DocNum': 10001241, 'CardCode': 'QA',
            'DocumentLines': [{
                'LineNum': base, 'ItemCode': '800099', 'LineStatus': 'bost_Open',
                'U_CONTAINER': contenedor, 'WarehouseCode': bodega,
            }],
        }

    def test_pedido_40397_exige_descarga_en_linea_cero(self):
        validar_pedido(self.pedido(40397, 'Z_DESCAR'), 40397, 'QA')
        for bodega in ('TK01', 'OTRA', None):
            with self.subTest(bodega=bodega), self.assertRaisesRegex(ValueError, 'POR1'):
                validar_pedido(self.pedido(40397, bodega), 40397, 'QA')

    def test_borrador_3646_exige_estanque_en_linea_uno(self):
        registro = SimpleNamespace(CI_NID_id=40397, id=108, preparacion={
            'borrador_docentry': 3646, 'borrador_payload': {'CardCode': 'QA'},
        })
        linea = {
            'LineNum': 1, 'BaseType': 22, 'BaseEntry': 7657, 'BaseLine': 0,
            'ItemCode': '800099', 'WarehouseCode': 'TK01', 'U_CONTAINER': CASOS[40397][4],
        }
        borrador = {
            'DocEntry': 3646, 'DocObjectCode': '20', 'DocumentStatus': 'bost_Open',
            'CardCode': 'QA', 'FolioPrefixString': 'GD', 'FolioNumber': 60257,
            'Reference2': 'TV40397', 'DocumentLines': [linea],
        }
        self.assertEqual(validar_draft(registro, borrador), 1)
        linea['WarehouseCode'] = 'Z_DESCAR'
        with self.assertRaisesRegex(ValueError, 'bodega'):
            validar_draft(registro, borrador)

    def test_pedido_40395_conserva_bodega_original(self):
        validar_pedido(self.pedido(40395, 'TK01'), 40395, 'QA')
        with self.assertRaisesRegex(ValueError, 'POR1'):
            validar_pedido(self.pedido(40395, 'Z_DESCAR'), 40395, 'QA')
