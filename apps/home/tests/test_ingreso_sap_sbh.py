import copy
import json
import uuid
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
from django.test import TransactionTestCase, override_settings
from apps.home.models import INGRESO_SAP_SBH, MUESTREO_PATIO, SYSLOGGER, NOTIFICACION
from apps.home.services import ingreso_sap_sbh as ingreso, muestreo_patio as mp
from apps.home.tests.test_muestreo_patio import MuestreoPatioTests
from apps.home import views
from django.test import RequestFactory
from django.urls import resolve, reverse

CONSTRUIR = ingreso.construir


class IngresoSbhTests(TransactionTestCase):
    crear_citacion = MuestreoPatioTests.crear_citacion
    camion = MuestreoPatioTests.camion
    etapa = MuestreoPatioTests.etapa
    derivar = MuestreoPatioTests.derivar

    def setUp(self):
        MuestreoPatioTests.setUpTestData.__func__(type(self))
        self.citacion = self.crear_citacion()
        self.truck = self.camion(self.citacion)
        self.etapa(2)
        self.derivar()
        self.addCleanup(patch.stopall)
        patch('requests.sessions.Session.request', side_effect=AssertionError('SAP real prohibido')).start()
        self.payload = {'CardCode': 'TEST', 'DocumentLines': [dict(ItemCode='QA', WarehouseCode='TK18',
            BaseEntry=100, BaseLine=0, Quantity=3, BatchNumbers=[dict(BatchNumber='QA-A', Quantity=1,
                U_SUI='SUI-A', U_ItemSerna='P1', ManufacturingDate='2026-01-01', ExpiryDate='2027-01-01'),
                dict(BatchNumber='QA-B', Quantity=2, U_SUI='SUI-B', U_ItemSerna='P2', ManufacturingDate='2026-02-01', ExpiryDate='2027-02-01')])]}
        self.client_sap = MagicMock()
        self.client_sap.get_json.side_effect = lambda path, *args: {'value': []} if '?' in path else dict(DocEntry=123, **copy.deepcopy(self.payload))
        self.client_sap.post_purchase_delivery_note.return_value = {'data': {'DocEntry': 123}}
        patch.object(ingreso, 'SapServiceLayerClient', return_value=self.client_sap).start()
        patch.object(ingreso, 'normalize_sap_environment', return_value='QA').start()
        patch.object(ingreso, 'load_config', return_value=SimpleNamespace(company_db='SBO_TST_SBH_USD')).start()
        patch.object(ingreso.sap, 'get_goods_receipt_draft_guide_status', return_value={}).start()
        patch.object(ingreso.sap, 'load_hana_config', return_value={'CompanyDB':'SBO_TST_SBH_USD'}).start()
        patch.object(ingreso, 'construir', side_effect=lambda c, **kwargs: copy.deepcopy(self.payload)).start()
        self.dbsettings = override_settings(DATABASES={'default': {**ingreso.connection.settings_dict, 'NAME': 'TERRAVIEW_QA'}})
        self.dbsettings.enable()
        self.addCleanup(self.dbsettings.disable)

    def test_confirmacion_reintento_lotes_y_fallo_local(self):
        a = ingreso.registrar(self.citacion, self.actor)
        b = ingreso.registrar(self.citacion, self.actor)
        self.assertTrue(a['success'], a)
        self.assertTrue(b['reused'])
        self.client_sap.post_purchase_delivery_note.assert_called_once()
        enviado = self.client_sap.post_purchase_delivery_note.call_args.args[0]
        self.assertEqual([b['U_SUI'] for b in enviado['DocumentLines'][0]['BatchNumbers']], ['SUI-A','SUI-B'])
        self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).docentry, 123)

    def test_incierto_busca_antes_de_reintentar(self):
        self.client_sap.post_purchase_delivery_note.side_effect = TimeoutError('Respuesta perdida')
        self.assertFalse(ingreso.registrar(self.citacion, self.actor)['success'])
        self.assertFalse(ingreso.registrar(self.citacion, self.actor)['success'])
        self.client_sap.post_purchase_delivery_note.assert_called_once()
        self.client_sap.get_json.side_effect = lambda path,*args: {'value':[{'DocEntry':123}]} if '?' in path else dict(DocEntry=123, **copy.deepcopy(self.payload))
        self.assertTrue(ingreso.registrar(self.citacion, self.actor)['success'])
        self.client_sap.post_purchase_delivery_note.assert_called_once()

    def test_campo_no_persistido_no_confirma(self):
        self.client_sap.get_json.side_effect = lambda path,*args: {'value':[]} if '?' in path else {'DocumentLines':[]}
        self.assertFalse(ingreso.registrar(self.citacion, self.actor)['success'])
        self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).estado, 'INCIERTO')

    def test_constructor_dos_sui_colision_y_diferencia(self):
        filas = [dict(id=str(uuid.uuid4()), sui_reporte=f'SUI-{i}', sernapesca=f'P{i}', cantidad=str(i),
                      elaboracion='2026-01-01', vencimiento='2027-01-01') for i in (1,2)]
        detalle = dict(numero_guia='123', unidad='MT', grupos=[dict(id=str(uuid.uuid4()), filas=filas)])
        self.citacion.CI_CNUMERODOCUMENTO = '123'
        preview = dict(payload=copy.deepcopy(self.payload), selected_line={'UoMCode':'MT'})
        with patch.object(ingreso.apertura,'requisito',return_value=True), patch.object(ingreso.apertura,'cargar',return_value=detalle), \
             patch.object(ingreso.sap,'build_goods_receipt_draft_preview',return_value=preview), \
             patch.object(ingreso,'codigos_hana',return_value={'ODBN':{'LOTE-MP-QA-109-01-01'},'OBTN':set()}), \
             patch.object(ingreso,'codigos_terraview',return_value=set()), patch.object(ingreso.nombres,'correlativo',return_value=109):
            payload = CONSTRUIR(self.citacion)
            batches = payload['DocumentLines'][0]['BatchNumbers']
            self.assertEqual([b['U_SUI'] for b in batches],['SUI-1','SUI-2'])
            self.assertEqual(batches[0]['BatchNumber'],'LOTE-MP-QA-110-01-01')
            self.assertNotIn('U_FolioSerna',str(payload))
            with patch.object(ingreso,'codigos_hana',return_value={'ODBN':set(),'OBTN':{batches[0]['BatchNumber']}}):
                with self.assertRaisesRegex(ValueError,'ya no está disponible'):
                    CONSTRUIR(self.citacion,codigos_candidatos=[b['BatchNumber'] for b in batches])
            preview['payload']['DocumentLines'][0]['Quantity'] = 4
            with self.assertRaisesRegex(ValueError,'diferencia'):
                CONSTRUIR(self.citacion)

    def test_aprobacion_planta_ingreso_antes_del_cierre_local(self):
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        request = RequestFactory().post('/', {'resultado_calidad':'APROBADO','comentario':'Apto'})
        request.user = self.calidad
        with patch.object(views,'Verificar_empresa',return_value=2), \
             patch.object(views,'citacion_habilitada_operacion',return_value=True), \
             patch.object(views,'obtener_paso_activo_operacion',return_value=('Analisis y calidad',[],set())), \
             patch.object(views,'crear_borrador_sap_recepcion_interno',side_effect=AssertionError('Draft prohibido')), \
             patch.object(views,'procesar_resultado_calidad',side_effect=ValueError('Fallo local sintético')):
            respuesta = views.ajax_operacion_planta_registrar_resultado_calidad(request,self.citacion.pk)
            self.assertEqual(respuesta.status_code,500)
            self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).estado,'CONFIRMADO')
            views.ajax_operacion_planta_registrar_resultado_calidad(request,self.citacion.pk)
            self.client_sap.post_purchase_delivery_note.assert_called_once()

    def test_rechazo_planta_no_crea_ingreso(self):
        request = RequestFactory().post('/', {'resultado_calidad':'RECHAZADO','comentario':'No apto'})
        request.user = self.calidad
        with patch.object(views,'Verificar_empresa',return_value=2), \
             patch.object(views,'citacion_habilitada_operacion',return_value=True), \
             patch.object(views,'obtener_paso_activo_operacion',return_value=('Analisis y calidad',[],set())):
            respuesta = views.ajax_operacion_planta_registrar_resultado_calidad(request,self.citacion.pk)
            self.assertEqual(respuesta.status_code,200,respuesta.content)
            self.client_sap.post_purchase_delivery_note.assert_not_called()

    def test_llamado_patio_solo_despues_de_sap_y_sin_patio_no_envia(self):
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'iniciar')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'finalizar','Tomada')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'aprobar','Apta')
        views.guardar_dato_operacion_codigo(self.citacion,views.CAMPO_PESO_INFORMADO_GUIA,'3000',self.actor)
        request = RequestFactory().post('/',{'estanque':'TK18','documentos_revisados':'1'})
        request.user = self.cd
        with patch.object(views,'Verificar_empresa',return_value=2), \
             patch.object(views,'validar_estanque_recepcion_persistido',return_value=('TK18','')), \
             patch.object(views,'requiere_ruta_transportista_revision',return_value=False), \
             patch.object(views,'obtener_almacen_planificacion',return_value='SBH'), \
             patch.object(views,'reservar_estanque_citacion',return_value=(None,None)), \
             patch.object(views,'obtener_guardias_relacionados_citacion',return_value=[]):
            respuesta = views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(request,self.citacion.pk)
            self.assertEqual(respuesta.status_code,409,respuesta.content)
            self.client_sap.post_purchase_delivery_note.assert_not_called()
            with patch.object(ingreso,'preview_habilitado',return_value=True), \
                 patch.object(ingreso.apertura,'requisito',return_value=True), \
                 patch.object(ingreso,'validar_destino'):
                ingreso.confirmar(self.citacion,self.cd)
                ingreso.preparar(self.citacion,'lotes')
                prep = ingreso.preparar(self.citacion,'preview')
                self.client_sap.post_purchase_delivery_note.side_effect = TimeoutError('Incierto')
                self.assertFalse(ingreso.registrar(self.citacion,self.cd,preview_token=prep['preview_token'])['success'])
            respuesta = views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(request,self.citacion.pk)
            self.assertEqual(respuesta.status_code,409,respuesta.content)
            self.assertFalse(SYSLOGGER.objects.filter(LOG_COPERACION='ENVIA_CD_NEXT',LOG_CADD1=str(self.citacion.pk)).exists())
            self.client_sap.get_json.side_effect = lambda path,*args: {'value':[{'DocEntry':123}]} if '?' in path else dict(DocEntry=123,**copy.deepcopy(self.payload))
            self.assertTrue(ingreso.registrar(self.citacion,self.cd)['success'])
            respuesta = views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(request,self.citacion.pk)
            self.assertEqual(respuesta.status_code,200,respuesta.content)
            self.assertTrue(SYSLOGGER.objects.filter(LOG_COPERACION='ENVIA_CD_NEXT',LOG_CADD1=str(self.citacion.pk)).exists())
            self.client_sap.post_purchase_delivery_note.assert_called_once()
            self.assertEqual(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(request,self.citacion.pk).status_code,409)
            self.client_sap.post_purchase_delivery_note.assert_called_once()

    def test_pasos_explicitos_preview_invalido_y_payload_identico(self):
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'iniciar')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'finalizar','Tomada')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'aprobar','Apta')
        with patch.object(ingreso,'preview_habilitado',return_value=True), \
             patch.object(ingreso.apertura,'requisito',return_value=True), patch.object(ingreso,'validar_destino'):
            with self.assertRaises(INGRESO_SAP_SBH.DoesNotExist):
                ingreso.preparar(self.citacion,'lotes')
            ingreso.confirmar(self.citacion,self.cd)
            with self.assertRaisesRegex(ValueError,'Crear lote SAP'):
                ingreso.preparar(self.citacion,'preview')
            p = ingreso.preparar(self.citacion,'lotes')
            self.assertFalse(p['preview_token'])
            self.client_sap.post_purchase_delivery_note.assert_not_called()
            p = ingreso.preparar(self.citacion,'preview')
            revisado = copy.deepcopy(p['preview_json'])
            views.guardar_dato_operacion_codigo(self.citacion,views.CAMPO_PESO_INFORMADO_GUIA,'9999',self.actor)
            self.assertFalse(ingreso.registrar(self.citacion,self.cd,preview_token=p['preview_token'])['success'])
            self.client_sap.post_purchase_delivery_note.assert_not_called()
            ingreso.confirmar(self.citacion,self.cd)
            ingreso.preparar(self.citacion,'lotes')
            p = ingreso.preparar(self.citacion,'preview')
            self.assertEqual(p['preview_json'],revisado)
            r = ingreso.registrar(self.citacion,self.cd,preview_token=p['preview_token'])
            self.assertTrue(r['success'],r)
            self.assertEqual(self.client_sap.post_purchase_delivery_note.call_args.args[0],p['preview_json'])
            ingreso.registrar(self.citacion,self.cd)
            self.client_sap.post_purchase_delivery_note.assert_called_once()

    def test_constructor_sin_apertura_no_pide_filas(self):
        preview = dict(payload=copy.deepcopy(self.payload))
        preview['payload']['DocumentLines'][0].pop('BatchNumbers')
        with patch.object(ingreso.apertura,'requisito',return_value=False), \
             patch.object(ingreso.apertura,'cargar',side_effect=AssertionError('No requiere lotes')), \
             patch.object(ingreso.sap,'build_goods_receipt_draft_preview',return_value=preview):
            self.assertNotIn('BatchNumbers',CONSTRUIR(self.citacion)['DocumentLines'][0])

    def test_confirmar_heredado_es_obligatorio_y_solo_local(self):
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'iniciar')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'finalizar','Tomada')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'aprobar','Apta')
        views.guardar_dato_operacion_codigo(self.citacion,views.CAMPO_PESO_INFORMADO_GUIA,'3000',self.actor)
        request = RequestFactory().post('/',{'estanque':'TK18','documentos_revisados':'1'})
        request.user = self.cd
        with patch.object(views,'Verificar_empresa',return_value=2), \
             patch.object(views,'validar_estanque_recepcion_persistido',return_value=('TK18','')), \
             patch.object(views,'requiere_ruta_transportista_revision',return_value=False), \
             patch.object(views,'obtener_almacen_planificacion',return_value='SBH'), \
             patch.object(ingreso.apertura,'requisito',return_value=True):
            self.assertFalse(ingreso.presentacion(self.citacion)['confirmado_estanque'])
            response = views.PLANIFICACION_CITACION_ESTANQUE(request,self.citacion.pk)
            self.assertEqual(response.status_code,200,response.content)
            self.assertTrue(ingreso.presentacion(self.citacion)['confirmado_estanque'])
            self.client_sap.post_purchase_delivery_note.assert_not_called()
            self.assertFalse(SYSLOGGER.objects.filter(LOG_COPERACION='ENVIA_CD_NEXT',LOG_CADD1=str(self.citacion.pk)).exists())

    def test_crear_lotes_usa_revision_guardada_sin_checkbox_en_post(self):
        from apps.home import ingreso_sap_sbh_views
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'iniciar')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'finalizar','Tomada')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'aprobar','Apta')
        views.guardar_dato_operacion_codigo(self.citacion,views.CAMPO_PESO_INFORMADO_GUIA,'25510',self.actor)
        self.assertIsNone(views.obtener_dato_estanque_operacional(self.citacion))
        datos = {'estanque':'TK18','almacen':'SBH','peso_guia':'25510'}
        request = RequestFactory().post('/', datos)
        request.user = self.cd
        with patch.object(views,'Verificar_empresa',return_value=2), \
             patch.object(ingreso,'validar_destino'), \
             patch.object(ingreso.apertura,'requisito',return_value=True):
            sin_revision = ingreso_sap_sbh_views.accion(request,self.citacion.pk,'lotes')
            self.assertEqual(sin_revision.status_code,409,sin_revision.content)
            self.assertIn('revis',json.loads(sin_revision.content)['message'])
            self.client_sap.post_purchase_delivery_note.assert_not_called()

            # Confirmar estanque es el único POST que lleva la casilla marcada.
            confirmar = RequestFactory().post('/', {'estanque':'TK18','almacen':'SBH',
                                                    'documentos_revisados':'1'})
            confirmar.user = self.cd
            with patch.object(views,'requiere_ruta_transportista_revision',return_value=False):
                respuesta = views.PLANIFICACION_CITACION_ESTANQUE(confirmar,self.citacion.pk)
            self.assertEqual(respuesta.status_code,200,respuesta.content)
            self.assertTrue(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).preparacion['confirmado'])
            self.assertIsNone(views.obtener_dato_estanque_operacional(self.citacion))

            preparado = ingreso_sap_sbh_views.accion(request,self.citacion.pk,'lotes')
            self.assertEqual(preparado.status_code,200,preparado.content)
            self.assertTrue(json.loads(preparado.content)['preparacion']['candidatos'])
            # Al reabrir se consulta un objeto fresco, sin volver a enviar la casilla.
            recargada = type(self.citacion).objects.get(pk=self.citacion.pk)
            self.assertTrue(ingreso.presentacion(recargada)['confirmado_estanque'])
            reintento = ingreso_sap_sbh_views.accion(request,self.citacion.pk,'lotes')
            self.assertEqual(reintento.status_code,200,reintento.content)
            self.client_sap.post_purchase_delivery_note.assert_not_called()
            self.assertFalse(SYSLOGGER.objects.filter(LOG_COPERACION='ENVIA_CD_NEXT',
                                                       LOG_CADD1=str(self.citacion.pk)).exists())

    def test_preview_sin_apertura_y_endpoint_fuera_de_alcance(self):
        from apps.home import ingreso_sap_sbh_views
        request = RequestFactory().post('/',{})
        request.user = self.cd
        with patch.object(views,'Verificar_empresa',return_value=2):
            self.assertEqual(ingreso_sap_sbh_views.accion(request,self.citacion.pk,'enviar').status_code,409)
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'iniciar')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'finalizar','Tomada')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'aprobar','Apta')
        self.payload['DocumentLines'][0].pop('BatchNumbers')
        with patch.object(ingreso,'preview_habilitado',return_value=True), \
             patch.object(ingreso.apertura,'requisito',return_value=False), patch.object(ingreso,'validar_destino'):
            ingreso.confirmar(self.citacion,self.cd)
            p = ingreso.preparar(self.citacion,'preview')
            self.assertEqual(p['candidatos'],[])
            request = RequestFactory().post('/',{'preview_token':p['preview_token']})
            request.user = self.cd
            with patch.object(views,'Verificar_empresa',return_value=2):
                r = ingreso_sap_sbh_views.accion(request,self.citacion.pk,'enviar')
                self.assertEqual(r.status_code,200,r.content)
            self.client_sap.post_purchase_delivery_note.assert_called_once()
            self.assertFalse(SYSLOGGER.objects.filter(LOG_COPERACION='ENVIA_CD_NEXT',LOG_CADD1=str(self.citacion.pk)).exists())

    def test_url_real_envia_fuera_de_atomic_requests_y_no_duplica(self):
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'iniciar')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'finalizar','Tomada')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'aprobar','Apta')
        views.guardar_dato_operacion_codigo(self.citacion,views.CAMPO_PESO_INFORMADO_GUIA,'3000',self.actor)
        url = reverse('ingreso_sbh_accion',args=[self.citacion.pk,'enviar'])
        self.assertIn('default',resolve(url).func._non_atomic_requests)
        self.client.force_login(self.cd)
        with patch.object(views,'Verificar_empresa',return_value=2), \
             patch.object(ingreso,'preview_habilitado',return_value=True), \
             patch.object(ingreso.apertura,'requisito',return_value=True), \
             patch.object(ingreso,'validar_destino'):
            ingreso.confirmar(self.citacion,self.cd)
            ingreso.preparar(self.citacion,'lotes')
            preview = ingreso.preparar(self.citacion,'preview')
            datos = {'estanque':'TK18','almacen':'SBH','peso_guia':'3000',
                     'preview_token':preview['preview_token']}

            def post_fuera_de_transaccion(payload):
                self.assertFalse(ingreso.connection.in_atomic_block)
                self.assertTrue(ingreso.connection.get_autocommit())
                intento = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
                self.assertEqual(intento.estado,'ENVIANDO')
                self.assertEqual(intento.payload,payload)
                return {'data':{'DocEntry':123}}

            self.client_sap.post_purchase_delivery_note.side_effect = post_fuera_de_transaccion
            with patch.dict(ingreso.connection.settings_dict, {'ATOMIC_REQUESTS':True}):
                primero = self.client.post(url,datos)
                segundo = self.client.post(url,datos)
            self.assertEqual(primero.status_code,200,primero.content)
            self.assertEqual(segundo.status_code,200,segundo.content)
            self.assertEqual(json.loads(segundo.content)['docentry'],123)
            self.client_sap.post_purchase_delivery_note.assert_called_once()
            self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).estado,'CONFIRMADO')
            self.assertFalse(SYSLOGGER.objects.filter(LOG_COPERACION='ENVIA_CD_NEXT',
                                                       LOG_CADD1=str(self.citacion.pk)).exists())

    def test_url_real_respuesta_incierta_recupera_sin_segundo_post(self):
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'iniciar')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'finalizar','Tomada')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'aprobar','Apta')
        views.guardar_dato_operacion_codigo(self.citacion,views.CAMPO_PESO_INFORMADO_GUIA,'3000',self.actor)
        self.client.force_login(self.cd)
        url = reverse('ingreso_sbh_accion',args=[self.citacion.pk,'enviar'])
        with patch.object(views,'Verificar_empresa',return_value=2), \
             patch.object(ingreso,'preview_habilitado',return_value=True), \
             patch.object(ingreso.apertura,'requisito',return_value=True), \
             patch.object(ingreso,'validar_destino'):
            ingreso.confirmar(self.citacion,self.cd)
            ingreso.preparar(self.citacion,'lotes')
            preview = ingreso.preparar(self.citacion,'preview')
            datos = {'estanque':'TK18','almacen':'SBH','peso_guia':'3000',
                     'preview_token':preview['preview_token']}
            self.client_sap.post_purchase_delivery_note.side_effect = TimeoutError('Respuesta perdida')
            with patch.dict(ingreso.connection.settings_dict, {'ATOMIC_REQUESTS':True}):
                primero = self.client.post(url,datos)
                segundo = self.client.post(url,datos)
            self.assertEqual(primero.status_code,409,primero.content)
            self.assertEqual(segundo.status_code,409,segundo.content)
            self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).estado,'INCIERTO')
            self.client_sap.post_purchase_delivery_note.assert_called_once()
            self.client_sap.get_json.side_effect = lambda path,*args: (
                {'value':[{'DocEntry':123}]} if '?' in path else dict(DocEntry=123,**copy.deepcopy(self.payload))
            )
            with patch.dict(ingreso.connection.settings_dict, {'ATOMIC_REQUESTS':True}):
                recuperado = self.client.post(url,datos)
            self.assertEqual(recuperado.status_code,200,recuperado.content)
            self.client_sap.post_purchase_delivery_note.assert_called_once()
            self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).estado,'CONFIRMADO')

    def test_url_real_fallo_lectura_tras_post_recupera_docentry(self):
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'iniciar')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'finalizar','Tomada')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'aprobar','Apta')
        views.guardar_dato_operacion_codigo(self.citacion,views.CAMPO_PESO_INFORMADO_GUIA,'3000',self.actor)
        self.client.force_login(self.cd)
        url = reverse('ingreso_sbh_accion',args=[self.citacion.pk,'enviar'])
        with patch.object(views,'Verificar_empresa',return_value=2), \
             patch.object(ingreso,'preview_habilitado',return_value=True), \
             patch.object(ingreso.apertura,'requisito',return_value=True), \
             patch.object(ingreso,'validar_destino'):
            ingreso.confirmar(self.citacion,self.cd)
            ingreso.preparar(self.citacion,'lotes')
            preview = ingreso.preparar(self.citacion,'preview')
            datos = {'estanque':'TK18','almacen':'SBH','peso_guia':'3000',
                     'preview_token':preview['preview_token']}
            self.client_sap.get_json.side_effect = lambda path,*args: (
                {'value':[]} if '?' in path else (_ for _ in ()).throw(TimeoutError('Lectura perdida'))
            )
            with patch.dict(ingreso.connection.settings_dict, {'ATOMIC_REQUESTS':True}):
                fallido = self.client.post(url,datos)
            self.assertEqual(fallido.status_code,409,fallido.content)
            intento = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
            self.assertEqual((intento.estado,intento.docentry),('INCIERTO',123))
            self.client_sap.get_json.side_effect = lambda path,*args: (
                {'value':[{'DocEntry':123}]} if '?' in path else dict(DocEntry=123,**copy.deepcopy(self.payload))
            )
            with patch.dict(ingreso.connection.settings_dict, {'ATOMIC_REQUESTS':True}):
                recuperado = self.client.post(url,datos)
            self.assertEqual(recuperado.status_code,200,recuperado.content)
            self.client_sap.post_purchase_delivery_note.assert_called_once()
            self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).estado,'CONFIRMADO')

    def test_destino_invalido_y_colision_invalida_preview(self):
        with patch.object(views,'validar_estanque_recepcion_persistido',return_value=('OTRO','')):
            with self.assertRaisesRegex(ValueError,'destino SAP'):
                ingreso.validar_destino(self.citacion,self.payload)
        with patch.object(views,'validar_estanque_recepcion_persistido',return_value=('TK18','')):
            self.client_sap.get_json.return_value = {'WarehouseCode':'TK18','Inactive':'tYES'}
            self.client_sap.get_json.side_effect = None
            with self.assertRaisesRegex(ValueError,'correspondencia'):
                ingreso.validar_destino(self.citacion,self.payload)

    def test_resultado_patio_aprobar_una_tarea_y_rechazar_sin_sap(self):
        mp.accionar(self.citacion.pk, self.truck.pk, self.calidad, 'iniciar')
        mp.accionar(self.citacion.pk, self.truck.pk, self.calidad, 'finalizar', 'Toma completa')
        self.assertIn('Pendiente de resultado', mp.motivo_bloqueo(self.citacion))
        for _ in range(2):
            mp.accionar(self.citacion.pk, self.truck.pk, self.calidad, 'aprobar', 'Apta')
        self.assertEqual(SYSLOGGER.objects.filter(LOG_COPERACION='APRUEBA_AR',LOG_CADD1=str(self.citacion.pk)).count(),1)
        self.assertEqual(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.cd,NOT_CURL__contains='evento=asistente_cd').count(),1)
        self.assertEqual(mp.motivo_bloqueo(self.citacion),'')
        self.client_sap.post_purchase_delivery_note.assert_not_called()
        otra = self.crear_citacion()
        self.etapa(2,ci=otra)
        truck = self.camion(otra,patente='OTRA')
        self.derivar(otra)
        mp.accionar(otra.pk,truck.pk,self.calidad,'iniciar')
        mp.accionar(otra.pk,truck.pk,self.calidad,'finalizar','Tomada')
        mp.accionar(otra.pk,truck.pk,self.calidad,'rechazar','No apta')
        self.assertEqual(MUESTREO_PATIO.objects.get(CI_NID=otra).resultado,'RECHAZADO')
        self.assertFalse(SYSLOGGER.objects.filter(LOG_COPERACION='APRUEBA_AR',LOG_CADD1=str(otra.pk)).exists())
        self.client_sap.post_purchase_delivery_note.assert_not_called()
