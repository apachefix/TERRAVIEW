"""Documentos sinteticos y conciliacion NJ P3, sin servicios externos ni datos operacionales."""
import copy
import os
import json
from pathlib import Path
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase, RequestFactory, override_settings
from apps.home import sap_transferencia_new_jersey_p3 as sap, views
from apps.home.models import DATO_OPERACION, OPERACION_PLANTA_LOG
from apps.home.tests import test_new_jersey_p3_cierre_unificado as cierre

BUSCAR_ORIGINAL = sap.buscar_transferencia_sap_new_jersey_p3


class VerificacionTransferenciaP3Tests(SimpleTestCase):
    def setUp(self):
        data=json.loads((Path(__file__).parent/'fixtures/new_jersey_p3_sintetico.json').read_text(encoding='utf-8'))
        self.payload=data['intention'];self.doc=data['document'];self.company=data['company_db']
        self.client=Mock();self.client.get_json.side_effect=lambda *args:copy.deepcopy(self.doc)
        self.schema=self.enterContext(patch.object(sap,'_schema_sap',return_value=self.company))
        self.rows=self.enterContext(patch.object(sap,'_rows',return_value=[{'docentry':8103,'canceled':'N'}]))
        self.find=self.enterContext(patch.object(sap,'buscar_transferencia_sap_new_jersey_p3',return_value={'docentry':8103,'docnum':8203}))

    def verificar(self):
        return sap._verificar_transferencia(self.client,8103,self.payload,company_db=self.company,intencion_original_guardada=True)

    def test_documento_sintetico_ausencia_cancelled_y_reference1_docnum(self):
        self.assertNotIn('Cancelled',self.doc);self.assertEqual(self.doc['Reference1'],'8203')
        snapshot=copy.deepcopy((self.payload,self.doc))
        self.assertEqual(self.verificar(),{'DocEntry':8103,'DocNum':8203})
        self.assertEqual((self.payload,self.doc),snapshot)
        self.assertEqual([(b['BatchNumber'],b['Quantity']) for b in self.doc['StockTransferLines'][0]['BatchNumbers']],
            [('LOTE-SINTETICO-A',5),('LOTE-SINTETICO-B',20)])
        self.client.post_stock_transfer.assert_not_called()
        self.find.assert_called_once_with(self.company,'7103')
        query,params=self.rows.call_args.args
        self.assertIn('"SBO_TEST_NJ"."OWTR"',query);self.assertEqual(params,[8103]);self.assertEqual(self.rows.call_args.kwargs,{'empresa_id':2})

    def test_referencia_terraview_tambien_valida(self):
        self.doc.update(Reference1='TERRAVIEW',Cancelled='tNO');self.verificar()

    def test_anulada_no_se_confirma(self):
        self.rows.return_value=[{'docentry':8103,'canceled':'Y'}]
        with self.assertRaisesMessage(ValueError,'esta anulada'):self.verificar()

    def test_fuentes_discrepantes_bloquean(self):
        for sl,hana in [('tNO','Y'),('tYES','N')]:
            with self.subTest(sl=sl):
                self.doc['Cancelled']=sl;self.rows.return_value=[{'docentry':8103,'canceled':hana}]
                with self.assertRaisesMessage(ValueError,'discrepante'):self.verificar()

    def test_hana_fallido_o_estado_desconocido_no_confirma(self):
        self.rows.side_effect=TimeoutError('simulado')
        with self.assertRaisesMessage(ValueError,'OWTR.CANCELED'):self.verificar()
        self.rows.side_effect=None
        for data in ([],[{'docentry':8103,'canceled':None}],[{'docentry':16,'canceled':'N'}]):
            with self.subTest(data=data):
                self.rows.return_value=data
                with self.assertRaisesMessage(ValueError,'no verificable'):self.verificar()

    def test_cancelled_nulo_no_equivale_a_tno(self):
        self.doc['Cancelled']=None
        with self.assertRaisesMessage(ValueError,'Cancelled no verificable'):self.verificar()

    def test_sociedad_distinta_no_consulta_hana(self):
        self.schema.return_value='SBO_SBH_USD'
        with self.assertRaisesMessage(ValueError,'sociedad HANA'):self.verificar()
        self.rows.assert_not_called()

    def test_identidad_cabecera_incorrecta_impide_aceptar_reference1_numerico(self):
        for field,value in [('DocEntry',8203),('Reference2','7104'),('FromWarehouse','OTRA'),('ToWarehouse','TK08'),('Comments','otro')]:
            with self.subTest(field=field):
                previo=self.doc[field];self.doc[field]=value
                with self.assertRaisesMessage(ValueError,field):self.verificar()
                self.doc[field]=previo

    def test_linea_cantidad_o_articulo_distintos_no_se_confirman(self):
        line=self.doc['StockTransferLines'][0]
        for field,value in [('ItemCode','OTRO'),('FromWarehouseCode','OTRA'),('WarehouseCode','TK08'),('Quantity',24.7)]:
            with self.subTest(field=field):
                previo=line[field];line[field]=value
                with self.assertRaisesMessage(ValueError,field):self.verificar()
                line[field]=previo

    def test_lotes_distintos_aun_sumando_25_bloquean(self):
        batches=self.doc['StockTransferLines'][0]['BatchNumbers']
        batches[0]['Quantity']=4;batches[1]['Quantity']=21
        with self.assertRaisesMessage(ValueError,'lotes'):self.verificar()

    def test_referencia_arbitraria_no_se_acepta(self):
        for value in ('16','OTRA',None,''):
            with self.subTest(value=value):
                self.doc['Reference1']=value
                with self.assertRaisesMessage(ValueError,'Reference1'):self.verificar()

    def test_coincidencia_ambigua_o_docentry_distinto_no_confirma(self):
        self.find.side_effect=ValueError('Hay mas de una transferencia SAP para esta P3')
        with self.assertRaisesMessage(ValueError,'mas de una'):self.verificar()
        self.find.side_effect=None
        for result in (None,{'docentry':8104}):
            with self.subTest(result=result):
                self.find.return_value=result
                with self.assertRaisesMessage(ValueError,'unico StockTransfer'):self.verificar()

    def test_busqueda_sql_por_ref2_no_exige_ref1_terraview(self):
        self.rows.return_value=[{'docentry':8103}]
        self.assertEqual(BUSCAR_ORIGINAL(self.company,7103),{'docentry':8103})
        query,params=self.rows.call_args.args
        self.assertIn('WHERE "Ref2" = ?',query);self.assertNotIn('"Ref1" = ?',query);self.assertEqual(params,['7103'])
        self.rows.return_value=[{'docentry':8103},{'docentry':8104}]
        with self.assertRaisesMessage(ValueError,'mas de una'):BUSCAR_ORIGINAL(self.company,7103)

    def test_no_se_exige_vinculo_base_que_no_formaba_parte_de_intencion(self):
        self.assertNotIn('BaseEntry',self.payload['StockTransferLines'][0])
        self.assertIsNone(self.doc['StockTransferLines'][0]['BaseEntry']);self.verificar()

    def test_docentry_guardado_invalido_o_contradictorio_no_se_ignora(self):
        for value in (0,True,'abc','8103 OR 1=1'):
            with self.subTest(value=value),self.assertRaises(ValueError):sap._docentry_transferencia_guardado({'post_response':{'DocEntry':value}})
        with self.assertRaisesMessage(ValueError,'discrepan'):
            sap._docentry_transferencia_guardado({'post_response':{'DocEntry':8103},'response':{'DocEntry':8104}})

    def test_referencia_docnum_no_se_acepta_sin_intencion_original_guardada(self):
        with self.assertRaisesMessage(ValueError,'intencion original guardada'):
            sap._verificar_transferencia(self.client,8103,self.payload,company_db=self.company)


