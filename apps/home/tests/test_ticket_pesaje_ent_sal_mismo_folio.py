"""Regresion ENT/SAL por tipo: SQLite en memoria y PDF sinteticos temporales."""
import json
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.db import connection
from django.test import TestCase, override_settings
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from apps.home import views
from apps.home.models import CITACION, CITACION_DESPACHO_DETALLE, DATO_OPERACION, OPERACION_PLANTA_LOG
from apps.home.services import ticket_pesaje
from apps.home.tests import test_ticket_pesaje_empresas as fixtures


@override_settings(QA_PESAJE=False, QA_PESAJE_SBH=True, QA_PESAJE_TERRAMAR=False)
class TicketEntSalMismoFolioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.HistoricosPorEmpresaTests.setUpTestData.__func__(cls)
        for empresa, pk in ((1, 40054), (2, 40065)):
            camion = cls.camiones[empresa]
            ci = camion.CI_NID
            ci.pk = pk
            ci.CI_CESTADO = 'EN PROCESO' if empresa == 1 else 'TERMINADO'
            if empresa == 1:
                ci.CI_CTIPO = 'DESPACHO'
                ci.SC_NID.SE_CCODIGO = 'DESPACHO_TERRAMAR_BODEGA_EXTERNA'
                ci.SC_NID.save(update_fields=['SE_CCODIGO'])
            ci.save(force_insert=True)
            camion.CI_NID = ci
            camion.CPA_CPATENTE = 'CPFP18'
            camion.save(update_fields=['CI_NID', 'CPA_CPATENTE'])
        CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID_id=40054, EP_NID_id=1, US_NID=cls.user, CDD_CPATENTE='CPFP18')

    def setUp(self):
        fixtures.HistoricosPorEmpresaTests.setUp(self)
        self.terramar = self.camiones[1].CI_NID
        self.sbh = self.camiones[2].CI_NID
        self.entrada = datetime(2026, 12, 17, 13, 57)
        self.salida = datetime(2026, 12, 17, 16, 9)
        self.enterContext(patch.object(views.timezone, 'now', return_value=datetime(
            2026, 12, 17, 18, 15, tzinfo=ZoneInfo('America/Santiago'))))
        self.original = self.evidencia(self.terramar, 'ENT', pk=305314)
        self.copia_qa = self.evidencia(
            self.sbh, 'ENT', pk=305407,
            nombre='COM_ENT_CPFP18_26_12_17_13_57_conflicto_qa.pdf',
            reutilizacion={
                'citacion_origen_id': 40054, 'empresa_origen_id': 1,
                'dato_operacion_origen_id': 305314,
                'ruta_pdf_original': json.loads(self.original.DO_CVALOR)['ruta_real_pdf'],
            })
        self.evidencia(self.sbh, 'SAL', pk=305426, folio='355700',
                       nombre='COM_SAL_CPFP18_26_12_15_13_28_conflicto_anterior.pdf')
        OPERACION_PLANTA_LOG.objects.create(
            CI_NID=self.terramar, EP_NID_id=1, US_NID=self.user,
            PL_NID=self.terramar.PL_NID, OPL_CPASO='Pesaje Entrada',
            OPL_CPERFIL_RESPONSABLE='OPERADOR ROMANA', OPL_CESTADO='COMPLETADO')
        self.snapshot_ci = list(CITACION.objects.filter(pk__in=(40054, 40065)).order_by('id').values())
        self.snapshot_datos = list(DATO_OPERACION.objects.filter(
            pk__in=(305314, 305407, 305426)).order_by('id').values())
        self.snapshot_pdf = {p: (p.read_bytes(), p.stat().st_mtime_ns)
                             for p in self.local.rglob('*.pdf')}

    def pdf(self, ruta, tipo='SAL', folio='355812'):
        lineas = [f'Folio Nro: {folio}', 'Patente: CPFP18', '17-12-202618:09',
                  'Entrada:', '17-12-202613:57 15.320PJE/AUTO OPERADOR']
        if tipo == 'SAL':
            lineas += ['Salida', '17-12-202616:09 41.540PJE/AUTO OPERADOR', 'Peso Neto 26.220']
        ruta.parent.mkdir(parents=True, exist_ok=True)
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
            writer.write(ruta)
        return ruta

    def evidencia(self, citacion, tipo, *, pk=None, folio='355812', nombre=None, reutilizacion=None):
        fecha = self.entrada if tipo == 'ENT' else self.salida
        nombre = nombre or f'COM_{tipo}_CPFP18_{fecha:%y_%m_%d_%H_%M}.pdf'
        ruta = self.pdf(self.local / f'citacion_{citacion.pk}' / nombre, tipo, folio)
        metadata = {
            'citacion_id': citacion.pk, 'tipo_ticket': tipo,
            'paso_operacion': 'Pesaje Entrada' if tipo == 'ENT' else 'Pesaje Salida',
            'patente': 'CPFP18', 'patente_pdf': 'CPFP18', 'folio': folio,
            'fecha_hora_ticket': fecha.isoformat(), 'nombre_archivo_pdf': nombre,
            'archivo_origen': nombre, 'ruta_real_pdf': str(ruta),
        }
        if reutilizacion:
            metadata['reutilizacion_qa_sbh'] = reutilizacion
        return DATO_OPERACION.objects.create(
            **({'id': pk} if pk else {}), CI_NID=citacion, EP_NID=citacion.EP_NID,
            SC_NID=citacion.SC_NID, ET_NID=citacion.ETAPA_ACTUAL, US_NID=self.user,
            CAMP_NID=views._obtener_campo_ticket_pesaje(citacion, tipo, self.user),
            DO_NPESO=15320 if tipo == 'ENT' else 26220, DO_CVALOR=json.dumps(metadata))

    def pedir(self, token=None):
        return fixtures.HistoricosPorEmpresaTests.ticket(self, 1, 'Pesaje Salida', token)

    def otra_citacion(self, empresa):
        ci = CITACION.objects.get(pk=self.camiones[empresa].CI_NID_id)
        ci.pk = 40100 + empresa
        ci.CI_CESTADO = 'TERMINADO'
        ci.save(force_insert=True)
        return ci

    def originales_intactos(self):
        self.assertEqual(list(CITACION.objects.filter(pk__in=(40054, 40065)).order_by('id').values()),
                         self.snapshot_ci)
        self.assertEqual(list(DATO_OPERACION.objects.filter(
            pk__in=(305314, 305407, 305426)).order_by('id').values()), self.snapshot_datos)
        for ruta, (contenido, mtime) in self.snapshot_pdf.items():
            self.assertEqual(ruta.read_bytes(), contenido)
            self.assertEqual(ruta.stat().st_mtime_ns, mtime)

    def comprobar_sal_valido(self, nombre):
        ruta = self.pdf(self.shared / nombre)
        contenido, mtime = ruta.read_bytes(), ruta.stat().st_mtime_ns
        candidato, = ticket_pesaje.descubrir_candidatos((str(self.shared),), 'CPFP18', 'SAL')
        self.assertEqual(candidato.timestamp_nombre, self.salida)
        self.assertEqual(candidato.timestamp, self.salida)
        self.assertEqual(candidato.timestamp_origen, 'PDF')
        datos = views._extraer_datos_ticket_pesaje(str(ruta), 'SAL')
        self.assertEqual(datos['fecha_hora_ticket'], self.salida)
        self.assertEqual(datos['peso_neto'], 26220)
        previo = self.pedir()
        self.assertEqual(previo.status_code, 200, previo.content)
        payload = previo.json()
        self.assertFalse(payload['guardado'])
        self.assertFalse(payload['qa_pesaje'])
        self.assertEqual(payload['peso_neto'], 26220)
        self.assertEqual(payload['fecha_hora_ticket'], '2026-12-17T16:09:00')
        guardado = self.pedir(payload['preview_token'])
        self.assertEqual(guardado.status_code, 200, guardado.content)
        dato = views._dato_ticket_pesaje(self.terramar, 'Pesaje Salida')
        self.assertEqual(dato.DO_NPESO, 26220)
        self.assertEqual(json.loads(dato.DO_CVALOR)['fecha_hora_ticket'], '2026-12-17T16:09:00')
        self.assertEqual(ruta.read_bytes(), contenido)
        self.assertEqual(ruta.stat().st_mtime_ns, mtime)
        self.originales_intactos()

    def test_copia_qa_ent_no_bloquea_sal_nombre_26(self):
        self.comprobar_sal_valido('COM_SAL_CPFP18_26_12_17_16_09.pdf')

    def test_copia_qa_ent_no_bloquea_sal_nombre_2026(self):
        self.comprobar_sal_valido('COM_SAL_CPFP18_2026_12_17_16_09.pdf')

    def test_copia_qa_ent_no_bloquea_sal_conflicto_26(self):
        self.comprobar_sal_valido('COM_SAL_CPFP18_26_12_17_16_09_conflicto_copia.pdf')

    def test_copia_qa_ent_no_bloquea_sal_conflicto_2026(self):
        self.comprobar_sal_valido('COM_SAL_CPFP18_2026_12_17_16_09_conflicto_copia.pdf')

    def test_sal_confirmado_bloquea_busqueda_en_ambas_empresas_y_otro_nombre(self):
        self.pdf(self.shared / 'COM_SAL_CPFP18_2026_12_17_16_09.pdf')
        for empresa in (1, 2):
            otra = self.otra_citacion(empresa)
            for nombre in ('COM_SAL_CPFP18_2026_12_17_16_09.pdf',
                           'COM_SAL_CPFP18_26_12_17_16_09_conflicto_confirmado.pdf'):
                with self.subTest(empresa=empresa, nombre=nombre):
                    usado = self.evidencia(otra, 'SAL', nombre=nombre)
                    candidato, = ticket_pesaje.descubrir_candidatos((str(self.shared),), 'CPFP18', 'SAL')
                    self.assertEqual(views._dato_que_ya_usa_ticket(self.terramar, candidato).pk, usado.pk)
                    r = self.pedir()
                    self.assertEqual(r.status_code, 404, r.content)
                    self.assertIn('asociad', r.json()['msg'])
                    self.assertIn(str(otra.pk), r.json()['msg'])
                    usado.delete()
        self.assertIsNone(views._dato_ticket_pesaje(self.terramar, 'Pesaje Salida'))
        self.originales_intactos()

    def test_sal_confirmado_despues_preview_bloquea_confirmacion_bajo_lock(self):
        self.pdf(self.shared / 'COM_SAL_CPFP18_2026_12_17_16_09.pdf')
        previo = self.pedir()
        self.assertEqual(previo.status_code, 200, previo.content)
        otra = self.otra_citacion(2)
        bloquear = views._bloquear_confirmacion_ticket_pesaje

        def confirmar_otra_citacion(*args):
            self.assertTrue(connection.in_atomic_block)
            bloquear(*args)
            self.evidencia(otra, 'SAL', nombre='COM_SAL_CPFP18_26_12_17_16_09_conflicto_concurrente.pdf')

        with patch.object(views, '_bloquear_confirmacion_ticket_pesaje',
                          side_effect=confirmar_otra_citacion) as lock:
            r = self.pedir(previo.json()['preview_token'])
        self.assertEqual(r.status_code, 409, r.content)
        self.assertIn('mientras se confirmaba', r.json()['msg'])
        lock.assert_called_once_with('COM_SAL_CPFP18_2026_12_17_16_09.pdf', '355812', 'CPFP18')
        self.assertIsNone(views._dato_ticket_pesaje(self.terramar, 'Pesaje Salida'))
        self.assertFalse((self.local / 'citacion_40054' / 'COM_SAL_CPFP18_2026_12_17_16_09.pdf').exists())
        self.originales_intactos()

    def test_sal_no_bloquea_ent_del_mismo_folio_y_patente(self):
        self.evidencia(self.sbh, 'SAL', folio='355999')
        self.pdf(self.shared / 'COM_ENT_CPFP18_2026_12_17_13_57.pdf', 'ENT', '355999')
        candidato, = ticket_pesaje.descubrir_candidatos((str(self.shared),), 'CPFP18', 'ENT')
        self.assertIsNone(views._dato_que_ya_usa_ticket(self.terramar, candidato))
        self.originales_intactos()

    def test_ent_confirmado_en_otra_empresa_sigue_bloqueando_ent(self):
        self.pdf(self.shared / 'COM_ENT_CPFP18_2026_12_17_13_57.pdf', 'ENT')
        candidato, = ticket_pesaje.descubrir_candidatos((str(self.shared),), 'CPFP18', 'ENT')
        self.assertEqual(views._dato_que_ya_usa_ticket(self.terramar, candidato).pk, 305407)
        self.originales_intactos()
