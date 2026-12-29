"""Ingreso P1 con apertura guardada: candidatos automáticos y retorno por contexto."""
import copy
import json
import uuid
from unittest.mock import patch

from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import resolve, reverse
from django.db import connection
from django.utils import timezone

from apps.home import apertura_lote_views, sap_di_api, sap_recepcion_new_jersey as sap, views
from apps.home.models import DATO_OPERACION, ETAPA_LOG, OPERACION_PLANTA_LOG
from apps.home.services import apertura_lote_new_jersey as apertura
from apps.home.tests import test_apertura_new_jersey as fixture


@override_settings(BODEGA_VIRTUAL_NEW_JERSEY='B_NJ_QA')
class IngresoUnificadoNewJerseyTests(TestCase):
    setUpTestData = classmethod(fixture.AperturaNewJerseyTests.setUpTestData.__func__)
    crear_citacion = fixture.AperturaNewJerseyTests.crear_citacion
    sap_get = fixture.AperturaNewJerseyTests.sap_get
    sap_post = fixture.AperturaNewJerseyTests.sap_post
    datos = fixture.AperturaNewJerseyTests.datos

    def setUp(self):
        fixture.AperturaNewJerseyTests.setUp(self)
        saldo = patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap', return_value={
            'DocEntry': 6880, 'LineNum': 0, 'ItemCode': '950105', 'DocStatus': 'O',
            'LineStatus': 'O', 'OpenQty': 30, 'unitMsr': 'MT',
        })
        self.consultar_saldo = saldo.start()
        self.addCleanup(saldo.stop)
        self.sap_client = self.client
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID=self.campo_peso).update(DO_CVALOR='20000')
        datos = self.datos()
        fila = datos['grupos'][0]['filas'][0]
        fila['cantidad'] = '10'
        datos['grupos'][0]['filas'] = [fila]
        otra = copy.deepcopy(fila)
        otra['id'] = str(uuid.uuid4())
        datos['grupos'].append({'id': str(uuid.uuid4()), 'filas': [otra]})
        apertura.guardar(self.citacion, self.actor, datos, 'MT')
        self.etapa_cd()

    def etapa_cd(self):
        ETAPA_LOG.objects.filter(CI_NID=self.citacion, EL_FFECHAFIN=None).update(EL_FFECHAFIN=timezone.now())
        ETAPA_LOG.objects.create(CI_NID=self.citacion, EP_NID_id=2, SC_NID=self.secuencia,
            ET_NID=self.etapas[2], US_INICIO_ID=self.cd, EL_FFECHAINICIO=timezone.now())
        self.citacion.CI_CESTADO = 'EN PROCESO'
        self.citacion.save(update_fields=['CI_CESTADO'])

    def request(self, method='post', data=None, usuario=None):
        req = getattr(RequestFactory(), method)('/qa-local/', data or {})
        req.user = usuario or self.cd
        req.session = {}
        return req

    def crear_ingreso(self):
        return views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR(self.request(data={
            'almacen': 'SBH', 'estanque': 'TK18', 'documentos_revisados': '1',
        }), self.citacion.pk)

    def test_ingreso_directo_sin_paso_manual_y_reintento_no_duplica(self):
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=apertura.CAMPO_ASIGNACIONES).exists())
        for _ in range(2):
            response = self.crear_ingreso()
            self.assertEqual(response.status_code, 200, response.content)
        self.sap_client.post_purchase_delivery_note.assert_called_once()
        linea = self.posted['DocumentLines'][0]
        self.assertEqual(linea['Quantity'], 20)
        self.assertEqual([b['Quantity'] for b in linea['BatchNumbers']], [10, 10])
        self.assertEqual(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['docentry'], 991)

    def test_ruta_http_crea_ingreso_con_usuario_cd(self):
        http = Client()
        http.force_login(self.cd)
        url = reverse('pla_citacion_new_jersey_p1_ingreso_sap', args=[self.citacion.pk])
        self.assertIn('default', resolve(url).func._non_atomic_requests)
        with patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': True}):
            response = http.post(url, {'_empresa_id': 2, 'almacen': 'SBH',
                                      'estanque': 'TK18', 'documentos_revisados': '1'})
        self.assertEqual(response.status_code, 200, response.content)
        self.sap_client.post_purchase_delivery_note.assert_called_once()

    def test_ruta_generica_nj_no_alcanza_sender_durable(self):
        http = Client()
        http.force_login(self.cd)
        url = reverse('pla_citacion_borrador_sap_peso_guia_enviar', args=[self.citacion.pk])
        with patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': True}):
            response = http.post(url, {'_empresa_id': 2, 'almacen': 'SBH',
                                      'estanque': 'TK18', 'documentos_revisados': '1'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['code'], 'NJ_P1_RUTA_ANTIGUA')
        self.assertIn('Recargue', response.json()['message'])
        self.sap_client.post_purchase_delivery_note.assert_not_called()
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).exists())

    def test_modal_recibe_ruta_resuelta_por_citacion_y_secuencia_efectivas(self):
        response = views.PLANIFICACION_CITACION_ESTANQUE(self.request('get'), self.citacion.pk)
        self.assertEqual(response.status_code, 200, response.content)
        datos = json.loads(response.content)
        self.assertTrue(datos['es_recepcion_new_jersey_p1'])
        self.assertEqual(datos['ingreso_sap_new_jersey_url'],
                         reverse('pla_citacion_new_jersey_p1_ingreso_sap', args=[self.citacion.pk]))

    @override_settings(BODEGA_VIRTUAL_NEW_JERSEY='EPSBH')
    def test_dos_lotes_20_mt_con_di_vacia_sin_udf_di(self):
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CDI = ''
        detalle.CDO_CTIPO_RECEPCION = 'IMPORTACION'
        detalle.save()
        self.camion.CPA_CDI = ''
        self.camion.save()
        response = self.crear_ingreso()
        self.assertEqual(response.status_code, 200, response.content)
        linea = self.posted['DocumentLines'][0]
        self.assertEqual(linea['WarehouseCode'], 'EPSBH')
        self.assertEqual(linea['Quantity'], 20)
        self.assertEqual([b['Quantity'] for b in linea['BatchNumbers']], [10, 10])
        self.assertNotIn('U_DI', linea)

    def test_referencia_ajena_en_sap_conserva_incertidumbre_y_no_reenvia(self):
        original = self.sap_get
        def sap_con_referencia_modificada(path, *args):
            resultado = original(path, *args)
            if path == 'PurchaseDeliveryNotes(991)':
                resultado['Reference1'] = 'OTRA-REFERENCIA'
            return resultado
        self.sap_client.get_json.side_effect = sap_con_referencia_modificada
        primera = self.crear_ingreso()
        self.assertEqual(primera.status_code, 400)
        self.assertIn('Reference1', json.loads(primera.content)['message'])
        self.assertTrue(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['outcome_unknown'])
        segunda = self.crear_ingreso()
        self.assertEqual(segunda.status_code, 400)
        self.sap_client.post_purchase_delivery_note.assert_called_once()
        self.assertTrue(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['outcome_unknown'])
        http = Client()
        http.force_login(self.cd)
        antigua = http.post(reverse('pla_citacion_borrador_sap_peso_guia_enviar', args=[self.citacion.pk]))
        self.assertEqual(antigua.status_code, 409)
        self.assertTrue(antigua.json()['status']['outcome_unknown'])
        self.assertIn('No vuelva a contabilizarlo', antigua.json()['message'])
        self.sap_client.post_purchase_delivery_note.assert_called_once()

    def test_ruta_nj_no_admite_archivadas_ni_otros_flujos(self):
        http = Client()
        http.force_login(self.cd)
        url = reverse('pla_citacion_new_jersey_p1_ingreso_sap', args=[self.citacion.pk])
        self.citacion.CI_BARCHIVADO = True
        self.citacion.save(update_fields=['CI_BARCHIVADO'])
        self.assertEqual(http.post(url).status_code, 409)
        self.citacion.CI_BARCHIVADO = False
        self.citacion.save(update_fields=['CI_BARCHIVADO'])
        for codigo in ('RECEPCION_ESTANQUE_SBH', 'RECEPCION_NEW_JERSEY_P2_OPERACION_INTERNA',
                       'RECEPCION_NEW_JERSEY_P3_RETIRO_VACIO'):
            self.secuencia.SE_CCODIGO = codigo
            self.secuencia.save(update_fields=['SE_CCODIGO'])
            self.assertEqual(http.post(url).status_code, 404)
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_preview_solo_prepara_y_confirmar_reutiliza_candidatos(self):
        with patch.object(views, 'qa_feature_enabled', return_value=True):
            response = views.PLANIFICACION_CITACION_ESTANQUE(self.request(data={'preview_sap': '1'}), self.citacion.pk)
        self.assertEqual(response.status_code, 200, response.content)
        candidatos = json.loads(response.content)['preview']['payload']['DocumentLines'][0]['BatchNumbers']
        self.sap_client.post_purchase_delivery_note.assert_not_called()
        self.assertFalse(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['sent'])
        self.assertEqual(self.crear_ingreso().status_code, 200)
        self.assertEqual(self.posted['DocumentLines'][0]['BatchNumbers'], candidatos)

    def test_errores_de_ambos_lotes_no_envian_ingreso(self):
        with patch.object(sap_di_api, 'consultar_catalogo_sernapesca', return_value=[]):
            response = self.crear_ingreso()
        self.assertEqual(response.status_code, 400, response.content)
        body = json.loads(response.content)
        self.assertEqual([e['lote'] for e in body['errores_sernapesca']], ['Lote A', 'Lote B'])
        for lote in ('Lote A, fila 1:', 'Lote B, fila 1:'):
            self.assertIn(lote, body['message'])
        self.sap_client.post_purchase_delivery_note.assert_not_called()

    def test_doble_click_y_timeout_concilian_sin_segundo_post(self):
        def timeout(payload):
            concurrente = self.crear_ingreso()
            self.assertEqual(concurrente.status_code, 400)
            self.sap_post(payload)
            raise TimeoutError('Respuesta perdida tras contabilizar en simulador')
        self.sap_client.post_purchase_delivery_note.side_effect = timeout
        response = self.crear_ingreso()
        self.assertEqual(response.status_code, 400)
        self.assertTrue(json.loads(response.content)['status']['outcome_unknown'])
        self.assertEqual(self.crear_ingreso().status_code, 200)
        self.sap_client.post_purchase_delivery_note.assert_called_once()

    def test_avance_sigue_exigiendo_docentry_y_guardar_estanque_responde_mt(self):
        data = {'almacen': 'SBH', 'estanque': 'TK18', 'documentos_revisados': '1'}
        response = views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(self.request(data=data), self.citacion.pk)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('Debe crear el Ingreso SAP', json.loads(response.content)['message'])
        guardado = views.PLANIFICACION_CITACION_ESTANQUE(self.request(data=data), self.citacion.pk)
        self.assertEqual(guardado.status_code, 200, guardado.content)
        self.assertEqual(json.loads(guardado.content)['peso_informado_guia'], '20')
        self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '20000')

    def test_retorno_cd_solo_lectura_y_ar_conserva_revision(self):
        url = reverse('new_jersey_apertura_lote', args=[self.plan.pk, self.citacion.pk])
        req = RequestFactory().get(url, {'origen': 'asistente_cd'})
        req.user, req.session = self.cd, {}
        response = apertura_lote_views.ventana_new_jersey(req, self.plan.pk, self.citacion.pk)
        self.assertContains(response, 'Volver al ingreso de camión')
        self.assertContains(response, 'abrir_ingreso=1')
        self.assertContains(response, f'citacion={self.citacion.pk}')
        self.assertNotContains(response, 'revision_citacion=')
        self.assertContains(response, '<fieldset disabled>')
        req = self.request('post', usuario=self.cd)
        self.assertEqual(apertura_lote_views.ventana_new_jersey(req, self.plan.pk, self.citacion.pk).status_code, 403)
        req = RequestFactory().get(url)
        req.user, req.session = self.actor, {}
        response = apertura_lote_views.ventana_new_jersey(req, self.plan.pk, self.citacion.pk)
        self.assertContains(response, 'Volver a la recepción')
        self.assertContains(response, f'revision_citacion={self.citacion.pk}')
        self.assertContains(response, 'revision_seccion=validacion')
