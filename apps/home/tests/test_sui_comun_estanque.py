import copy
import json
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, TransactionTestCase

from apps.home import views
from apps.home.models import DATO_OPERACION, INGRESO_SAP_SBH, OPERACION_PLANTA_LOG
from apps.home.services import apertura_lote as apertura, ingreso_sap_sbh as ingreso


class SuiComunAperturaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from apps.home.tests.test_apertura_lote_registro import AperturaLoteRegistroTests
        AperturaLoteRegistroTests.setUpTestData.__func__(cls)

    def setUp(self):
        from apps.home.tests.test_apertura_lote_registro import AperturaLoteRegistroTests
        from apps.home.tests.test_muestreo_patio import MuestreoPatioTests
        type(self).crear_citacion = AperturaLoteRegistroTests.crear_citacion
        AperturaLoteRegistroTests.setUp(self)
        self.truck = MuestreoPatioTests.camion(self, self.citacion)
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=apertura.CAMPO_SUI_CONFIRMADO).delete()

    def datos(self):
        from apps.home.tests.test_apertura_lote_registro import AperturaLoteRegistroTests
        d = AperturaLoteRegistroTests.detalle(self)
        d['grupos'] = d['grupos'][:2]
        for g, cantidad in zip(d['grupos'], ('10', '9.2')):
            g['filas'] = g['filas'][:1]
            g['filas'][0]['cantidad'] = cantidad
        return {**d, 'accion': 'guardar'}

    def request(self, datos=None, metodo='post'):
        from apps.home.tests.test_apertura_lote_registro import AperturaLoteRegistroTests
        # Los casos de captura previos realizan ahora los dos pasos explicitos.
        if metodo == 'post' and datos and datos.get('accion') == 'guardar' and apertura.captura_en_mt(self.citacion):
            if not apertura.estado_sui(self.citacion)['sui_confirmado']:
                valor = datos.get('sui_comun', apertura.sui_ingreso(self.citacion))
                response = AperturaLoteRegistroTests.request(self, {'accion': 'confirmar_sui', 'sui_comun': valor})
                if response.status_code != 200:
                    return response
        return AperturaLoteRegistroTests.request(self, datos, metodo=metodo)

    def filas(self, detalle):
        return [f for g in detalle['grupos'] for f in g['filas']]

    def test_ingreso_reutilizado_en_dos_lotes_con_ceros_y_post_manipulado_ignorado(self):
        self.truck.CPA_CSUI = '0001234567'
        self.truck.save(update_fields=['CPA_CSUI'])
        datos = self.datos()
        datos.pop('sui_comun')
        before = [{k:v for k,v in f.items() if k!='sui_reporte'} for f in self.filas(datos)]
        response = self.request(datos)
        self.assertEqual(response.status_code, 200, response.content)
        detalle = apertura.cargar(self.citacion)
        self.assertEqual(detalle['sui_comun'], '0001234567')
        self.assertEqual([f['sui_reporte'] for f in self.filas(detalle)], ['0001234567']*2)
        self.assertEqual([{k:v for k,v in f.items() if k!='sui_reporte'} for f in self.filas(detalle)], before)
        html = self.request(metodo='get')
        self.assertContains(html, 'value="0001234567" readonly')
        self.assertContains(html, 'Recuperado desde Ingreso')

    def test_sin_ingreso_exige_un_solo_valor_manual_y_reabre_sin_repedir(self):
        datos = self.datos()
        datos.pop('sui_comun')
        self.assertEqual(self.request(datos).status_code, 400)
        self.assertEqual(apertura.cargar(self.citacion)['version'], 0)
        datos['sui_comun'] = '0007654321'
        response = self.request(datos)
        self.assertEqual(response.status_code, 200, response.content)
        detalle = apertura.cargar(self.citacion)
        self.assertEqual([f['sui_reporte'] for f in self.filas(detalle)], ['0007654321']*2)
        self.assertContains(self.request(metodo='get'), 'value="0007654321" readonly')
        self.assertFalse(self.truck.CPA_CSUI)

    def test_no_admite_valor_numerico_ni_vacio_ni_largo_excesivo(self):
        for valor in (123456, '', ' ', '1'*51):
            with self.subTest(valor=valor):
                self.assertEqual(self.request({**self.datos(), 'sui_comun':valor}).status_code, 400)
        self.assertEqual(apertura.cargar(self.citacion)['version'], 0)

    def test_filas_sin_sui_individual_se_guardan_desde_el_comun(self):
        datos = self.datos()
        datos['sui_comun'] = '0000000'
        for fila in self.filas(datos):fila.pop('sui_reporte')
        response = self.request(datos)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([f['sui_reporte'] for f in self.filas(apertura.cargar(self.citacion))], ['0000000']*2)

    def test_otro_flujo_sbh_conserva_sui_por_lote(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_TRASVASIJE'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        datos = self.datos()
        expected = [f['sui_reporte'] for f in self.filas(datos)]
        response = self.request(datos)
        self.assertEqual(response.status_code, 200, response.content)
        detalle = apertura.cargar(self.citacion)
        self.assertNotIn('sui_comun', detalle)
        self.assertEqual([f['sui_reporte'] for f in self.filas(detalle)], expected)
        self.assertNotContains(self.request(metodo='get'), 'id="sui-comun"')

    def test_empresa_1_no_se_modifica(self):
        self.citacion.EP_NID_id = 1
        datos = self.datos()
        self.assertEqual(apertura.detalle_con_sui_comun(self.citacion, datos, obligatorio=True), datos)
        self.assertFalse(apertura.aplica(self.citacion))


class SuiComunPayloadTests(SimpleTestCase):
    def test_dos_lotes_sap_comparten_sui_y_conservan_cantidades_codigos_fechas(self):
        cita = SimpleNamespace(EP_NID_id=2, CI_CTIPO='RECEPCION', CI_CNUMERODOCUMENTO='123',
                               SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH'))
        filas = [dict(id=str(i),sui_reporte='DISTINTO-'+str(i),sernapesca='P'+str(i),cantidad=q,
                      elaboracion='2026-09-0'+str(i),vencimiento='2027-03-0'+str(i)) for i,q in ((1,'10'),(2,'9.2'))]
        detalle = dict(numero_guia='123',unidad='MT',sui_comun='000777',grupos=[dict(id=str(uuid.uuid4()),filas=[{**f,'id':str(uuid.uuid4())} for f in filas])])
        preview = {'payload':{'DocumentLines':[dict(ItemCode='800104',Quantity=19.2,WarehouseCode='TK09',BaseEntry=6878,BaseLine=0)]},'selected_line':{'UoMCode':'MT'}}
        with patch.object(apertura,'requisito',return_value=True), patch.object(apertura,'cargar',return_value=detalle), \
             patch.object(apertura,'estado_sui',return_value={'sui_comun':'000777','sui_confirmado':True}), \
             patch('apps.home.services.muestreo_patio.camion_actual',return_value=None), \
             patch.object(ingreso.sap,'build_goods_receipt_draft_preview',return_value=preview), \
             patch.object(ingreso.sap,'load_hana_config',return_value={'CompanyDB':'SBO_TST_SBH_USD'}), \
             patch.object(ingreso,'codigos_hana',return_value={'ODBN':set(),'OBTN':set()}), \
             patch.object(ingreso,'codigos_terraview',return_value=set()), \
             patch.object(INGRESO_SAP_SBH.objects,'exclude',return_value=[]):
            payload=ingreso.construir(cita,codigos_candidatos=['QA-1','QA-2'])
        linea=payload['DocumentLines'][0]
        self.assertEqual(linea['U_SUI'],'000777')
        batches=linea['BatchNumbers']
        self.assertEqual([b['U_SUI'] for b in batches],['000777']*2)
        self.assertEqual([b['Quantity'] for b in batches],[10,9.2])
        self.assertEqual([b['U_ItemSerna'] for b in batches],['P1','P2'])
        self.assertEqual([b['ManufacturingDate'] for b in batches],['2026-09-01','2026-09-02'])
        self.assertEqual([b['ExpiryDate'] for b in batches],['2027-03-01','2027-03-02'])
        historical=copy.deepcopy(payload)
        for b in historical['DocumentLines'][0]['BatchNumbers']:b['U_SUI']='ANTERIOR'
        before=copy.deepcopy(historical)
        self.assertEqual(ingreso.verificar(payload,historical,sui_comun='000777'),[])
        self.assertEqual(historical,before)
        batches[1]['U_SUI']='OTRO'
        self.assertIn('QA-2: U_SUI',ingreso.verificar(payload,historical,sui_comun='000777'))
        batches[1]['U_ItemSerna']='CAMBIADO'
        self.assertIn('QA-2: U_ItemSerna',ingreso.verificar(payload,historical,sui_comun='000777'))


class SuiComunConciliacionTests(TransactionTestCase):
    def setUp(self):
        from apps.home.tests.test_sbh_cierre_borrador import CierreBorradorTests
        from apps.home.tests.test_ingreso_sap_sbh import IngresoSbhTests
        for method in ('crear_citacion','camion','etapa','derivar'):
            setattr(type(self),method,getattr(IngresoSbhTests,method))
        CierreBorradorTests.setUp(self)
        self.truck.CPA_CSUI='0001234567'
        self.truck.save(update_fields=['CPA_CSUI'])
        DATO_OPERACION.objects.filter(CI_NID=self.citacion,CAMP_NID__CA_CCODIGO=apertura.CAMPO_SUI_CONFIRMADO).update(DO_CVALOR=json.dumps({'sui':'0001234567','confirmado':True}))
        self.record=INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion,clave=uuid.uuid4(),estado='INCIERTO',
            preparacion={'borrador_docentry':3556,'historial_cierre':[{'resultado':'INCIERTO','error':'JSON invalido Status=204'}]},
            payload=copy.deepcopy(self.payload),error='JSON invalido Status=204')
        self.record.payload['Comments']='TerraView SBH ingreso '+str(self.record.clave)
        self.record.save(update_fields=['payload'])
        self.document=copy.deepcopy(self.record.payload)
        for b in self.document['DocumentLines'][0]['BatchNumbers']:b['U_SUI']='0001234567'
        self.document.update(DocEntry=20436,DocNum=13203)
        self.client_sap.get_json.side_effect=lambda path,*args: ({'value':[{'DocEntry':20436}]} if path.startswith('PurchaseDeliveryNotes?') else {'value':[]} if '?' in path else copy.deepcopy(self.document))

    def test_concilia_sin_post_y_sin_reescribir_payload_ni_historial(self):
        before=copy.deepcopy(self.record.payload)
        history=copy.deepcopy(self.record.preparacion['historial_cierre'])
        logs=OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).count()
        def filas_hana(sql, params):
            if '"OPDN"' in sql:
                self.assertEqual(params, [3556, 20436])
                return [{'DocEntry': 20436, 'draftKey': 3556, 'CANCELED': 'N',
                         'Comments': self.record.payload['Comments'], 'DocStatus': 'C'}]
            return []
        with patch('apps.home.sap_di_api._configured_hana_schema', return_value='SBO_TST_SBH_USD'), \
             patch('apps.home.sap_di_api._rows', side_effect=filas_hana):
            first=ingreso.registrar(self.citacion,self.cd,cierre=True,solo_conciliar=True)
            second=ingreso.registrar(self.citacion,self.cd,cierre=True,solo_conciliar=True)
        self.assertTrue(first['success'],first)
        self.assertTrue(second['reused'])
        self.record.refresh_from_db()
        self.assertEqual(self.record.estado,'CONFIRMADO')
        self.assertEqual(self.record.docentry,20436)
        self.assertEqual(self.record.payload,before)
        self.assertEqual(self.record.preparacion['historial_cierre'],history)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).count(),logs)
        self.client_sap.post_json.assert_not_called()
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_draft.assert_not_called()
        self.client_sap.post_purchase_delivery_note.assert_not_called()

    def test_diferencia_real_no_confirma_ni_recontabiliza(self):
        self.document['DocumentLines'][0]['BatchNumbers'][0]['U_SUI']='DISTINTO'
        result=ingreso.registrar(self.citacion,self.cd,cierre=True)
        self.assertFalse(result['success'])
        self.assertIn('U_SUI',result['message'])
        self.record.refresh_from_db()
        self.assertEqual(self.record.estado,'INCIERTO')
        self.client_sap.post_json.assert_not_called()
        self.client_sap.patch_json.assert_not_called()


class SuiIngresoTextoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from apps.home.tests.test_camion_patio_sui_opcional_sbh import RegistroSuiOpcionalSbhTests
        RegistroSuiOpcionalSbhTests.setUpTestData.__func__(cls)

    def test_ingreso_persiste_sui_como_texto_con_ceros_iniciales(self):
        from apps.home.tests.test_camion_patio_sui_opcional_sbh import RegistroSuiOpcionalSbhTests
        from apps.home.models import CAMION_PATIO
        datos = RegistroSuiOpcionalSbhTests.datos(self)
        datos['sui'] = '0001234567'
        respuesta, error = RegistroSuiOpcionalSbhTests.registrar(self, datos)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(CAMION_PATIO.objects.get().CPA_CSUI, '0001234567')
        error.assert_not_called()
