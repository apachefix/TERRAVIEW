"""QA SBH: selección por patente/tipo y confirmación del PDF revisado."""
import os
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.home import views
from apps.home.services import ticket_pesaje as servicio
from apps.home.tests import test_ticket_pesaje_empresas as fixtures


@override_settings(QA_PESAJE_SBH=True, QA_PESAJE_TERRAMAR=False)
class TicketQaSbhTests(TestCase):
    setUpTestData = classmethod(fixtures.HistoricosPorEmpresaTests.setUpTestData.__func__)
    generar = fixtures.HistoricosPorEmpresaTests.generar
    ticket = fixtures.HistoricosPorEmpresaTests.ticket
    confirmar = fixtures.HistoricosPorEmpresaTests.confirmar
    finalizar = fixtures.HistoricosPorEmpresaTests.finalizar

    def setUp(self):
        fixtures.HistoricosPorEmpresaTests.setUp(self)
        entorno = patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'QA', 'SAP_SBH_COMPANY_DB': 'SBO_TST_SBH_USD'})
        entorno.start()
        self.addCleanup(entorno.stop)
        self.citacion = self.camiones[2].CI_NID
        self.camiones[2].CPA_CPATENTE = 'PGKZ19'
        self.camiones[2].save(update_fields=['CPA_CPATENTE'])
        self.generar(2, 'ENT', self.ahora - timedelta(hours=1))
        self.confirmar(2, 'Pesaje Entrada')
        self.finalizar(2, 'Pesaje Entrada', True)
        self.paso = 'Pesaje Salida'

    def elegir(self, nombre=None, token=None, **extra):
        datos = {'citacion_id': self.citacion.pk, 'paso_nombre': self.paso, '_empresa_id': 2, **extra}
        if nombre:
            datos['archivo'] = nombre
        url = reverse('ajax_operacion_planta_obtener_ticket_pesaje')
        if token:
            return self.pestanas[2].post(url, {**datos, 'accion': 'confirmar', 'preview_token': token})
        return self.pestanas[2].get(url, datos)

    def test_qa_sbh_sin_ventana_requiere_destino_qa_real_y_empresa_2(self):
        self.assertTrue(views._qa_sbh_tickets_sin_ventana(self.citacion))
        self.assertFalse(views._qa_sbh_tickets_sin_ventana(self.camiones[1].CI_NID))
        with patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'PROD', 'SAP_SBH_COMPANY_DB': 'SBO_SBH_USD'}):
            self.assertFalse(views._qa_sbh_tickets_sin_ventana(self.citacion))
            self.assertFalse(views._permitir_tickets_historicos(self.citacion))
        with patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'QA', 'SAP_SBH_COMPANY_DB': 'SBO_SBH_USD'}):
            self.assertFalse(views._qa_sbh_tickets_sin_ventana(self.citacion))
        with override_settings(QA_PESAJE_SBH=False):
            self.assertFalse(views._qa_sbh_tickets_sin_ventana(self.citacion))

    def test_nombre_pgkz19_con_pdf_ae716xi_se_rechaza_como_caso_39822(self):
        ruta = self.generar(2, 'SAL', self.ahora - timedelta(hours=5), patente_pdf='AE716XI')
        datos_pdf = servicio._datos_pdf(str(ruta))
        self.assertEqual(datos_pdf[2], 'AE716XI')
        respuesta = self.elegir(ruta.name)
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        self.assertIn('AE716XI', respuesta.json()['msg'])
        self.assertIsNone(views._dato_ticket_pesaje(self.citacion, self.paso))

    def test_sal_antiguo_anterior_al_ent_y_con_otro_folio_se_confirma(self):
        viejo = self.generar(2, 'SAL', self.ahora - timedelta(days=90), folio='111222')
        previo = self.elegir(viejo.name)
        self.assertEqual(previo.status_code, 200, previo.content)
        confirmado = self.elegir(token=previo.json()['preview_token'])
        self.assertEqual(confirmado.status_code, 200, confirmado.content)
        self.assertTrue(confirmado.json()['guardado'])
        self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.citacion, self.paso))
        self.assertEqual(views._leer_metadata_ticket_dato(views._dato_ticket_pesaje(self.citacion, self.paso))['folio'], '111222')

    def test_sal_0155_correcto_confirma_aunque_ingreso_sea_0546(self):
        zona = ZoneInfo('America/Santiago')
        fecha = datetime(2026, 12, 10, 1, 55, tzinfo=zona)
        ruta = self.generar(2, 'SAL', fecha, folio='111222')
        with patch.object(views.timezone, 'now', return_value=datetime(2026, 12, 10, 6, tzinfo=zona)), \
             patch.object(views, '_referencia_operacional_ticket_entrada',
                          return_value=datetime(2026, 12, 10, 5, 46, tzinfo=zona)):
            previo = self.elegir(ruta.name)
            self.assertEqual(previo.status_code, 200, previo.content)
            confirmado = self.elegir(token=previo.json()['preview_token'])
            self.assertEqual(confirmado.status_code, 200, confirmado.content)
            self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.citacion, self.paso))

    def test_buscar_nuevamente_lista_solo_patente_normalizada_y_tipo(self):
        viejo = self.generar(2, 'SAL', self.ahora - timedelta(days=40), folio='111222')
        nuevo = self.generar(2, 'SAL', self.ahora - timedelta(hours=5), folio='333444')
        fixtures.escribir_ticket(self.shared, 'SAL', 'OTRA99', self.ahora - timedelta(minutes=1), '555666')
        self.generar(2, 'ENT', self.ahora - timedelta(minutes=2))
        candidatos = servicio.descubrir_candidatos([str(self.shared)], 'pgkz-19', 'SAL')
        self.assertEqual([c.nombre for c in candidatos], [nuevo.name, viejo.name])
        for _ in range(2):
            respuesta = self.elegir()
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            self.assertEqual([c['archivo'] for c in respuesta.json()['candidatos']], [nuevo.name, viejo.name])
        previo = self.elegir(viejo.name)
        self.assertEqual(previo.json()['nombre_archivo_pdf'], viejo.name)
        # Un ticket nuevo no invalida la elección expresa del operador en QA.
        self.generar(2, 'SAL', self.ahora - timedelta(minutes=1), folio='777888')
        confirmado = self.elegir(token=previo.json()['preview_token'])
        self.assertEqual(confirmado.status_code, 200, confirmado.content)
        self.assertEqual(confirmado.json()['nombre_archivo_pdf'], viejo.name)

    def test_descubrimiento_qa_no_consulta_asociaciones_por_cada_pdf(self):
        viejo = self.generar(2, 'SAL', self.ahora - timedelta(days=1), folio='111222')
        with patch.object(views, '_citacion_que_ya_usa_ticket',
                          side_effect=AssertionError('La reutilización QA se audita al confirmar')):
            previo = self.elegir(viejo.name)
        self.assertEqual(previo.status_code, 200, previo.content)
        self.assertEqual(previo.json()['nombre_archivo_pdf'], viejo.name)
        self.assertFalse(previo.json()['guardado'])

    def test_ent_y_otra_patente_no_se_pueden_seleccionar_en_salida(self):
        sal = self.generar(2, 'SAL', self.ahora - timedelta(days=30), folio='111222')
        ent = self.generar(2, 'ENT', self.ahora - timedelta(days=30))
        otro = fixtures.escribir_ticket(self.shared, 'SAL', 'OTRA99', self.ahora - timedelta(minutes=1), '333444')
        for nombre in (ent.name, otro.name, '../' + sal.name):
            with self.subTest(nombre=nombre):
                self.assertEqual(self.elegir(nombre).status_code, 404)
        self.assertIsNone(views._dato_ticket_pesaje(self.citacion, self.paso))

    def test_pdf_alterado_entre_busqueda_y_confirmacion_no_se_guarda(self):
        fecha = self.ahora - timedelta(days=30)
        ruta = self.generar(2, 'SAL', fecha, folio='111222')
        previo = self.elegir(ruta.name)
        self.generar(2, 'SAL', fecha, folio='111222', patente_pdf='OTRA99')
        respuesta = self.elegir(token=previo.json()['preview_token'])
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        self.assertIn('OTRA99', respuesta.json()['msg'])
        self.assertIsNone(views._dato_ticket_pesaje(self.citacion, self.paso))

    def test_parametros_del_navegador_no_habilitan_excepcion_en_produccion(self):
        ruta = self.generar(2, 'SAL', self.ahora - timedelta(days=30), folio='111222')
        with patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'PROD', 'SAP_SBH_COMPANY_DB': 'SBO_SBH_USD'}):
            respuesta = self.elegir(ruta.name, qa_sbh_sin_ventana='true', qa_pesaje='true', QA_PESAJE_SBH='true')
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        self.assertNotIn('candidatos', respuesta.json())

    def test_produccion_rechaza_historicos_aunque_coincidan_orden_y_folio(self):
        viejo = self.ahora - timedelta(days=30)
        self.generar(2, 'SAL', viejo)
        with patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'PROD', 'SAP_SBH_COMPANY_DB': 'SBO_SBH_USD'}):
            self.assertFalse(views._permitir_tickets_historicos(self.citacion))
            with patch.object(views, '_metadata_ticket_entrada_asociada', return_value={
                'folio': '987212', 'fecha_hora_ticket': (viejo - timedelta(hours=1)).isoformat(),
            }):
                respuesta = self.elegir()
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        self.assertNotIn('candidatos', respuesta.json())
        self.assertIn('8 horas', respuesta.json()['msg'])

    def test_qa_sbh_permite_confirmar_aunque_se_detecte_uso_previo(self):
        ruta = self.generar(2, 'SAL', self.ahora - timedelta(days=30), folio='111222')
        previo = self.elegir(ruta.name)
        with patch.object(views, '_citacion_que_ya_usa_ticket', return_value=999):
            respuesta = self.elegir(token=previo.json()['preview_token'])
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(respuesta.json()['guardado'])
        self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.citacion, self.paso))