@override_settings(BODEGA_VIRTUAL_NEW_JERSEY='EPSBH',SAP_RECEPCION_PREVIEW_ENABLED=True,QA_PESAJE=True)
class ConciliacionTransferenciaP3Tests(TestCase):
    def setUp(self):
        cierre.CierreNewJerseyP3Tests.setUp(self)

    def preparar_existente(self,anclada=True):
        previo=self.preparar();source=previo['preview']['source_data'];payload=previo['preview']['payload']
        self.sap.documentos[8103]={**copy.deepcopy(payload),'DocEntry':8103,'DocNum':8203,'Reference1':'8203'}
        audit={'estado':'INCIERTO','company_db':'SBO_TST_SBH_USD','payload':copy.deepcopy(payload),
            'citacion_p3':self.p3.pk,'solicitud_p2_docentry':467,'ingreso_p1_docentry':source['ingreso_p1_docentry'],
            'post_response':{'DocEntry':8103,'DocNum':8203} if anclada else {}}
        self.intencion=OPERACION_PLANTA_LOG.objects.create(CI_NID=self.p3,US_NID=self.usuario,EP_NID=self.empresa,
            PL_NID=self.planificacion_origen,OPL_CPASO=sap.LOG_TRANSFERENCIA,OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_PENDIENTE,
            OPL_COBSERVACION=json.dumps(audit))
        self.stock={k:0 for k in self.stock}  # SAP ya traslado el stock; conciliar no vuelve a exigirlo.
        return previo

    def conciliar(self,**datos):
        req=RequestFactory().post('/conciliar/',{'_empresa_id':2,**datos});req.user=self.usuario
        return views.ajax_operacion_planta_conciliar_transferencia_sap_new_jersey_p3(req,self.p3.pk)

    def comprobar_sin_escritura_sap_ni_salida(self):
        self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()
        self.assertEqual(list(OPERACION_PLANTA_LOG.objects.filter(CI_NID__in=[self.p1,self.p2]).values()),self.snapshot_origen)

    def test_8103_guardado_se_concilia_sin_post_ni_autorizar(self):
        self.preparar_existente();r=self.conciliar();self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(json.loads(r.content)['docentry'],8103);self.assertFalse(json.loads(r.content)['salida_autorizada'])
        self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['docentry'],8103)
        self.intencion.refresh_from_db();self.assertEqual(self.intencion.OPL_CESTADO,OPERACION_PLANTA_LOG.ESTADO_COMPLETADO)
        self.assertEqual(DATO_OPERACION.objects.filter(CI_NID=self.p3,CAMP_NID__CA_CCODIGO=sap.CAMPO_TRANSFERENCIA).count(),1)
        self.comprobar_sin_escritura_sap_ni_salida()
        self.assertFalse(any(c.kwargs.get('for_write') is True for c in sap.load_config.call_args_list))

    def test_autorizar_reutiliza_8103_y_solo_entonces_guarda_autorizacion(self):
        self.preparar_existente();r=self.confirmar(self.preparar()['cierre_token'])
        self.assertEqual(r.status_code,200,r.content);self.assertEqual(self.sap.posts,[])
        data=json.loads(r.content);self.assertTrue(data['sap_confirmado']);self.assertTrue(data['salida_autorizada']);self.assertEqual(data['docentry'],8103)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.p3,OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).count(),1)

    def test_conciliar_luego_autorizar_no_repite_traslado(self):
        self.preparar_existente();self.assertEqual(self.conciliar().status_code,200);self.sin_autorizacion()
        token=self.preparar()['cierre_token']
        for _ in range(2):self.assertEqual(self.confirmar(token).status_code,200)
        self.assertEqual(self.sap.posts,[])

    def test_sin_docentry_guardado_busca_ref2_y_concilia(self):
        self.preparar_existente(anclada=False);r=self.conciliar()
        self.assertEqual(r.status_code,200,r.content);self.assertEqual(json.loads(r.content)['docentry'],8103)
        self.comprobar_sin_escritura_sap_ni_salida()

    def test_sin_documento_en_sap_conciliar_nunca_hace_post(self):
        self.preparar_existente(anclada=False);self.sap.documentos.clear();r=self.conciliar()
        self.assertEqual(r.status_code,409,r.content);self.assertTrue(json.loads(r.content)['pending_reconciliation'])
        self.comprobar_sin_escritura_sap_ni_salida()

    def test_docentry_guardado_no_encontrado_no_se_reemplaza_por_otro(self):
        self.preparar_existente();self.sap.documentos[8104]=self.sap.documentos.pop(8103)
        r=self.conciliar();self.assertEqual(r.status_code,409,r.content)
        self.assertTrue(json.loads(r.content)['pending_reconciliation']);self.comprobar_sin_escritura_sap_ni_salida()

    def test_anulada_mantiene_bloqueo(self):
        self.preparar_existente();self.transferencia_cancelada_hana='Y';r=self.conciliar()
        self.assertEqual(r.status_code,409,r.content);self.assertIn('anulada',json.loads(r.content)['message'])
        self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['estado'],'INCIERTO');self.comprobar_sin_escritura_sap_ni_salida()

    def test_estado_no_verificable_mantiene_bloqueo(self):
        self.preparar_existente();self.transferencia_cancelada_hana=None;r=self.conciliar()
        self.assertEqual(r.status_code,409,r.content);self.assertIn('OWTR.CANCELED',json.loads(r.content)['message'])
        self.comprobar_sin_escritura_sap_ni_salida()

    def test_ambigua_mantiene_bloqueo(self):
        self.preparar_existente()
        with patch.object(sap,'buscar_transferencia_sap_new_jersey_p3',side_effect=ValueError('Hay mas de una transferencia SAP para esta P3')):
            r=self.conciliar()
        self.assertEqual(r.status_code,409,r.content);self.assertIn('mas de una',json.loads(r.content)['message']);self.comprobar_sin_escritura_sap_ni_salida()

    def test_lotes_distintos_no_confirman_ni_autorizan(self):
        self.preparar_existente();batches=self.sap.documentos[8103]['StockTransferLines'][0]['BatchNumbers'];batches[0]['Quantity']=4;batches[1]['Quantity']=21
        r=self.conciliar();self.assertEqual(r.status_code,409,r.content);self.assertIn('lotes',json.loads(r.content)['message']);self.comprobar_sin_escritura_sap_ni_salida()

    def test_post_nuevo_usa_mismo_verificador_y_docnum_se_reutiliza(self):
        self.sap.omitir_cancelled=True;self.sap.referencia_docnum=True;token=self.preparar()['cierre_token']
        r=self.confirmar(token);self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(self.confirmar(token).status_code,200);self.assertEqual(len(self.sap.posts),1)
        self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['docentry'],900)

    def test_no_se_acepta_docentry_enviado_por_navegador(self):
        self.preparar_existente();r=self.conciliar(docentry=8104)
        self.assertEqual(r.status_code,409,r.content);self.comprobar_sin_escritura_sap_ni_salida()

    def test_permiso_actual_requerido_para_conciliar(self):
        self.preparar_existente();self.permiso=False;r=self.conciliar()
        self.assertEqual(r.status_code,403);self.comprobar_sin_escritura_sap_ni_salida()

    def test_generar_pantallas_completas_y_handlers_para_chrome(self):
        from django.template import Template,Context
        from types import SimpleNamespace
        e=self.artifact_dir / 'browser';e.mkdir(exist_ok=True)
        p3=self.render_pantalla_p3();(e/'p3.html').write_text(p3,encoding='utf-8')
        prepared=self.preparar();(e/'preparacion-p3.json').write_text(json.dumps(prepared),encoding='utf-8')
        source=Path('apps/templates/home/CITACION/operacion_planta.html').read_text(encoding='utf-8-sig')
        estanque=copy.copy(self.p3);estanque.SC_NID=copy.copy(self.p3.SC_NID);estanque.SC_NID.SE_CCODIGO='RECEPCION_ESTANQUE_SBH'
        paso={'nombre':'Autorizar Salida','etapa_codigo':'AUTORIZAR_SALIDA','nombre_visible':'Autorizar Salida','estado':'PENDIENTE',
            'es_sbh_recepcion':True,'es_despacho':False,'seleccionado':True,'activo':True,'puede_editar':True,'puede_guardar_observacion':True,
            'requiere_autorizar_salida':True,'requiere_autorizar_salida_terramar':True,'responsable':'ASISTENTE RECEPCION',
            'observacion':'','documentacion_terramar':{'timbrado_completo':True,'originales':[],'tickets':[]},
            'autorizar_salida':{'registrada':False,'observacion_descarga':'','revision_conformidad':{'recepcion_conforme':'SI','observacion':''}},
            'ingreso_sbh_preparacion_cierre':{'peso_ticket_kg':25000,'peso_efectivo_kg':25000,'requiere_apertura':True,'preparacion_vigente':True,
                'lotes_preparados':{'filas':[{'codigo':'LOTE-A','original':5,'ajustada':5},{'codigo':'LOTE-B','original':20,'ajustada':20}],'cantidad':25,'unidad':'MT'}}}
        ctx={'citacion':estanque,'pasos':[paso],'planificacion':self.p3.PL_NID,'empresa_activa_id':2,'empresa_id':2,'request':SimpleNamespace(user=self.usuario)}
        html=Template(source.replace('{% extends "layouts/base.html" %}','',1)).render(Context(ctx))
        self.assertIn('data-estanque-sbh="true"',html);self.assertIn('data-sap-estanque-sbh="true"',html)
        (e/'estanque.html').write_text(html,encoding='utf-8')
        self.preparar_existente();(e/'p3-incierto.html').write_text(self.render_pantalla_p3(),encoding='utf-8')
        inicio=source.index('    function iniciarEsperaSap(');fin=source.index("    $(document).on('click', '.btn-verificar-documentos-sap-despacho'",inicio)
        script=source[inicio:fin]
        inicio=source.index("    $(document).on('click', '.btn-autorizar-salida-terramar'");fin=source.index("    $(document).on(",inicio+12)
        script+=source[inicio:fin]
        inicio=source.index("    $(document).on('click', '.btn-autorizar-salida-operacion'");fin=source.index("    $(document).on(",inicio+12)
        script+=source[inicio:fin]
        inicio=source.index('    function mostrarConfirmacionSalida(');fin=source.index("    $(document).on(",inicio)
        script+=source[inicio:fin]
        rendered=Template(script).render(Context({'citacion':self.p3}))
        (e/'handlers.js').write_text(rendered,encoding='utf-8')
        self.assertEqual(self.sap.posts,[])
        if os.environ.get('TV_P3_RUN_BROWSER') == '1':
            import subprocess
            import sys
            env = {**os.environ, 'TV_P3_BROWSER_DIR': str(e.resolve())}
            for script in ('browser_sap_autorizacion_loader.py', 'browser_sap_autorizacion_loader_real.py'):
                subprocess.run([sys.executable, str(Path(__file__).with_name(script))], env=env, check=True, timeout=180)

    def preparar_estanque_visual(self):
        self.p3.SC_NID=copy.copy(self.p3.SC_NID);self.p3.SC_NID.SE_CCODIGO='RECEPCION_ESTANQUE_SBH'
        self.stack.enter_context(patch.object(views,'_empresa_timbre_recepcion',return_value='SBH'))
        self.stack.enter_context(patch.object(views,'_leer_revision_conformidad_sbh',return_value={'recepcion_conforme':'SI','observacion':'Revisado'}))
        self.stack.enter_context(patch.object(views,'_estado_timbrado_documentos_terramar',return_value={'completo':True}))
        self.stack.enter_context(patch.object(views,'aplica_timbraje_recepcion',return_value=True))

    def test_estanque_estado_sap_incierto_se_informa_sin_autorizar(self):
        self.preparar_estanque_visual()
        for estado in ('INCIERTO','ENVIANDO','ERROR'):
            with self.subTest(estado=estado), patch.object(views.ingreso_sbh,'registrar',return_value={'success':False,'message':'Motivo exacto SAP simulado'}) as registrar, patch.object(views.ingreso_sbh,'estado',return_value={'estado':estado}):
                r=self.request();self.assertEqual(r.status_code,409,r.content);data=json.loads(r.content)
                self.assertEqual(data['message'],'Motivo exacto SAP simulado');self.assertEqual(data['pending_reconciliation'],estado in ('INCIERTO','ENVIANDO'))
                registrar.assert_called_once_with(self.p3,self.usuario,cierre=True);self.sin_autorizacion()

    def test_estanque_solo_confirma_marcadores_despues_de_autorizacion_local(self):
        self.preparar_estanque_visual()
        with patch.object(views.ingreso_sbh,'registrar',return_value={'success':True,'docentry':7000}), patch.object(views.ingreso_sbh,'estado',return_value={'estado':'CONFIRMADO','docentry':7000}):
            r=self.request()
        self.assertEqual(r.status_code,200,r.content);data=json.loads(r.content)
        self.assertTrue(data['sap_confirmado']);self.assertTrue(data['salida_autorizada']);self.assertEqual(data['docentry'],7000)
        self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.p3,OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).exists())

    def test_sin_perfil_operacion_no_se_consulta_ni_concilia(self):
        with patch.object(views,'usuario_es_operacion_planta',return_value=False), patch.object(views,'_obtener_citacion_operacion_planta_ajax') as consultar:
            r=self.conciliar()
        self.assertEqual(r.status_code,403);consultar.assert_not_called();self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()

    def test_docnum_sin_payload_original_mantiene_bloqueo_y_no_autoriza(self):
        self.preparar_existente();data=json.loads(self.intencion.OPL_COBSERVACION);data.pop('payload');self.intencion.OPL_COBSERVACION=json.dumps(data);self.intencion.save()
        r=self.conciliar();self.assertEqual(r.status_code,409,r.content)
        self.assertIn('intencion original guardada',json.loads(r.content)['message']);self.comprobar_sin_escritura_sap_ni_salida()


# Reutiliza unicamente fixtures/helpers; no duplica los tests de la clase base.
for _name,_value in cierre.CierreNewJerseyP3Tests.__dict__.items():
    if _name not in ConciliacionTransferenciaP3Tests.__dict__ and not _name.startswith('test_') and (callable(_value) or isinstance(_value,classmethod)):
        setattr(ConciliacionTransferenciaP3Tests,_name,_value)
