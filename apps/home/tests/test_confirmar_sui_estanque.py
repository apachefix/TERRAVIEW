import copy
import json
import uuid
from unittest.mock import patch
from django.test import TestCase
from django.utils import timezone
from apps.home.tests import test_apertura_lote_registro as fixture
from apps.home.tests import test_muestreo_patio as patio
from apps.home import apertura_lote_views as web
from apps.home.models import DATO_OPERACION, INGRESO_SAP_SBH, ETAPA_LOG
from apps.home.services import apertura_lote as apertura, ingreso_sap_sbh as ingreso


class ConfirmarSuiEstanqueTests(TestCase):
    setUpTestData=classmethod(fixture.AperturaLoteRegistroTests.setUpTestData.__func__)
    crear_citacion=fixture.AperturaLoteRegistroTests.crear_citacion
    request=fixture.AperturaLoteRegistroTests.request

    def setUp(self):
        fixture.AperturaLoteRegistroTests.setUp(self)
        DATO_OPERACION.objects.filter(CI_NID=self.citacion,CAMP_NID__CA_CCODIGO=apertura.CAMPO_SUI_CONFIRMADO).delete()
        self.truck=patio.MuestreoPatioTests.camion(self,self.citacion)

    def confirmar(self,valor='002244',**extra):
        return self.request({'accion':'confirmar_sui','sui_comun':valor,**extra})

    def datos(self):
        d=fixture.AperturaLoteRegistroTests.detalle(self)
        for g,q in zip(d['grupos'],('10','10','2')):
            g['filas']=g['filas'][:1];g['filas'][0]['cantidad']=q
        return {**d,'accion':'guardar'}

    def estado(self):return apertura.estado_sui(self.citacion)
    def dato(self):return DATO_OPERACION.objects.get(CI_NID=self.citacion,CAMP_NID__CA_CCODIGO=apertura.CAMPO_SUI_CONFIRMADO)

    def test_ingreso_precargado_no_es_confirmacion(self):
        self.truck.CPA_CSUI='2244';self.truck.save(update_fields=['CPA_CSUI'])
        response=self.request(metodo='get')
        self.assertContains(response,'value="2244" required')
        self.assertContains(response,'Confirmar SUI')
        self.assertFalse(self.estado()['sui_confirmado'])
        response=self.request({**self.datos(),'sui_confirmado':True})
        self.assertEqual(response.status_code,400)
        self.assertEqual(json.loads(response.content)['message'],apertura.SUI_SIN_CONFIRMAR)
        self.assertEqual(apertura.cargar(self.citacion)['version'],0)

    def test_confirma_solo_sui_sin_lotes_ni_unidad_ni_guia_ni_sap(self):
        self.catalogo.reset_mock()
        with patch.object(web,'unidad_pedido',side_effect=AssertionError('No leer SAP al confirmar SUI')) as unidad:
            response=self.confirmar('002244',numero_guia='',grupos=[{'incompleto':True}],unidad='INVALIDA')
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(json.loads(response.content)['sui_comun'],'002244')
        self.assertTrue(json.loads(response.content)['sui_confirmado'])
        self.assertEqual(apertura.cargar(self.citacion)['version'],0)
        self.assertEqual(apertura.cargar(self.citacion)['grupos'],[])
        self.assertEqual(DATO_OPERACION.objects.filter(CI_NID=self.citacion).count(),1)
        self.assertEqual(json.loads(self.dato().DO_CVALOR)['sui'],'002244')
        self.catalogo.assert_not_called();unidad.assert_not_called()

    def test_confirmar_no_reescribe_apertura_existente_ni_incrementa_version(self):
        self.assertEqual(self.confirmar().status_code,200)
        self.assertEqual(self.request(self.datos()).status_code,200)
        opening=DATO_OPERACION.objects.get(CI_NID=self.citacion,CAMP_NID__CA_CCODIGO=apertura.CAMPO_APERTURA)
        before=opening.DO_CVALOR
        self.dato().delete()  # Estado historico sin la nueva confirmacion.
        self.assertFalse(self.estado()['sui_confirmado'])
        response=self.confirmar('2244',grupos=[],numero_guia='NO GUARDAR',version=999)
        self.assertEqual(response.status_code,200,response.content)
        opening.refresh_from_db();self.assertEqual(opening.DO_CVALOR,before)

    def test_error_de_guardado_revierte_y_permite_reintentar(self):
        with patch.object(DATO_OPERACION.objects,'update_or_create',side_effect=RuntimeError('fallo controlado')),self.assertLogs('apps.home.apertura_lote_views',level='ERROR'):
            response=self.confirmar()
        self.assertEqual(response.status_code,503)
        self.assertFalse(self.estado()['sui_confirmado'])
        self.assertEqual(self.confirmar().status_code,200)
        self.assertEqual(self.estado(),{'sui_comun':'002244','sui_confirmado':True})

    def test_recarga_y_reapertura_conservan_sui_bloqueado_sin_lotes(self):
        self.assertEqual(self.confirmar().status_code,200)
        response=self.request(metodo='get')
        self.assertContains(response,'value="002244" readonly')
        self.assertContains(response,'SUI confirmado')
        self.assertContains(response,'id="confirmar-sui"')
        self.assertTrue(self.estado()['sui_confirmado'])
        self.assertEqual(apertura.cargar(self.citacion)['grupos'],[])

    def test_reintento_idempotente_y_cambio_de_confirmado_rechazado(self):
        self.assertEqual(self.confirmar().status_code,200)
        before=self.dato().DO_CVALOR
        self.assertEqual(self.confirmar().status_code,200)
        self.assertEqual(self.dato().DO_CVALOR,before)
        response=self.confirmar('2244')
        self.assertEqual(response.status_code,400)
        self.assertIn('confirmado',json.loads(response.content)['message'])
        self.assertEqual(self.dato().DO_CVALOR,before)

    def test_guardar_usa_sui_servidor_e_ignora_valores_y_flags_del_post(self):
        self.assertEqual(self.confirmar().status_code,200)
        d=self.datos();d.update(sui_comun='MANIPULADO',sui_confirmado=False)
        for i,g in enumerate(d['grupos']):g['filas'][0]['sui_reporte']='OTRO-'+str(i)
        before=[{k:v for k,v in g['filas'][0].items() if k!='sui_reporte'} for g in d['grupos']]
        response=self.request(d)
        self.assertEqual(response.status_code,200,response.content)
        saved=apertura.cargar(self.citacion)
        self.assertEqual(saved['sui_comun'],'002244')
        self.assertEqual([g['filas'][0]['sui_reporte'] for g in saved['grupos']],['002244']*3)
        self.assertEqual([{k:v for k,v in g['filas'][0].items() if k!='sui_reporte'} for g in saved['grupos']],before)
        self.assertTrue(json.loads(response.content)['detalle']['sui_confirmado'])

    def test_nuevo_lote_tambien_recibe_sui_servidor(self):
        self.assertEqual(self.confirmar().status_code,200)
        d=self.datos();d['grupos']=d['grupos'][:1]
        self.assertEqual(self.request(d).status_code,200)
        saved=apertura.cargar(self.citacion)
        extra=self.datos()['grupos'][1]
        saved['grupos'].append(extra);saved['accion']='guardar'
        self.assertEqual(self.request(saved).status_code,200)
        self.assertEqual([f['sui_reporte'] for g in apertura.cargar(self.citacion)['grupos'] for f in g['filas']],['002244']*2)

    def test_no_infiere_confirmacion_desde_legacy_o_flag_del_cliente(self):
        self.assertFalse(self.estado()['sui_confirmado'])
        response=self.request({**self.datos(),'sui_comun':'002244','sui_confirmado':True})
        self.assertEqual(response.status_code,400)
        self.assertFalse(self.estado()['sui_confirmado'])

    def test_limite_texto_sin_longitud_fija_y_sin_truncar(self):
        for value in (None,2244,'',' ','X'*31):
            response=self.confirmar(value)
            self.assertEqual(response.status_code,400)
            self.assertFalse(self.estado()['sui_confirmado'])
        self.assertEqual(self.confirmar('0'*30).status_code,200)
        self.assertEqual(self.estado()['sui_comun'],'0'*30)

    def test_otros_flujos_y_permisos_no_cambian(self):
        response=self.request({'accion':'confirmar_sui','sui_comun':'002244'},usuario=self.calidad)
        self.assertEqual(response.status_code,403)
        self.secuencia.SE_CCODIGO='RECEPCION_TRASVASIJE';self.secuencia.save(update_fields=['SE_CCODIGO'])
        self.assertEqual(self.confirmar().status_code,400)
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,CAMP_NID__CA_CCODIGO=apertura.CAMPO_SUI_CONFIRMADO).exists())

    def test_sui_confirmado_no_modifica_ingreso(self):
        self.truck.CPA_CSUI='2244';self.truck.save(update_fields=['CPA_CSUI'])
        self.assertEqual(self.confirmar('002244').status_code,200)
        self.truck.refresh_from_db();self.assertEqual(self.truck.CPA_CSUI,'2244')

    def test_recuperacion_apertura_en_autorizar_salida_con_borrador_confirmado(self):
        from apps.home import views

        ETAPA_LOG.objects.filter(CI_NID=self.citacion).update(EL_FFECHAFIN=timezone.now())
        registro = INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(), preparacion={
            'borrador_payload': {'DocumentLines': [{'Quantity': 22, 'UoMCode': 'MT'}]},
        })
        with patch.object(views, 'obtener_paso_activo_operacion', return_value=(views.PASO_AUTORIZAR_SALIDA, [], set())):
            self.assertEqual(self.request(metodo='get').status_code, 403)
            registro.preparacion.update(borrador_docentry=700, borrador_estado='CONFIRMADO')
            registro.save(update_fields=['preparacion'])
            self.assertEqual(self.request(metodo='get').status_code, 200)
            self.assertEqual(self.confirmar().status_code, 200)
            datos = self.datos()
            datos['grupos'][-1]['filas'][0]['cantidad'] = '2.05'
            respuesta = self.request(datos)
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            self.assertEqual(apertura.cargar(self.citacion)['grupos'][-1]['filas'][0]['cantidad'], '2.05')
            registro.refresh_from_db()
            self.assertEqual(registro.preparacion['borrador_payload']['DocumentLines'][0]['Quantity'], 22)
            self.assertEqual(registro.preparacion['borrador_docentry'], 700)
            registro.payload = {'DocumentLines': [{'Quantity': 22.05}]}
            registro.save(update_fields=['payload'])
            self.assertEqual(self.request(metodo='get').status_code, 403)

    def test_sap_simulado_usa_mismo_sui_confirmado_para_tres_lotes(self):
        self.citacion.CI_CNUMERODOCUMENTO='123';self.citacion.save(update_fields=['CI_CNUMERODOCUMENTO'])
        self.assertEqual(self.confirmar().status_code,200)
        self.assertEqual(self.request(self.datos()).status_code,200)
        preview={'payload':{'DocumentLines':[dict(ItemCode='800104',Quantity=22,WarehouseCode='TK09',BaseEntry=6878,BaseLine=0)]},'selected_line':{'UoMCode':'MT'}}
        with patch.object(ingreso.sap,'build_goods_receipt_draft_preview',return_value=preview), \
             patch.object(ingreso.sap,'load_hana_config',return_value={'CompanyDB':'SBO_TST_SBH_USD'}), \
             patch.object(ingreso,'codigos_hana',return_value={'ODBN':set(),'OBTN':set()}), \
             patch.object(ingreso,'codigos_terraview',return_value=set()):
            payload=ingreso.construir(self.citacion,codigos_candidatos=['QA-1','QA-2','QA-3'])
        self.assertEqual([b['U_SUI'] for b in payload['DocumentLines'][0]['BatchNumbers']],['002244']*3)
        self.assertEqual([b['Quantity'] for b in payload['DocumentLines'][0]['BatchNumbers']],[10,10,2])
