"""MT en Revision de camion; contrato del servidor e historicos en kg."""
import copy
import html
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from apps.home import views, sap_di_api
from apps.home.sap_di_api import consultar_saldo_linea_pedido_sap as consulta_saldo_real
from apps.home.services import ingreso_sap_sbh, saldo_peso_guia
from apps.home.models import NOTIFICACION, SYSLOGGER, DATO_OPERACION
from apps.home.tests import test_transferencia_sbh_peso_revision as fixture_revision
from apps.home.tests import test_sap_recepcion_estanque_sbh_udf as fixture_sap
from apps.integrations.sap_b1 import sap_recepcion as sap

ROOT = Path(__file__).resolve().parents[3]


def modal_en_chrome(casos):
    source = Path(os.environ.get('SBH_PESO_TEMPLATE', ROOT / 'apps/templates/home/PLANIFICACION/pla_listone.html')).read_text(encoding='utf-8')
    funciones = '\n'.join(re.search(r'    function ' + nombre + r'\([^\n]*\) \{.*?\n    \}', source, re.S).group()
                          for nombre in ('renderRevisionValidacion', 'renderRevisionRutaTransportistaCampo', 'aprobarRevisionAsistente', 'actualizarEstadoAprobacionRevision', 'validarSaldoPesoGuiaRevision', 'validarSaldoPesoGuiaCampo',
                                         'validarNumeroContenedorRevision', 'capturarBorradorRevision', 'restaurarBorradorRevision',
                                         'claveBorradorRevision', 'recuperarBorradorRevisionGuardado'))
    funciones += '\n' + re.search(
        r"    \$\(document\)\.on\('input change', '\.revision-transferencia-peso', function \(\) \{.*?\n    \}\);",
        source, re.S,
    ).group()
    funciones += '\n' + re.search(
        r"    \$\(document\)\.on\('click', '#ModalRevisionAsistente a\[href\*=\"/apertura-lote/\"\]', function \(\) \{.*?\n    \}\);",
        source, re.S,
    ).group()
    script = r"""
function escapeHtml(value) {const d=document.createElement('div');d.textContent=String(value ?? '');return d.innerHTML;}
function normalizarTexto(value) {return String(value ?? '').trim();}
var revisionAsistenteCitacionId=1, revisionRequiereConfirmacionDatos=false,
    revisionEsNewJerseyP1=false,
    revisionRequiereRutaTransportista=false, revisionRutaGuardada=false, revisionRequiereTiposDocumentoDespacho=false,
    revisionRequierePesoInformadoGuia=true, revisionRequiereContenedorNewJerseyConCalidad=false,
    revisionDerivarCalidadMuestreo=false, revisionPuedeEditar=true, revisionAprobadoAsistente=false;
var enviado=null, aviso=null, Swal={fire: data => {aviso=data;}};
var revisionSaldoPesoGuia=null;
$.ajax = data => {enviado=data.data;};
const results=[];
for (const caso of CASOS) {
    enviado=null; aviso=null;
    revisionRequierePesoInformadoGuia=!!caso.data.requiere_peso_informado_guia;
    revisionSaldoPesoGuia=caso.data.saldo_peso_guia_sap || null;
    $('#modal').html(renderRevisionValidacion(caso.data, false));
    const input=document.getElementById('revision_peso_informado_guia');
    const visible=input ? input.value : null;
    if (input && caso.entrada !== undefined) input.value=caso.entrada;
    if (caso.pesosMovimientos) {
        $('.revision-transferencia-peso').each(function(index) {
            $(this).val(caso.pesosMovimientos[index]).trigger('input');
        });
    }

    if (caso.numeroContenedor !== undefined) $('#revision_numero_contenedor').val(caso.numeroContenedor);
    if (caso.bl !== undefined) $('#revision_bl').val(caso.bl);
    if (caso.lote !== undefined) $('#revision_lote_contenedor').val(caso.lote);
    if (caso.regresoData) {
        const enlace = $('#modal a[href*="/apertura-lote/"]').first();
        if (!enlace.length) throw new Error('Falta enlace de apertura');
        enlace.on('click', function (e) { e.preventDefault(); });
        enlace.trigger('click');
        // Simula volver desde la ventana con una nueva lectura de la citacion.
        $('#modal').html(renderRevisionValidacion(caso.regresoData, false));
        recuperarBorradorRevisionGuardado(revisionAsistenteCitacionId, true);
    }
    actualizarEstadoAprobacionRevision();
    const bloqueado=$('#btn_revision_aprobar').prop('disabled');
    aprobarRevisionAsistente();
    results.push({visible, numeroContenedor:$('#revision_numero_contenedor').val(), contenedorRequired:!!document.getElementById('revision_numero_contenedor')?.required, total:input?.value, etiqueta: $('#modal label[for="revision_peso_informado_guia"]').text().trim(),
        required: input ? input.required : false, inputmode: input ? input.inputMode : '',
        enviado, aviso, bloqueado, saldoError:$('#revision_saldo_guia_error').text(), saldo:$('#revision_saldo_guia').text(), contenedorError: $('#revision_numero_contenedor_error').text(),
        contenedorErrorVisible: $('#revision_numero_contenedor_error').is(':visible'),
        contenedorInvalido: $('#revision_numero_contenedor').attr('aria-invalid'),
        resumenApertura: $('#modal').text(), borradorConsumido: sessionStorage.getItem(claveBorradorRevision(revisionAsistenteCitacionId)) === null});
}
document.getElementById('result').textContent=JSON.stringify(results);
""".replace('CASOS', json.dumps(casos))
    with tempfile.TemporaryDirectory(prefix='sbh_peso_mt_') as directory:
        page = Path(directory) / 'test.html'
        vendor = (ROOT / 'apps/static/assets/js/vendor-all.min.js').as_uri()
        page.write_text('<meta charset="utf-8"><div id="ModalRevisionAsistente"><div id="modal"></div></div><button id="btn_revision_aprobar">Aprobar</button><pre id="result">PENDING</pre>'
                        + '<script src="' + vendor + '"></script><script>' + funciones + '\ntry {' + script
                        + '} catch(e){document.getElementById("result").textContent="FAIL "+e.stack;}</script>', encoding='utf-8')
        chrome = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe'
        result = subprocess.run([str(chrome), '--headless=new', '--disable-gpu', '--no-sandbox',
            '--disable-background-networking', '--no-first-run', '--no-default-browser-check',
            '--allow-file-access-from-files', '--user-data-dir=' + str(Path(directory) / 'profile'),
            '--dump-dom', page.as_uri()], capture_output=True, text=True, encoding='utf-8', timeout=45)
        match = re.search(r'<pre id="result">(.*?)</pre>', result.stdout, re.S)
        if not match or not match.group(1).startswith('['):
            raise AssertionError((match.group(1) if match else result.stderr)[-2500:])
        return json.loads(html.unescape(match.group(1)))


