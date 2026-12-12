"""Recorrido New Jersey con SQLite desechable y SAP completamente simulado."""
import copy
import json
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from requests import HTTPError, Response

from apps.home import apertura_lote_views as web, sap_di_api, sap_recepcion_new_jersey as sap, views
from apps.home.models import CAMPO, DATO_OPERACION, ETAPA_LOG, OPERACION_PLANTA_LOG
from apps.home.services import apertura_lote_new_jersey as apertura
from apps.home.services import apertura_lote_sap as reservas, apertura_lote_nomenclatura as nombres
from apps.home.tests import test_muestreo_patio as fixtures
from apps.integrations.sap_b1 import document_destination


@override_settings(BODEGA_VIRTUAL_NEW_JERSEY='B_NJ_QA')
class AperturaNewJerseyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.MuestreoPatioTests.setUpTestData.__func__(cls)
        cls.secuencia.SE_CCODIGO = 'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'
        cls.secuencia.save(update_fields=['SE_CCODIGO'])

    crear_citacion = fixtures.MuestreoPatioTests.crear_citacion

    def setUp(self):
        self.addCleanup(patch.stopall)
        self.citacion = self.crear_citacion()
        self.citacion.CI_CTIPODOCUMENTO = 'GD'
        self.citacion.CI_CNUMERODOCUMENTO = '123'
        self.citacion.save()
        ETAPA_LOG.objects.create(CI_NID=self.citacion, EP_NID_id=2,
            SC_NID=self.secuencia, ET_NID=self.etapas[1], US_INICIO_ID=self.actor,
            EL_FFECHAINICIO=timezone.now())
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CCODIGO_SAP = '950105'
        detalle.CDO_CDOCENTRY = '6880'
        detalle.CDO_CBL_CONTENEDOR = 'CONT-QA'
        detalle.CDO_CBL = 'BL-QA'
        detalle.CDO_CDI = 'DI-QA'
        detalle.CDO_CSUI = 'SUI-GUIA'
        detalle.save()
        self.camion = fixtures.MuestreoPatioTests.camion(self, self.citacion)
        self.campo_peso = CAMPO.objects.create(US_NID=self.actor, EP_NID_id=2,
            CA_CCODIGO='SAP_PESO_INFORMADO_GUIA', CA_CTIPO='TEXTO', CA_CETIQUETA='Peso guía')
        DATO_OPERACION.objects.create(CI_NID=self.citacion, CAMP_NID=self.campo_peso,
            EP_NID_id=2, SC_NID=self.secuencia, ET_NID=self.etapas[1], US_NID=self.actor,
            DO_CVALOR='24000', DO_FFECHAREGISTRO=timezone.now())
        patch.object(views, 'Verificar_empresa', return_value=2).start()
        patch.object(sap_di_api, 'consultar_catalogo_sernapesca',
            side_effect=lambda codigos: [{'Code': c, 'Name': 'Producto ' + c, 'Canceled': 'N'} for c in codigos]).start()
        patch.object(reservas, 'codigos_hana', return_value={'OBTN': set(), 'ODBN': set()}).start()
        patch.object(nombres, 'correlativo', return_value=800).start()
        patch.object(sap, 'load_config', return_value=SimpleNamespace(company_db='QA')).start()
        patch.object(document_destination, 'get_sap_company_db', return_value='QA').start()
        patch.object(sap.technical, 'obtener_fecha_sistema_sap', return_value='2026-12-09').start()
        self.client = MagicMock()
        self.posted = None
        self.client.get_json.side_effect = self.sap_get
        self.client.post_purchase_delivery_note.side_effect = self.sap_post
        patch.object(sap, 'SapServiceLayerClient', return_value=self.client).start()
        apertura.confirmar_sui(self.citacion, self.actor, 'SUI-QA')

    def sap_get(self, path, *args):
        if path.startswith('PurchaseOrders('):
            return {'DocEntry': 6880, 'CardCode': 'P-QA', 'DocumentLines': [
                {'LineNum': 0, 'ItemCode': '950105', 'UoMCode': 'MT',
                 'LineStatus': 'bost_Open', 'RemainingOpenQuantity': 30}]}
        if path.startswith('Items('):
            return {'ManageBatchNumbers': 'tYES'}
        if path.startswith('PurchaseDeliveryNotes?'):
            return {'value': [{'DocEntry': 991}] if self.posted else []}
        if path == 'PurchaseDeliveryNotes(991)':
            return {**copy.deepcopy(self.posted), 'DocEntry': 991, 'DocNum': 1001}
        raise AssertionError(path)

    def sap_post(self, payload):
        self.posted = copy.deepcopy(payload)
        return {'status_code': 201, 'data': {'DocEntry': 991, 'DocNum': 1001}}

    def datos(self):
        return {'accion': 'guardar', 'version': 0, 'numero_guia': '123', 'unidad': 'MT',
            'grupos': [{'id': str(uuid.uuid4()), 'filas': [
                {'id': str(uuid.uuid4()), 'cantidad': cantidad, 'sui_reporte': 'SUI-' + str(i),
                 'sernapesca': '44799', 'elaboracion': f'2026-11-0{i}', 'vencimiento': f'2027-11-0{i}'}
                for i, cantidad in enumerate(('10.125001', '13.874999'), 1)]}]}

    def ventana(self, datos=None, usuario=None, method='post'):
        url = reverse('new_jersey_apertura_lote', args=[self.plan.pk, self.citacion.pk])
        request = RequestFactory().get(url) if method == 'get' else RequestFactory().post(
            url, json.dumps(datos or self.datos()), content_type='application/json')
        request.user = usuario or self.actor
        request.session = {}
        return web.ventana_new_jersey(request, self.plan.pk, self.citacion.pk)

    def guardar(self):
        response = self.ventana()
        self.assertEqual(response.status_code, 200, response.content)
        return apertura.cargar(self.citacion)

    def test_guarda_reabre_decimales_fechas_y_no_contabiliza(self):
        detalle = self.guardar()
        self.assertEqual(detalle['grupos'][0]['filas'][1]['cantidad'], '13.874999')
        self.assertEqual(detalle['identidad']['citacion'], self.citacion.pk)
        self.assertContains(self.ventana(method='get'), '2026-11-02')
        self.client.post_purchase_delivery_note.assert_not_called()
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).exists())
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=apertura.CAMPO_ASIGNACIONES).exists())

    def test_perfil_empresa_flujo_y_etapa_se_validan_en_servidor(self):
        for actor in (self.sin_rol, self.calidad, self.cd):
            self.assertEqual(self.ventana(usuario=actor).status_code, 403)
        with patch.object(views, 'Verificar_empresa', return_value=1):
            self.assertEqual(self.ventana().status_code, 403)
        for codigo in ('RECEPCION_ESTANQUE_SBH', 'RECEPCION_NEW_JERSEY_P2_OPERACION_INTERNA',
                       'RECEPCION_NEW_JERSEY_P3_RETIRO_CONTENEDOR_VACIO'):
            self.secuencia.SE_CCODIGO = codigo
            self.secuencia.save()
            self.assertEqual(self.ventana().status_code, 403)
        self.secuencia.SE_CCODIGO = 'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'
        self.secuencia.save()
        ETAPA_LOG.objects.filter(CI_NID=self.citacion).update(EL_FFECHAFIN=timezone.now())
        ETAPA_LOG.objects.create(CI_NID=self.citacion, EP_NID_id=2,
            SC_NID=self.secuencia, ET_NID=self.etapas[2], US_INICIO_ID=self.actor,
            EL_FFECHAINICIO=timezone.now())
        self.assertEqual(self.ventana().status_code, 403)

    def test_version_concurrente_y_fila_invalida_no_pierden_apertura(self):
        guardado = self.guardar()
        self.assertEqual(self.ventana().status_code, 400)
        datos = copy.deepcopy(guardado)
        datos.update(accion='guardar')
        datos['grupos'][0]['filas'][0]['cantidad'] = 'NaN'
        self.assertEqual(self.ventana(datos).status_code, 400)
        self.assertEqual(apertura.cargar(self.citacion), guardado)

    def test_ingreso_unico_con_todos_lotes_y_campos_existentes(self):
        self.guardar()
        result = sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)
        self.assertTrue(result['success'], result)
        linea = self.posted['DocumentLines'][0]
        self.assertEqual((linea['BaseEntry'], linea['BaseLine'], linea['BaseType']), (6880, 0, 22))
        self.assertEqual(linea['U_NXContenedor'], 'CONT-QA')
        self.assertEqual(linea['U_DI'], 'DI-QA')
        self.assertEqual(linea['WarehouseCode'], 'B_NJ_QA')
        self.assertEqual([b['BatchNumber'] for b in linea['BatchNumbers']],
            ['LOTE-MP-950105-800-01-01', 'LOTE-MP-950105-800-01-02'])
        self.assertEqual([b['Quantity'] for b in linea['BatchNumbers']], [10.125001, 13.874999])
        self.assertEqual(linea['BatchNumbers'][1]['ManufacturingDate'], '2026-11-02')
        self.assertEqual(linea['U_SUI'], 'SUI-QA')
        self.assertNotIn('U_SUI', linea['BatchNumbers'][1])
        self.assertEqual(linea['BatchNumbers'][1]['U_ItemSerna'], '44799')
        self.assertTrue(sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)['reused'])
        self.client.post_purchase_delivery_note.assert_called_once()
        self.client.post_draft.assert_not_called()
        self.assertEqual(self.ventana().status_code, 403)

    def test_falta_apertura_no_envia_y_historico_es_visible(self):
        self.assertContains(self.ventana(method='get'), 'Apertura de lotes')
        result = sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)
        self.assertFalse(result['success'])
        self.assertIn('Falta apertura', result['message'])
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_no_envia_si_suma_identidad_o_contenedor_no_cuadran(self):
        self.guardar()
        for campo, valor in [('CDO_CCODIGO_SAP', 'OTRO'), ('CDO_CBL_CONTENEDOR', '')]:
            detalle = self.citacion.detalle_operacional
            anterior = getattr(detalle, campo)
            setattr(detalle, campo, valor)
            detalle.save()
            self.assertFalse(sap.build_purchase_delivery_note_new_jersey_p1(self.citacion)['ready_for_post'])
            setattr(detalle, campo, anterior)
            detalle.save()
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID=self.campo_peso).update(DO_CVALOR='25000')
        result = sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)
        self.assertIn('suma de lotes', result['message'])
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_rechazo_conserva_apertura_y_reintenta_mismos_lotes(self):
        guardado = self.guardar()
        response = Response()
        response.status_code = 400
        self.client.post_purchase_delivery_note.side_effect = HTTPError('rechazo simulado', response=response)
        primero = sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)
        self.assertFalse(primero['success'])
        payload = self.client.post_purchase_delivery_note.call_args.args[0]
        self.assertEqual(apertura.cargar(self.citacion), guardado)
        self.assertEqual(self.ventana({**guardado, 'accion': 'guardar'}).status_code, 200)
        self.client.post_purchase_delivery_note.side_effect = self.sap_post
        segundo = sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)
        self.assertTrue(segundo['success'], segundo)
        self.assertEqual(payload, self.posted)

    def test_timeout_despues_de_crear_concilia_sin_segundo_post(self):
        self.guardar()
        def timeout(payload):
            self.sap_post(payload)
            raise TimeoutError('SAP creó el documento pero se perdió la respuesta')
        self.client.post_purchase_delivery_note.side_effect = timeout
        self.assertFalse(sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)['success'])
        self.assertFalse(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['sent'])
        result = sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)
        self.assertTrue(result['reused'], result)
        self.client.post_purchase_delivery_note.assert_called_once()

    def test_rechazo_en_cd_permite_corregir_apertura_existente_sin_nueva_transicion(self):
        guardado = self.guardar()
        response = Response()
        response.status_code = 400
        self.client.post_purchase_delivery_note.side_effect = HTTPError('rechazo', response=response)
        self.assertFalse(sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)['success'])
        ETAPA_LOG.objects.filter(CI_NID=self.citacion).update(EL_FFECHAFIN=timezone.now())
        ETAPA_LOG.objects.create(CI_NID=self.citacion, EP_NID_id=2, SC_NID=self.secuencia,
            ET_NID=self.etapas[2], US_INICIO_ID=self.cd, EL_FFECHAINICIO=timezone.now())
        guardado['grupos'][0]['filas'][0]['sui_reporte'] = 'SUI-CORREGIDO'
        self.assertEqual(self.ventana({**guardado, 'accion': 'guardar'}).status_code, 200)
        self.client.post_purchase_delivery_note.side_effect = self.sap_post
        result = sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.cd)
        self.assertTrue(result['success'], result)
        self.assertEqual(self.posted['DocumentLines'][0]['U_SUI'], 'SUI-QA')
        self.assertNotIn('U_SUI', self.posted['DocumentLines'][0]['BatchNumbers'][0])

    def test_resultado_incierto_sin_documento_mantiene_bloqueo(self):
        self.guardar()
        self.client.post_purchase_delivery_note.side_effect = TimeoutError('sin respuesta')
        for _ in range(2):
            self.assertFalse(sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)['success'])
        self.client.post_purchase_delivery_note.assert_called_once()
        self.assertTrue(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['outcome_unknown'])

    def test_doble_clic_durante_post_encuentra_intencion_persistida(self):
        self.guardar()
        def doble_click(payload):
            estado = sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)
            self.assertTrue(estado['outcome_unknown'])
            self.assertFalse(sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)['success'])
            return self.sap_post(payload)
        self.client.post_purchase_delivery_note.side_effect = doble_click
        self.assertTrue(sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)['success'])
        self.client.post_purchase_delivery_note.assert_called_once()

    def test_sap_sin_docentry_no_confirma_ni_repite_post(self):
        self.guardar()
        self.client.post_purchase_delivery_note.side_effect = None
        self.client.post_purchase_delivery_note.return_value = {'status_code': 201, 'data': {}}
        for _ in range(2):
            self.assertFalse(sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)['success'])
        self.client.post_purchase_delivery_note.assert_called_once()

    def test_dos_citaciones_reservan_codigos_distintos(self):
        self.guardar()
        primeros = apertura.preparar_lotes(self.citacion, self.actor, 24)
        otra = self.crear_citacion()
        detalle = otra.detalle_operacional
        detalle.CDO_CCODIGO_SAP = '950105'
        detalle.CDO_CDOCENTRY = '6880'
        detalle.save()
        ETAPA_LOG.objects.create(CI_NID=otra, EP_NID_id=2, SC_NID=self.secuencia,
            ET_NID=self.etapas[1], US_INICIO_ID=self.actor, EL_FFECHAINICIO=timezone.now())
        apertura.confirmar_sui(otra, self.actor, 'SUI-OTRA')
        apertura.guardar(otra, self.actor, self.datos(), 'MT')
        segundos = apertura.preparar_lotes(otra, self.actor, 24)
        self.assertFalse({b['BatchNumber'] for b in primeros} & {b['BatchNumber'] for b in segundos})

    def test_documento_no_coincidente_no_se_confirma(self):
        self.guardar()
        original = self.sap_get
        def get(path, *args):
            data = original(path, *args)
            if path == 'PurchaseDeliveryNotes(991)':
                data['DocumentLines'][0]['BatchNumbers'].pop()
            return data
        self.client.get_json.side_effect = get
        self.assertFalse(sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.actor)['success'])
        self.assertFalse(sap.get_purchase_delivery_note_new_jersey_p1_status(self.citacion)['sent'])

    def test_sender_no_acepta_usuario_sin_permiso(self):
        self.guardar()
        self.assertFalse(sap.send_purchase_delivery_note_new_jersey_p1_to_sap(self.citacion, self.sin_rol)['success'])
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_apertura_corrupta_no_rompe_pantalla_ni_se_sobrescribe(self):
        self.guardar()
        DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=apertura.CAMPO_APERTURA).update(DO_CVALOR='{')
        self.assertContains(self.ventana(method='get'), 'ilegible')
        self.assertEqual(self.ventana().status_code, 400)

    def test_backend_no_acepta_captura_kg(self):
        datos = self.datos()
        datos['unidad'] = 'KG'
        for fila, cantidad in zip(datos['grupos'][0]['filas'], ('10125.001', '13874.999')):
            fila['cantidad'] = cantidad
        self.assertEqual(self.ventana(datos).status_code, 400)
        self.assertEqual(apertura.cargar(self.citacion)['version'], 0)
        self.client.post_purchase_delivery_note.assert_not_called()

    def test_mt_fija_sin_selector_ni_unidad_de_pedido(self):
        datos = self.datos()
        datos.pop('unidad')
        self.assertEqual(self.ventana(datos).status_code, 200)
        self.assertEqual(apertura.cargar(self.citacion)['unidad'], 'MT')
        pagina = self.ventana(method='get')
        self.assertNotContains(pagina, 'id="unidad-captura"')
        self.assertContains(pagina, 'MT (toneladas métricas)')
        self.assertContains(pagina, 'id="confirmar-sui"')

    def test_confirmacion_sui_vigente_persiste_sin_guardar_lotes(self):
        DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=apertura.comun.CAMPO_SUI_CONFIRMADO).delete()
        self.camion.CPA_CSUI = 'SUI-DESDE-INGRESO'
        self.camion.save(update_fields=['CPA_CSUI'])
        self.assertFalse(apertura.estado_sui(self.citacion)['sui_confirmado'])
        self.assertContains(self.ventana(method='get'), 'SUI-DESDE-INGRESO')
        self.assertEqual(self.ventana(self.datos()).status_code, 400)
        respuesta = self.ventana({'accion': 'confirmar_sui', 'sui_comun': '  REPORTE-39815  '})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(json.loads(respuesta.content)['sui_comun'], 'REPORTE-39815')
        self.assertTrue(json.loads(respuesta.content)['sui_confirmado'])
        self.assertEqual(apertura.cargar(self.citacion)['version'], 0)
        pagina = self.ventana(method='get')
        self.assertContains(pagina, 'value="REPORTE-39815" readonly')
        self.assertContains(pagina, 'SUI confirmado')
        self.assertEqual(self.ventana({'accion': 'confirmar_sui', 'sui_comun': 'REPORTE-39815'}).status_code, 200)
        self.assertEqual(self.ventana({'accion': 'confirmar_sui', 'sui_comun': 'OTRO'}).status_code, 400)
        self.client.post_purchase_delivery_note.assert_not_called()
        self.client.post_stock_transfer.assert_not_called()
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).exists())

    def test_sui_invalida_reutiliza_validaciones_y_no_persiste(self):
        DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=apertura.comun.CAMPO_SUI_CONFIRMADO).delete()
        for valor in ('', '   ', 'A' * 31, 123, None):
            respuesta = self.ventana({'accion': 'confirmar_sui', 'sui_comun': valor})
            self.assertEqual(respuesta.status_code, 400)
            with self.assertRaises(ValidationError) as error:
                apertura.comun.validar_sui(valor)
            self.assertEqual(json.loads(respuesta.content)['message'], ' '.join(error.exception.messages))
        self.assertFalse(apertura.estado_sui(self.citacion)['sui_confirmado'])

    def test_historico_kg_se_convierte_exactamente_una_vez(self):
        guardado = self.guardar()
        dato = DATO_OPERACION.objects.get(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=apertura.CAMPO_APERTURA)
        guardado['unidad'] = 'KG'
        guardado['grupos'][0]['filas'][0]['cantidad'] = '10125.001'
        guardado['grupos'][0]['filas'][1]['cantidad'] = '13874.999'
        dato.DO_CVALOR = json.dumps(guardado)
        dato.save()
        self.assertEqual(self.ventana({**guardado, 'accion': 'guardar'}).status_code, 400)
        with patch.object(web, 'render', side_effect=lambda request, template, contexto: contexto):
            contexto = self.ventana(method='get')
        convertido = contexto['detalle']
        self.assertEqual(convertido['unidad'], 'MT')
        self.assertEqual(convertido['grupos'][0]['filas'][0]['cantidad'], '10.125001')
        self.assertEqual(apertura.cargar(self.citacion)['unidad'], 'KG')
        self.assertEqual(self.ventana({**convertido, 'accion': 'guardar'}).status_code, 200)
        reabierto = apertura.cargar(self.citacion)
        self.assertEqual(reabierto['unidad'], 'MT')
        self.assertEqual(reabierto['grupos'][0]['filas'][0]['cantidad'], '10.125001')
        self.assertEqual(self.ventana({**reabierto, 'accion': 'guardar'}).status_code, 200)
        self.assertEqual(apertura.cargar(self.citacion)['grupos'][0]['filas'][0]['cantidad'], '10.125001')
