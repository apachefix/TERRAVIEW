import copy
import os
import uuid
from unittest.mock import patch
from django.test import SimpleTestCase, TransactionTestCase, RequestFactory
from django.http import JsonResponse
from apps.home import views
from apps.home.tests import test_sap_recepcion_estanque_sbh_udf as constructor_fixture
from apps.home.tests import test_ingreso_sap_sbh as db_fixture
from apps.home.services import sbh_transporte as transporte, ingreso_sap_sbh as ingreso
from apps.integrations.sap_b1 import sap_recepcion as sap
from apps.home.models import CAMION_PATIO, DATO_OPERACION, INGRESO_SAP_SBH


def columnas_nombre_transporte(odrf, opdn):
    return [{'TABLE_NAME': tabla, 'DATA_TYPE_NAME': 'NVARCHAR', 'LENGTH': limite}
            for tabla, limite in (('ODRF', odrf), ('OPDN', opdn))]


class LimiteNombreTransporteTests(SimpleTestCase):
    def test_usa_sociedad_activa_y_menor_longitud_de_ambas_tablas(self):
        with patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'QA', 'SAP_SBH_COMPANY_DB': 'SBO_TST_SBH_USD',
                                    'SAP_SBH_QA_NOMBRE_TRANSPORTE_MAX_LENGTH': '20'}), \
             patch('apps.home.sap_di_api._rows', return_value=columnas_nombre_transporte(80, 51)) as leer:
            self.assertEqual(transporte.limite_nombre_transporte(2), (51, 'SBO_TST_SBH_USD', 'metadatos SAP'))
            self.assertIn('"SYS"."TABLE_COLUMNS"', leer.call_args.args[0])
            self.assertEqual(leer.call_args.args[1], ['SBO_TST_SBH_USD', 'U_NXNombreTransporte'])
            self.assertEqual(leer.call_args.kwargs, {'empresa_id': 2})

    def test_metadatos_prod_se_consultan_en_la_sociedad_prod(self):
        with patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'PROD', 'SAP_SBH_COMPANY_DB': 'SBO_SBH_USD'}), \
             patch('apps.home.sap_di_api._rows', return_value=columnas_nombre_transporte(40, 40)) as leer:
            self.assertEqual(transporte.limite_nombre_transporte(2), (40, 'SBO_SBH_USD', 'metadatos SAP'))
            self.assertEqual(leer.call_args.args[1], ['SBO_SBH_USD', 'U_NXNombreTransporte'])

    def test_metadatos_no_disponibles_exigen_configuracion_del_ambiente(self):
        from apps.home.sap_di_api import SapDiApiError
        with patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'QA', 'SAP_SBH_COMPANY_DB': 'SBO_TST_SBH_USD',
                                    'SAP_SBH_QA_NOMBRE_TRANSPORTE_MAX_LENGTH': '',
                                    'SAP_SBH_PROD_NOMBRE_TRANSPORTE_MAX_LENGTH': '40'}), \
             patch('apps.home.sap_di_api._rows', side_effect=SapDiApiError('Sin acceso a metadatos')):
            with self.assertRaisesRegex(transporte.LongitudTransporteError, 'SAP_SBH_QA_NOMBRE_TRANSPORTE_MAX_LENGTH'):
                transporte.limite_nombre_transporte(2)
            with patch.dict(os.environ, {'SAP_SBH_QA_NOMBRE_TRANSPORTE_MAX_LENGTH': '80'}):
                maximo, sociedad, origen = transporte.limite_nombre_transporte(2)
                self.assertEqual((maximo, sociedad), (80, 'SBO_TST_SBH_USD'))
                self.assertIn('metadatos incompletos', origen)

    def test_metadato_parcial_respeta_longitud_conocida_y_tipo_incompatible_bloquea(self):
        with patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'QA', 'SAP_SBH_COMPANY_DB': 'SBO_TST_SBH_USD',
                                    'SAP_SBH_QA_NOMBRE_TRANSPORTE_MAX_LENGTH': '80'}), \
             patch('apps.home.sap_di_api._rows', return_value=columnas_nombre_transporte(40, 80)[:1]) as leer:
            self.assertEqual(transporte.limite_nombre_transporte(2)[0], 40)
            leer.return_value[0]['DATA_TYPE_NAME'] = 'INTEGER'
            with self.assertRaisesRegex(transporte.LongitudTransporteError, 'incompatible'):
                transporte.limite_nombre_transporte(2)


