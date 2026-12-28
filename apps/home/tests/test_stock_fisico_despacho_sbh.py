import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from apps.home.sap_di_api import SapDiApiError, consultar_stock_fisico_despacho_sap
from apps.home.views import API_SAP_DESPACHO_STOCK
from apps.home import despacho_carga, sap_despacho_carga


class StockFisicoDespachoSbhTests(SimpleTestCase):
    def test_resumen_distingue_estado_comprometido_reservado_y_vencido(self):
        filas = [
            dict(warehouse_code='TK01', item_code='P', batch_number=batch,
                 stock=stock, estado_sap=estado, comprometido_sap=comprometido,
                 unit='MT', fecha_vencimiento=vence)
            for batch, stock, estado, comprometido, vence in (
                ('LIBRE', 40, '0', 5, '2099-01-01'),
                ('900113', 30, '2', 0, '2099-01-01'),
                ('NO-ACCESIBLE', 20, '1', 0, '2099-01-01'),
                ('VENCIDO', 15, '0', 0, '2000-01-01'),
            )
        ]
        with patch.object(sap_despacho_carga, '_schema', return_value='SBO_TEST'), patch.object(
            sap_despacho_carga, '_rows', side_effect=lambda *a, **kw: [dict(f) for f in filas],
        ), patch.object(despacho_carga, 'reservas_activas', return_value={
            'cantidades': {('P', 'TK01', 'LIBRE'): Decimal(10)}, 'trazabilidad': {},
        }):
            resumen = despacho_carga.resumen_stock_planificacion('P')
            self.assertEqual(resumen['stock_total'], 105)
            self.assertEqual(resumen['stock_liberado'], 25)
            self.assertEqual(resumen['stock_bloqueado'], 50)
            self.assertEqual(resumen['saldo_bloqueado'], 50)
            def intencion(valor):
                return dict(codigo_producto_sap='P', cantidad_intentada_despachar=valor)

            self.assertEqual(despacho_carga.advertencias_stock_planificacion([intencion('25')]), [])
            avisos = despacho_carga.advertencias_stock_planificacion([intencion('20'), intencion('10')])
            self.assertEqual(len(avisos), 1)
            self.assertIn('bloqueados', avisos[0])
            self.assertIn('Asistente de Carga', avisos[0])
            self.assertTrue(despacho_carga.advertencias_stock_planificacion([intencion('80')]))
            with self.assertRaisesMessage(despacho_carga.CargaInvalida, sap_despacho_carga.MENSAJE_STOCK_BLOQUEADO):
                despacho_carga.validar_limite_stock(30, 25, 50, 'P')
            with self.assertRaisesMessage(despacho_carga.CargaInvalida, sap_despacho_carga.MENSAJE_STOCK_INSUFICIENTE):
                despacho_carga.validar_limite_stock(80, 25, 50, 'P')

    def test_estado_sap_desconocido_no_se_considera_liberado(self):
        with patch.object(sap_despacho_carga, '_schema', return_value='SBO_TEST'), patch.object(
            sap_despacho_carga, '_rows', return_value=[{'stock': 30, 'comprometido_sap': 0, 'estado_sap': None}],
        ):
            with self.assertRaisesMessage(SapDiApiError, sap_despacho_carga.MENSAJE_STOCK_CONSULTA):
                sap_despacho_carga.consultar_stock_producto('P')

    @patch('apps.home.sap_di_api._rows')
    @patch('apps.home.sap_di_api.get_sap_company_db', return_value='SBO_TST_SBH_USD')
    def test_un_warehouse_muestra_total_unidad_y_parametro_posicional(self, _db, rows):
        rows.return_value = [{
            'item_code': '900129', 'whs_code': 'TK01',
            'whs_name': 'Estanque Almacenamiento TK 01',
            'on_hand': 29.5863, 'committed': 0, 'on_order': 0,
            'net_available': 29.5863, 'unit': 'Toneladas Metricas',
        }]

        resultado = consultar_stock_fisico_despacho_sap('900129', empresa_id=2)

        sql, params = rows.call_args.args
        self.assertIn('FROM "SBO_TST_SBH_USD"."OITW" W', sql)
        self.assertIn('INNER JOIN "SBO_TST_SBH_USD"."OWHS" H', sql)
        self.assertIn('INNER JOIN "SBO_TST_SBH_USD"."OITM" I', sql)
        self.assertIn('WHERE W."ItemCode" = ?', sql)
        self.assertEqual(params, ['900129'])
        self.assertEqual(resultado['stock_total'], 29.5863)
        self.assertEqual(resultado['unit'], 'Toneladas Metricas')
        self.assertEqual(resultado['warehouses'][0]['whs_code'], 'TK01')

    @patch('apps.home.sap_di_api._rows')
    @patch('apps.home.sap_di_api.get_sap_company_db', return_value='SBO_TST_SBH_USD')
    def test_varios_warehouses_suman_on_hand_sin_mezclar_productos(self, _db, rows):
        rows.return_value = [
            {'whs_code': 'TK01', 'on_hand': 20, 'unit': 'Toneladas Metricas'},
            {'whs_code': 'TK03', 'on_hand': 12.8, 'unit': 'Toneladas Metricas'},
            {'whs_code': 'TKMX01', 'on_hand': 10, 'unit': 'Toneladas Metricas'},
        ]
        resultado = consultar_stock_fisico_despacho_sap('900129', empresa_id=2)
        self.assertEqual(resultado['stock_total'], 42.8)
        self.assertEqual(len(resultado['warehouses']), 3)

    @patch('apps.home.sap_di_api._rows', return_value=[])
    @patch('apps.home.sap_di_api.get_sap_company_db', return_value='SBO_TST_SBH_USD')
    def test_sin_stock_devuelve_total_cero_y_lista_vacia(self, _db, _rows):
        resultado = consultar_stock_fisico_despacho_sap('900129', empresa_id=2)
        self.assertEqual(resultado['stock_total'], 0)
        self.assertEqual(resultado['warehouses'], [])

    def test_ep1_esta_aislado(self):
        with self.assertRaisesRegex(SapDiApiError, 'sólo está disponible para SBH'):
            consultar_stock_fisico_despacho_sap('900129', empresa_id=1)

    @patch('apps.home.despacho_carga.resumen_stock_planificacion', side_effect=SapDiApiError('sin conexión'))
    @patch('apps.home.views.Verificar_empresa', return_value=2)
    def test_error_sap_se_distingue_de_stock_cero(self, _empresa, _consultar):
        request = RequestFactory().get('/api/sap/despacho-stock/', {'item_code': '900129'})
        response = API_SAP_DESPACHO_STOCK(request)
        data = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(data['available'])
        self.assertIn('no disponible temporalmente', data['message'])

    def test_frontend_renderiza_stock_liberado_y_bloqueado(self):
        base = Path('apps/templates/home/PLANIFICACION')
        template = (base / '_etapa0_despacho_form.html').read_text(encoding='utf-8') + (base / '_etapa0_recepcion_scripts.html').read_text(encoding='utf-8')
        self.assertIn('Saldo disponible del contrato', template)
        self.assertIn('Existencia f&iacute;sica en planta', template)
        self.assertIn('Estanque(s) con stock', template)
        self.assertIn("url: '/api/sap/despacho-stock/'", template)
        self.assertIn('datos.stock_liberado', template)
        self.assertIn('datos.stock_bloqueado', template)
        self.assertIn('stockFisicoSapPorAsignacion[asignacionId]', template)
        self.assertIn('Sin existencia física disponible en SAP.', template)
        self.assertIn('mensajeStockDespacho', template)

