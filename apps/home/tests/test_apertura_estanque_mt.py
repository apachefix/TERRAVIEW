import copy
import json
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.home import apertura_lote_views as web
from apps.home.models import DATO_OPERACION
from apps.home.services import apertura_lote as apertura
from apps.home.tests import test_apertura_lote_registro as fixture


class AperturaEstanqueMtTests(TestCase):
    setUpTestData = classmethod(fixture.AperturaLoteRegistroTests.setUpTestData.__func__)
    setUp = fixture.AperturaLoteRegistroTests.setUp
    crear_citacion = fixture.AperturaLoteRegistroTests.crear_citacion
    request = fixture.AperturaLoteRegistroTests.request
    detalle = fixture.AperturaLoteRegistroTests.detalle

    def datos(self):
        datos = self.detalle()
        datos.pop('unidad', None)
        datos['grupos'] = datos['grupos'][:1]
        for fila, cantidad in zip(datos['grupos'][0]['filas'], ('10', '12')):
            fila['cantidad'] = cantidad
        return {**datos, 'accion': 'guardar'}

    def contexto(self):
        with patch.object(web, 'render', side_effect=lambda request, template, contexto: contexto):
            return self.request(metodo='get')

    def historico(self, unidad='KG', cantidad='10000'):
        self.assertEqual(self.request(self.datos()).status_code, 200)
        registro = DATO_OPERACION.objects.get(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=apertura.CAMPO_APERTURA)
        datos = json.loads(registro.DO_CVALOR)
        datos['grupos'][0]['filas'] = datos['grupos'][0]['filas'][:1]
        datos['grupos'][0]['filas'][0]['cantidad'] = cantidad
        if unidad is None:
            datos.pop('unidad')
        else:
            datos['unidad'] = unidad
        registro.DO_CVALOR = json.dumps(datos)
        registro.save(update_fields=['DO_CVALOR'])
        return datos, registro

    def test_nuevo_sin_unidad_suma_22_y_calcula_lotes_10_y_12_mt(self):
        respuesta = self.request(self.datos())
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        guardado = apertura.cargar(self.citacion)
        self.assertEqual(guardado['unidad'], 'MT')
        analisis = apertura.analizar_detalle(guardado)
        self.assertEqual(analisis['unidad'], 'MT')
        self.assertEqual(Decimal(analisis['total']), Decimal('22'))
        self.assertEqual(Decimal(analisis['grupos'][0]['subtotal']), Decimal('22'))
        filas = guardado['grupos'][0]['filas']
        self.assertEqual(apertura.cantidades_en_unidad_sap(filas, guardado['unidad'], 'MT'), [Decimal('10'), Decimal('12')])
        self.assertEqual(apertura.cantidades_en_unidad_sap(filas, guardado['unidad'], 'KG'), [Decimal('10000'), Decimal('12000')])
        asignaciones = [dict(fila_id=f['id'], batch_number='LOTE-' + str(i), cantidad=f['cantidad']) for i, f in enumerate(filas)]
        self.assertEqual(apertura.validar_asignaciones(guardado, asignaciones, '22'), Decimal('22'))

    def test_nuevo_se_guarda_mt_aunque_linea_sap_kg_y_servicio_sin_argumento_unidad(self):
        with patch.object(web, 'unidad_pedido', return_value={'unidad': 'KG'}):
            contexto = self.contexto()
            self.assertEqual(contexto['unidad_sap'], 'KG')
            self.assertEqual(contexto['detalle']['unidad'], 'MT')
            self.assertTrue(contexto['unidad_fija_mt'])
        guardado = apertura.guardar(self.citacion, self.actor, self.datos())
        self.assertEqual(guardado['unidad'], 'MT')
        self.assertNotContains(self.request(metodo='get'), 'id="unidad-captura"')

    def test_declarar_kg_o_unidad_invalida_no_se_guarda_como_mt(self):
        for unidad in ('KG', 'kg', 'Kilogramos', 'UNIDAD_INVALIDA'):
            with self.subTest(unidad=unidad):
                respuesta = self.request({**self.datos(), 'unidad': unidad})
                self.assertEqual(respuesta.status_code, 400)
                self.assertEqual(apertura.cargar(self.citacion)['version'], 0)
        with self.assertRaises(ValidationError):
            apertura.guardar(self.citacion, self.actor, {**self.datos(), 'unidad': 'MT'}, 'KG')
        self.catalogo.assert_not_called()

    def test_historico_10000_kg_muestra_10_mt_guarda_convertido_y_no_reconvierte(self):
        anterior, registro = self.historico()
        contexto = self.contexto()
        convertido = contexto['detalle']
        self.assertEqual(convertido['unidad'], 'MT')
        self.assertEqual(Decimal(convertido['grupos'][0]['filas'][0]['cantidad']), Decimal('10'))
        self.assertEqual(apertura.cargar(self.citacion), anterior)
        self.assertEqual(self.request({**convertido, 'accion': 'guardar'}).status_code, 200)
        guardado = apertura.cargar(self.citacion)
        self.assertEqual(guardado['unidad'], 'MT')
        self.assertEqual(Decimal(guardado['grupos'][0]['filas'][0]['cantidad']), Decimal('10'))
        reabierto = self.contexto()['detalle']
        self.assertEqual(Decimal(reabierto['grupos'][0]['filas'][0]['cantidad']), Decimal('10'))
        self.assertEqual(self.request({**reabierto, 'accion': 'guardar'}).status_code, 200)
        self.assertEqual(Decimal(apertura.cargar(self.citacion)['grupos'][0]['filas'][0]['cantidad']), Decimal('10'))
        self.assertEqual(apertura.cantidades_en_unidad_sap(guardado['grupos'][0]['filas'], 'MT', 'MT'), [Decimal('10')])

    def test_historico_mt_no_se_divide_y_conversion_decimal_kg_es_exacta(self):
        anterior, registro = self.historico('MT')
        self.assertEqual(self.contexto()['detalle']['grupos'][0]['filas'][0]['cantidad'], '10000')
        anterior['unidad'] = 'KG'
        anterior['grupos'][0]['filas'][0]['cantidad'] = '10000.125'
        copia = copy.deepcopy(anterior)
        convertido = apertura.detalle_para_captura(self.citacion, anterior)
        self.assertEqual(convertido['grupos'][0]['filas'][0]['cantidad'], '10.000125')
        self.assertEqual(anterior, copia)

    def test_historico_sin_unidad_no_asume_no_convierte_ni_permite_sobrescribir(self):
        for unidad in (None, ''):
            with self.subTest(unidad=unidad):
                if apertura.cargar(self.citacion)['version']:
                    DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=apertura.CAMPO_APERTURA).delete()
                anterior, registro = self.historico(unidad)
                contexto = self.contexto()
                self.assertTrue(contexto['unidad_sin_confirmar'])
                self.assertEqual(contexto['detalle']['unidad'], '')
                self.assertEqual(contexto['detalle']['grupos'][0]['filas'][0]['cantidad'], '10000')
                for version in (0, anterior['version']):
                    respuesta = self.request({**contexto['detalle'], 'unidad': 'MT', 'version': version, 'accion': 'guardar'})
                    self.assertEqual(respuesta.status_code, 400)
                self.assertEqual(apertura.cargar(self.citacion), anterior)
                with self.assertRaises(ValueError):
                    apertura.cantidades_en_unidad_sap(anterior['grupos'][0]['filas'], anterior.get('unidad'), 'MT')

    def test_conversion_equivalente_conserva_lotes_confirmados(self):
        anterior, registro = self.historico()
        anterior['grupos'][0]['lotes_sap'] = ['LOTE-HISTORICO']
        registro.DO_CVALOR = json.dumps(anterior)
        registro.save(update_fields=['DO_CVALOR'])
        convertido = self.contexto()['detalle']
        respuesta = self.request({**convertido, 'accion': 'guardar'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        guardado = apertura.cargar(self.citacion)
        self.assertEqual(guardado['grupos'][0]['lotes_sap'], ['LOTE-HISTORICO'])
        self.assertEqual(guardado['grupos'][0]['filas'][0]['cantidad'], '10')

    def test_otros_flujos_conservan_selector_y_guardado_kg(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_BODEGA_EXTERNA'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        self.citacion.refresh_from_db()
        self.assertFalse(apertura.captura_en_mt(self.citacion))
        self.assertContains(self.request(metodo='get'), 'id="unidad-captura"')
        datos = {**self.datos(), 'unidad': 'KG'}
        self.assertEqual(self.request(datos).status_code, 200)
        self.assertEqual(apertura.cargar(self.citacion)['unidad'], 'KG')
        self.citacion.EP_NID_id = 1
        self.assertFalse(apertura.captura_en_mt(self.citacion))

    def test_javascript_sin_selector_renderiza_mt_y_bloquea_historicos_desconocidos(self):
        import os
        import re
        import subprocess
        import tempfile
        from pathlib import Path
        root = Path(__file__).resolve().parents[3]
        js = Path(os.environ.get('APERTURA_MT_JS', root / 'apps/static/assets/js/apertura-lote.js')).resolve()
        datos = self.datos()
        datos['unidad'] = 'MT'
        desconocido = copy.deepcopy(datos)
        desconocido['unidad'] = ''
        desconocido['grupos'][0]['filas'] = desconocido['grupos'][0]['filas'][:1]
        desconocido['grupos'][0]['filas'][0]['cantidad'] = '10000'
        for detalle in (datos, desconocido):
            with self.subTest(unidad=detalle['unidad']), tempfile.TemporaryDirectory(prefix='apertura_mt_') as directory:
                page = Path(directory) / 'apertura.html'
                inicio = '<meta charset="utf-8"><pre id="result">PENDING</pre><form id="apertura-form" data-unidad-fija-mt="true" data-volver-url="about:blank" novalidate>'
                inicio += '<input name="csrfmiddlewaretoken" value="prueba"><input id="numero-guia" value="123"><div id="grupos-lote"></div><span id="total-general"></span><span class="unidad-cantidad"></span><span id="estado-guardado"></span>'
                inicio += '<button id="guardar-apertura" type="submit">Guardar</button>'
                inicio += ''.join('<button type="button" id="'+i+'"></button>' for i in ('agregar-lote', 'terminar-volver'))
                inicio += '</form><dialog id="volver-dialogo"></dialog>'
                inicio += ''.join('<button type="button" id="'+i+'"></button>' for i in ('guardar-volver', 'descartar-volver', 'cancelar-volver'))
                inicio += '<script id="apertura-detalle" type="application/json">'+json.dumps(detalle)+'</script>'
                inicio += '<script>window.onerror=(m)=>{document.getElementById("result").textContent="FAIL "+m;};window.enviado=null;window.fetch=async(url,opts)=>{window.enviado=JSON.parse(opts.body);return {ok:true,json:async()=>({detalle:window.enviado,message:"Guardado"})};};</script>'
                inicio += '<script src="'+js.as_uri()+'"></script>'
                cierre = """<script>
const form=document.getElementById('apertura-form');
form.dispatchEvent(new Event('submit',{cancelable:true}));
setTimeout(()=>{if(document.getElementById('result').textContent.startsWith('FAIL'))return;
document.getElementById('result').textContent=JSON.stringify({
 total:document.getElementById('total-general').textContent,
 subtotales:Array.from(document.querySelectorAll('[id^="subtotal-"]')).map(n=>n.textContent),
 unidades:Array.from(document.querySelectorAll('.unidad-cantidad')).map(n=>n.textContent),
 encabezado:document.querySelector('th:nth-child(3)').textContent,
 readonly:document.querySelector('[data-campo="cantidad"]').readOnly,
 enviado:window.enviado});},20);
</script>"""
                page.write_text(inicio+cierre, encoding='utf-8')
                chrome = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe'
                resultado = subprocess.run([str(chrome), '--headless=new', '--disable-gpu', '--no-sandbox',
                    '--disable-background-networking', '--no-first-run', '--no-default-browser-check', '--allow-file-access-from-files',
                    '--virtual-time-budget=1000', '--user-data-dir='+str(Path(directory)/'profile'), '--dump-dom', page.as_uri()],
                    capture_output=True, text=True, encoding='utf-8', timeout=45)
                match = re.search(r'<pre id="result">(.*?)</pre>', resultado.stdout, re.S)
                self.assertIsNotNone(match, resultado.stderr)
                self.assertTrue(match.group(1).startswith('{'), match.group(1))
                vista = json.loads(match.group(1))
                if detalle['unidad']:
                    self.assertEqual(vista['total'], '22')
                    self.assertEqual(vista['subtotales'], ['22'])
                    self.assertEqual(vista['unidades'], ['MT'])
                    self.assertIn('(MT)', vista['encabezado'])
                    self.assertEqual(vista['enviado']['unidad'], 'MT')
                    self.assertEqual([f['cantidad'] for f in vista['enviado']['grupos'][0]['filas']], ['10', '12'])
                else:
                    self.assertEqual(vista['total'], '10000')
                    self.assertNotIn('(MT)', vista['encabezado'])
                    self.assertTrue(vista['readonly'])
                    self.assertIsNone(vista['enviado'])
