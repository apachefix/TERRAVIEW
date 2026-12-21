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

from apps.home import views
from apps.home.services import ingreso_sap_sbh
from apps.home.tests import test_transferencia_sbh_peso_revision as fixture_revision
from apps.home.tests import test_sap_recepcion_estanque_sbh_udf as fixture_sap
from apps.integrations.sap_b1 import sap_recepcion as sap

ROOT = Path(__file__).resolve().parents[3]


def modal_en_chrome(casos):
    source = Path(os.environ.get('SBH_PESO_TEMPLATE', ROOT / 'apps/templates/home/PLANIFICACION/pla_listone.html')).read_text(encoding='utf-8')
    funciones = '\n'.join(re.search(r'    function ' + nombre + r'\([^\n]*\) \{.*?\n    \}', source, re.S).group()
                          for nombre in ('renderRevisionValidacion', 'renderRevisionRutaTransportistaCampo', 'aprobarRevisionAsistente', 'actualizarEstadoAprobacionRevision',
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
$.ajax = data => {enviado=data.data;};
const results=[];
for (const caso of CASOS) {
    enviado=null; aviso=null;
    revisionRequierePesoInformadoGuia=!!caso.data.requiere_peso_informado_guia;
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
        enviado, aviso, bloqueado, contenedorError: $('#revision_numero_contenedor_error').text(),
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

    def test_sap_recibe_unidad_de_linea_y_ajuste_usa_cantidad_original(self):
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
                self.assertEqual(Decimal(ajuste['diferencia']), final - cantidad)
                self.assertEqual(Decimal(ajuste['total_ajustado']), final)
                self.assertEqual(detalle, original)
