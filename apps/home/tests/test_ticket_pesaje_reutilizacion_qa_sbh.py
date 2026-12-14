"""Reutilizacion QA entre empresas: solo fixtures SQLite y PDFs temporales, nunca datos reales."""
import json
import shutil
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings
from django.urls import reverse
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from apps.home import views
from apps.home.models import CITACION, CITACION_DETALLE_OPERACIONAL, DATO_OPERACION, SYSLOGGER
from apps.home.tests import test_ticket_pesaje_empresas as fixtures


@override_settings(QA_PESAJE=True, QA_PESAJE_SBH=True, QA_PESAJE_TERRAMAR=False)
class ReutilizacionTicketQaSbhTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.HistoricosPorEmpresaTests.setUpTestData.__func__(cls)
        for empresa, pk in ((1, 7201), (2, 7202)):
            camion = cls.camiones[empresa]
            ci = camion.CI_NID
            ci.pk = pk
            ci.CI_CESTADO = 'TERMINADO' if empresa == 1 else 'EN PROCESO'
            ci.save(force_insert=True)
            camion.CI_NID = ci
            camion.CPA_CPATENTE = 'qaz-8x49'
            camion.save(update_fields=['CI_NID', 'CPA_CPATENTE'])

    def setUp(self):
        fixtures.HistoricosPorEmpresaTests.setUp(self)
        self.original = self.camiones[1].CI_NID
        self.destino = self.camiones[2].CI_NID
        self.producto_destino = CITACION_DETALLE_OPERACIONAL.objects.create(
            CI_NID=self.destino, EP_NID_id=2, US_NID=self.user,
            CDO_CCODIGO_SAP='SBH-QA', CDO_CINSUMO='ACEITE DISTINTO SBH QA', CDO_CGUIA='999888',
        )
        self.fecha = datetime(2026, 12, 12, 10, 41, tzinfo=ZoneInfo('America/Santiago'))
        self.ruta = self.shared / 'COM_ENT_QAZ8X49_26_12_12_10_41.pdf'
        self.escribir_pdf()
        self.copia_original = self.local / 'citacion_7201' / self.ruta.name
        self.copia_original.parent.mkdir()
        shutil.copy2(self.ruta, self.copia_original)
        campo = views._obtener_campo_ticket_pesaje(self.original, 'ENT', self.user)
        self.dato_original = DATO_OPERACION.objects.create(
            id=8301, CI_NID=self.original, EP_NID=self.original.EP_NID,
            SC_NID=self.original.SC_NID, ET_NID=self.original.ETAPA_ACTUAL,
            CAMP_NID=campo, US_NID=self.user, DO_NPESO=15000,
            DO_FFECHAREGISTRO=self.fecha,
            DO_CVALOR=json.dumps({
                'citacion_id': 7201, 'tipo_ticket': 'ENT', 'paso_operacion': 'Pesaje Entrada',
                'patente': 'QAZ8X49', 'patente_pdf': 'QAZ8X49', 'folio': '8301',
                'nombre_archivo_pdf': self.ruta.name, 'ruta_real_pdf': str(self.copia_original),
                'archivo_origen': self.ruta.name, 'fecha_hora_ticket': self.fecha.isoformat(),
                'peso_neto': 15000, 'guia': '111222', 'producto': 'PRODUCTO ORIGINAL TERRAMAR',
            }),
        )
        self.snapshot_dato = DATO_OPERACION.objects.filter(pk=8301).values().get()
        self.snapshot_ci = CITACION.objects.filter(pk=7201).values().get()
        self.pdf_original = self.copia_original.read_bytes()
        self.mtime_original = self.copia_original.stat().st_mtime_ns

    def escribir_pdf(self, patente='QAZ8X49', peso='15.000'):
        lineas = [
            'Folio Nro: 8301', 'Producto PRODUCTO ORIGINAL TERRAMAR', 'Guia: 111222',
            *([f'Patente: {patente}'] if patente else []),
            f'{self.fecha:%d-%m-%Y %H:%M} {peso}',
            *(['Peso Neto 20.000'] if '_SAL_' in self.ruta.name else []),
        ]
        with PdfWriter() as writer:
            pagina = writer.add_blank_page(width=600, height=800)
            fuente = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
            pagina[NameObject('/Resources')] = DictionaryObject({
                NameObject('/Font'): DictionaryObject({NameObject('/F1'): fuente})})
            contenido = DecodedStreamObject()
            contenido.set_data(('BT /F1 12 Tf 50 700 Td ' +
                ' 0 -20 Td '.join(f'({linea}) Tj' for linea in lineas) + ' ET').encode('ascii'))
            pagina[NameObject('/Contents')] = writer._add_object(contenido)
            writer.write(self.ruta)

    def pedir(self, *, empresa=2, archivo=None, token=None, paso='Pesaje Entrada', **params):
        datos = {'citacion_id': self.camiones[empresa].CI_NID_id, '_empresa_id': empresa,
                 'paso_nombre': paso, **params}
        if archivo: datos['archivo'] = archivo
        url = reverse('ajax_operacion_planta_obtener_ticket_pesaje')
        if token is None: return self.pestanas[empresa].get(url, datos)
        return self.pestanas[empresa].post(url, {**datos, 'accion': 'confirmar', 'preview_token': token})

    def original_intacto(self):
        self.assertEqual(DATO_OPERACION.objects.filter(pk=8301).values().get(), self.snapshot_dato)
        self.assertEqual(CITACION.objects.filter(pk=7201).values().get(), self.snapshot_ci)
        self.assertEqual(self.copia_original.read_bytes(), self.pdf_original)
        self.assertEqual(self.copia_original.stat().st_mtime_ns, self.mtime_original)

    def preview(self):
        r = self.pedir()
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def test_7202_busca_selecciona_confirma_y_conserva_7201(self):
        self.assertNotEqual(self.producto_destino.CDO_CINSUMO, json.loads(self.dato_original.DO_CVALOR)['producto'])
        with patch.object(views, 'resolver_numero_guia_operacion', return_value=self.producto_destino.CDO_CGUIA):
            listado = self.preview()
            self.assertEqual([c['archivo'] for c in listado['candidatos']], [self.ruta.name])
            self.assertEqual(listado['guia_ticket'], '111222')
            self.assertTrue(any('no coincide' in aviso for aviso in listado['advertencias']))
            elegido = self.pedir(archivo=self.ruta.name)
            self.assertEqual(elegido.status_code, 200, elegido.content)
            r = self.pedir(token=elegido.json()['preview_token'])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()['guardado'])
        dato = views._dato_ticket_pesaje(self.destino, 'Pesaje Entrada')
        self.assertNotEqual(dato.pk, 8301)
        self.assertEqual(dato.DO_NPESO, 15000)
        metadata = views._leer_metadata_ticket_dato(dato)
        self.assertEqual(metadata['citacion_id'], 7202)
        self.assertEqual(metadata['patente_pdf'], 'QAZ8X49')
        self.assertEqual(metadata['archivo_origen'], self.ruta.name)
        self.assertEqual(metadata['reutilizacion_qa_sbh'], {
            'citacion_origen_id': 7201, 'empresa_origen_id': 1,
            'dato_operacion_origen_id': 8301, 'ruta_pdf_original': str(self.copia_original),
        })
        self.assertNotEqual(metadata['ruta_real_pdf'], str(self.copia_original))
        self.assertEqual((self.local / 'citacion_7202' / self.ruta.name).read_bytes(), self.pdf_original)
        self.assertEqual(self.ruta.read_bytes(), self.pdf_original)
        self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.destino, 'Pesaje Entrada'))
        self.assertTrue(self.pedir().json()['guardado'])
        self.assertEqual(DATO_OPERACION.objects.filter(CI_NID=self.destino).count(), 1)
        self.assertTrue(SYSLOGGER.objects.filter(LOG_CADD1='7202', LOG_COPERACION='TICKET_CONFIRMADO').exists())
        self.original_intacto()

    def comprobar_pdf_rechazado(self, alterar):
        token = self.preview()['preview_token']
        alterar()
        for r in (self.pedir(), self.pedir(token=token)):
            self.assertEqual(r.status_code, 404, r.content)
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.destino).exists())
        self.original_intacto()

    def test_patente_distinta_se_rechaza_al_buscar_y_confirmar(self):
        self.comprobar_pdf_rechazado(lambda: self.escribir_pdf(patente='ZZYY99'))

    def test_pdf_sin_patente_se_rechaza_al_buscar_y_confirmar(self):
        self.comprobar_pdf_rechazado(lambda: self.escribir_pdf(patente=''))

    def test_pdf_ilegible_se_rechaza_al_buscar_y_confirmar(self):
        self.comprobar_pdf_rechazado(lambda: self.ruta.write_bytes(b'PDF ilegible'))

    def test_peso_cero_se_rechaza_al_buscar_y_confirmar(self):
        self.comprobar_pdf_rechazado(lambda: self.escribir_pdf(peso='0'))

    def test_sal_se_rechaza_en_entrada_al_buscar_y_confirmar(self):
        self.comprobar_pdf_rechazado(lambda: self.ruta.rename(self.ruta.with_name(self.ruta.name.replace('_ENT_', '_SAL_'))))

    def preparar_destino_terramar(self):
        ci = self.original
        ci.pk = 7203
        ci.CI_CESTADO = 'EN PROCESO'
        ci.save(force_insert=True)
        self.camiones[1].CI_NID = ci
        self.camiones[1].save(update_fields=['CI_NID'])

    def comprobar_bloqueo_estricto(self, empresa):
        # Ventana y referencia validas: el rechazo debe ser especificamente por uso previo.
        with patch.object(views.timezone, 'now', return_value=self.fecha + timedelta(hours=1)), \
             patch.object(views, '_referencia_operacional_ticket_entrada', return_value=self.fecha):
            r = self.pedir(empresa=empresa, QA_PESAJE_SBH='true', qa_sbh_sin_ventana='true')
            self.assertEqual(r.status_code, 404, r.content)
            self.assertIn('asociad', r.json()['msg'])
            # Simular una asociacion concurrente: no existe en el listado, si al confirmar bajo lock.
            with patch.object(views, '_citacion_que_ya_usa_ticket', side_effect=[None, None, 7201]):
                previo = self.pedir(empresa=empresa)
                self.assertEqual(previo.status_code, 200, previo.content)
                r = self.pedir(empresa=empresa, token=previo.json()['preview_token'])
            self.assertEqual(r.status_code, 409, r.content)
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.camiones[empresa].CI_NID).exists())
        self.original_intacto()

    @override_settings(QA_PESAJE_SBH=False)
    def test_sbh_sin_qa_rechaza_usado_en_busqueda_y_confirmacion_concurrente(self):
        self.comprobar_bloqueo_estricto(2)

    @override_settings(QA_PESAJE_TERRAMAR=True)
    def test_terramar_rechaza_usado_aunque_flags_global_y_sbh_sean_true(self):
        self.preparar_destino_terramar()
        self.comprobar_bloqueo_estricto(1)

    def test_desactivar_qa_entre_preview_y_confirmacion_no_persiste(self):
        token = self.preview()['preview_token']
        with override_settings(QA_PESAJE_SBH=False):
            r = self.pedir(token=token, QA_PESAJE_SBH='true', qa_sbh_sin_ventana='true')
        self.assertEqual(r.status_code, 404, r.content)
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.destino).exists())
        self.original_intacto()
    def test_sal_reutilizado_conserva_traza_del_sal_original_y_finaliza(self):
        previo = self.preview()
        r = self.pedir(token=previo['preview_token'])
        self.assertEqual(r.status_code, 200, r.content)
        fixtures.HistoricosPorEmpresaTests.finalizar(self, 2, 'Pesaje Entrada', True)
        self.fecha -= timedelta(days=2)
        self.ruta = self.shared / f'COM_SAL_QAZ8X49_{self.fecha:%y_%m_%d_%H_%M}.pdf'
        self.escribir_pdf()
        sal_original = self.copia_original.parent / self.ruta.name
        shutil.copy2(self.ruta, sal_original)
        campo = views._obtener_campo_ticket_pesaje(self.camiones[1].CI_NID, 'SAL', self.user)
        dato_sal = DATO_OPERACION.objects.create(
            CI_NID_id=7201, EP_NID_id=1, SC_NID=self.original.SC_NID,
            ET_NID=self.original.ETAPA_ACTUAL, CAMP_NID=campo, US_NID=self.user, DO_NPESO=20000,
            DO_CVALOR=json.dumps({
                'citacion_id': 7201, 'tipo_ticket': 'SAL', 'patente': 'QAZ8X49', 'folio': '8301',
                'nombre_archivo_pdf': self.ruta.name, 'ruta_real_pdf': str(sal_original),
            }),
        )
        snapshot = DATO_OPERACION.objects.filter(pk=dato_sal.pk).values().get()
        sal_bytes = sal_original.read_bytes()
        previo = self.pedir(paso='Pesaje Salida', archivo=self.ruta.name)
        self.assertEqual(previo.status_code, 200, previo.content)
        r = self.pedir(paso='Pesaje Salida', token=previo.json()['preview_token'])
        self.assertEqual(r.status_code, 200, r.content)
        metadata = views._leer_metadata_ticket_dato(views._dato_ticket_pesaje(self.destino, 'Pesaje Salida'))
        self.assertEqual(metadata['reutilizacion_qa_sbh']['dato_operacion_origen_id'], dato_sal.pk)
        self.assertEqual(metadata['reutilizacion_qa_sbh']['ruta_pdf_original'], str(sal_original))
        self.assertEqual(DATO_OPERACION.objects.filter(pk=dato_sal.pk).values().get(), snapshot)
        self.assertEqual(sal_original.read_bytes(), sal_bytes)
        fixtures.HistoricosPorEmpresaTests.finalizar(self, 2, 'Pesaje Salida', True)
        self.original_intacto()
