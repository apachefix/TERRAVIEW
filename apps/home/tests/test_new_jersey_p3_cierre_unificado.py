"""Cierre P3 con SAP simulado, SQLite y documentos independientes de produccion."""
import copy
import json
from contextlib import ExitStack
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from apps.home import views, sap_transferencia_new_jersey_p3 as sap
from apps.home.models import CITACION_DETALLE_OPERACIONAL, DATO_OPERACION, OPERACION_PLANTA_LOG
from apps.home.tests import test_sap_transferencia_new_jersey_p3 as fixture
from apps.home.sap_recepcion_new_jersey import LOG_PURCHASE_DELIVERY_NOTE_NEW_JERSEY_P1
from apps.home.sap_solicitud_new_jersey_p2 import LOG_SOLICITUD


class SapSimulado:
    def __init__(self, p1, p2):
        self.p1, self.p2 = p1, p2
        self.documentos = {}; self.posts = []; self.timeout = None; self.antes_post = None
        self.transferencia_invalida = False; self.sin_docentry = False; self.rechazo = None; self.aplicar_stock = None
    def login(self): pass
    def logout(self): pass
    def get_json(self, path, *args):
        if path.startswith('PurchaseDeliveryNotes('): return copy.deepcopy(self.p1)
        if path.startswith('InventoryTransferRequests('): return copy.deepcopy(self.p2)
        if path.startswith('StockTransfers('):
            doc = copy.deepcopy(self.documentos[int(path.split('(')[1].split(')')[0])])
            if self.transferencia_invalida: doc['StockTransferLines'][0]['Quantity'] = 999
            return doc
        raise AssertionError('GET inesperado: '+path)
    def post_stock_transfer(self, payload):
        self.posts.append(copy.deepcopy(payload))
        if self.antes_post: self.antes_post()
        if self.timeout == 'sin_documento': raise TimeoutError('respuesta perdida')
        if self.rechazo is not None:
            from requests.exceptions import HTTPError
            raise HTTPError('HTTP error', response=self.rechazo)
        doc = {**copy.deepcopy(payload), 'DocEntry': 900, 'DocNum': 901, 'Cancelled': 'tNO'}
        if getattr(self,'omitir_cancelled',False): doc.pop('Cancelled')
        if getattr(self,'referencia_docnum',False): doc['Reference1']=str(doc['DocNum'])
        self.documentos[900] = doc
        if self.aplicar_stock: self.aplicar_stock(payload)
        if self.timeout == 'con_documento': raise TimeoutError('SAP contabilizo pero se perdio respuesta')
        return {'data': {} if self.sin_docentry else {'DocEntry':900, 'DocNum':901}, 'status_code':201}