class RevisionEstanqueSbhPesoMtTests(TestCase):
    setUpTestData = classmethod(fixture_revision.TransferenciaSbhPesoRevisionTests.setUpTestData.__func__)
    request = fixture_revision.TransferenciaSbhPesoRevisionTests.request
    peso = fixture_revision.TransferenciaSbhPesoRevisionTests.peso
    aprobar = fixture_revision.TransferenciaSbhPesoRevisionTests.aprobar

    def setUp(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_ESTANQUE_SBH'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        self.citacion.CI_CNUMERODOCUMENTO = '1234'
        self.citacion.save(update_fields=['CI_CNUMERODOCUMENTO'])
        no_sap = patch('requests.sessions.Session.request', side_effect=AssertionError('SAP real prohibido'))
        no_sap.start()
        self.addCleanup(no_sap.stop)
        resumen = patch('apps.home.sap_di_api.consultar_apertura_lote_resumen_sbh', return_value=None)
        resumen.start()
        self.addCleanup(resumen.stop)
        consulta = patch.object(saldo_peso_guia.sap_di_api, 'consultar_saldo_linea_pedido_sap', return_value={
            'DocEntry': 6618, 'LineNum': 3, 'ItemCode': '800099', 'DocStatus': 'O',
            'LineStatus': 'O', 'OpenQty': '100', 'unitMsr': 'MT',
        })
        self.consultar_saldo = consulta.start()
        self.addCleanup(consulta.stop)

    def test_22000_con_saldo_21730_bloquea_modal_y_post_directo(self):
        self.consultar_saldo.return_value['OpenQty'] = '21.73'
        data = self.revision()
        self.assertEqual(data['saldo_peso_guia_sap']['saldo_kg'], '21730.00')
        casos = modal_en_chrome([{'data': data, 'entrada': p} for p in ('22', '21,73', '21')])
        self.assertTrue(casos[0]['bloqueado'])
        self.assertIsNone(casos[0]['enviado'])
        self.assertIn('0,27 MT (270 kg)', casos[0]['saldoError'])
        self.assertFalse(casos[1]['bloqueado'])
        self.assertFalse(casos[2]['bloqueado'])
        etapa = self.citacion.ETAPA_ACTUAL.pk
        avisos = NOTIFICACION.objects.count()
        respuesta = self.aprobar('22000')
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('0,27 MT (270 kg)', json.loads(respuesta.content)['message'])
        self.citacion.refresh_from_db()
        self.assertEqual(self.citacion.ETAPA_ACTUAL.pk, etapa)
        self.assertEqual(NOTIFICACION.objects.count(), avisos)
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=views.CAMPO_PESO_INFORMADO_GUIA).exists())
        log = SYSLOGGER.objects.get(LOG_COPERACION='BLOQUEO_SALDO_GUIA', LOG_CADD1=str(self.citacion.pk))
        self.assertEqual(json.loads(log.LOG_CDESCRIPCION)['line_num'], 3)

    def test_saldo_cambia_y_post_relee_misma_linea_con_igualdad_en_kg(self):
        saldo_peso_guia.guardar_identidad(self.citacion, self.ar, '6618', '800099', 3)
        self.consultar_saldo.return_value.update(OpenQty='22', unitMsr='MT')
        self.assertEqual(self.revision()['saldo_peso_guia_sap']['saldo'], '22')
        self.consultar_saldo.return_value.update(OpenQty='21730', unitMsr='kg')
        respuesta = self.aprobar('22000')
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertEqual(json.loads(respuesta.content)['saldo_peso_guia_sap']['saldo'], '21730')
        self.assertEqual(self.aprobar('21730').status_code, 200)
        self.assertEqual(Decimal(self.peso().DO_CVALOR), Decimal(21730))
        self.assertEqual(self.consultar_saldo.call_args.args, (6618, '800099', 3))

    def test_consulta_fallida_bloquea_sin_notificar(self):
        avisos = NOTIFICACION.objects.count()
        self.consultar_saldo.side_effect = TimeoutError('SAP simulado sin respuesta')
        data = self.revision()
        self.assertFalse(data['saldo_peso_guia_sap']['verificado'])
        respuesta = self.aprobar('21000')
        self.assertEqual(respuesta.status_code, 503, respuesta.content)
        self.assertEqual(NOTIFICACION.objects.count(), avisos)

    def test_peso_inferior_y_edicion_posterior_revalida(self):
        self.consultar_saldo.return_value['OpenQty'] = '21.73'
        self.assertEqual(self.aprobar('21000').status_code, 200)
        peso = self.peso()
        avisos = NOTIFICACION.objects.count()
        with patch.object(views, 'Verificar_empresa', return_value=2):
            respuesta = views.CITACION_EDITAR_ETAPA_TERMINADA(self.request(self.ar, data={
                f'campo_{peso.pk}': '22000',
            }))
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        peso.refresh_from_db()
        self.assertEqual(peso.DO_CVALOR, '21000')
        self.assertEqual(NOTIFICACION.objects.count(), avisos)

    def test_cd_reconsulta_peso_guardado_al_confirmar_estanque(self):
        self.consultar_saldo.return_value['OpenQty'] = '22'
        self.assertEqual(self.aprobar('22000').status_code, 200)
        self.consultar_saldo.return_value['OpenQty'] = '21.73'
        avisos = NOTIFICACION.objects.count()
        with patch.object(views, 'Verificar_empresa', return_value=2):
            respuesta = views.PLANIFICACION_CITACION_ESTANQUE(self.request(self.cd, data={
                'estanque': 'TK08', 'documentos_revisados': '1', 'peso_informado': '20000',
            }), self.citacion.pk)
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertEqual(json.loads(respuesta.content)['saldo_peso_guia_sap']['saldo'], '21.73')
        self.assertEqual(self.peso().DO_CVALOR, '22000')
        self.assertEqual(NOTIFICACION.objects.count(), avisos)

    def test_endpoint_borrador_no_guarda_peso_que_supera_saldo(self):
        self.consultar_saldo.return_value['OpenQty'] = '21.73'
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'build_goods_receipt_draft_preview_from_peso_guia',
        ) as preview:
            respuesta = views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA(self.request(self.ar, data={
                'peso_informado_guia': '22000',
            }), self.citacion.pk)
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        preview.assert_not_called()
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=views.CAMPO_PESO_INFORMADO_GUIA).exists())

    def test_reenvio_borrador_no_admite_confirmacion_forzada(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_BODEGA_EXTERNA'
        self.secuencia.save()
        self.detalle.CDO_CALMACEN_DESTINO = 'PROSESA'
        self.detalle.save()
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '22', self.ar)
        self.consultar_saldo.return_value['OpenQty'] = '21.73'
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'validar_estanque_recepcion_persistido', return_value=('PROSESA', ''),
        ), patch.object(views, 'send_goods_receipt_draft_from_peso_guia_to_sap') as enviar:
            respuesta = views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR(self.request(self.ar, data={
                'confirm_quantity_exceeds': '1',
            }), self.citacion.pk)
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertEqual(json.loads(respuesta.content)['saldo_peso_guia_sap']['saldo'], '21.73')
        enviar.assert_not_called()

    def test_dos_lineas_mismo_articulo_no_elige_por_saldo(self):
        lineas = [dict(ItemCode='800099', LineNum=0, OpenQty=100, DocEntry=6618,
                       DocStatus='O', LineStatus='O', unitMsr='MT'),
                  dict(ItemCode='800099', LineNum=3, OpenQty='21.73', DocEntry=6618,
                       DocStatus='O', LineStatus='O', unitMsr='MT')]
        self.consultar_saldo.side_effect = consulta_saldo_real
        with patch.object(sap_di_api, '_rows', return_value=lineas):
            respuesta = self.aprobar('22000')
            self.assertEqual(respuesta.status_code, 503, respuesta.content)
            self.assertIn('línea SAP única', json.loads(respuesta.content)['message'])
        saldo_peso_guia.guardar_identidad(self.citacion, self.ar, '6618', '800099', 3)
        # Verificar la consulta parametrizada y el constructor con productos repetidos.
        with patch.object(sap_di_api, '_rows', return_value=[lineas[1]]) as filas:
            self.consultar_saldo.side_effect = consulta_saldo_real
            datos = self.revision()['saldo_peso_guia_sap']
            self.assertEqual(datos['line_num'], 3)
            self.assertEqual(filas.call_args.args[1], [6618, '800099', 3])
            self.assertIn('T1."LineNum" = ?', filas.call_args.args[0])
        linea, _ = sap.find_matching_purchase_order_line({'DocumentLines': lineas}, {
            'item_code': '800099', 'line_num': 3, 'cantidad_disponible': 100,
        })
        self.assertEqual(linea['LineNum'], 3)
        self.assertEqual(sap._line_open_quantity({'RemainingOpenQuantity': 0, 'OpenQuantity': 50}), Decimal(0))

    def revision(self):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.PLANIFICACION_CITACION_REVISION_ASISTENTE(
                self.request(self.ar, 'get'), self.citacion.pk,
            )
        self.assertEqual(response.status_code, 200, response.content)
        return json.loads(response.content)

    def test_20_coma_5_mt_guarda_20500_kg_y_reabre_20_coma_5_mt(self):
        data = self.revision()
        self.assertTrue(data['es_flujo_recepcion_estanque_sbh'])
        self.assertEqual(data['peso_informado_guia_unidad'], 'kg')
        capturado = modal_en_chrome([{'data': data, 'entrada': '20,5'}])[0]
        self.assertEqual(capturado['etiqueta'], 'Peso informado de guía (MT) *')
        self.assertTrue(capturado['required'])
        self.assertEqual(capturado['inputmode'], 'decimal')
        self.assertEqual(Decimal(capturado['enviado']['peso_informado_guia']), Decimal('20500'))
        response = self.aprobar(capturado['enviado']['peso_informado_guia'])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Decimal(self.peso().DO_CVALOR), Decimal('20500'))
        reabierto = modal_en_chrome([{'data': self.revision()}])[0]
        self.assertEqual(reabierto['visible'], '20,5')
        self.assertEqual(Decimal(reabierto['enviado']['peso_informado_guia']), Decimal('20500'))
        self.assertEqual(Decimal(self.peso().DO_CVALOR), Decimal('20500'))

    def test_historico_solo_se_convierte_al_mostrar_y_no_se_reescribe(self):
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '16000', self.ar)
        before = self.peso()
        data = self.revision()
        self.assertEqual(data['peso_informado_guia'], '16000')
        visible = modal_en_chrome([{'data': data}])[0]
        self.assertEqual(visible['visible'], '16')
        self.assertEqual(visible['enviado']['peso_informado_guia'], '16000')
        after = self.peso()
        self.assertEqual((after.pk, after.DO_CVALOR), (before.pk, '16000'))

    def test_obligatoriedad_y_validacion_se_conservan(self):
        data = self.revision()
        casos = ['', '0', '-1', 'abc', 'NaN', 'Infinity']
        for entrada, resultado in zip(casos, modal_en_chrome([{'data': data, 'entrada': v} for v in casos])):
            with self.subTest(entrada=entrada):
                self.assertTrue(resultado['bloqueado'])
                self.assertIsNone(resultado['enviado'])
                response = self.aprobar(entrada)
                self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(self.citacion.dato_operacion_set.filter(CAMP_NID__CA_CCODIGO=views.CAMPO_PESO_INFORMADO_GUIA).exists())

    def test_otras_recepciones_conservan_sus_valores_y_unidades(self):
        data = self.revision()
        casos = []
        for unidad in ('kg', 'MT'):
            otro = dict(data, es_flujo_recepcion_estanque_sbh=False, peso_informado_guia_en_mt=False,
                        peso_informado_guia='20500', peso_informado_guia_unidad=unidad)
            casos.append({'data': otro, 'entrada': '20,5'})
        for unidad, resultado in zip(('kg', 'MT'), modal_en_chrome(casos)):
            with self.subTest(unidad=unidad):
                self.assertEqual(resultado['visible'], '20500')
                self.assertEqual(resultado['enviado']['peso_informado_guia'], '20,5')
                self.assertTrue(resultado['required'])
                self.assertIn('(' + unidad + ')', resultado['etiqueta'])
        self.citacion.EP_NID_id = 1
        self.assertFalse(views.es_flujo_recepcion_estanque_sbh(self.citacion))
        self.assertEqual(views.unidad_peso_guia_revision_recepcion(self.citacion), '')

    def test_sap_recibe_unidad_de_linea_y_ajuste_usa_total_declarado(self):
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '20500', self.ar)
        fixture = fixture_sap.DraftRecepcionEstanqueSbhUdfTests()
        fixture.setUp()
        for unidad, cantidad, final, lotes in (
            ('MT', Decimal('20.5'), Decimal('20'), ('10', '10.5')),
            ('KG', Decimal('20500'), Decimal('20000'), ('10000', '10500')),
        ):
            with self.subTest(unidad=unidad), fixture._mocks():
                fixture.linea.update(UoMCode=unidad, OpenQuantity=100000, Quantity=100000)
                with patch.object(sap, '_dato_valor', side_effect=lambda _c, code: self.peso().DO_CVALOR if code == sap.CAMPO_PESO_INFORMADO_GUIA else ''):
                    preview = sap.build_goods_receipt_draft_preview_from_peso_guia(self.citacion)
                    self.assertEqual(preview['errors'], [], preview)
                    self.assertEqual(Decimal(str(preview['payload']['DocumentLines'][0]['Quantity'])), cantidad)
                    with patch.object(sap, '_save_guide_send_log'):
                        result = sap.send_goods_receipt_draft_from_peso_guia_to_sap(self.citacion, self.ar)
                    self.assertTrue(result['success'], result)
                payload = copy.deepcopy(fixture.client.post_draft.call_args.args[0])
                self.assertEqual(Decimal(str(payload['DocumentLines'][0]['Quantity'])), cantidad)
                registro = SimpleNamespace(preparacion={'borrador_payload': payload},
                                           payload={'DocumentLines': [{'Quantity': str(final)}]})
                detalle = {'unidad': unidad, 'grupos': [{'filas': [{'cantidad': v} for v in lotes]}]}
                original = copy.deepcopy(detalle)
                # Una edicion posterior o el peso final no sustituyen el POST original del borrador.
                with patch.object(views, 'obtener_peso_informado_guia', return_value='99999'):
                    ajuste = ingreso_sap_sbh._ajuste_lotes_cierre(self.citacion, registro, detalle, final, unidad)
                self.assertEqual(Decimal(ajuste['peso_original']), cantidad)
                self.assertEqual(Decimal(ajuste['diferencia']), sum(Decimal(lote) for lote in lotes) - final)
                self.assertEqual(Decimal(ajuste['diferencia_borrador']), final - cantidad)
                self.assertEqual(Decimal(ajuste['total_ajustado']), final)
                self.assertEqual(detalle, original)
