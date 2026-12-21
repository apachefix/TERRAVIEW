"""Ingreso Prosesa con apertura, reservas y payload SAP simulado."""
import json
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from apps.home import views
from apps.home.services import apertura_lote, apertura_lote_prosesa as prosesa
from apps.home.tests import test_prosesa_sui_apertura as fixture
from apps.home.tests import test_sap_recepcion_prosesa_piso1 as builder


@override_settings(BODEGA_VIRTUAL='B_TRANSI')
class IngresoProsesaAperturaTests(TestCase):
    setUpTestData = classmethod(fixture.SuiProsesaTests.setUpTestData.__func__)
    crear_citacion = fixture.SuiProsesaTests.crear_citacion
    request = fixture.SuiProsesaTests.request
    datos = fixture.SuiProsesaTests.datos
    confirmar = fixture.SuiProsesaTests.confirmar
    _build = builder.ProsesaContenedorPiso1BuilderTests._build

    def setUp(self):
        fixture.SuiProsesaTests.setUp(self)
        auxiliar = builder.ProsesaContenedorPiso1BuilderTests()
        auxiliar.setUp()
        self.detalle = self.citacion.detalle_operacional
        self.detalle.CDO_CDOCENTRY = '6880'
        self.detalle.CDO_CSAP_OPOR_ID = '6880'
        self.detalle.CDO_CCODIGO_SAP = '950105'
        self.detalle.CDO_CALMACEN_DESTINO = 'PROSESA'
        self.detalle.CDO_CESTANQUE_DESTINO = 'PROSESA_PISO'
        self.detalle.CDO_CPROVEEDOR_CODIGO = 'P77424780'
        self.citacion.CI_CTIPODOCUMENTO = 'GD'
        self.citacion.CI_CNUMERODOCUMENTO = '12345'
        self.citacion.save()
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        self.detalle.save()
        self.purchase_order = auxiliar.purchase_order
        self.documentos = auxiliar.documentos
        for nombre, valor in [('codigos_hana', {'OBTN': set(), 'ODBN': set()}), ('codigos_terraview', set())]:
            parche = patch('apps.home.services.apertura_lote_sap.' + nombre, return_value=valor)
            parche.start()
            self.addCleanup(parche.stop)
        parche = patch('apps.home.services.apertura_lote_nomenclatura.correlativo', return_value=7)
        parche.start()
        self.addCleanup(parche.stop)

    def guardar_apertura(self):
        self.assertEqual(self.confirmar('QA-SUI').status_code, 200)
        datos = self.datos()
        datos['grupos'] = datos['grupos'][:2]
        datos['grupos'][0]['filas'][0]['cantidad'] = '10.25'
        datos['grupos'][1]['filas'][0]['cantidad'] = '17.25'
        datos['grupos'][1]['filas'][0]['elaboracion'] = '2026-11-02'
        datos['grupos'][1]['filas'][0]['vencimiento'] = '2027-11-02'
        with patch('apps.home.apertura_lote_views.unidad_pedido', return_value={
            'docentry': 6880, 'item_code': '950105', 'line_num': 1, 'unidad': 'MT',
        }):
            response = self.request(datos)
        self.assertEqual(response.status_code, 200, response.content)

    def test_dos_lotes_y_trazabilidad_sin_lote_generico(self):
        self.guardar_apertura()
        original = apertura_lote.cargar(self.citacion)
        preview, _ = self._build(peso='27500')
        self.assertFalse(preview['errors'], preview)
        linea = preview['payload']['DocumentLines'][0]
        self.assertEqual(linea['WarehouseCode'], 'B_TRANSI')
        self.assertEqual([Decimal(str(b['Quantity'])) for b in linea['BatchNumbers']], [Decimal('10.25'), Decimal('17.25')])
        self.assertEqual(sum(Decimal(str(b['Quantity'])) for b in linea['BatchNumbers']), Decimal(str(linea['Quantity'])))
        self.assertEqual(len({b['BatchNumber'] for b in linea['BatchNumbers']}), 2)
        self.assertEqual([(b['ManufacturingDate'], b['ExpiryDate']) for b in linea['BatchNumbers']],
                         [('2026-11-01', '2027-11-01'), ('2026-11-02', '2027-11-02')])
        self.assertEqual([a['fila_id'] for a in prosesa.asignaciones(self.citacion)['asignaciones']],
                         [f['id'] for g in original['grupos'] for f in g['filas']])
        self.assertEqual(apertura_lote.cargar(self.citacion), original)
        segunda, _ = self._build(peso='27500')
        self.assertEqual(segunda['payload'], preview['payload'])
        sin_fechas_comunes, _ = self._build(peso='27500', documentos=dict(
            self.documentos, fecha_produccion='', fecha_vencimiento=''))
        self.assertFalse(sin_fechas_comunes['errors'])
        self.assertEqual(sin_fechas_comunes['payload']['DocumentLines'][0]['BatchNumbers'], linea['BatchNumbers'])

    def test_apertura_faltante_o_total_incorrecto_bloquea(self):
        preview, cliente = self._build(peso='27500')
        self.assertIn('Falta guardar Apertura', ' '.join(preview['errors']))
        self.assertFalse(preview['payload'])
        cliente.get_json.assert_not_called()
        self.guardar_apertura()
        preview, cliente = self._build(peso='28000')
        self.assertIn('debe coincidir', ' '.join(preview['errors']))
        self.assertFalse(preview['payload'])

    def test_sin_apertura_mantiene_lote_unico(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        self.detalle.CDO_CFECHA_PRODUCCION = ''
        self.detalle.CDO_CFECHA_VENCIMIENTO = ''
        self.detalle.save()
        self.truck.CPA_CFECHAPRODUCCION = '15062026'
        self.truck.CPA_CFECHAVENCIMIENTOPRODUCTO = '15052027'
        self.truck.save(update_fields=['CPA_CFECHAPRODUCCION', 'CPA_CFECHAVENCIMIENTOPRODUCTO'])
        self.citacion.CI_CFECHAVENCIMIENTOPRODUCTO = '15052027'
        self.citacion.save(update_fields=['CI_CFECHAVENCIMIENTOPRODUCTO'])
        preview, cliente = self._build(peso='25000', usar_documentos_guardados=True)
        self.assertFalse(preview['errors'], preview)
        linea = preview['payload']['DocumentLines'][0]
        self.assertEqual(linea['WarehouseCode'], 'B_TRANSI')
        self.assertEqual(linea['Quantity'], 25)
        self.assertEqual(linea['BatchNumbers'], [{
            'BatchNumber': 'LOTE-PT-950105-7-01', 'Quantity': 25,
            'ManufacturingDate': '2026-06-15', 'ExpiryDate': '2027-05-15',
        }])
        self.assertEqual(linea['U_NXFlote'], '2027-05-15T00:00:00')
        resumen = views.datos_snapshot_recepcion_sbh_presentacion(
            self.citacion, views.detalle_operacional_dict(self.citacion))
        self.assertEqual(resumen['Fecha producción'], '15/06/2026')
        self.assertEqual(resumen['Fecha vencimiento'], '15/05/2027')
        cliente.post_purchase_delivery_note.assert_not_called()

    def test_sin_apertura_y_sin_vencimiento_bloquea_ingreso(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        self.detalle.CDO_CFECHA_VENCIMIENTO = ''
        self.detalle.save()
        self.truck.CPA_CFECHAVENCIMIENTOPRODUCTO = ''
        self.truck.save(update_fields=['CPA_CFECHAVENCIMIENTOPRODUCTO'])
        self.citacion.CI_CFECHAVENCIMIENTOPRODUCTO = None
        self.citacion.save(update_fields=['CI_CFECHAVENCIMIENTOPRODUCTO'])
        preview, cliente = self._build(peso='25000', usar_documentos_guardados=True)
        self.assertFalse(preview['ready_for_post'])
        self.assertFalse(preview['payload'])
        self.assertIn('Falta fecha de vencimiento', ' '.join(preview['errors']))
        cliente.login.assert_not_called()
        cliente.post_purchase_delivery_note.assert_not_called()