@override_settings(BODEGA_VIRTUAL_NEW_JERSEY='EPSBH', SAP_RECEPCION_PREVIEW_ENABLED=True, QA_PESAJE=True)
class CierreNewJerseyP3Tests(TestCase):
    setUpTestData = classmethod(fixture.StockTransferNewJerseyP3Tests.setUpTestData.__func__)
    _crear_operacion_lista_p3 = fixture.StockTransferNewJerseyP3Tests._crear_operacion_lista_p3
    _campo = fixture.StockTransferNewJerseyP3Tests._campo
    _crear_ticket = fixture.StockTransferNewJerseyP3Tests._crear_ticket
    _crear_lote_p1 = fixture.StockTransferNewJerseyP3Tests._crear_lote_p1
    _crear_ingreso_p1 = fixture.StockTransferNewJerseyP3Tests._crear_ingreso_p1
    _crear_solicitud_p2 = fixture.StockTransferNewJerseyP3Tests._crear_solicitud_p2

    def setUp(self):
        self.artifact_dir = Path(self.enterContext(TemporaryDirectory(prefix="tv-nj-p3-test-")))
        fixture.StockTransferNewJerseyP3Tests.setUp(self)
        DATO_OPERACION.objects.filter(CI_NID=self.p1, CAMP_NID__CA_CCODIGO='OP_TICKET_PESAJE_ENT').update(DO_NPESO=45000)
        self.batches = [{'BatchNumber':'LOTE-P1-A','Quantity':5}, {'BatchNumber':'LOTE-P1-B','Quantity':20}]
        log = OPERACION_PLANTA_LOG.objects.get(CI_NID=self.p1, OPL_CPASO=LOG_PURCHASE_DELIVERY_NOTE_NEW_JERSEY_P1)
        audit = json.loads(log.OPL_COBSERVACION)
        audit['payload'].update(Reference1='TV_NJ_P1', Reference2=str(self.p1.pk))
        audit['payload']['DocumentLines'][0].update(Quantity=25, BatchNumbers=copy.deepcopy(self.batches))
        log.OPL_COBSERVACION=json.dumps(audit);log.save()
        self.ingreso = {'DocEntry':20355,'Cancelled':'tNO', **copy.deepcopy(audit['payload'])}
        detalle=CITACION_DETALLE_OPERACIONAL.objects.get(CI_NID=self.p2)
        detalle.CDO_CESTANQUE_DESTINO='TK11';detalle.save()
        log=OPERACION_PLANTA_LOG.objects.get(CI_NID=self.p2,OPL_CPASO=LOG_SOLICITUD)
        audit=json.loads(log.OPL_COBSERVACION);audit.update(destino='TK11',response={'DocEntry':467,'DocNum':10})
        log.OPL_COBSERVACION=json.dumps(audit);log.save()
        self.solicitud={'DocEntry':467,'Cancelled':'tNO','Reference1':'TERRAVIEW','Reference2':str(self.p2.pk),
            'FromWarehouse':'EPSBH','ToWarehouse':'TK11','StockTransferLines':[{
                'ItemCode':'950105','Quantity':25,'FromWarehouseCode':'EPSBH','WarehouseCode':'TK11'}]}
        self.sap=SapSimulado(self.ingreso,self.solicitud)
        self.stock={'LOTE-P1-A':Decimal('5'), 'LOTE-P1-B':Decimal('20')}
        self.sap.aplicar_stock=self.consumir_stock
        sap.calcular_y_persistir_peso_real_new_jersey_p3(self.p3,self.usuario)
        self.permiso=True
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        patches=[
            patch.object(sap,'_schema_sap',return_value='SBO_TST_SBH_USD'),
            patch.object(sap,'load_config',return_value=SimpleNamespace(company_db='SBO_TST_SBH_USD')),
            patch.object(sap.nj_p2,'estanques_validos_p2',return_value=('TK08','TK11')),
            patch.object(sap,'consultar_ingreso_virtual_new_jersey_p1',return_value={
                'docentry':20355,'item_code':'950105','warehouse':'EPSBH','quantity':Decimal('25')}),
            patch.object(sap,'consultar_articulo_y_bodegas_prosesa',return_value={'unit':'MT','batch_managed':'Y'}),
            patch.object(sap,'consultar_stock_lote_prosesa',side_effect=lambda schema,item,origen,lote:{'available':self.stock[lote],'stock':self.stock[lote]}),
            patch.object(sap,'obtener_fecha_sistema_sap',return_value=date(2026,12,13).isoformat()),
            patch.object(sap,'buscar_transferencia_sap_new_jersey_p3',side_effect=self.buscar),
            patch.object(sap,'SapServiceLayerClient',side_effect=lambda config:self.sap),
            patch.object(views,'usuario_es_operacion_planta',return_value=True),
            patch.object(views,'usuario_es_asistente_recepcion',return_value=True),
            patch.object(views,'_usuario_tiene_acceso_empresa',side_effect=lambda *a:self.permiso),
            patch.object(views,'usuario_puede_paso_operacion',side_effect=lambda *a:self.permiso),
            patch.object(views,'_obtener_citacion_operacion_planta_ajax',return_value=(self.p3,None)),
            patch.object(views,'obtener_pasos_operacion_citacion',return_value=('P3',[])),
            patch.object(views,'obtener_paso_activo_operacion',side_effect=self.activo),
        ]
        for p in patches:self.stack.enter_context(p)
        self.hana_rows=self.stack.enter_context(patch.object(sap,'_rows',side_effect=self.hana))
        self.snapshot_origen=list(OPERACION_PLANTA_LOG.objects.filter(CI_NID__in=[self.p1,self.p2]).values())

    def hana(self, sql, params, **kwargs):
        if '"OWTQ"' in sql: return [{'docentry':467,'canceled':'N'}]
        if '"OWTR"' in sql and '"CANCELED" AS "canceled"' in sql:
            return [{'docentry':int(params[0]),'canceled':getattr(self,'transferencia_cancelada_hana','N')}]
        raise AssertionError('HANA inesperado: '+sql)

    def buscar(self, schema, citacion):
        docs=[d for d in self.sap.documentos.values() if d['Reference2']==str(citacion)]
        return {'docentry':docs[0]['DocEntry'],'docnum':docs[0]['DocNum']} if docs else None
    def activo(self,*args):
        autorizado=OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.p3,OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).exists()
        return (views.PASO_CONFIRMAR_SALIDA if autorizado else views.PASO_AUTORIZAR_SALIDA,['ASISTENTE RECEPCION'],None)
    def request(self,**datos):
        r=RequestFactory().post('/autorizar/',{'recepcion_conforme':'SI','observacion_descarga':'ok',**datos});r.user=self.usuario
        return views.ajax_operacion_planta_autorizar_salida(r,self.p3.pk)
    def preparar(self):
        r=self.request(accion='preparar_cierre');self.assertEqual(r.status_code,200,r.content);return json.loads(r.content)
    def confirmar(self,token):return self.request(cierre_token=token)
    def sin_autorizacion(self):
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.p3,OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).exists())
    def test_25_mt_dos_lotes_una_transferencia_y_autorizacion(self):
        previo=self.preparar();self.assertEqual(previo['preview']['source_data']['destino'],'TK11')
        self.assertEqual(previo['preview']['source_data']['quantity_mt'],25)
        r=self.confirmar(previo['cierre_token']);self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(len(self.sap.posts),1);self.assertEqual(self.sap.posts[0]['StockTransferLines'][0]['BatchNumbers'],self.batches)
        self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['docentry'],900)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.p3,OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).count(),1)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.p3,OPL_CPASO=views.PASO_CONFIRMAR_SALIDA).exists())
        self.assertEqual(list(OPERACION_PLANTA_LOG.objects.filter(CI_NID__in=[self.p1,self.p2]).values()),self.snapshot_origen)
    def cambiar_peso_p3(self, kg):
        # P1 cargado 30 MT, P3 tara 13 MT. Solo se modifica la pesada sintetica P3.
        fixture.StockTransferNewJerseyP3Tests.actualizar_peso_sal(self.p3, 43000 - kg)
        sap.calcular_y_persistir_peso_real_new_jersey_p3(self.p3,self.usuario)

    def consumir_stock(self, payload):
        for b in payload['StockTransferLines'][0]['BatchNumbers']:
            self.stock[b['BatchNumber']] -= Decimal(str(b['Quantity']))

    def test_24700_transfiere_peso_real_y_deja_0300_en_epsbh(self):
        self.cambiar_peso_p3(24700);previo=self.preparar()
        src=previo['preview']['source_data']
        self.assertEqual(src['diferencia_mt'],-0.3);self.assertEqual(src['remanente_ingreso_mt'],0.3)
        from pathlib import Path
        e=(self.artifact_dir / 'diferencias');e.mkdir(exist_ok=True)
        (e/'24700-preparacion.json').write_text(json.dumps(previo,indent=2),encoding='utf-8')
        self.assertEqual(src['batch_numbers'],[{'BatchNumber':'LOTE-P1-A','Quantity':5},{'BatchNumber':'LOTE-P1-B','Quantity':19.7}])
        r=self.confirmar(previo['cierre_token']);self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(self.sap.posts[0]['StockTransferLines'][0]['Quantity'],24.7)
        self.assertEqual(sum(self.stock.values()),Decimal('0.3'))
        self.assertEqual(self.sap.p1['DocumentLines'][0]['BatchNumbers'],self.batches)
        self.assertEqual(list(OPERACION_PLANTA_LOG.objects.filter(CI_NID__in=[self.p1,self.p2]).values()),self.snapshot_origen)

    def test_25960_con_stock_real_suficiente_no_recorta_y_autoriza(self):
        self.cambiar_peso_p3(25960);self.stock['LOTE-P1-B']=Decimal('20.96');previo=self.preparar()
        src=previo['preview']['source_data']
        self.assertEqual(src['quantity_mt'],25.96);self.assertEqual(src['diferencia_mt'],0.96)
        self.assertEqual(src['remanente_ingreso_mt'],0);self.assertEqual(src['exceso_sobre_ingreso_mt'],0.96)
        self.assertTrue(previo['preview']['warnings']);self.assertIn('Exceso',src['diferencia_descripcion'])
        r=self.confirmar(previo['cierre_token']);self.assertEqual(r.status_code,200,r.content)
        linea=self.sap.posts[0]['StockTransferLines'][0]
        self.assertEqual(linea['Quantity'],25.96)
        self.assertEqual(linea['BatchNumbers'],[{'BatchNumber':'LOTE-P1-A','Quantity':5},{'BatchNumber':'LOTE-P1-B','Quantity':20.96}])
        self.assertEqual(sum(self.stock.values()),0)
        self.assertEqual(self.sap.p1['DocumentLines'][0]['BatchNumbers'],self.batches)

    def test_25960_stock_real_25_informa_causa_local_sin_rechazo_sap(self):
        self.cambiar_peso_p3(25960);previo=self.preparar();r=self.confirmar(previo['cierre_token'])
        self.assertEqual(r.status_code,409,r.content);data=json.loads(r.content)
        self.assertEqual(data['failure_stage'],'DETALLE_LOTES');self.assertFalse(data['sap_rejected'])
        for t in ('LOTE-P1-B','20,960','20,000','0,960'):self.assertIn(t,data['message'])
        self.assertEqual(data['payload_propuesto']['StockTransferLines'][0]['Quantity'],25.96)
        self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()
        self.assertEqual(self.stock['LOTE-P1-B'],Decimal('20'))
        from pathlib import Path
        e=(self.artifact_dir / 'diferencias');e.mkdir(exist_ok=True)
        (e/'25960-sin-stock.json').write_text(json.dumps(data,indent=2),encoding='utf-8')

    def test_25960_payload_completo_y_error_exacto_si_sap_rechaza(self):
        from requests import Response
        from pathlib import Path
        self.cambiar_peso_p3(25960);self.stock['LOTE-P1-B']=Decimal('20.96')
        response=Response();response.status_code=400
        mensaje='Quantity falls into negative inventory [StockTransferLines.WarehouseCode][line: 1]'
        response._content=json.dumps({'error':{'code':-10,'message':{'lang':'en-us','value':mensaje}}}).encode()
        self.sap.rechazo=response;previo=self.preparar()
        e=(self.artifact_dir / 'diferencias');e.mkdir(exist_ok=True)
        (e/'25960-preparacion.json').write_text(json.dumps(previo,indent=2),encoding='utf-8')
        r=self.confirmar(previo['cierre_token'])
        self.assertEqual(r.status_code,409,r.content);data=json.loads(r.content)
        self.assertEqual(data['failure_stage'],'SAP_RECHAZO');self.assertTrue(data['sap_rejected'])
        self.assertEqual(data['message'],mensaje);self.assertEqual(data['sap_error']['code'],-10)
        self.assertEqual(len(self.sap.posts),1);self.assertEqual(self.sap.posts[0]['StockTransferLines'][0]['Quantity'],25.96)
        self.sin_autorizacion();self.assertFalse(sap.estado_transferencia_new_jersey_p3(self.p3)['creada'])
        self.assertEqual(self.stock['LOTE-P1-B'],Decimal('20.96'))
        e=(self.artifact_dir / 'diferencias');e.mkdir(exist_ok=True)
        (e/'25960-payload-enviado-simulado.json').write_text(json.dumps(self.sap.posts[0],indent=2),encoding='utf-8')
        (e/'25960-rechazo-sap-simulado.json').write_text(json.dumps(data,indent=2),encoding='utf-8')

    def test_no_existe_tolerancia_de_300_kg(self):
        for peso in (24700,24699,25300,25301,25960):
            self.cambiar_peso_p3(peso);r=self.request(accion='preparar_cierre')
            self.assertEqual(r.status_code,200,r.content)
            self.assertEqual(json.loads(r.content)['preview']['source_data']['quantity_mt'],peso/1000)
        self.assertEqual(self.sap.posts,[])

    def test_doble_clic_retorna_mismo_docentry_y_una_autorizacion(self):
        token=self.preparar()['cierre_token']
        for _ in range(2):self.assertEqual(self.confirmar(token).status_code,200)
        self.assertEqual(len(self.sap.posts),1)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.p3,OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).count(),1)
    def test_doble_clic_mientras_sap_esta_enviando_no_duplica(self):
        token=self.preparar()['cierre_token'];segundo=[]
        self.sap.antes_post=lambda:segundo.append(self.confirmar(token).status_code)
        r=self.confirmar(token);self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(segundo,[409]);self.assertEqual(len(self.sap.posts),1)
    def test_timeout_con_documento_concilia_sin_otro_post(self):
        token=self.preparar()['cierre_token'];self.sap.timeout='con_documento'
        self.assertEqual(self.confirmar(token).status_code,409);self.sin_autorizacion()
        self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['estado'],'INCIERTO')
        self.sap.timeout=None;r=self.confirmar(token)
        self.assertEqual(r.status_code,200,r.content);self.assertTrue(json.loads(r.content)['reused']);self.assertEqual(len(self.sap.posts),1)
    def test_timeout_sin_documento_se_mantiene_bloqueado_sin_reenviar(self):
        token=self.preparar()['cierre_token'];self.sap.timeout='sin_documento'
        self.assertEqual(self.confirmar(token).status_code,409)
        self.sap.timeout=None;self.assertEqual(self.confirmar(token).status_code,409)
        self.assertEqual(len(self.sap.posts),1);self.sin_autorizacion()
    def test_falla_local_despues_sap_guarda_docentry_y_reintento_reutiliza(self):
        token=self.preparar()['cierre_token']
        with patch.object(views,'_registrar_autorizar_salida',side_effect=RuntimeError('fallo local')):
            self.assertEqual(self.confirmar(token).status_code,500)
        self.sin_autorizacion();self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['docentry'],900)
        self.assertTrue(DATO_OPERACION.objects.filter(CI_NID=self.p3,CAMP_NID__CA_CCODIGO=sap.CAMPO_TRANSFERENCIA).exists())
        r=self.confirmar(token);self.assertEqual(r.status_code,200,r.content);self.assertEqual(len(self.sap.posts),1)
    def test_sap_existente_sin_evidencia_local_se_verifica_y_reutiliza(self):
        previo=self.preparar();self.sap.documentos[900]={**previo['preview']['payload'],'DocEntry':900,'DocNum':901,'Cancelled':'tNO'}
        r=self.confirmar(previo['cierre_token']);self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(self.sap.posts,[]);self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['docentry'],900)
    def test_sin_docentry_en_respuesta_no_autoriza_hasta_conciliar(self):
        token=self.preparar()['cierre_token'];self.sap.sin_docentry=True
        self.assertEqual(self.confirmar(token).status_code,409);self.sin_autorizacion()
        self.assertEqual(self.confirmar(token).status_code,200);self.assertEqual(len(self.sap.posts),1)
    def test_lectura_inmediata_sin_folio_retiene_docentry_y_bloquea_el_reenvio(self):
        token = self.preparar()['cierre_token']
        leer = self.sap.get_json

        def sin_folio(ruta, *args):
            doc = leer(ruta, *args)
            if ruta.startswith('StockTransfers('):
                doc['StockTransferLines'][0].pop('U_NXTicket')
            return doc

        with patch.object(self.sap, 'get_json', side_effect=sin_folio):
            respuesta = self.confirmar(token)
            self.assertEqual(respuesta.status_code, 409)
            self.assertIn('U_NXTicket', respuesta.content.decode())
            self.sin_autorizacion()
        self.assertEqual(self.confirmar(token).status_code, 200)
        self.assertEqual(len(self.sap.posts), 1)
        self.assertEqual(len(self.sap.documentos), 1)

    def test_sal_perdido_o_distinto_requiere_conciliar_el_mismo_traslado(self):
        token = self.preparar()['cierre_token']
        self.sap.timeout = 'con_documento'
        self.assertEqual(self.confirmar(token).status_code, 409)
        self.sap.timeout = None
        linea = self.sap.documentos[900]['StockTransferLines'][0]
        self.assertEqual(linea.pop('U_NXTicket'), 'P3-SAL')
        for ticket in (None, 'P1-SAL', 'P3-ENT'):
            if ticket:
                linea['U_NXTicket'] = ticket
            respuesta = self.confirmar(token)
            self.assertEqual(respuesta.status_code, 409)
            self.assertIn('U_NXTicket', respuesta.content.decode())
            self.sin_autorizacion()
        linea['U_NXTicket'] = 'P3-SAL'
        self.assertEqual(self.confirmar(token).status_code, 200)
        self.assertEqual(len(self.sap.posts), 1)

    def test_transferencia_releida_con_cantidad_distinta_no_autoriza(self):
        token=self.preparar()['cierre_token'];self.sap.transferencia_invalida=True
        self.assertEqual(self.confirmar(token).status_code,409);self.sin_autorizacion()
        self.assertEqual(self.confirmar(token).status_code,409);self.assertEqual(len(self.sap.posts),1)
    def test_lotes_reales_p1_distintos_bloquean_antes_post(self):
        token=self.preparar()['cierre_token'];self.sap.p1['DocumentLines'][0]['BatchNumbers'][0]['Quantity']=6
        r=self.confirmar(token);self.assertEqual(r.status_code,409,r.content)
        self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()
    def test_solicitud_sap_p2_con_tk_distinto_bloquea(self):
        token=self.preparar()['cierre_token'];self.sap.p2['ToWarehouse']='TK08'
        self.assertEqual(self.confirmar(token).status_code,409);self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()
    def test_permiso_revalidado_al_confirmar(self):
        token=self.preparar()['cierre_token'];self.permiso=False
        self.assertEqual(self.confirmar(token).status_code,403);self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()
    def test_permiso_revocado_durante_sap_impide_autorizacion_local(self):
        token=self.preparar()['cierre_token'];self.sap.antes_post=lambda:setattr(self,'permiso',False)
        self.assertEqual(self.confirmar(token).status_code,403);self.sin_autorizacion()
        self.permiso=True;r=self.confirmar(token);self.assertEqual(r.status_code,200,r.content);self.assertEqual(len(self.sap.posts),1)
    def test_otro_folio_tras_preparar_invalida_el_token_aunque_se_recalcule_el_mismo_peso(self):
        token = self.preparar()['cierre_token']
        dato = DATO_OPERACION.objects.get(CI_NID=self.p3, CAMP_NID__CA_CCODIGO='OP_TICKET_PESAJE_SAL')
        dato.DO_CVALOR = json.dumps({**json.loads(dato.DO_CVALOR), 'folio': '000100'})
        dato.save()
        sap.calcular_y_persistir_peso_real_new_jersey_p3(self.p3, self.usuario)
        self.assertEqual(self.confirmar(token).status_code, 409)
        self.assertEqual(self.sap.posts, [])
        self.sin_autorizacion()

    def test_peso_cambiado_despues_confirmacion_visual_exige_revisar(self):
        token=self.preparar()['cierre_token']
        DATO_OPERACION.objects.filter(CI_NID=self.p3,CAMP_NID__CA_CCODIGO='OP_TICKET_PESAJE_ENT').update(DO_NPESO=12000)
        sap.calcular_y_persistir_peso_real_new_jersey_p3(self.p3,self.usuario)
        self.assertEqual(self.confirmar(token).status_code,409);self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()
    def test_preview_y_preparacion_no_contabilizan_ni_guardan(self):
        antes=(DATO_OPERACION.objects.count(),OPERACION_PLANTA_LOG.objects.count())
        self.preparar()
        req=RequestFactory().post('/preview/');req.user=self.usuario
        r=views.ajax_operacion_planta_preview_transferencia_sap_new_jersey_p3(req,self.p3.pk)
        self.assertEqual(r.status_code,200,r.content);self.assertTrue(json.loads(r.content)['read_only'])
        self.assertEqual(antes,(DATO_OPERACION.objects.count(),OPERACION_PLANTA_LOG.objects.count()));self.assertEqual(self.sap.posts,[])
    def test_endpoint_crear_separado_esta_bloqueado(self):
        req=RequestFactory().post('/crear/');req.user=self.usuario
        r=views.ajax_operacion_planta_crear_transferencia_sap_new_jersey_p3(req,self.p3.pk)
        self.assertEqual(r.status_code,409);self.assertEqual(self.sap.posts,[])

    def render_pantalla_p3(self, source=None, permiso=True, activo=True):
        from pathlib import Path
        from django.template import Template, Context
        source=source or Path('apps/templates/home/CITACION/operacion_planta.html').read_text(encoding='utf-8-sig')
        source=source.replace('{% extends "layouts/base.html" %}','',1)
        paso={'nombre':'Autorizar Salida','etapa_codigo':'AUTORIZAR_SALIDA','nombre_visible':'Autorizar Salida','estado':'PENDIENTE',
            'es_new_jersey_p3':True,'es_sbh_recepcion':True,'es_despacho':False,'seleccionado':True,
            'activo':activo,'puede_editar':permiso,'puede_guardar_observacion':True,'observacion':'observacion QA',
            'requiere_autorizar_salida':True,'requiere_autorizar_salida_terramar':True,'responsable':'ASISTENTE RECEPCION',
            'documentacion_terramar':{'timbrado_completo':True,'originales':[],'tickets':[]},
            'autorizar_salida':{'registrada':False,'observacion_descarga':'','revision_conformidad':{'recepcion_conforme':'SI','observacion':''}}}
        previo=self.preparar()
        ctx={'citacion':self.p3,'planificacion':self.p3.PL_NID,'pasos':[paso],'empresa_activa_id':2,'empresa_id':2,
             'request':SimpleNamespace(user=self.usuario),'transferencia_sap_new_jersey_p3':{
             'disponible':True,'resultado_valido':True,'calculo_valido':True,'preview_habilitado':True,'transferencia_sap':previo['preview']}}
        return Template(source).render(Context(ctx))

    def test_pantalla_p3_unico_boton_final_bajo_observacion(self):
        from html.parser import HTMLParser
        class Botones(HTMLParser):
            def __init__(self):super().__init__();self.items=[];self.act=None
            def handle_starttag(self,tag,attrs):
                if tag=='button':self.act={'attrs':dict(attrs),'text':''}
            def handle_data(self,text):
                if self.act is not None:self.act['text']+=text
            def handle_endtag(self,tag):
                if tag=='button' and self.act is not None:self.items.append(self.act);self.act=None
        html=self.render_pantalla_p3();parser=Botones();parser.feed(html)
        botones=[b for b in parser.items if b['text'].strip()=='Autorizar salida']
        self.assertEqual(len(botones),1)
        self.assertIn('btn-autorizar-salida-terramar',botones[0]['attrs']['class'])
        self.assertEqual(botones[0]['attrs']['data-new-jersey-p3'],'true')
        self.assertNotIn('btn-preview-transferencia-sap-new-jersey-p3',html)
        self.assertNotIn('btn-autorizar-salida-operacion', ''.join(b['attrs'].get('class','') for b in botones))
        self.assertLess(html.index('Observaci'),html.index('data-new-jersey-p3="true"'))
        for key in ('permiso','activo'):
            p=Botones();p.feed(self.render_pantalla_p3(**{key:False}))
            self.assertFalse([b for b in p.items if b['text'].strip()=='Autorizar salida'])
        from pathlib import Path
        e=(self.artifact_dir / 'diferencias');e.mkdir(exist_ok=True)
        (e/'pantalla-p3.html').write_text(html,encoding='utf-8')

    def test_preparacion_y_js_real_generan_confirmacion_sin_escritura_extra(self):
        from pathlib import Path
        from django.template import Template, Context
        preparado=self.preparar()
        self.assertEqual(preparado['preview']['source_data']['batch_numbers'],self.batches)
        source=Path('apps/templates/home/CITACION/operacion_planta.html').read_text(encoding='utf-8-sig')
        inicio=source.index('    function autorizarSalidaOperacion(')
        fin=source.index("    $(document).on(",inicio)
        funcion=Template(source[inicio:fin]).render(Context({'citacion':self.p3}))
        evidencia=(self.artifact_dir / 'cierre');evidencia.mkdir(exist_ok=True)
        (evidencia/'autorizar-renderizado.js').write_text(funcion,encoding='utf-8')
        inicio_handler=source.index("    $(document).on('click', '.btn-autorizar-salida-terramar'")
        fin_handler=source.index("    $(document).on(",inicio_handler+10)
        handler=Template(source[inicio_handler:fin_handler]).render(Context({'citacion':self.p3}))
        (evidencia/'boton-final-renderizado.js').write_text(handler,encoding='utf-8')
        (evidencia/'preparacion-sintetica.json').write_text(json.dumps(preparado),encoding='utf-8')
        self.assertEqual(self.sap.posts,[])


    def test_fallo_guardado_docentry_concilia_sin_otro_post(self):
        token=self.preparar()['cierre_token']
        with patch.object(sap,'_guardar_transferencia_verificada',side_effect=RuntimeError('persistencia interrumpida')):
            self.assertEqual(self.confirmar(token).status_code,409)
        self.sin_autorizacion();self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['estado'],'INCIERTO')
        r=self.confirmar(token);self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(len(self.sap.posts),1)

    def test_solicitud_p2_cambiada_tras_transferencia_no_reetiqueta_docentry(self):
        token=self.preparar()['cierre_token']
        with patch.object(views,'_registrar_autorizar_salida',side_effect=RuntimeError('fallo local')):
            self.assertEqual(self.confirmar(token).status_code,500)
        log=OPERACION_PLANTA_LOG.objects.get(CI_NID=self.p2,OPL_CPASO=LOG_SOLICITUD)
        data=json.loads(log.OPL_COBSERVACION);data['response']['DocEntry']=468
        log.OPL_COBSERVACION=json.dumps(data);log.save()
        self.sap.p2['DocEntry']=468
        nuevo=self.preparar()['cierre_token'];r=self.confirmar(nuevo)
        self.assertEqual(r.status_code,409,r.content);self.sin_autorizacion()
        self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['docentry'],900)
        self.assertEqual(len(self.sap.posts),1)

    def test_http_408_es_incierto_y_no_habilita_reenvio(self):
        from requests.exceptions import HTTPError
        token=self.preparar()['cierre_token']
        error=HTTPError('gateway timeout',response=SimpleNamespace(status_code=408))
        with patch.object(self.sap,'post_stock_transfer',side_effect=error) as post:
            self.assertEqual(self.confirmar(token).status_code,409)
            self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['estado'],'INCIERTO')
            self.assertEqual(self.confirmar(token).status_code,409)
            post.assert_called_once()
        self.sin_autorizacion()

    def test_verificacion_no_acepta_recorte_sap_de_25960_a_25(self):
        self.cambiar_peso_p3(25960);self.stock['LOTE-P1-B']=Decimal('20.96')
        token=self.preparar()['cierre_token'];leer=self.sap.get_json
        def truncado(path,*args):
            documento=leer(path,*args)
            if path.startswith('StockTransfers('):
                documento['StockTransferLines'][0].update(Quantity=25,BatchNumbers=copy.deepcopy(self.batches))
            return documento
        with patch.object(self.sap,'get_json',side_effect=truncado):
            r=self.confirmar(token)
        self.assertEqual(r.status_code,409,r.content);self.sin_autorizacion()
        self.assertEqual(len(self.sap.posts),1);self.assertEqual(self.sap.posts[0]['StockTransferLines'][0]['Quantity'],25.96)
        self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['estado'],'INCIERTO')

    def test_descuento_deja_ultimo_ingresado_en_cero_y_lo_omite(self):
        self.cambiar_peso_p3(5000);previo=self.preparar()
        source=previo['preview']['source_data']
        self.assertEqual(source['regla_asignacion_lotes'],'ULTIMO_LOTE_INGRESADO_P1')
        self.assertEqual(source['batch_numbers'],[{'BatchNumber':'LOTE-P1-A','Quantity':5}])
        self.assertEqual(source['batch_numbers_p1'],self.batches)
        r=self.confirmar(previo['cierre_token']);self.assertEqual(r.status_code,200,r.content)
        linea=self.sap.posts[0]['StockTransferLines'][0]
        self.assertEqual(linea['Quantity'],5)
        self.assertEqual(linea['BatchNumbers'],[{'BatchNumber':'LOTE-P1-A','Quantity':5}])
        self.assertEqual(self.stock,{'LOTE-P1-A':Decimal('0'),'LOTE-P1-B':Decimal('20')})
        self.assertEqual(self.sap.p1['DocumentLines'][0]['BatchNumbers'],self.batches)
        self.assertEqual(list(OPERACION_PLANTA_LOG.objects.filter(CI_NID__in=[self.p1,self.p2]).values()),self.snapshot_origen)

    def test_descuento_supera_ultimo_ingresado_no_redistribuye_ni_envia(self):
        token=self.preparar()['cierre_token'];self.cambiar_peso_p3(4700)
        previo=self.request(accion='preparar_cierre')
        self.assertEqual(previo.status_code,409,previo.content)
        mensaje=json.loads(previo.content)['message']
        for texto in ('20,300','20,000','LOTE-P1-B','ultimo lote ingresado','No se redistribuira'):
            self.assertIn(texto,mensaje)
        self.assertEqual(self.confirmar(token).status_code,409)
        enviado=sap.send_stock_transfer_new_jersey_p3_to_sap(self.p3,self.usuario)
        self.assertFalse(enviado['success'])
        self.assertEqual(enviado['preview']['failure_stage'],'DETALLE_LOTES')
        self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()
        self.assertEqual(self.sap.p1['DocumentLines'][0]['BatchNumbers'],self.batches)
        self.assertEqual(self.stock,{'LOTE-P1-A':Decimal('5'),'LOTE-P1-B':Decimal('20')})

    def test_descuento_respeta_orden_p1_y_mantiene_todos_los_anteriores(self):
        casos=[
            ([{'BatchNumber':'B','Quantity':20},{'BatchNumber':'A','Quantity':5}],24.7,
             [{'BatchNumber':'B','Quantity':20},{'BatchNumber':'A','Quantity':4.7}]),
            ([{'BatchNumber':'A','Quantity':5},{'BatchNumber':'B','Quantity':10},{'BatchNumber':'C','Quantity':20}],34.7,
             [{'BatchNumber':'A','Quantity':5},{'BatchNumber':'B','Quantity':10},{'BatchNumber':'C','Quantity':19.7}]),
            ([{'BatchNumber':'A','Quantity':5},{'BatchNumber':'B','Quantity':10},{'BatchNumber':'C','Quantity':20}],15,
             [{'BatchNumber':'A','Quantity':5},{'BatchNumber':'B','Quantity':10}]),
        ]
        for origen,cantidad,esperado in casos:
            with self.subTest(cantidad=cantidad,origen=origen):
                snapshot=copy.deepcopy(origen)
                self.assertEqual(sap.asignar_lotes_traslado_p3(origen,cantidad),esperado)
                self.assertEqual(origen,snapshot)
        with self.assertRaisesMessage(sap.DetalleLotesP3NoDisponible,'ultimo lote ingresado C'):
            sap.asignar_lotes_traslado_p3(casos[-1][0],14.7)

    def solicitud_variante_docnum(self):
        self.sap.p2.pop('Cancelled', None)
        self.sap.p2.update(DocNum=16, Reference1='16')

    def test_p2_docnum_sin_cancelled_hana_n_crea_una_y_autoriza_con_docentry(self):
        self.solicitud_variante_docnum();token=self.preparar()['cierre_token']
        for _ in range(2):
            r=self.confirmar(token);self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(len(self.sap.posts),1)
        self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['docentry'],900)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.p3,OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).count(),1)
        self.assertEqual(list(OPERACION_PLANTA_LOG.objects.filter(CI_NID__in=[self.p1,self.p2]).values()),self.snapshot_origen)

    def test_p2_anulada_no_transfiere_ni_autoriza(self):
        self.solicitud_variante_docnum();self.hana_rows.side_effect=None;self.hana_rows.return_value=[{'docentry':467,'canceled':'Y'}]
        r=self.confirmar(self.preparar()['cierre_token'])
        self.assertEqual(r.status_code,409,r.content);self.assertIn('esta anulada',json.loads(r.content)['message'])
        self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()

    def test_p2_hana_no_verificable_no_transfiere_ni_autoriza(self):
        self.solicitud_variante_docnum();self.hana_rows.side_effect=TimeoutError('simulado')
        r=self.confirmar(self.preparar()['cierre_token'])
        self.assertEqual(r.status_code,409,r.content);self.assertIn('OWTQ.CANCELED',json.loads(r.content)['message'])
        self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()

    def test_p2_referencia_incorrecta_indica_campo_sin_transferir(self):
        self.solicitud_variante_docnum();self.sap.p2['Reference1']='OTRA'
        r=self.confirmar(self.preparar()['cierre_token'])
        self.assertEqual(r.status_code,409,r.content);self.assertIn('Reference1',json.loads(r.content)['message'])
        self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()

    def test_p2_destino_incorrecto_indica_campo_sin_transferir(self):
        self.solicitud_variante_docnum();self.sap.p2['StockTransferLines'][0]['WarehouseCode']='TK08'
        r=self.confirmar(self.preparar()['cierre_token'])
        self.assertEqual(r.status_code,409,r.content);self.assertIn('StockTransferLines[0].WarehouseCode',json.loads(r.content)['message'])
        self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()

    def test_p2_fuentes_discrepantes_no_transfiere_ni_autoriza(self):
        self.hana_rows.side_effect=None;self.hana_rows.return_value=[{'docentry':467,'canceled':'Y'}]
        r=self.confirmar(self.preparar()['cierre_token'])
        self.assertEqual(r.status_code,409,r.content);self.assertIn('discrepante',json.loads(r.content)['message'])
        self.assertEqual(self.sap.posts,[]);self.sin_autorizacion()

    def test_p2_docnum_timeout_concilia_transferencia_sin_reenvio(self):
        self.solicitud_variante_docnum();token=self.preparar()['cierre_token'];self.sap.timeout='con_documento'
        self.assertEqual(self.confirmar(token).status_code,409);self.sin_autorizacion()
        self.sap.timeout=None;r=self.confirmar(token)
        self.assertEqual(r.status_code,200,r.content);self.assertTrue(json.loads(r.content)['reused'])
        self.assertEqual(len(self.sap.posts),1);self.assertEqual(sap.estado_transferencia_new_jersey_p3(self.p3)['docentry'],900)
