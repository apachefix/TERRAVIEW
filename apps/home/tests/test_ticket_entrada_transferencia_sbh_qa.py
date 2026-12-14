"""ENT 09:16 / ingreso 14:04: solo citaciones y PDFs sintéticos, sin SAP."""
import json
import os
import runpy
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings
from django.urls import reverse
from pypdf import PdfReader, PdfWriter

from apps.home import transferencia_sbh, views
from apps.home.models import OPERACION_PLANTA_LOG, SYSLOGGER
from apps.home.tests import test_ticket_pesaje_empresas as fixture


class TicketEntradaTransferenciaSbhQaTests(TestCase):
    setUpTestData = classmethod(fixture.HistoricosPorEmpresaTests.setUpTestData.__func__)
    ticket = fixture.HistoricosPorEmpresaTests.ticket

    def setUp(self):
        pasos_reales = views.obtener_pasos_operacion_citacion
        fixture.HistoricosPorEmpresaTests.setUp(self)
        # Reutiliza únicamente usuarios/permisos y carpetas de la fixture.
        # Selección, lectura PDF, confirmación, fechas y cierre son los reales.
        self.enterContext(patch.object(views, 'obtener_pasos_operacion_citacion', pasos_reales))
        zona = ZoneInfo('America/Santiago')
        self.pesaje = datetime(2026, 12, 14, 9, 16, tzinfo=zona)
        self.ingreso = datetime(2026, 12, 14, 14, 4, tzinfo=zona)
        self.ahora = datetime(2026, 12, 14, 14, 10, tzinfo=zona)
        self.enterContext(patch.object(views.timezone, 'now', return_value=self.ahora))
        self.camion = self.camiones[2]
        self.camion.CPA_CPATENTE = 'KZPH87'
        self.camion.CPA_FFECHALLEGADA = self.ingreso
        self.camion.save(update_fields=['CPA_CPATENTE', 'CPA_FFECHALLEGADA'])
        self.citacion = self.camion.CI_NID
        self.assertNotEqual(self.citacion.pk, 39833)
        self.citacion.CI_CNUMERODOCUMENTO = '53'
        self.citacion.save(update_fields=['CI_CNUMERODOCUMENTO'])
        secuencia = self.citacion.SC_NID
        secuencia.SE_CCODIGO = transferencia_sbh.SECUENCIA
        secuencia.SE_CNOMBRE = 'Recepción de Transferencia SBH'
        secuencia.save(update_fields=['SE_CCODIGO', 'SE_CNOMBRE'])
        views.guardar_dato_operacion_codigo(
            self.citacion, transferencia_sbh.CAMPO_GUIA,
            json.dumps({'version': 2, 'folio': '53'}), self.user,
        )
        SYSLOGGER.objects.create(
            EP_NID=self.camion.EP_NID, US_NID=self.user,
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(self.citacion.pk), LOG_FFECHAREGISTRO=self.ingreso,
        )
        self.assertTrue(transferencia_sbh.es_nuevo(self.citacion))
        self.assertEqual(pasos_reales(self.citacion)[0], 'RECEPCION TRANSFERENCIA SBH')
        self.assertEqual(views._hito_ingreso_ticket_entrada(self.citacion),
                         (self.ingreso, 'SYSLOGGER.AUTORIZA_INGRESO_PLANTA'))

    def configuracion(self, valor):
        """Ejecuta la configuración de arranque con un entorno controlado."""
        with patch.dict(os.environ):
            os.environ.pop('QA_PESAJE_SBH', None)
            if valor is not None:
                os.environ['QA_PESAJE_SBH'] = valor
            return runpy.run_path(str(Path(__file__).resolve().parents[3] /
                                      'core/settings_development.py'))

    def activar(self, valor='True'):
        self.enterContext(override_settings(QA_PESAJE_SBH=self.configuracion(valor)['QA_PESAJE_SBH']))

    def pdf(self, *, tipo='ENT', patente_pdf='KZPH87'):
        return fixture.escribir_ticket(self.shared, tipo, 'KZPH87', self.pesaje,
                                       '987212', patente_pdf=patente_pdf)

    def cerrar(self, empresa=2):
        ci = self.camiones[empresa].CI_NID
        return self.pestanas[empresa].post(
            reverse('operacion_planta_guardar_paso', args=[ci.pk]),
            {'paso': 'Pesaje Entrada', '_empresa_id': empresa},
        )

    def congelar(self):
        previo = self.ticket(2, 'Pesaje Entrada')
        self.assertEqual(previo.status_code, 200, previo.content)
        self.assertTrue(previo.json()['qa_pesaje'])
        resultado = self.ticket(2, 'Pesaje Entrada', previo.json()['preview_token'])
        self.assertEqual(resultado.status_code, 200, resultado.content)
        self.assertTrue(resultado.json()['guardado'])
        return resultado

    def test_configuracion_respeta_flag_explicito_y_es_false_por_defecto(self):
        for valor, esperado in ((None, False), ('False', False), ('0', False),
                                ('True', True), ('yes', True), ('1', True), (' ON ', True)):
            with self.subTest(valor=valor):
                config = self.configuracion(valor)
                self.assertIs(config['QA_PESAJE_SBH'], esperado)
                self.assertIs(config['QA_PESAJE_TERRAMAR'], False)

    def test_qa_busca_confirma_y_cierra_ent_anterior_al_ingreso(self):
        self.activar()
        archivo = self.pdf()
        self.assertEqual(archivo.name, 'COM_ENT_KZPH87_26_12_14_09_16.pdf')
        self.assertTrue(views._qa_sbh_tickets_sin_ventana(self.citacion))
        self.congelar()
        self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Entrada'))
        cierre = self.cerrar()
        self.assertEqual(cierre.status_code, 200, cierre.content)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO='Pesaje Entrada', OPL_CESTADO='COMPLETADO',
        ).count(), 1)
        dato = views._dato_ticket_pesaje(self.citacion, 'Pesaje Entrada')
        self.assertEqual(dato.DO_NPESO, 15000)
        metadata = views._leer_metadata_ticket_dato(dato)
        self.assertEqual(metadata['patente_pdf'], 'KZPH87')
        self.assertEqual(metadata['tipo_ticket'], 'ENT')
        self.assertEqual(views._timestamp_metadata_ticket(metadata).replace(tzinfo=None),
                         self.pesaje.replace(tzinfo=None))
        self.assertEqual(views._hito_ingreso_ticket_entrada(self.citacion)[0], self.ingreso)

    def test_qa_apagado_reproduce_rechazo_por_autorizacion_1404(self):
        self.activar('False')
        self.pdf()
        resultado = self.ticket(2, 'Pesaje Entrada')
        self.assertEqual(resultado.status_code, 404, resultado.content)
        self.assertFalse(resultado.json()['qa_pesaje'])
        for texto in ('Rechazado por fecha', '09:16', '14:04', 'autorización de ingreso a planta'):
            self.assertIn(texto, resultado.json()['msg'])
        self.assertEqual(self.cerrar().status_code, 400)

    def test_desactivar_qa_revalida_confirmacion_y_cierre(self):
        self.activar()
        self.pdf()
        previo = self.ticket(2, 'Pesaje Entrada').json()
        with override_settings(QA_PESAJE_SBH=False):
            respuesta = self.ticket(2, 'Pesaje Entrada', previo['preview_token'])
            self.assertEqual(respuesta.status_code, 404, respuesta.content)
            self.assertIsNone(views._dato_ticket_pesaje(self.citacion, 'Pesaje Entrada'))
        self.congelar()
        with override_settings(QA_PESAJE_SBH=False):
            cierre = self.cerrar()
            self.assertEqual(cierre.status_code, 400, cierre.content)
            self.assertIn('Rechazado por fecha', cierre.json()['message'])
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO='Pesaje Entrada',
        ).exists())

    def test_sbh_produccion_no_aplica_excepcion_aunque_flag_este_activo(self):
        self.activar()
        self.pdf()
        with patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'PROD',
                                     'SAP_SBH_COMPANY_DB': 'SBO_SBH_USD'}):
            self.assertFalse(views._qa_sbh_tickets_sin_ventana(self.citacion))
            resultado = self.ticket(2, 'Pesaje Entrada')
            self.assertEqual(resultado.status_code, 404, resultado.content)
            self.assertIn('Rechazado por fecha', resultado.json()['msg'])

    def test_terramar_conserva_rechazo_temporal(self):
        self.activar()
        self.enterContext(override_settings(QA_PESAJE_TERRAMAR=False))
        camion = self.camiones[1]
        SYSLOGGER.objects.create(
            EP_NID=camion.EP_NID, US_NID=self.user,
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(camion.CI_NID_id), LOG_FFECHAREGISTRO=self.ingreso,
        )
        fixture.escribir_ticket(self.shared, 'ENT', camion.CPA_CPATENTE, self.pesaje, '987112')
        resultado = self.ticket(1, 'Pesaje Entrada')
        self.assertEqual(resultado.status_code, 404, resultado.content)
        self.assertFalse(resultado.json()['qa_pesaje'])
        self.assertIn('Rechazado por fecha', resultado.json()['msg'])

    def test_qa_rechaza_patente_distinta_dentro_del_pdf(self):
        self.activar()
        self.pdf(patente_pdf='OTRA99')
        respuesta = self.ticket(2, 'Pesaje Entrada')
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        self.assertIn('OTRA99', respuesta.json()['msg'])
        self.assertIsNone(views._dato_ticket_pesaje(self.citacion, 'Pesaje Entrada'))

    def test_qa_rechaza_sal_en_entrada(self):
        self.activar()
        self.pdf(tipo='SAL')
        respuesta = self.ticket(2, 'Pesaje Entrada')
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        self.assertEqual(self.cerrar().status_code, 400)
        self.assertIsNone(views._dato_ticket_pesaje(self.citacion, 'Pesaje Entrada'))

    def test_qa_revalida_pdf_modificado_antes_de_confirmar(self):
        self.activar()
        self.pdf()
        previo = self.ticket(2, 'Pesaje Entrada').json()
        self.pdf(patente_pdf='OTRA99')
        respuesta = self.ticket(2, 'Pesaje Entrada', previo['preview_token'])
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        self.assertIsNone(views._dato_ticket_pesaje(self.citacion, 'Pesaje Entrada'))

    def test_qa_rechaza_pdf_ilegible_y_peso_cero(self):
        self.activar()
        archivo = self.pdf()
        archivo.write_bytes(b'PDF ilegible')
        respuesta = self.ticket(2, 'Pesaje Entrada')
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        archivo = self.pdf()
        with PdfReader(archivo) as reader, PdfWriter() as writer:
            writer.clone_document_from_reader(reader)
            contenido = writer.pages[0]['/Contents'].get_object()
            contenido.set_data(contenido.get_data().replace(b'15.000', b'0.000'))
            with archivo.open('wb') as salida:
                writer.write(salida)
        respuesta = self.ticket(2, 'Pesaje Entrada')
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        self.assertIsNone(views._dato_ticket_pesaje(self.citacion, 'Pesaje Entrada'))