class TransporteConstructorTests(SimpleTestCase):
    _mocks = constructor_fixture.DraftRecepcionEstanqueSbhUdfTests._mocks

    def setUp(self):
        constructor_fixture.DraftRecepcionEstanqueSbhUdfTests.setUp(self)
        self.camion.CPA_CRUT_TRANSPORTISTA='76.000.000-0'
        self.camion.CPA_CTRANSPORTISTA_DECLARADO='Transportista de prueba'
        self.camion.CPA_CRUT_CONDUCTOR='12345678-5'
        self.camion.CPA_CNOMBRE_CONDUCTOR='Conductor de prueba'
        self.camion.CPA_CTELEFONO_CONDUCTOR='912345678'
        self.camion.CPA_CCODIGO_PAIS_TELEFONO='+56'
        self.camion.CPA_CPATENTE='QA1234'
        self.camion.CPA_CPATENTE_RAMPLA='QA5678'
        self.camion.transporte_a_cargo='CLIENTE'

    def preview(self):
        with self._mocks():
            sap.CAMION_PATIO.objects.filter.return_value.select_related.return_value.order_by.return_value.first.return_value=self.camion
            return sap.build_goods_receipt_draft_preview(self.citacion,origen_cantidad=sap.ORIGEN_CANTIDAD_PESO_GUIA,lotes_locales=True)

    def test_cabecera_ruts_independientes_y_sin_lotes(self):
        p=self.preview()
        self.assertFalse(p['errors'],p)
        self.assertEqual(p['payload']['U_NXRutTransporte'],'76000000-0')
        self.assertEqual(p['payload']['U_NXRutChofer'],'12345678-5')
        self.assertEqual(p['payload']['U_NXNombreTransporte'],'Transportista de prueba')
        self.assertEqual(p['payload']['U_NXSemi'],'QA5678')
        self.assertNotIn('BatchNumbers',p['payload']['DocumentLines'][0])
        self.client.post_draft.assert_not_called()

    def test_nombre_largo_se_envia_completo(self):
        nombre = 'TRANSPORTES Y SERVICIOS LOGÍSTICOS DEL SUR LIMITADA - DESARROLLO QA'
        self.camion.CPA_CTRANSPORTISTA_DECLARADO = nombre
        preview = self.preview()
        self.assertFalse(preview['errors'], preview)
        self.assertEqual(preview['payload']['U_NXNombreTransporte'], nombre)

    def test_verificacion_todos_los_udf_enviados(self):
        payload = self.preview()['payload']
        for campo in transporte.CAMPOS_SAP:
            with self.subTest(campo=campo):
                guardado = copy.deepcopy(payload)
                guardado[campo] = None
                with self.assertRaises(transporte.VerificacionTransporteError) as error:
                    transporte.verificar_borrador(guardado, payload)
                self.assertEqual(error.exception.campos, [campo])
        transporte.verificar_borrador(payload, payload)

    def test_sin_rut_no_sustituye_conductor_ni_proveedor(self):
        self.camion.CPA_CRUT_TRANSPORTISTA=''
        p=self.preview()
        self.assertTrue(any('Falta RUT del transportista' in e for e in p['errors']))
        self.assertEqual(p['payload'],{})
        self.client.post_draft.assert_not_called()

    def test_faltantes_obligatorios_y_rut_invalido(self):
        for field in ('CPA_CRUT_TRANSPORTISTA','CPA_CNOMBRE_CONDUCTOR','CPA_CTELEFONO_CONDUCTOR','CPA_CPATENTE','CPA_CTRANSPORTISTA_DECLARADO'):
            with self.subTest(field=field):
                anterior=getattr(self.camion,field)
                setattr(self.camion,field,'')
                self.assertTrue(self.preview()['errors'])
                setattr(self.camion,field,anterior)
        with self.assertRaises(ValueError):
            transporte.validar_rut('12345678-0')

    def test_semirremolque_solo_con_valor(self):
        self.camion.CPA_CPATENTE_RAMPLA=''
        self.assertNotIn('U_NXSemi',self.preview()['payload'])

    def test_lectura_posterior_no_oculta_perdida_cabecera(self):
        p=self.preview()['payload']
        d=copy.deepcopy(p)
        d['U_NXRutTransporte']=None
        self.assertIn('Cabecera: U_NXRutTransporte',ingreso.verificar(d,p))


