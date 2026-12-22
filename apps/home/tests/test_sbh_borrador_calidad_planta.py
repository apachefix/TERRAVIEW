import copy
import json
from decimal import Decimal
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, TransactionTestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import ETAPA_LOG, INGRESO_SAP_SBH, OPERACION_PLANTA_LOG, RESULTADO_CALIDAD_OPERACION
from apps.home.services import calidad_service as calidad, ingreso_sap_sbh as ingreso
from apps.home.tests import test_ingreso_sap_sbh as fixtures
from apps.home.tests.test_sbh_transporte_borrador import columnas_nombre_transporte

ESTADO_BORRADOR = ingreso.sap.get_goods_receipt_draft_guide_status


class BorradorCalidadPlantaTests(TransactionTestCase):
    crear_citacion = fixtures.IngresoSbhTests.crear_citacion
    camion = fixtures.IngresoSbhTests.camion
    etapa = fixtures.IngresoSbhTests.etapa
    derivar = fixtures.IngresoSbhTests.derivar

    def setUp(self):
        fixtures.IngresoSbhTests.setUp(self)
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        ETAPA_LOG.objects.filter(CI_NID=self.citacion, EL_FFECHAFIN__isnull=True).update(EL_FFECHAFIN=timezone.now())
        self.etapa(3)
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '20500', self.actor)
        self.client_sap.post_draft.return_value = {'data': {'DocEntry': 700, 'DocNum': 701}}
        self.client_sap.get_json.side_effect = self.leer_sap
        self.builder = patch.object(ingreso.sap, 'build_goods_receipt_draft_preview', side_effect=self.preview).start()
        patch.object(ingreso.apertura, 'requisito', return_value=False).start()
        patch.object(ingreso, 'preview_habilitado', return_value=False).start()

    def preview(self, citacion, **kwargs):
        self.assertEqual(kwargs['origen_cantidad'], ingreso.sap.ORIGEN_CANTIDAD_PESO_GUIA)
        self.assertNotIn('cantidad_informada', kwargs)
        payload = copy.deepcopy(self.payload)
        peso = views.obtener_peso_informado_guia(citacion)
        payload['DocumentLines'][0]['Quantity'] = float(Decimal(peso) / 1000)
        return {'payload': payload, 'errors': []}

    def leer_sap(self, path, *args):
        if path.startswith('Warehouses('):
            return {'WarehouseCode': 'TK18', 'Inactive': 'tNO'}
        if '?' in path:
            return {'value': []}
        payload = self.client_sap.post_draft.call_args.args[0]
        return dict(DocEntry=700, DocNum=701, **copy.deepcopy(payload))

    def confirmar(self):
        request = RequestFactory().post('/', {'estanque': 'TK18', 'documentos_revisados': '1'})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'requiere_ruta_transportista_revision', return_value=False,
        ):
            response = views.PLANIFICACION_CITACION_ESTANQUE(request, self.citacion.pk)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(ingreso.presentacion(self.citacion)['confirmado_estanque'])

    def decidir(self, resultado='APROBADO'):
        request = RequestFactory().post('/', {'resultado_calidad': resultado, 'comentario': 'Decision de prueba'})
        request.user = self.calidad
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'citacion_habilitada_operacion', return_value=True,
        ), patch.object(views, 'obtener_paso_activo_operacion', return_value=('Analisis y calidad', [], set())):
            return views.ajax_operacion_planta_registrar_resultado_calidad(request, self.citacion.pk)

    def test_estanque_confirmado_pendiente_avanza_sin_crear_borrador(self):
        self.confirmar()
        request = RequestFactory().post('/', {'estanque': 'TK18', 'documentos_revisados': '1'})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'obtener_guardias_relacionados_citacion', return_value=[],
        ):
            response = views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA(request, self.citacion.pk)
        self.assertEqual(response.status_code, 200, response.content)
        self.client_sap.post_draft.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'Calidad debe aprobar'):
            ingreso.generar_borrador(self.citacion, self.cd, 'token-no-autorizado')
        self.assertNotIn('borrador_docentry', INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).preparacion)

    def test_inicio_de_analisis_y_toma_de_muestra_no_crean_borrador(self):
        self.confirmar()
        OPERACION_PLANTA_LOG.objects.create(CI_NID=self.citacion, EP_NID_id=2, PL_NID=self.plan,
            US_NID=self.calidad, OPL_CPASO='Toma de muestra', OPL_CESTADO='COMPLETADO')
        calidad.asegurar_calidad_iniciada(self.citacion, self.calidad)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO, 'PENDIENTE')
        self.client_sap.post_draft.assert_not_called()
        self.assertTrue(ingreso.generar_borrador_por_calidad(self.citacion, self.calidad)['skipped'])

    def test_analisis_rechazado_no_crea_borrador(self):
        self.confirmar()
        response = self.decidir('RECHAZADO')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO, 'RECHAZADO')
        self.client_sap.post_draft.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'Calidad debe aprobar'):
            ingreso.generar_borrador(self.citacion, self.cd, 'token')

    def test_aprobado_crea_un_borrador_con_peso_original_y_vinculo_de_cierre(self):
        self.confirmar()
        def post_tras_commit(payload):
            self.assertFalse(ingreso.connection.in_atomic_block)
            self.assertTrue(ingreso.confirmacion_documental_vigente(self.citacion))
            self.assertTrue(ingreso.calidad_planta_aprobada(self.citacion))
            return {'data': {'DocEntry': 700, 'DocNum': 701}}
        self.client_sap.post_draft.side_effect = post_tras_commit
        response = self.decidir()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO, 'APROBADO')
        self.client_sap.post_draft.assert_called_once()
        payload = self.client_sap.post_draft.call_args.args[0]
        self.assertEqual(payload['DocumentLines'][0]['Quantity'], 20.5)
        self.assertNotIn('BatchNumbers', payload['DocumentLines'][0])
        r = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
        self.assertEqual(r.preparacion['borrador_docentry'], 700)
        self.assertEqual(r.preparacion['borrador_payload'], payload)
        self.assertEqual(ESTADO_BORRADOR(self.citacion)['docentry'], 700)
        self.assertEqual(ingreso._payload_creacion_borrador(self.citacion, r), payload)
        self.assertIsNone(r.docentry)
        self.client_sap.post_json.assert_not_called()
        self.client_sap.post_purchase_delivery_note.assert_not_called()

    def test_nombre_no_guardado_post_calidad_impide_preparar_descarga(self):
        self.payload.update(U_NXRutTransporte='76000000-0', U_NXNombreTransporte='TRANSPORTES DEL SUR LIMITADA QA',
                            U_NXRutChofer='12345678-5', U_NXNombreChofer='Conductor QA',
                            U_NXTelefonoChofer='+56912345678', U_NXPatente='QA1234')
        self.confirmar()

        def leer_con_nombre_vacio(path, *args):
            documento = self.leer_sap(path, *args)
            if path == 'Drafts(700)':
                documento['U_NXNombreTransporte'] = ''
            return documento

        self.client_sap.get_json.side_effect = leer_con_nombre_vacio
        with patch('apps.home.sap_di_api._rows', return_value=columnas_nombre_transporte(40, 40)):
            respuesta = self.decidir()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        mensaje = 'SAP no guardó el nombre del transportista en el borrador. Concilie antes de avanzar'
        self.assertEqual(json.loads(respuesta.content)['advertencia_borrador'], mensaje)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.citacion).RCO_CESTADO, 'APROBADO')
        estado = ESTADO_BORRADOR(self.citacion)
        self.assertFalse(estado['sent'])
        self.assertEqual(estado['docentry'], 700)
        self.assertEqual(estado['sap_error_message'], mensaje)
        request = RequestFactory().post('/', {'sitio_descarga': 'Sitio 1', 'bomba_descarga': 'Bomba 1'})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, 'citacion_habilitada_operacion', return_value=True), \
             patch.object(views, '_leer_metadata_resultado_calidad', return_value={'resultado_calidad': 'APROBADO'}), \
             patch.object(views, 'obtener_paso_activo_operacion', return_value=(views.PASO_RESULTADO_CALIDAD, ['ASISTENTE_C_D'], set())), \
             patch.object(views, 'usuario_puede_paso_operacion', return_value=True):
            respuesta = views.ajax_operacion_planta_guardar_preparacion_descarga(request, self.citacion.pk)
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertEqual(json.loads(respuesta.content)['message'], mensaje)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO=views.PASO_RESULTADO_CALIDAD).exists())
        self.client_sap.get_json.side_effect = self.leer_sap
        conciliado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
        self.assertTrue(conciliado['success'], conciliado)
        self.assertTrue(ESTADO_BORRADOR(self.citacion)['sent'])
        self.client_sap.post_draft.assert_called_once()
        self.client_sap.post_json.assert_not_called()

    def test_longitud_invalida_post_calidad_bloquea_creacion_y_admite_ampliacion(self):
        self.payload['U_NXNombreTransporte'] = 'T' * 51
        self.confirmar()
        with patch('apps.home.sap_di_api._rows', return_value=columnas_nombre_transporte(40, 40)) as metadatos:
            respuesta = self.decidir()
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            estado = ESTADO_BORRADOR(self.citacion)
            self.assertFalse(estado['sent'])
            self.assertIsNone(estado['docentry'])
            self.assertIn('51 caracteres', estado['error_transporte'])
            self.assertIn('40 caracteres', estado['error_transporte'])
            self.assertEqual(json.loads(respuesta.content)['advertencia_borrador'], estado['error_transporte'])
            self.client_sap.post_draft.assert_not_called()
            request = RequestFactory().post('/', {'sitio_descarga': 'Sitio 1', 'bomba_descarga': 'Bomba 1'})
            request.user = self.cd
            with patch.object(views, 'Verificar_empresa', return_value=2), \
                 patch.object(views, 'citacion_habilitada_operacion', return_value=True), \
                 patch.object(views, '_leer_metadata_resultado_calidad', return_value={'resultado_calidad': 'APROBADO'}), \
                 patch.object(views, 'obtener_paso_activo_operacion', return_value=(views.PASO_RESULTADO_CALIDAD, ['ASISTENTE_C_D'], set())), \
                 patch.object(views, 'usuario_puede_paso_operacion', return_value=True):
                respuesta = views.ajax_operacion_planta_guardar_preparacion_descarga(request, self.citacion.pk)
            self.assertEqual(respuesta.status_code, 409, respuesta.content)
            self.assertEqual(json.loads(respuesta.content)['message'], estado['error_transporte'])
            metadatos.return_value = columnas_nombre_transporte(80, 80)
            resultado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
            self.assertTrue(resultado['success'], resultado)
            self.client_sap.post_draft.assert_called_once()
            self.assertEqual(self.client_sap.post_draft.call_args.args[0]['U_NXNombreTransporte'], 'T' * 51)

    def test_saldo_cambia_tras_confirmar_estanque_y_bloquea_borrador(self):
        detalle = self.citacion.detalle_operacional
        detalle.CDO_CSAP_OPOR_ID = '100'
        detalle.CDO_CPEDIDO_SAP = '100'
        detalle.CDO_CCODIGO_SAP = 'QA'
        detalle.save(update_fields=['CDO_CSAP_OPOR_ID', 'CDO_CPEDIDO_SAP', 'CDO_CCODIGO_SAP'])
        linea = dict(DocEntry=100, LineNum=0, ItemCode='QA', unitMsr='MT',
                     OpenQty=Decimal('21'), DocStatus='O', LineStatus='O')
        with patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap', return_value=linea):
            self.confirmar()
            linea['OpenQty'] = Decimal('20')
            self.assertEqual(self.decidir().status_code, 200)
            resultado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
            self.assertFalse(resultado['success'])
            self.assertEqual(resultado['saldo_peso_guia_sap']['saldo'], '20')
            self.client_sap.post_draft.assert_not_called()
            self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).preparacion.get('borrador_estado', 'NUEVO'), 'NUEVO')
            linea['OpenQty'] = Decimal('20.5')
            resultado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
            self.assertTrue(resultado['success'], resultado)
            self.client_sap.post_draft.assert_called_once()

    def test_aprobacion_repetida_y_reintento_reutilizan_borrador(self):
        self.confirmar()
        self.assertEqual(self.decidir().status_code, 200)
        self.assertEqual(self.decidir().status_code, 409)
        registro, cambiado = calidad.procesar_resultado_calidad(self.citacion, 'APROBADO',
            RESULTADO_CALIDAD_OPERACION.Origen.MANUAL_CALIDAD, usuario=self.calidad,
            responsable_sistema='MANUAL_CALIDAD', enviar_draft_post_commit=False)
        self.assertFalse(cambiado)
        resultado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
        self.assertTrue(resultado['reused'], resultado)
        self.assertEqual(resultado['status']['docentry'], 700)
        self.client_sap.post_draft.assert_called_once()

    def test_aprobacion_sin_estanque_no_envia_y_confirmacion_posterior_crea(self):
        self.assertEqual(self.decidir().status_code, 200)
        self.client_sap.post_draft.assert_not_called()
        self.confirmar()
        self.client_sap.post_draft.assert_called_once()

    def test_respuesta_incierta_se_concilia_sin_repetir_post(self):
        self.confirmar()
        self.client_sap.post_draft.side_effect = TimeoutError('Respuesta perdida')
        self.assertEqual(self.decidir().status_code, 200)
        self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).preparacion['borrador_estado'], 'INCIERTO')
        self.client_sap.post_draft.side_effect = None
        self.client_sap.get_json.side_effect = lambda path, *args: (
            {'value': [{'DocEntry': 700, 'DocNum': 701}]} if path.startswith('Drafts?') else self.leer_sap(path, *args))
        resultado = calidad.crear_borrador_sap_recepcion_por_calidad_aprobada(self.citacion.pk, self.cd.pk)
        self.assertTrue(resultado['success'], resultado)
        self.client_sap.post_draft.assert_called_once()
        self.assertEqual(ESTADO_BORRADOR(self.citacion)['docentry'], 700)

    def test_alcance_excluye_patio_empresa_uno_y_otras_secuencias(self):
        self.assertTrue(ingreso.requiere_calidad_planta(self.citacion))
        self.citacion.CI_BMUESTREO_PATIO = True
        self.assertFalse(ingreso.requiere_calidad_planta(self.citacion))
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.EP_NID_id = 1
        self.assertFalse(ingreso.requiere_calidad_planta(self.citacion))
        self.citacion.EP_NID_id = 2
        self.citacion.SC_NID.SE_CCODIGO = 'RECEPCION_BODEGA_EXTERNA'
        self.assertFalse(ingreso.requiere_calidad_planta(self.citacion))


