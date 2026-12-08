"""Indicador informativo de Etapa 0; SAP se simula, sin conexiones ni escrituras."""

import json
from decimal import Decimal
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase

from apps.home import sap_di_api, views


class RecepcionSbhAperturaLoteTests(SimpleTestCase):
    def test_resumen_consulta_identidad_guardada_y_propiedad_sin_filtros_de_saldo(self):
        for marca, esperado in (('Y', True), ('N', False), (None, None)):
            with self.subTest(marca=marca), \
                 patch.object(sap_di_api, '_configured_hana_schema', return_value='QA_CONFIGURADA'), \
                 patch.object(sap_di_api, 'get_sap_company_db', return_value='QA_CONFIGURADA'), \
                 patch.object(sap_di_api, '_rows', return_value=[{'QryGroup10': marca}]) as rows:
                self.assertIs(sap_di_api.consultar_apertura_lote_resumen_sbh('6979', '800034', 0, '10001093'), esperado)
                sql, params = rows.call_args.args
                self.assertEqual(params, [6979, '800034', 10001093, 0])
                self.assertIn('I."QryGroup10"', sql)
                self.assertIn('L."LineNum" = ?', sql)
                self.assertNotIn('OpenQty', sql)
                self.assertNotIn('DocStatus', sql)

    def test_resumen_bloquea_esquema_ajeno_a_qa_antes_de_conectar(self):
        with patch.object(sap_di_api, '_configured_hana_schema', side_effect=['QA', 'PROD']), \
             patch.object(sap_di_api, '_rows') as rows:
            with self.assertRaises(sap_di_api.SapDiApiError):
                sap_di_api.consultar_apertura_lote_resumen_sbh('6979', '800034')
        rows.assert_not_called()

    def test_resumen_sin_identidad_o_fila_no_inventa_no(self):
        with patch.object(sap_di_api, '_rows') as rows:
            self.assertIsNone(sap_di_api.consultar_apertura_lote_resumen_sbh('', '800034'))
        rows.assert_not_called()
        with patch.object(sap_di_api, '_configured_hana_schema', return_value='QA_CONFIGURADA'), \
             patch.object(sap_di_api, 'get_sap_company_db', return_value='QA_CONFIGURADA'), \
             patch.object(sap_di_api, '_rows', return_value=[]) as rows:
            self.assertIsNone(sap_di_api.consultar_apertura_lote_resumen_sbh('6979', '800034'))
            self.assertEqual(rows.call_args.args[1], [6979, '800034'])

    def fila(self, pedido, marca):
        # Resultados ya confirmados en SAP QA, sin volver a consultar SAP.
        return {
            'DocEntry': 123, 'DocNum': pedido, 'LineNum': 0,
            'CardCode': 'PROV', 'CardName': 'Proveedor', 'ItemCode': 'ITEM',
            'Dscription': 'Producto', 'OpenQty': Decimal('28'),
            'QryGroup10': marca,
        }

    def test_consultas_existentes_incluyen_propiedad_sin_cambiar_filtros(self):
        for pedido, marca, esperado in ((10001093, 'Y', True), (10001085, 'N', False)):
            with self.subTest(pedido=pedido):
                fila = self.fila(pedido, marca)
                with patch.object(sap_di_api, '_rows', return_value=[fila]) as rows:
                    producto = sap_di_api.consultar_pedidos_por_producto_sap('ITEM')['pedidos'][0]
                    rows.assert_called_once()
                    sql_producto, params = rows.call_args.args
                    self.assertEqual(params, ['ITEM'])
                with patch.object(sap_di_api, '_rows', return_value=[fila]) as rows:
                    detalle = sap_di_api.consultar_detalle_pedido_sap(str(pedido))['lineas'][0]
                    rows.assert_called_once()
                    sql_detalle, params = rows.call_args.args
                    self.assertEqual(params, [pedido])
                with patch.object(sap_di_api, '_first_row', return_value=fila) as first:
                    directo = sap_di_api.consultar_pedido_sap(str(pedido), 'ITEM')
                    first.assert_called_once()
                    sql_directo, params = first.call_args.args
                    self.assertEqual(params, [pedido, 'ITEM'])
                for sql in (sql_producto, sql_detalle, sql_directo):
                    self.assertIn('T2."QryGroup10"', sql)
                    self.assertIn('LEFT JOIN OITM T2', sql)
                    self.assertIn('ON T2."ItemCode" = T1."ItemCode"', sql)
                    self.assertIn('T0."DocStatus" = \'O\'', sql)
                    self.assertIn('T1."OpenQty" > 0', sql)
                    self.assertNotIn('QryGroup10', sql.split('WHERE', 1)[1])
                for linea in (producto, detalle, directo):
                    self.assertIs(linea['requiere_apertura_lote'], esperado)
                    self.assertEqual(linea['docnum'], pedido)
                    self.assertEqual(linea['line_num'], 0)
                    self.assertEqual(linea['cantidad_disponible'], Decimal('28'))

    def test_apis_publican_booleano_de_la_linea(self):
        for pedido, marca, esperado in ((10001093, 'Y', True), (10001085, 'N', False)):
            with self.subTest(pedido=pedido), patch.object(
                sap_di_api, '_rows', return_value=[self.fila(pedido, marca)],
            ):
                request = RequestFactory().get('/', {'pedido': str(pedido), 'codigo': 'ITEM'})
                response = views.API_SAP_PEDIDO_DETALLE(request)
                self.assertEqual(response.status_code, 200)
                self.assertIs(json.loads(response.content)['lineas'][0]['requiere_apertura_lote'], esperado)
                response = views.API_SAP_PEDIDOS_POR_PRODUCTO(request)
                self.assertIs(json.loads(response.content)['pedidos'][0]['requiere_apertura_lote'], esperado)

    def test_propiedad_ausente_no_se_presenta_como_no(self):
        for marca in (None, '', 'desconocido'):
            with self.subTest(marca=marca):
                self.assertIsNone(sap_di_api._pedido_row_to_dict(self.fila(10001093, marca))['requiere_apertura_lote'])

    def test_indicador_solo_en_ingreso_sbh_y_sin_valor_enviado(self):
        for empresa, tipo, flujo, visible in (
            (2, 'RECEPCION', 'INGRESO_MERCADERIA', True),
            (1, 'RECEPCION', 'INGRESO_MERCADERIA', False),
            (2, 'RECEPCION', 'TRANSFERENCIA', False),
            (2, 'DESPACHO', 'INGRESO_MERCADERIA', False),
        ):
            with self.subTest(empresa=empresa, tipo=tipo, flujo=flujo):
                contexto = views.contexto_etapa0_recepcion_sbh(empresa, tipo, flujo, [], proveedores=[])
                html = render_to_string('home/PLANIFICACION/_etapa0_recepcion_form.html', contexto)
                self.assertEqual('id="requiere_apertura_lote"' in html, visible)
                if visible:
                    self.assertIn('id="requiere_apertura_lote" readonly', html)
                    self.assertIn('Requiere Apertura de Lote', html)
                    self.assertNotIn('name="requiere_apertura_lote"', html)
