"""Errores por fila y contrato MT de New Jersey, sin SAP ni datos operacionales."""
import copy
import json
import uuid
from decimal import Decimal
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.home import sap_di_api, views
from apps.home.models import DATO_OPERACION
from apps.home.services import apertura_lote_new_jersey as apertura
from apps.home.tests import test_apertura_new_jersey as fixture


@override_settings(BODEGA_VIRTUAL_NEW_JERSEY='B_NJ_QA')
class NewJerseyErroresMtTests(TestCase):
    setUpTestData = classmethod(fixture.AperturaNewJerseyTests.setUpTestData.__func__)
    setUp = fixture.AperturaNewJerseyTests.setUp
    crear_citacion = fixture.AperturaNewJerseyTests.crear_citacion
    sap_get = fixture.AperturaNewJerseyTests.sap_get
    sap_post = fixture.AperturaNewJerseyTests.sap_post
    ventana = fixture.AperturaNewJerseyTests.ventana
    datos = fixture.AperturaNewJerseyTests.datos

    def dos_lotes(self):
        datos = self.datos()
        fila = datos['grupos'][0]['filas'][0]
        fila.update(cantidad='10', sernapesca='VALIDO')
        datos['grupos'][0]['filas'] = [fila]
        otro = copy.deepcopy(fila)
        otro.update(id=str(uuid.uuid4()), sernapesca='44799')
        datos['grupos'].append({'id': str(uuid.uuid4()), 'filas': [otro]})
        return datos

    def test_codigo_invalido_en_b_devuelve_json_400_sin_guardar_a(self):
        client = Client(raise_request_exception=False)
        client.force_login(self.actor)
        with patch.object(sap_di_api, 'consultar_catalogo_sernapesca', return_value=[
                {'Code': 'VALIDO', 'Name': 'Válido', 'Canceled': 'N'}]):
            response = client.post(reverse('new_jersey_apertura_lote', args=[self.plan.pk, self.citacion.pk]),
                                   json.dumps(self.dos_lotes()), content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('application/json', response['Content-Type'])
        error, = response.json()['errores_sernapesca']
        self.assertEqual((error['lote'], error['fila'], error['campo'], error['codigo']),
                         ('Lote B', 1, 'sernapesca', '44799'))
        self.assertIn('Lote B, fila 1:', error['mensaje'])
        self.assertEqual(apertura.cargar(self.citacion)['version'], 0)

    def test_varios_lotes_invalidos_preservan_toda_apertura_anterior(self):
        datos = self.dos_lotes()
        self.assertEqual(self.ventana(datos).status_code, 200)
        anterior = apertura.cargar(self.citacion)
        datos = {**copy.deepcopy(anterior), 'accion': 'guardar'}
        with patch.object(sap_di_api, 'consultar_catalogo_sernapesca', return_value=[]):
            response = self.ventana(datos)
        self.assertEqual(response.status_code, 400)
        errores = json.loads(response.content)['errores_sernapesca']
        self.assertEqual([e['lote'] for e in errores], ['Lote A', 'Lote B'])
        self.assertEqual([e['grupo_id'] for e in errores], [g['id'] for g in datos['grupos']])
        self.assertEqual(apertura.cargar(self.citacion), anterior)
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_falla_catalogo_no_es_codigo_invalido_y_detalle_tecnico_se_registra(self):
        for exc, status in [(sap_di_api.SapDiApiError('Falla de conexión técnica'), 503),
                            (RuntimeError('Falla interna técnica'), 500)]:
            with self.subTest(status=status), patch.object(sap_di_api, 'consultar_catalogo_sernapesca', side_effect=exc), \
                    self.assertLogs('apps.home.apertura_lote_views', level='ERROR') as log:
                response = self.ventana(self.dos_lotes())
            self.assertEqual(response.status_code, status)
            resultado = json.loads(response.content)
            self.assertNotIn('errores_sernapesca', resultado)
            self.assertNotIn('técnica', resultado['message'])
            self.assertIn('técnica', '\n'.join(log.output))
            self.assertEqual(apertura.cargar(self.citacion)['version'], 0)

    def test_20_mt_dos_lotes_reapertura_y_payload_sap_sin_doble_conversion(self):
        peso, error = views._validar_peso_informado_guia('20', unidad='MT')
        self.assertFalse(error)
        self.assertEqual(peso, Decimal('20000'))
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID=self.campo_peso).update(DO_CVALOR=format(peso, 'f'))
        self.assertEqual(self.ventana(self.dos_lotes()).status_code, 200)
        detalle = apertura.cargar(self.citacion)
        self.assertEqual(detalle['unidad'], 'MT')
        self.assertEqual([g['filas'][0]['cantidad'] for g in detalle['grupos']], ['10', '10'])
        self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '20000')
        self.assertEqual(views.peso_guia_para_presentacion(self.citacion, '20000'), '20')
        self.assertContains(self.ventana(method='get'), '"cantidad": "10"')
        from apps.home import sap_recepcion_new_jersey as sap
        preview = sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)
        self.assertTrue(preview['ready_for_post'], preview)
        self.assertEqual(preview['source_data']['quantity_unit'], 'MT')
        self.assertEqual(Decimal(str(preview['payload']['DocumentLines'][0]['Quantity'])), Decimal('20'))
        apertura.validar_para_contabilizar(self.citacion, Decimal('20'))
        with patch.object(sap_di_api, 'consultar_catalogo_sernapesca', return_value=[]):
            with self.assertRaises(apertura.CodigosSernapescaInvalidos) as invalidos:
                apertura.validar_para_contabilizar(self.citacion, Decimal('20'))
        self.assertEqual([e['lote'] for e in invalidos.exception.filas], ['Lote A', 'Lote B'])
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_decimal_mt_y_otros_flujos_no_reinterpretan_kg(self):
        peso, error = views._validar_peso_informado_guia('20,123456', unidad='MT')
        self.assertFalse(error)
        self.assertEqual(peso, Decimal('20123.456000'))
        self.assertEqual(Decimal(views.peso_guia_para_presentacion(self.citacion, str(peso))), Decimal('20.123456'))
        for codigo in ('RECEPCION_ESTANQUE_SBH', 'RECEPCION_NEW_JERSEY_P2_OPERACION_INTERNA', 'DESPACHO_ESTANQUE_SBH'):
            self.secuencia.SE_CCODIGO = codigo
            self.assertEqual(views.peso_guia_para_presentacion(self.citacion, '20000'), '20000')
        self.assertEqual(views._validar_peso_informado_guia('20000')[0], Decimal('20000'))
        self.secuencia.SE_CCODIGO = 'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'
        self.citacion.EP_NID_id = 1
        self.assertEqual(views.peso_guia_para_presentacion(self.citacion, '20000'), '20000')

    def test_presentacion_ticket_kg_a_mt_preserva_decimales(self):
        from apps.home.templatetags.unidades_peso import kg_a_mt
        for kg, mt in [('20000', '20'), ('20123.456', '20,123456'), ('0.001', '0,000001')]:
            self.assertEqual(kg_a_mt(kg), mt)
        self.assertEqual(kg_a_mt(None), '')
