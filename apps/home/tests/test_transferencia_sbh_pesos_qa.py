"""Solicitud sintética 469, guía 53: pesos QA separados de Romana, sin SAP real."""
import hashlib
import base64
import json
import os
import runpy
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from unittest import skipUnless
from zoneinfo import ZoneInfo

from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase, override_settings
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from apps.home import sap_transferencia_sbh as sap, transferencia_sbh as flujo
from apps.home import transferencia_sbh_views as http, views
from apps.home.models import CAMION_PATIO, DATO_OPERACION, OPERACION_PLANTA_LOG
from apps.home.tests import test_transferencia_sbh_v2 as fixture
from apps.integrations.sap_b1.sap_recepcion import get_exit_weight_from_citation


@override_settings(QA_PESAJE=True, QA_PESAJE_SBH=True, SAP_RECEPCION_PREVIEW_ENABLED=True,
                   BODEGA_VIRTUAL_PROSESA='Z_DESCAR')
class PesosQaTransferenciaTests(TestCase):
    setUpTestData = classmethod(fixture.TransferenciaV2Tests.setUpTestData.__func__)
    log = fixture.TransferenciaV2Tests.log

    def setUp(self):
        validar_ticket = views._ticket_pesaje_obligatorio_guardado
        fixture.TransferenciaV2Tests.setUp(self)
        self.enterContext(patch.object(sap, 'get_exit_weight_from_citation', get_exit_weight_from_citation))
        self.enterContext(patch.object(views, '_ticket_pesaje_obligatorio_guardado', validar_ticket))
        self.enterContext(patch.object(views, 'obtener_paso_activo_operacion',
            return_value=('Autorizar Salida', ['ASISTENTE RECEPCION'], {'Pesaje Entrada', 'Pesaje Salida'})))
        self.enterContext(patch.object(views, 'Verificar_empresa', return_value=2))
        self.ahora = datetime(2026, 12, 14, 14, 30, tzinfo=ZoneInfo('America/Santiago'))
        self.enterContext(patch.object(views.timezone, 'now', return_value=self.ahora))
        self.temp = self.enterContext(TemporaryDirectory())
        self.local = Path(self.temp)
        self.enterContext(patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', str(self.local)))
        self.enterContext(patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(self.local)))
        self.camion = CAMION_PATIO.objects.get(CI_NID=self.citacion)
        self.camion.CPA_CPATENTE = 'KZPH87'
        self.camion.save(update_fields=['CPA_CPATENTE'])
        self.assertNotEqual(self.citacion.pk, 39833)
        self.snapshot = fixture.guia()
        self.snapshot['folio'] = '53'
        self.snapshot['lines'][0].update(quantity='25', batch_quantity='25',
            batches=[{'batch_number': 'LOTE-SINTETICO', 'quantity': '25'}])
        flujo.guardar_dato(self.citacion, self.ar, flujo.CAMPO_GUIA, self.snapshot)
        self.enterContext(patch.object(sap, 'consultar_guia', return_value=self.snapshot))
        self.detalle.CDO_CESTANQUE_DESTINO = 'TK11'
        self.detalle.save()
        self.archivos = []
        for tipo, peso in (('ENT', 44390), ('SAL', 28910)):
            self.ticket(tipo, peso)
        for paso in ('Pesaje Entrada', 'Pesaje Salida'):
            OPERACION_PLANTA_LOG.objects.create(CI_NID=self.citacion, EP_NID=self.empresa,
                PL_NID=self.citacion.PL_NID, US_NID=self.ar, OPL_CPASO=paso,
                OPL_CPERFIL_RESPONSABLE='OPERADOR ROMANA', OPL_CESTADO='COMPLETADO')
        solicitud = sap.build_documento(self.citacion, 'solicitud')
        self.assertTrue(solicitud['ready_for_post'], solicitud)
        self.log('solicitud', payload=solicitud['payload'], docentry=469, docnum=17)
        self.originales = self.huella_tickets()
        self.client_sap = self.enterContext(patch.object(sap, 'SapServiceLayerClient')).return_value

    def ticket(self, tipo, peso):
        carpeta = self.local / f'citacion_{self.citacion.pk}'
        carpeta.mkdir(exist_ok=True)
        hora = '09_16' if tipo == 'ENT' else '13_37'
        ruta = carpeta / f'COM_{tipo}_KZPH87_26_12_14_{hora}.pdf'
        lineas = ['Patente: KZPH87', 'Folio Nro: 355604',
                  '14-12-2026 09:16 44.390 PJE/AUTO']
        if tipo == 'SAL':
            lineas += ['14-12-2026 13:37 15.480 PJE/AUTO', 'Peso Neto 28.910']
        with PdfWriter() as writer:
            pagina = writer.add_blank_page(width=600, height=800)
            fuente = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
            pagina[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):
                DictionaryObject({NameObject('/F1'): fuente})})
            stream = DecodedStreamObject()
            stream.set_data(('BT /F1 12 Tf 50 700 Td ' +
                ' 0 -20 Td '.join(f'({l}) Tj' for l in lineas) + ' ET').encode('ascii'))
            pagina[NameObject('/Contents')] = writer._add_object(stream)
            writer.write(ruta)
        leido = views._extraer_datos_ticket_pesaje(str(ruta), tipo)
        self.assertEqual(leido['peso_neto'], peso)
        metadata = views._metadata_ticket_pesaje(self.citacion,
            'Pesaje Entrada' if tipo == 'ENT' else 'Pesaje Salida', tipo, 'KZPH87',
            str(ruta), leido, self.ar)
        metadata['patente_pdf'] = 'KZPH87'
        dato = flujo.guardar_dato(self.citacion, self.ar, f'OP_TICKET_PESAJE_{tipo}', metadata)
        dato.DO_NPESO = peso
        dato.save(update_fields=['DO_NPESO'])
        self.archivos.append(ruta)

    def huella_tickets(self):
        return (list(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO__in=['OP_TICKET_PESAJE_ENT', 'OP_TICKET_PESAJE_SAL']).order_by('pk').values()),
            [hashlib.sha256(p.read_bytes()).hexdigest() for p in self.archivos],
            list(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion,
                OPL_CPASO__in=['Pesaje Entrada', 'Pesaje Salida']).order_by('pk').values()))

    def guardar(self, entrada='', salida='25', usuario=None, **extra):
        request = RequestFactory().post('/', {'_empresa_id': '2', 'peso_entrada_qa_mt': entrada,
            'peso_salida_qa_mt': salida, **extra})
        request.user = usuario or self.ar
        return http.documento(request, self.citacion.pk, 'final', 'peso-qa')

    def panel(self, usuario=None):
        return render_to_string('home/CITACION/_transferencia_sbh_final.html', {
            'citacion': self.citacion, 'transferencia_sbh_v2': True,
            'transferencia_sbh_solicitud': sap.estado(self.citacion, 'solicitud'),
            'transferencia_sbh_final': sap.estado(self.citacion, 'final'),
            'transferencia_sbh_puede_final': True, 'transferencia_sbh_preview_enabled': True,
            'transferencia_sbh_editar_pesos_qa': sap.puede_editar_pesos_qa(self.citacion, usuario or self.ar),
            'transferencia_sbh_peso': sap.resumen_peso_final(self.citacion),
        })

    def test_origen_neto_sal_28910_no_se_resta_entrada_44390(self):
        resumen = sap.resumen_peso_final(self.citacion)
        self.assertEqual(resumen['base_calculo'], 'NETO_SAL')
        self.assertEqual(resumen['peso_utilizado_sap_kg'], '28910')
        self.assertTrue(resumen['excede_solicitud'])
        self.assertEqual([p['peso_original_mt'] for p in resumen['pesajes']], ['44.39', '28.91'])
        preview = sap.build_documento(self.citacion, 'final')
        self.assertFalse(preview['ready_for_post'])
        self.assertIn('25.0 MT', ' '.join(preview['errors']))
        self.assertIn('28.91 MT', ' '.join(preview['errors']))

    def test_ajuste_neto_25_coincide_pantalla_preview_y_post_sap(self):
        self.assertEqual(self.guardar(entrada='40,500', salida='25,000').status_code, 200)
        self.assertEqual(self.huella_tickets(), self.originales)
        self.assertFalse(sap.estado(self.citacion, 'final')['created'])
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion,
            OPL_CPASO='Autorizar Salida').exists())
        self.client_sap.post_stock_transfer.assert_not_called()
        resumen = sap.resumen_peso_final(self.citacion)
        self.assertEqual(Decimal(resumen['cantidad_transferida_mt']), Decimal('25'))
        self.assertIn('25.000 MT', self.panel())
        preview = sap.build_documento(self.citacion, 'final')
        self.assertTrue(preview['ready_for_post'], preview)
        linea = preview['payload']['StockTransferLines'][0]
        self.assertEqual((linea['Quantity'], linea['BaseEntry'], linea['WarehouseCode']), (25, 469, 'TK11'))
        self.assertEqual(preview['payload']['FromWarehouse'], 'Z_DESCAR')
        self.client_sap.post_stock_transfer.return_value = {'status_code': 201,
            'data': {'DocEntry': 600, 'DocNum': 601}}
        with patch.object(sap, '_transaccion_abierta', return_value=False):
            enviado = sap.enviar_documento(self.citacion, self.ar, 'final')
        self.assertTrue(enviado['success'], enviado)
        self.client_sap.post_stock_transfer.assert_called_once_with(preview['payload'])
        self.assertEqual(self.huella_tickets(), self.originales)
        fuente = sap.estado(self.citacion, 'final')['source']
        self.assertEqual(fuente['peso_utilizado_sap_kg'], '25000.000')
        self.assertEqual(fuente['usuario_modificacion'], self.ar.pk)
        self.assertTrue(fuente['fecha_modificacion'])

    def test_sobre_limite_no_se_guarda_ni_envia(self):
        respuesta = self.guardar(salida='26')
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('25.0 MT', json.loads(respuesta.content)['message'])
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=sap.CAMPO_PESO_QA_FINAL).exists())
        self.client_sap.post_stock_transfer.assert_not_called()
        self.assertEqual(self.huella_tickets(), self.originales)

    def test_vacios_restauran_originales_y_bloquean_limite_sap(self):
        self.assertEqual(self.guardar().status_code, 200)
        respuesta = self.guardar(entrada='', salida='')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        resumen = json.loads(respuesta.content)['peso']
        self.assertEqual(resumen['peso_utilizado_sap_kg'], '28910')
        self.assertTrue(resumen['excede_solicitud'])
        self.assertTrue(all(p['peso_qa_mt'] == '' for p in resumen['pesajes']))
        self.assertFalse(sap.build_documento(self.citacion, 'final')['ready_for_post'])
        self.assertEqual(self.huella_tickets(), self.originales)

    def test_qa_false_no_muestra_controles_rechaza_post_e_ignora_ajuste(self):
        self.assertEqual(self.guardar().status_code, 200)
        with override_settings(QA_PESAJE=False):
            self.assertNotIn('>Editar pesos QA<', self.panel())
            self.assertNotIn('name="peso_salida_qa_mt"', self.panel())
            self.assertEqual(self.guardar().status_code, 403)
            with self.assertRaises(PermissionError):
                sap.guardar_peso_qa_final(self.citacion, self.ar, '25000')
            self.assertEqual(sap.resumen_peso_final(self.citacion)['peso_utilizado_sap_kg'], '28910')
            self.assertFalse(sap.build_documento(self.citacion, 'final')['ready_for_post'])

    def test_arranque_respeta_qa_pesaje_del_entorno_y_false_por_defecto(self):
        for valor in (None, 'False', 'True'):
            with self.subTest(valor=valor), patch.dict(os.environ):
                os.environ.pop('QA_PESAJE', None)
                if valor is not None:
                    os.environ['QA_PESAJE'] = valor
                config = runpy.run_path(str(Path(__file__).resolve().parents[3] / 'core/settings_development.py'))
                with override_settings(QA_PESAJE=config['QA_PESAJE']):
                    self.assertEqual(self.guardar().status_code, 200 if valor == 'True' else 403)

    def test_flag_sbh_destino_y_parametros_no_habilitan_excepcion(self):
        with override_settings(QA_PESAJE_SBH=False):
            self.assertEqual(self.guardar().status_code, 403)
        with patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'PROD', 'SAP_SBH_COMPANY_DB': 'SBO_SBH_USD'}):
            self.assertEqual(self.guardar().status_code, 403)
        with override_settings(QA_PESAJE=False):
            for extra in ({'QA_PESAJE': 'true'}, {'quantity': '25'}, {'peso_sap_qa_kg': '25000'}):
                self.assertNotEqual(self.guardar(**extra).status_code, 200)

    def test_solo_ar_y_solo_autorizar_salida(self):
        self.assertNotIn('>Editar pesos QA<', self.panel(self.cd))
        self.assertEqual(self.guardar(usuario=self.cd).status_code, 403)
        with self.assertRaises(PermissionError):
            sap.guardar_peso_qa_final(self.citacion, self.cd, '25000')
        with patch.object(views, 'obtener_paso_activo_operacion', return_value=('Pesaje Salida', [], set())):
            self.assertNotIn('>Editar pesos QA<', self.panel())
            self.assertEqual(self.guardar().status_code, 409)

    def test_intento_confirmado_o_incierto_bloquea_edicion_y_conserva_peso(self):
        self.assertEqual(self.guardar().status_code, 200)
        source = sap.resumen_peso_final(self.citacion)
        for estado in ('CONFIRMADO', 'ENVIANDO', 'INCIERTO', 'PENDIENTE_CONCILIACION'):
            with self.subTest(estado=estado):
                log = self.log('final', estado=estado, docentry=600 if estado == 'CONFIRMADO' else None)
                audit = json.loads(log.OPL_COBSERVACION)
                audit['source'] = source
                log.OPL_COBSERVACION = json.dumps(audit)
                log.save(update_fields=['OPL_COBSERVACION'])
                self.assertNotIn('>Editar pesos QA<', self.panel())
                self.assertEqual(self.guardar(salida='24').status_code, 409)
                with override_settings(QA_PESAJE=False):
                    self.assertEqual(sap.resumen_peso_final(self.citacion)['cantidad_transferida_mt'], '25')
                log.delete()

    def test_ajuste_vacio_independiente_y_datos_invalidos(self):
        respuesta = self.guardar(entrada='', salida='25')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        pesos = json.loads(respuesta.content)['peso']['pesajes']
        self.assertEqual(pesos[0]['peso_efectivo_mt'], '44.39')
        for valor in ('0', '-1', 'NaN', 'Infinity', 'texto', '0.0001', '1001'):
            with self.subTest(valor=valor):
                self.assertEqual(self.guardar(salida=valor).status_code, 409)
        self.assertEqual(self.huella_tickets(), self.originales)

    def test_no_depende_del_preview_sap_y_rechaza_ajuste_desactualizado(self):
        with override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False):
            self.assertEqual(self.guardar().status_code, 200)
            self.assertIn('>Editar pesos QA<', self.panel())
        dato = views._dato_ticket_pesaje(self.citacion, 'Pesaje Entrada')
        meta = json.loads(dato.DO_CVALOR)
        meta['folio'] = 'OTRO'
        dato.DO_CVALOR = json.dumps(meta)
        dato.save(update_fields=['DO_CVALOR'])
        self.assertTrue(sap.resumen_peso_final(self.citacion)['ajuste_desactualizado'])
        self.assertFalse(sap.build_documento(self.citacion, 'final')['ready_for_post'])

    @skipUnless(os.environ.get('TV_TRANSFERENCIA_PESOS_BROWSER') == '1' and os.environ.get('CHROMEDRIVER'),
                'Recorrido Chrome separado con controlador local y red solo loopback')
    def test_chrome_edita_mt_y_envia_ambos_campos_sin_crear_transferencia(self):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        options = webdriver.ChromeOptions()
        for arg in ('--headless=new', '--window-size=1300,1000', '--disable-gpu',
                    '--no-sandbox', '--disable-background-networking', '--no-first-run',
                    '--proxy-server=http://127.0.0.1:9'):
            options.add_argument(arg)
        service = Service(os.environ['CHROMEDRIVER'], service_args=['--disable-build-check'])
        self.addCleanup(service.stop)
        driver = webdriver.Chrome(service=service, options=options)
        self.addCleanup(driver.quit)
        # Página aislada; intercepta fetch. Ningún request sale del navegador.
        stub = '''<script>window.fetch=async(url,options)=>{
            window.peticionQA={url,datos:Object.fromEntries(options.body)};
            return {ok:false,json:async()=>({success:false,message:'Respuesta sintética de prueba'})};
        };</script>'''
        html = '<meta charset="utf-8"><style>[hidden]{display:none!important}</style>' + stub + self.panel()
        driver.get('data:text/html;base64,' + base64.b64encode(html.encode()).decode())
        boton = driver.find_element(By.CLASS_NAME, 'transferencia-sbh-editar-pesos')
        self.assertEqual(boton.text, 'Editar pesos QA')
        self.assertFalse(driver.find_element(By.ID, 'transferencia-sbh-editor-qa').is_displayed())
        boton.click()
        self.assertTrue(driver.find_element(By.ID, 'transferencia-sbh-editor-qa').is_displayed())
        driver.find_element(By.ID, 'transferencia-sbh-qa-entrada').send_keys('40,500')
        driver.find_element(By.ID, 'transferencia-sbh-qa-salida').send_keys('25,000')
        driver.find_element(By.CLASS_NAME, 'transferencia-sbh-guardar-peso').click()
        peticion = WebDriverWait(driver, 5).until(lambda d: d.execute_script('return window.peticionQA'))
        self.assertEqual(peticion['datos'], {'_empresa_id': '2',
            'peso_entrada_qa_mt': '40,500', 'peso_salida_qa_mt': '25,000'})
        self.assertTrue(peticion['url'].endswith('/final/peso-qa/'))
        self.assertEqual(self.huella_tickets(), self.originales)
        self.client_sap.post_stock_transfer.assert_not_called()
