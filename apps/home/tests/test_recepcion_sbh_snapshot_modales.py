from pathlib import Path
import re
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.home import views


class RecepcionSbhSnapshotModalesTests(SimpleTestCase):
    def setUp(self):
        sap = patch('apps.home.sap_di_api.consultar_apertura_lote_resumen_sbh', return_value=None)
        sap.start()
        self.addCleanup(sap.stop)
        camion = patch.object(views.mp, 'camion_actual', return_value=None)
        camion.start()
        self.addCleanup(camion.stop)
        self.citacion = SimpleNamespace(
            EP_NID_id=2,
            CI_CTIPO='RECEPCION',
            PL_NID=None,
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH'),
            PRO_NID=SimpleNamespace(SN_CRAZONSOCIAL='Proveedor citación'),
        )
        self.detalle = {
            'origen': 'planificacion',
            'inf_24hrs': 'Sí',
            'codigo': 'ITEM01',
            'insumo': 'Aceite',
            'pedido': '450001',
            'proveedor_sap': 'Proveedor SAP',
            'proveedor_codigo': 'P001',
            'cantidad_disponible': '12500',
            'docentry': '77',
            'sap_opor_id': '88',
            'guia': 'GUIA-1',
            'cda': 'CDA-1',
            'di': 'DI-1',
            'bl': 'BL-1',
            'nave_naviera': 'NAVE-1',
            'booking': 'BOOK-1',
            'contenedor': 'CONT-1',
            'fecha_produccion': '2026-08-01',
            'fecha_vencimiento': '2027-09-02T00:00:00',
            'sui': 'SUI-1',
            'almacen_destino': 'CISTERNA',
            'estanque_destino': 'CISTER20',
            'observacion': 'Revisar sello',
        }
        self.datos_operacion = {
            'PLAN_CONTRATO_SAP': SimpleNamespace(DO_CVALOR='CON-99'),
            'PLAN_CODIGO_PROVEEDOR_SAP': SimpleNamespace(DO_CVALOR='P-SNAPSHOT'),
        }

    @patch('apps.home.views.obtener_contrato_sap_visible_por_pedido')
    def test_resumen_usa_solo_snapshot_y_mantiene_campos_separados(self, consultar_contrato):
        items = views.datos_operacionales_resumen_planificacion(
            self.citacion,
            self.detalle,
            self.datos_operacion,
        )
        datos = {item['label']: item['value'] for item in items}

        consultar_contrato.assert_not_called()
        self.assertEqual(datos['Contrato SAP'], 'CON-99')
        self.assertEqual(datos['Código proveedor SAP'], 'P001')
        self.assertEqual(datos['BL'], 'BL-1')
        self.assertEqual(datos['Contenedor'], 'CONT-1')
        self.assertEqual(datos['Almacén destino'], 'CISTERNA')
        self.assertEqual(datos['Estanque destino'], 'CISTER20')
        self.assertEqual(datos['Fecha producción'], '01/08/2026')
        self.assertEqual(datos['Fecha vencimiento'], '02/09/2027')

    def test_resumen_muestra_respuesta_guardada_y_apertura_consultada(self):
        for muestreo, apertura, esperado_muestreo, esperado_apertura in (
            (True, True, 'Sí', 'Sí'),
            (False, False, 'No', 'No'),
            (None, None, 'Sin información', 'No verificado'),
        ):
            with self.subTest(muestreo=muestreo, apertura=apertura):
                self.citacion.CI_BMUESTREO_PATIO = muestreo
                with patch('apps.home.sap_di_api.consultar_apertura_lote_resumen_sbh', return_value=apertura) as consultar:
                    items = views.datos_operacionales_resumen_planificacion(
                        self.citacion, self.detalle, self.datos_operacion,
                    )
                datos = {item['label']: item['value'] for item in items}
                self.assertEqual(datos['¿Requiere muestreo en patio de camiones?'], esperado_muestreo)
                self.assertEqual(datos['¿Requiere Apertura de Lote?'], esperado_apertura)
                consultar.assert_called_once_with('77', 'ITEM01', None, '450001')

    def test_resumen_no_inventa_apertura_si_sap_falla(self):
        with patch('apps.home.sap_di_api.consultar_apertura_lote_resumen_sbh', side_effect=RuntimeError('SAP no disponible')):
            items = views.datos_operacionales_resumen_planificacion(self.citacion, self.detalle)
        datos = {item['label']: item['value'] for item in items}
        self.assertEqual(datos['¿Requiere Apertura de Lote?'], 'No verificado')

    def test_estado_fisico_del_camion_actual_y_sin_escrituras(self):
        self.citacion.CI_BMUESTREO_PATIO = True
        self.assertEqual(views.datos_muestreo_patio_resumen(self.citacion), ('Sí', 'Pendiente de asociación'))
        camion = SimpleNamespace(pk=20, CPA_CPATENTE='QA-20')
        for toma, esperado in ((None, 'Pendiente de toma'),
                               (SimpleNamespace(inicio=None, termino=None), 'Pendiente de toma'),
                               (SimpleNamespace(inicio=True, termino=None), 'En curso'),
                               (SimpleNamespace(inicio=True, termino=True), 'Finalizada')):
            with self.subTest(estado=esperado), patch.object(views.mp, 'camion_actual', return_value=camion), \
                 patch.object(views.mp, 'toma_actual', return_value=toma) as leer_toma:
                self.assertEqual(views.datos_muestreo_patio_resumen(self.citacion), ('Sí', esperado))
                leer_toma.assert_called_once_with(self.citacion, camion)

    def test_piso_2_ignora_marca_residual_e_historicas_no_inventan_respuesta(self):
        for respuesta, esperado in ((True, 'No aplica'), (False, 'No aplica'), (None, 'No aplica')):
            self.citacion.CI_BMUESTREO_PATIO = respuesta
            self.citacion.SC_NID.SE_CCODIGO = views.SECUENCIA_RECEPCION_PROSESA_PISO_2
            self.assertEqual(views.datos_muestreo_patio_resumen(self.citacion), (esperado, esperado))
        self.citacion.SC_NID.SE_CCODIGO = 'RECEPCION_ESTANQUE_SBH'
        self.assertEqual(views.datos_muestreo_patio_resumen(self.citacion), ('Sin información', 'Sin información'))
        self.citacion.CI_BMUESTREO_PATIO = False
        self.assertEqual(views.datos_muestreo_patio_resumen(self.citacion), ('No', 'No aplica'))

    def test_toma_actual_filtra_camion_y_patente_actual_no_camion_anterior(self):
        camion = SimpleNamespace(pk=20, CPA_CPATENTE='qa-20')
        with patch.object(views.mp.MUESTREO_PATIO.objects, 'filter') as filtrar:
            filtrar.return_value.first.return_value = None
            self.assertIsNone(views.mp.toma_actual(self.citacion, camion))
            filtrar.assert_called_once_with(EP_NID_id=2, CI_NID=self.citacion, CPA_NID=camion, patente='QA20')

    def test_transferencia_no_agrega_indicadores_ni_consulta_sap(self):
        self.citacion.SC_NID.SE_CCODIGO = views.SECUENCIA_RECEPCION_TRANSFERENCIA_SBH
        with patch('apps.home.sap_di_api.consultar_apertura_lote_resumen_sbh') as consultar:
            items = views.datos_operacionales_resumen_planificacion(self.citacion, self.detalle)
        self.assertNotIn('Estado de la muestra en patio', [item['label'] for item in items])
        consultar.assert_not_called()

    def test_empresa_1_conserva_resumen_actual(self):
        self.citacion.EP_NID_id = 1
        with patch('apps.home.views.obtener_contrato_sap_visible_por_pedido', return_value='CONTRATO'), \
             patch('apps.home.sap_di_api.consultar_apertura_lote_resumen_sbh') as consultar:
            items = views.datos_operacionales_resumen_planificacion(self.citacion, self.detalle)
        labels = [item['label'] for item in items]
        self.assertIn('Pedido SAP', labels)
        self.assertNotIn('Estado de la muestra en patio', labels)
        self.assertNotIn('¿Requiere Apertura de Lote?', labels)
        consultar.assert_not_called()

    def test_renderizador_del_modal_conserva_indicadores_junto_a_pedido(self):
        chrome = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
        if not chrome.exists():
            self.skipTest('Chrome no disponible')
        template = Path('apps/templates/home/PLANIFICACION/pla_listone.html').read_text(encoding='utf-8')
        functions = template.split('    function citationSummaryReceptionItems(', 1)[1]
        functions = 'function citationSummaryReceptionItems(' + functions.split('    function renderContactoOperacionalResumen(', 1)[0]
        checks = """
        function escapeHtml(value) { return String(value); }
        const labels = ['Pedido SAP', '¿Requiere muestreo en patio de camiones?', 'Estado de la muestra en patio', '¿Requiere Apertura de Lote?', 'Proveedor SAP'];
        for (const value of [false, 'No', null, '', 'No aplica', 'Sin información', 'No verificado']) {
            const rows = citationSummaryReceptionItems([
                {label:'Pedido SAP', value:'10001093'}, {label:'Proveedor SAP', value:'Proveedor'},
                {label:labels[1], value:value}, {label:labels[2], value:value}, {label:labels[3], value:value}
            ]);
            if (JSON.stringify(rows.map(x=>x.label)) !== JSON.stringify(labels)) throw Error('Orden o duplicados');
            document.getElementById('modal').innerHTML = renderCitationSummarySection('Datos operacionales', rows);
            const rendered = document.getElementById('modal').innerText;
            if (!labels.every(label=>rendered.includes(label))) throw Error('Campo oculto');
            if (!rendered.includes(value === false ? 'No' : value || 'No verificado')) throw Error('Valor oculto');
            if (!rendered.includes('Consultado en SAP')) throw Error('Origen SAP oculto');
        }
        const missing = citationSummaryReceptionItems([{label:'Pedido SAP', value:'10001093'}]);
        if (missing.length !== 4 || missing[1].value !== 'Sin información' || missing[3].value !== 'No verificado') throw Error('Campos ausentes');
        document.getElementById('result').textContent='PASS';
        """
        with tempfile.TemporaryDirectory(prefix='summary_renderer_') as folder:
            page = Path(folder) / 'check.html'
            page.write_text('<meta charset="utf-8"><div id="modal"></div><pre id="result">PENDING</pre><script>' +
                            functions + '\ntry {' + checks + '} catch(e) {document.getElementById("result").textContent=e.stack;}</script>', encoding='utf-8')
            result = subprocess.run([str(chrome), '--headless=new', '--no-sandbox', '--disable-gpu',
                                     '--disable-software-rasterizer', '--in-process-gpu', '--disable-background-networking',
                                     '--no-first-run', '--no-default-browser-check', '--user-data-dir=' + str(Path(folder) / 'profile'),
                                     '--dump-dom', page.as_uri()], capture_output=True, text=True, encoding='utf-8', timeout=45)
        match = re.search(r'<pre id="result">(.*?)</pre>', result.stdout, re.S)
        self.assertIsNotNone(match, result.stderr[-1000:])
        self.assertEqual(match.group(1), 'PASS')

    def test_campos_vacios_muestran_sin_informacion(self):
        citacion_sin_proveedor = SimpleNamespace(
            **{**self.citacion.__dict__, 'PRO_NID': None}
        )
        snapshot = views.datos_snapshot_recepcion_sbh_presentacion(
            citacion_sin_proveedor,
            {},
            {},
        )

        self.assertTrue(snapshot)
        self.assertTrue(all(valor == 'Sin información' for valor in snapshot.values()))
        self.assertIn('Guía', snapshot)
        self.assertIn('CDA', snapshot)
        self.assertIn('DI', snapshot)
        self.assertIn('SUI', snapshot)

    def test_snapshot_esta_aislado_de_otras_empresas_y_despacho(self):
        terramar = SimpleNamespace(**{**self.citacion.__dict__, 'EP_NID_id': 1})
        despacho = SimpleNamespace(**{**self.citacion.__dict__, 'CI_CTIPO': 'DESPACHO'})

        self.assertIsNone(views.datos_snapshot_recepcion_sbh_presentacion(terramar, self.detalle))
        self.assertIsNone(views.datos_snapshot_recepcion_sbh_presentacion(despacho, self.detalle))

    def test_plantillas_muestran_snapshot_solo_en_recepcion_sbh(self):
        planificacion = Path(
            'apps/templates/home/PLANIFICACION/pla_listone.html'
        ).read_text(encoding='utf-8')
        operacion = Path(
            'apps/templates/home/CITACION/operacion_planta.html'
        ).read_text(encoding='utf-8')

        self.assertIn(
            "response.es_recepcion_sbh ? renderRevisionSection('Datos SAP / operacionales', response.datos_operacionales) : ''",
            planificacion,
        )
        self.assertIn('{% if snapshot_recepcion_sbh %}', operacion)
        self.assertIn('{% for etiqueta, valor in snapshot_recepcion_sbh.items %}', operacion)