class CorreccionTransporteTests(TransactionTestCase):
    crear_citacion=db_fixture.IngresoSbhTests.crear_citacion
    camion=db_fixture.IngresoSbhTests.camion
    etapa=db_fixture.IngresoSbhTests.etapa
    derivar=db_fixture.IngresoSbhTests.derivar
    setUp=db_fixture.IngresoSbhTests.setUp

    def test_vista_previa_y_post_conservan_cabecera_identica_40_caracteres(self):
        self._probar_nombre('T' * 40, 40)

    def test_nombre_51_bloqueado_con_limite_40_y_permitido_tras_ampliar(self):
        self._probar_nombre('T' * 51, 40, ampliado=80)

    def _probar_nombre(self, nombre, limite, ampliado=None):
        self.truck.CPA_CRUT_TRANSPORTISTA='76000000-0'
        self.truck.CPA_CTRANSPORTISTA_DECLARADO=nombre
        self.truck.CPA_CRUT_CONDUCTOR='12345678-5'
        self.truck.CPA_CTELEFONO_CONDUCTOR='912345678'
        self.truck.CPA_CCODIGO_PAIS_TELEFONO='+56'
        self.truck.save()
        draft=copy.deepcopy(self.payload)
        draft['DocumentLines'][0].pop('BatchNumbers')
        draft.update(transporte.cabecera(self.citacion))
        self.client_sap.post_draft.return_value={'data':{'DocEntry':700,'DocNum':701}}
        self.client_sap.get_json.side_effect=lambda path,*args: {'value':[]} if '?' in path else dict(DocEntry=700,DocNum=701,**draft)
        with patch.object(ingreso,'construir_borrador',side_effect=lambda c:copy.deepcopy(draft)), \
             patch.object(ingreso,'validar_destino'),patch.object(ingreso,'preview_habilitado',return_value=True), \
             patch.object(ingreso.apertura,'requisito',return_value=False), \
             patch('apps.home.sap_di_api._rows', return_value=columnas_nombre_transporte(limite, limite)) as metadatos:
            ingreso.confirmar(self.citacion,self.cd)
            p=ingreso.preparar(self.citacion,'preview')
            if ampliado is not None:
                with self.assertRaises(transporte.LongitudTransporteError) as exc:
                    ingreso.generar_borrador(self.citacion, self.cd, p['preview_token'])
                self.assertIn('U_NXNombreTransporte', str(exc.exception))
                self.assertIn(f'{len(nombre)} caracteres', str(exc.exception))
                self.assertIn(f'{limite} caracteres', str(exc.exception))
                self.client_sap.post_draft.assert_not_called()
                registro = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
                clave = registro.clave
                self.assertEqual(registro.preparacion['borrador_estado'], 'NUEVO')
                self.assertIsNone(registro.preparacion.get('borrador_docentry'))
                self.assertEqual(registro.preparacion['borrador_payload']['U_NXNombreTransporte'], nombre)
                self.truck.refresh_from_db()
                self.assertEqual(self.truck.CPA_CTRANSPORTISTA_DECLARADO, nombre)
                metadatos.return_value = columnas_nombre_transporte(ampliado, ampliado)
            resultado = ingreso.generar_borrador(self.citacion,self.cd,p['preview_token'])
            self.assertEqual(resultado['estado'], 'CONFIRMADO')
            self.client_sap.post_draft.assert_called_once()
            self.assertEqual(self.client_sap.post_draft.call_args.args[0],p['preview_json'])
            self.assertEqual(self.client_sap.post_draft.call_args.args[0]['U_NXNombreTransporte'], nombre)
            registro = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
            self.assertNotIn('borrador_error_longitud', registro.preparacion)
            if ampliado is not None:
                self.assertEqual(registro.clave, clave)
                self.assertEqual(metadatos.call_count, 2)
            self.client_sap.post_purchase_delivery_note.assert_not_called()
            self.client_sap.post_json.assert_not_called()

    def test_conversion_conserva_y_verifica_transporte(self):
        headers={'U_NXRutTransporte':'76000000-0','U_NXNombreTransporte':'Transporte prueba',
                 'U_NXRutChofer':'12345678-5','U_NXNombreChofer':'Conductor prueba',
                 'U_NXTelefonoChofer':'+56912345678','U_NXPatente':'QA1234','U_NXSemi':'QA5678'}
        self.payload.update(headers)
        self.payload['DocumentLines'][0].pop('BatchNumbers')
        self.client_sap.post_json.return_value={'status_code':204,'data':{}}
        self.client_sap.get_json.side_effect=lambda path,*args: (
            {'value':[{'DocEntry':123}]} if path.startswith('PurchaseDeliveryNotes?') and self.client_sap.post_json.called
            else {'value':[]} if '?' in path
            else dict(DocumentStatus='bost_Open',**copy.deepcopy(self.payload)) if path.startswith('Drafts(')
            else dict(DocEntry=123,**copy.deepcopy(self.payload)))
        self.client_sap.patch_json.return_value = {'status_code': 204}
        with patch.object(ingreso,'validar_cierre'),patch.object(ingreso,'validar_destino'), \
             patch.object(ingreso, '_condiciones_comerciales', return_value={}), patch.object(ingreso, '_verificar_comerciales'), \
             patch.object(ingreso, '_verificar_vinculo_conversion'), patch.object(ingreso, 'diferencias_elaboracion', return_value=[]), \
             patch.object(ingreso.apertura, 'requisito', return_value=False), \
             patch.object(ingreso.sap,'get_goods_receipt_draft_guide_status',return_value={'sent':True,'docentry':700}):
            r=ingreso.registrar(self.citacion,self.cd,cierre=True)
        self.assertTrue(r['success'],r)
        enviados=self.client_sap.patch_json.call_args.args[1]
        self.assertEqual({k:enviados[k] for k in headers},headers)
        self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).estado,'CONFIRMADO')

    def test_ingreso_real_bloquea_sin_rut_transportista(self):
        request=RequestFactory().post('/',{'transporte_a_cargo':'CLIENTE','empresa_transporte':'Transportista de prueba',
            'conductor_nombre_manual':'Conductor de prueba','rut_conductor':'12345678-5','patente':'QA1234',
            'telefono_conductor':'912345678','telefono_codigo_pais':'+56'})
        request.user=self.actor
        before=CAMION_PATIO.objects.count()
        with patch.object(views,'Verificar_empresa',return_value=2),patch.object(views.messages,'error') as error, \
             patch.object(views,'_validar_carga_planificada_patio',return_value=(None,None)), \
             patch.object(views,'_render_camiones_patio_registrar',return_value=JsonResponse({'success':False},status=400)):
            respuesta=views.CAMIONES_PATIO_REGISTRAR(request)
        self.assertEqual(respuesta.status_code,400)
        self.assertIn('Falta RUT del transportista',error.call_args.args[1])
        self.assertEqual(CAMION_PATIO.objects.count(),before)

    def test_cabecera_lee_camion_sin_snapshot_operacional(self):
        self.truck.CPA_CRUT_TRANSPORTISTA='76000000-0'
        self.truck.CPA_CTRANSPORTISTA_DECLARADO='Transportista prueba'
        self.truck.CPA_CRUT_CONDUCTOR='12345678-5'
        self.truck.CPA_CTELEFONO_CONDUCTOR='912345678'
        self.truck.CPA_CCODIGO_PAIS_TELEFONO='+56'
        self.truck.save()
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,CAMP_NID__CA_CCODIGO='ING_RUT_TRANSPORTISTA').exists())
        self.assertEqual(transporte.cabecera(self.citacion)['U_NXRutTransporte'],'76000000-0')
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,CAMP_NID__CA_CCODIGO='ING_RUT_TRANSPORTISTA').exists())

    def test_editor_retirado_no_modifica_camion_ni_preparacion(self):
        from apps.home import ingreso_sap_sbh_views
        registro=INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion,clave=uuid.uuid4(),preparacion={'token':'conservar'})
        request=RequestFactory().post('/',{'rut_transportista':'76000000-0'})
        request.user=self.cd
        with patch.object(views,'Verificar_empresa',return_value=2):
            respuesta=ingreso_sap_sbh_views.accion(request,self.citacion.pk,'transporte')
        self.assertEqual(respuesta.status_code,404)
        self.truck.refresh_from_db()
        registro.refresh_from_db()
        self.assertFalse(self.truck.CPA_CRUT_TRANSPORTISTA)
        self.assertEqual(registro.preparacion,{'token':'conservar'})