class BorradorPlantaModalTests(SimpleTestCase):
    def test_modal_permite_avance_confirmado_sin_ofrecer_creacion_anticipada(self):
        import os
        import re
        import subprocess
        import tempfile
        from pathlib import Path
        root = Path(__file__).resolve().parents[3]
        source = Path(os.environ.get('SBH_BORRADOR_TEMPLATE', root / 'apps/templates/home/PLANIFICACION/pla_listone.html')).read_text(encoding='utf-8')
        nombres = ('validarSaldoPesoGuiaCampo', 'validarSaldoGuiaEstanque', 'renderIngresoPatio')
        funcion = '\n'.join(re.search(rf'    function {nombre}\(.*?\n    \}}', source, re.S).group() for nombre in nombres)
        checks = r"""
function escapeHtml(v){let d=document.createElement('div');d.textContent=String(v??'');return d.innerHTML;}
var estanqueCamionPuedeEditar=true, ingresoPatioOcupado=false;
var ingresoPatio={aplica:true,borrador_tras_calidad:true,confirmado_estanque:false,preview_enabled:true,estado:'NUEVO'};
let passed=[];
function check(v,m){if(!v)throw Error(m);passed.push(m);}
renderIngresoPatio();
check($('#btn_enviar_estanque').prop('disabled'),'Confirmar es obligatorio');
check(getComputedStyle(document.getElementById('btn_patio_ingreso')).display==='none','No se ofrece generar antes de Calidad');
check(getComputedStyle(document.getElementById('btn_patio_preview')).display==='none','No exige preview para avanzar');
ingresoPatio.confirmado_estanque=true;renderIngresoPatio();
check(!$('#btn_enviar_estanque').prop('disabled'),'Confirmado permite avanzar a planta sin borrador');
check($('#ingreso_patio_panel').text().includes('Calidad'),'Explica que espera aprobacion de Calidad');
ingresoPatio.borrador_tras_calidad=false;renderIngresoPatio();
check($('#btn_enviar_estanque').prop('disabled'),'Patio conserva exigencia de borrador');
check(getComputedStyle(document.getElementById('btn_patio_ingreso')).display!=='none','Patio conserva generacion manual');
ingresoPatio.request_json={U_NXNombreTransporte:'T'.repeat(51)};
ingresoPatio.error='El campo U_NXNombreTransporte tiene 51 caracteres. El máximo permitido es 40 caracteres.';
renderIngresoPatio();
check($('#ingreso_patio_panel').text().includes('JSON del borrador pendiente de envío'),'Longitud bloqueada muestra JSON pendiente');
check(!$('#ingreso_patio_panel').text().includes('Respuesta del Borrador SAP'),'Sin POST no se presenta respuesta SAP');
check($('#btn_enviar_estanque').prop('disabled'),'Longitud excedida conserva el bloqueo');
ingresoPatio.error='';ingresoPatio.estado='CONFIRMADO';ingresoPatio.docentry=700;renderIngresoPatio();
check(!$('#btn_enviar_estanque').prop('disabled'),'Patio con borrador permite avanzar');
document.getElementById('result').textContent=JSON.stringify(passed);
"""
        with tempfile.TemporaryDirectory(prefix='sbh_borrador_calidad_') as directory:
            page = Path(directory) / 'modal.html'
            vendor = (root / 'apps/static/assets/js/vendor-all.min.js').as_uri()
            ids = ['btn_patio_preview', 'btn_patio_ingreso', 'btn_guardar_estanque', 'btn_enviar_estanque']
            page.write_text('<meta charset="utf-8"><div id="ingreso_patio_panel"></div><pre id="result">PENDING</pre>'
                + '<input type="checkbox" checked id="recepcion_documentos_revisados"><select id="estanque_operacional"><option>TK18</option></select>'
                + ''.join('<button id="'+i+'"></button>' for i in ids) + '<script src="'+vendor+'"></script><script>'
                + funcion + '\ntry {' + checks + '}catch(e){document.getElementById("result").textContent="FAIL "+e.stack;}</script>', encoding='utf-8')
            chrome = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe'
            result = subprocess.run([str(chrome), '--headless=new', '--disable-gpu', '--no-sandbox',
                '--disable-background-networking', '--no-first-run', '--no-default-browser-check',
                '--allow-file-access-from-files', '--user-data-dir='+str(Path(directory)/'profile'),
                '--dump-dom', page.as_uri()], capture_output=True, text=True, encoding='utf-8', timeout=45)
            match = re.search(r'<pre id="result">(.*?)</pre>', result.stdout, re.S)
            self.assertIsNotNone(match, result.stderr)
            self.assertTrue(match.group(1).startswith('['), match.group(1))
            self.assertEqual(len(json.loads(match.group(1))), 11)
