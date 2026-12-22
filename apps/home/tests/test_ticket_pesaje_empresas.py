import json
import os
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from apps.home import views
from apps.home.models import (
    CAMION_PATIO, CAMPO, DATO_OPERACION, DETALLE_SECUENCIA, ETAPA,
    OPERACION_PLANTA_LOG, SYSLOGGER, USERS_EMPRESA,
)
from apps.home.services import ingreso_sap_sbh
from apps.home.tests import test_camiones_patio_control_eventos as fixtures


def escribir_ticket(carpeta, tipo, patente, fecha, folio, *, patente_pdf=None, peso_neto='20.000'):
    archivo = carpeta / f'COM_{tipo}_{patente}_{fecha:%y_%m_%d_%H_%M}.pdf'
    linea_pesada = f'{fecha:%d-%m-%Y %H:%M} 15.000'
    lineas = [
        f'Patente: {patente_pdf or patente}', linea_pesada,
        *([f'Folio Nro: {folio}'] if folio else []),
        *([f'Peso Neto {peso_neto}'] if tipo == 'SAL' else []),
    ]
    with PdfWriter() as writer:
        pagina = writer.add_blank_page(width=600, height=800)
        fuente = DictionaryObject({
            NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/Helvetica'),
        })
        pagina[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): fuente}),
        })
        contenido = DecodedStreamObject()
        contenido.set_data((
            'BT /F1 12 Tf 50 700 Td ' + ' 0 -20 Td '.join(f'({linea}) Tj' for linea in lineas) + ' ET'
        ).encode('ascii'))
        pagina[NameObject('/Contents')] = writer._add_object(contenido)
        writer.write(archivo)
    return archivo


@override_settings(QA_PESAJE=False, QA_PESAJE_SBH=True, QA_PESAJE_TERRAMAR=False)
class HistoricosPorEmpresaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.ControlPatioEventosTests.setUpTestData.__func__(cls)
        for empresa_id, camion in cls.camiones.items():
            empresa = camion.EP_NID
            USERS_EMPRESA.objects.create(US_NID=cls.user, EP_NID=empresa)
            etapa = ETAPA.objects.create(
                EP_NID=empresa, ET_CTIPO='OPERACION', ET_CCODIGO='PESAJE',
                ET_CNOMBRE='Pesaje', ET_NCANTIDADMAXIMA=1, ET_BHABILITADO=True,
            )
            DETALLE_SECUENCIA.objects.create(
                US_NID=cls.user, EP_NID=empresa, SC_NID=camion.CI_NID.SC_NID,
                ET_NID=etapa, SE_NPASO=1, SE_BHABILITADO=True,
            )
            camion.CPA_CPATENTE = {1: 'TRRM11', 2: 'ACSB22'}[empresa_id]
            camion.save(update_fields=['CPA_CPATENTE'])

    def setUp(self):
        entorno = patch.dict(os.environ, {
            'SAP_SBH_ENVIRONMENT': 'QA', 'SAP_SBH_COMPANY_DB': 'SBO_TST_SBH_USD',
        })
        entorno.start()
        self.addCleanup(entorno.stop)
        self.pestanas = {1: Client(), 2: Client()}
        self.pestanas[1].force_login(self.user)
        nombre_cookie = settings.SESSION_COOKIE_NAME
        self.pestanas[2].cookies[nombre_cookie] = self.pestanas[1].cookies[nombre_cookie].value
        self.assertEqual(self.pestanas[1].session.session_key, self.pestanas[2].session.session_key)
        self.ahora = timezone.localtime().replace(second=0, microsecond=0)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.shared = Path(temp.name) / 'share'
        self.shared.mkdir()
        self.local = Path(temp.name) / 'local'
        self.local.mkdir()
        self.pasos = (
            ('Pesaje Entrada', ['OPERADOR ROMANA']), ('Pesaje Salida', ['OPERADOR ROMANA']),
            ('Siguiente etapa', ['ASISTENTE']),
        )
        for atributo, valor in (
            ('TICKET_PESAJE_SHARED_PATH', str(self.shared)),
            ('TICKET_PESAJE_LOCAL_PATH', str(self.local)),
            ('usuario_es_operacion_planta', True),
            ('usuario_puede_acceder_operacion_planta_empresa', True),
            ('usuario_puede_paso_operacion', True),
            ('citacion_habilitada_operacion', True),
            ('obtener_pasos_operacion_citacion', ('PRUEBA_PESAJE', self.pasos)),
        ):
            if atributo.startswith('TICKET_'):
                parche = patch.object(views, atributo, valor)
            else:
                parche = patch.object(views, atributo, return_value=valor)
            parche.start()
            self.addCleanup(parche.stop)

    def generar(self, empresa, tipo, fecha, *, folio=None, patente_pdf=None):
        return escribir_ticket(
            self.shared, tipo, self.camiones[empresa].CPA_CPATENTE, fecha,
            folio if folio is not None else f'987{empresa}12', patente_pdf=patente_pdf,
        )

    def ticket(self, empresa, paso, token=None, *, empresa_request=None):
        cliente = self.pestanas[empresa]
        url = reverse('ajax_operacion_planta_obtener_ticket_pesaje')
        params = {
            'citacion_id': self.camiones[empresa].CI_NID_id,
            '_empresa_id': empresa if empresa_request is None else empresa_request,
            'paso_nombre': paso,
            # Un navegador no puede activar la politica enviando estos parametros.
            'qa_pesaje': 'true', 'QA_PESAJE_SBH': 'true', 'QA_PESAJE_TERRAMAR': 'true',
        }
        if token is None:
            return cliente.get(url, params)
        return cliente.post(url, {**params, 'accion': 'confirmar', 'preview_token': token})

    def confirmar(self, empresa, paso, *, historico=True):
        previo = self.ticket(empresa, paso)
        self.assertEqual(previo.status_code, 200, previo.content)
        p = previo.json()
        self.assertIs(p['qa_pesaje'], historico)
        self.assertFalse(p['guardado'])
        guardado = self.ticket(empresa, paso, p['preview_token'])
        self.assertEqual(guardado.status_code, 200, guardado.content)
        self.assertTrue(guardado.json()['guardado'])
        self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.camiones[empresa].CI_NID, paso))
        return p

    def finalizar(self, empresa, paso, valido):
        citacion = self.camiones[empresa].CI_NID
        respuesta = self.pestanas[empresa].post(
            reverse('operacion_planta_guardar_paso', args=[citacion.id]), {
                'paso': paso, '_empresa_id': empresa,
            },
        )
        self.assertEqual(respuesta.status_code, 200 if valido else 400, respuesta.content)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO=paso).count(), int(valido))

    def test_pestanas_de_una_sesion_mantienen_su_empresa_en_ent_y_sal(self):
        viejo = self.ahora - timedelta(days=30)
        for empresa in (1, 2):
            self.generar(empresa, 'ENT', viejo)
            self.generar(empresa, 'SAL', viejo + timedelta(hours=1))

        self.assertEqual(self.ticket(2, 'Pesaje Entrada', empresa_request=1).status_code, 404)
        self.assertEqual(self.ticket(1, 'Pesaje Entrada', empresa_request=2).status_code, 404)
        primero = self.confirmar(2, 'Pesaje Entrada')
        for _ in range(2):
            rechazado = self.ticket(1, 'Pesaje Entrada')
            self.assertEqual(rechazado.status_code, 404, rechazado.content)
            self.assertFalse(rechazado.json()['qa_pesaje'])
            self.assertEqual(self.pestanas[2].session['empresa_id'], 1)
        self.assertEqual(self.ticket(1, 'Pesaje Entrada', primero['preview_token']).status_code, 404)
        self.finalizar(2, 'Pesaje Entrada', True)

        # Caso de una operacion que ya tenia un ENT antiguo correctamente asociado.
        # Se genera en fixture activando el historico de Terramar solo para ese ENT.
        with override_settings(QA_PESAJE_TERRAMAR=True):
            self.confirmar(1, 'Pesaje Entrada')
            self.finalizar(1, 'Pesaje Entrada', True)
        self.confirmar(2, 'Pesaje Salida')
        sal_viejo = self.ticket(1, 'Pesaje Salida')
        self.assertEqual(sal_viejo.status_code, 404, sal_viejo.content)
        self.assertIn('8 horas', sal_viejo.json()['msg'])
        self.assertFalse(sal_viejo.json()['qa_pesaje'])
        self.finalizar(2, 'Pesaje Salida', True)

    def test_cambiar_flag_revalida_preview_y_ticket_guardado_al_finalizar(self):
        self.generar(2, 'ENT', self.ahora - timedelta(days=30))
        previo = self.ticket(2, 'Pesaje Entrada').json()
        with override_settings(QA_PESAJE_SBH=False, QA_PESAJE=True):
            self.assertEqual(self.ticket(2, 'Pesaje Entrada', previo['preview_token']).status_code, 404)
            self.assertIsNone(views._dato_ticket_pesaje(self.camiones[2].CI_NID, 'Pesaje Entrada'))
        self.confirmar(2, 'Pesaje Entrada')
        with override_settings(QA_PESAJE_SBH=False, QA_PESAJE=True):
            self.finalizar(2, 'Pesaje Entrada', False)
        self.finalizar(2, 'Pesaje Entrada', True)
        self.generar(2, 'SAL', self.ahora - timedelta(days=30) + timedelta(hours=1))
        self.confirmar(2, 'Pesaje Salida')
        with override_settings(QA_PESAJE_SBH=False, QA_PESAJE=True):
            self.finalizar(2, 'Pesaje Salida', False)
        self.finalizar(2, 'Pesaje Salida', True)

    @override_settings(QA_PESAJE=True)
    def test_global_antiguo_no_habilita_historicos_con_flags_ausentes(self):
        del settings.QA_PESAJE_SBH
        del settings.QA_PESAJE_TERRAMAR
        with patch.dict(os.environ):
            os.environ.pop('QA_PESAJE_SBH', None)
            os.environ.pop('QA_PESAJE_TERRAMAR', None)
            self.comprobar_global_antiguo_sin_flags()

    def comprobar_global_antiguo_sin_flags(self):
        self.assertFalse(views._permitir_tickets_historicos(None))
        self.assertFalse(views._permitir_tickets_historicos(SimpleNamespace(EP_NID_id=999)))
        for empresa in (1, 2):
            self.generar(empresa, 'ENT', self.ahora - timedelta(days=30))
            respuesta = self.ticket(empresa, 'Pesaje Entrada')
            self.assertEqual(respuesta.status_code, 404, respuesta.content)
            self.assertFalse(respuesta.json()['qa_pesaje'])
            with override_settings(QA_PESAJE_SBH=True, QA_PESAJE_TERRAMAR=True):
                self.confirmar(empresa, 'Pesaje Entrada')
                self.finalizar(empresa, 'Pesaje Entrada', True)
            self.generar(empresa, 'SAL', self.ahora - timedelta(days=30) + timedelta(hours=1))
            respuesta = self.ticket(empresa, 'Pesaje Salida')
            self.assertEqual(respuesta.status_code, 404, respuesta.content)
            self.assertFalse(respuesta.json()['qa_pesaje'])
            self.assertIn('8 horas', respuesta.json()['msg'])

    @override_settings(QA_PESAJE=True)
    def test_flags_desde_el_entorno_son_independientes_y_false_por_defecto(self):
        del settings.QA_PESAJE_SBH
        del settings.QA_PESAJE_TERRAMAR
        with patch.dict(os.environ):
            os.environ.pop('QA_PESAJE_SBH', None)
            os.environ.pop('QA_PESAJE_TERRAMAR', None)
            self.assertFalse(views._permitir_tickets_historicos(self.camiones[1].CI_NID))
            self.assertFalse(views._permitir_tickets_historicos(self.camiones[2].CI_NID))
            os.environ['QA_PESAJE_SBH'] = 'True'
            self.assertFalse(views._permitir_tickets_historicos(self.camiones[1].CI_NID))
            self.assertTrue(views._permitir_tickets_historicos(self.camiones[2].CI_NID))
            os.environ['QA_PESAJE_SBH'] = 'False'
            os.environ['QA_PESAJE_TERRAMAR'] = 'True'
            self.assertTrue(views._permitir_tickets_historicos(self.camiones[1].CI_NID))
            self.assertFalse(views._permitir_tickets_historicos(self.camiones[2].CI_NID))

    @override_settings(QA_PESAJE_SBH=False, QA_PESAJE_TERRAMAR=False)
    def test_normal_confirma_y_finaliza_ent_y_sal_recientes_en_ambas_empresas(self):
        for empresa in (1, 2):
            with self.subTest(empresa=empresa), patch.object(
                views, '_referencia_operacional_ticket_entrada', return_value=self.ahora - timedelta(hours=3),
            ):
                self.generar(empresa, 'ENT', self.ahora - timedelta(hours=2))
                self.confirmar(empresa, 'Pesaje Entrada', historico=False)
                self.finalizar(empresa, 'Pesaje Entrada', True)
                self.generar(empresa, 'SAL', self.ahora - timedelta(hours=1))
                self.confirmar(empresa, 'Pesaje Salida', historico=False)
                self.finalizar(empresa, 'Pesaje Salida', True)

    def test_historico_rechaza_tipo_patente_pdf_folio_y_futuro(self):
        viejo = self.ahora - timedelta(days=30)
        solo_sal = self.generar(2, 'SAL', viejo)
        self.assertEqual(self.ticket(2, 'Pesaje Entrada').status_code, 404)
        solo_sal.unlink()
        for archivo, razon in (
            ('patente', 'patente del ticket no coincide'),
            ('folio', 'lectura'),
            ('corrupto', 'lectura'),
            ('futuro', 'futuro'),
        ):
            with self.subTest(archivo=archivo):
                ruta = self.generar(
                    2, 'ENT', self.ahora + timedelta(hours=1) if archivo == 'futuro' else viejo,
                    folio='' if archivo == 'folio' else None,
                    patente_pdf='ZZYY99' if archivo == 'patente' else None,
                )
                if archivo == 'corrupto':
                    ruta.write_bytes(b'no es un PDF')
                resultado = self.ticket(2, 'Pesaje Entrada')
                self.assertEqual(resultado.status_code, 404, resultado.content)
                self.assertIn(razon, resultado.json()['msg'])
                ruta.unlink()

    def test_qa_sbh_lista_ticket_ya_asociado(self):
        ruta = self.generar(2, 'ENT', self.ahora - timedelta(days=30))
        with patch.object(views, '_citacion_que_ya_usa_ticket', return_value=1000):
            respuesta = self.ticket(2, 'Pesaje Entrada')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual([c['archivo'] for c in respuesta.json()['candidatos']], [ruta.name])

    @patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'PROD', 'SAP_SBH_COMPANY_DB': 'SBO_SBH_USD'})
    def test_fuera_qa_sal_exige_ent_asociado_orden_y_folio_del_ciclo(self):
        viejo = self.ahora - timedelta(hours=2)
        referencia = patch.object(views, '_referencia_operacional_ticket_entrada', return_value=viejo)
        referencia.start()
        self.addCleanup(referencia.stop)
        self.generar(2, 'ENT', viejo)
        self.confirmar(2, 'Pesaje Entrada', historico=False)
        self.finalizar(2, 'Pesaje Entrada', True)
        for fecha, folio, razon in (
            (viejo - timedelta(hours=1), None, 'anterior al ENT'),
            (viejo, None, 'anterior al ENT'),
            (viejo + timedelta(hours=1), '987000', 'folio SAL no coincide'),
        ):
            with self.subTest(fecha=fecha, folio=folio):
                ruta = self.generar(2, 'SAL', fecha, folio=folio)
                resultado = self.ticket(2, 'Pesaje Salida')
                self.assertEqual(resultado.status_code, 404, resultado.content)
                self.assertIn(razon, resultado.json()['msg'])
                ruta.unlink()
        self.generar(2, 'SAL', viejo + timedelta(hours=1))
        dato = views._dato_ticket_pesaje(self.camiones[2].CI_NID, 'Pesaje Entrada')
        alterado = json.loads(dato.DO_CVALOR)
        alterado['citacion_id'] = self.camiones[1].CI_NID_id
        dato.DO_CVALOR = json.dumps(alterado)
        dato.save(update_fields=['DO_CVALOR'])
        resultado = self.ticket(2, 'Pesaje Salida')
        self.assertEqual(resultado.status_code, 404, resultado.content)
        self.assertIn('No existe un ticket ENT asociado', resultado.json()['msg'])

    @patch.dict(os.environ, {'SAP_SBH_ENVIRONMENT': 'PROD', 'SAP_SBH_COMPANY_DB': 'SBO_SBH_USD'})
    def test_ent_estanque_completado_consulta_pdf_y_cierra_tras_48_horas(self):
        citacion = self.camiones[2].CI_NID
        citacion.CI_CNUMERODOCUMENTO = '987123'
        citacion.CI_CTIPODOCUMENTO = 'GD'
        citacion.save(update_fields=['CI_CNUMERODOCUMENTO', 'CI_CTIPODOCUMENTO'])
        camion = self.camiones[2]
        camion.transporte_a_cargo = 'CLIENTE'
        camion.save(update_fields=['transporte_a_cargo'])
        entrada = datetime(2026, 12, 17, 8, 0, tzinfo=ZoneInfo('America/Santiago'))
        cierre_ent = entrada + timedelta(minutes=1)
        salida = entrada + timedelta(hours=48)
        campo_patente = CAMPO.objects.create(EP_NID=citacion.EP_NID, CA_CCODIGO='ING_PATENTE',
                                             CA_CETIQUETA='Patente', CA_CTIPO='TEXTO')
        DATO_OPERACION.objects.create(EP_NID=citacion.EP_NID, CI_NID=citacion, SC_NID=citacion.SC_NID,
                                      ET_NID=citacion.ETAPA_ACTUAL, CAMP_NID=campo_patente, US_NID=self.user,
                                      DO_CVALOR=camion.CPA_CPATENTE)
        SYSLOGGER.objects.create(EP_NID=citacion.EP_NID, US_NID=self.user,
                                 LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(citacion.pk),
                                 LOG_FFECHAREGISTRO=entrada - timedelta(minutes=2))
        pasos = (
            ('Pesaje Entrada', ['OPERADOR ROMANA']),
            ('Ciclo Descarga', ['ASISTENTE C D']),
            ('Pesaje Salida', ['OPERADOR ROMANA']),
            ('Autorizar Salida', ['ASISTENTE RECEPCION']),
            ('Confirmar Salida', ['GUARDIA PORTERIA']),
        )
        cliente = self.pestanas[2]
        url_detalle = reverse('operacion_planta_citacion', args=[citacion.pk])

        def consultar_ent():
            respuesta = cliente.get(url_detalle, {'_empresa_id': 2})
            self.assertEqual(respuesta.status_code, 200)
            paso = next(paso for paso in respuesta.context['pasos'] if paso['nombre'] == 'Pesaje Entrada')
            return respuesta, paso

        def descargar(dato):
            respuesta = cliente.get(reverse('ajax_operacion_planta_descargar_ticket_pesaje'),
                                    {'_empresa_id': 2, 'dato_id': dato.pk})
            if respuesta.status_code == 200:
                contenido = b''.join(respuesta.streaming_content)
                respuesta.close()
                return respuesta.status_code, contenido
            return respuesta.status_code, respuesta.content

        def cierre_sap_simulado(ci, usuario, *, cierre):
            self.assertTrue(cierre)
            ingreso_sap_sbh.validar_cierre(ci)
            self.assertEqual(ingreso_sap_sbh.peso_efectivo_kg(ci), 20000)
            return {'success': True, 'docentry': 123456}

        with ExitStack() as stack:
            stack.enter_context(patch('socket.socket.connect', side_effect=AssertionError('Conexión externa')))
            stack.enter_context(patch('apps.home.sap_di_api._rows', side_effect=AssertionError('Consulta HANA')))
            for atributo, valor in (
                ('obtener_pasos_operacion_citacion', ('RECEPCION_ESTANQUE_SBH', pasos)),
                ('usuario_puede_ver_operacion_planta', True),
                ('usuario_puede_operar_operacion_planta', True),
                ('usuario_es_asistente_recepcion', True),
                ('usuario_es_guardia_porteria', True),
                ('usuario_puede_leer_documento_operacion_planta', True),
                ('_estado_timbrado_documentos_terramar', {
                    'completo': True, 'obligatorios_pendientes': [], 'documentos': [], 'metadata': {},
                }),
            ):
                stack.enter_context(patch.object(views, atributo, return_value=valor))
            stack.enter_context(patch.object(ingreso_sap_sbh, 'presentacion_cierre', return_value={}))
            reloj = stack.enter_context(patch.object(views.timezone, 'now', return_value=cierre_ent))
            self.assertFalse(views._permitir_tickets_historicos(citacion))
            viejo = self.generar(2, 'ENT', entrada - timedelta(hours=9))
            rechazado = self.ticket(2, 'Pesaje Entrada')
            self.assertEqual(rechazado.status_code, 404)
            self.assertIn('8 horas', rechazado.json()['msg'])
            viejo.unlink()
            self.generar(2, 'ENT', entrada)
            self.confirmar(2, 'Pesaje Entrada', historico=False)
            dato = views._dato_ticket_pesaje(citacion, 'Pesaje Entrada')
            metadata = json.loads(dato.DO_CVALOR)
            ruta = Path(metadata['ruta_real_pdf'])
            contenido = ruta.read_bytes()

            # Un ENT pendiente de finalizar sigue sujeto al reloj actual.
            reloj.return_value = salida + timedelta(minutes=1)
            self.assertTrue(views._ticket_entrada_historico_bloqueado(citacion, metadata))
            self.finalizar(2, 'Pesaje Entrada', False)
            reloj.return_value = cierre_ent
            self.finalizar(2, 'Pesaje Entrada', True)
            log = OPERACION_PLANTA_LOG.objects.get(CI_NID=citacion, OPL_CPASO='Pesaje Entrada')
            # El default del modelo conserva el reloj original; fijar el cierre simulado.
            OPERACION_PLANTA_LOG.objects.filter(pk=log.pk).update(OPL_FFECHAREGISTRO=cierre_ent)
            reloj.return_value = salida + timedelta(minutes=1)
            self.assertFalse(views._ticket_pesaje_obligatorio_guardado(citacion, 'Pesaje Entrada'))
            self.assertTrue(views._ticket_pesaje_obligatorio_guardado(citacion, 'Pesaje Entrada', validar_en_cierre=True))
            self.assertFalse(views._ticket_entrada_historico_bloqueado(citacion, metadata))
            respuesta, paso = consultar_ent()
            self.assertFalse(paso['ticket_pesaje']['historico_bloqueado'])
            self.assertEqual(paso['ticket_pesaje']['rechazo_validacion'], '')
            self.assertFalse(paso['bloqueo_finalizar_ticket_pesaje'])
            self.assertContains(respuesta, ruta.name)
            self.assertNotContains(respuesta, 'class="alert alert-warning mb-2 ticket-entrada-warning"')
            self.assertTrue(paso['ticket_pesaje']['download_url'])
            self.assertEqual(descargar(dato), (200, contenido))

            # Un cierre que ya era inválido conserva un aviso referido al cierre.
            OPERACION_PLANTA_LOG.objects.filter(pk=log.pk).update(OPL_FFECHAREGISTRO=entrada + timedelta(hours=9))
            respuesta, paso = consultar_ent()
            self.assertTrue(paso['ticket_pesaje']['historico_bloqueado'])
            self.assertIn('al cierre de Pesaje Entrada', paso['ticket_pesaje']['rechazo_validacion'])
            self.assertContains(respuesta, 'al cierre de Pesaje Entrada')
            OPERACION_PLANTA_LOG.objects.filter(pk=log.pk).update(OPL_FFECHAREGISTRO=cierre_ent)

            # Si falta el PDF, se conserva la advertencia y la descarga devuelve 404.
            respaldo = ruta.with_suffix('.tmp')
            ruta.rename(respaldo)
            try:
                respuesta, paso = consultar_ent()
                self.assertTrue(paso['ticket_pesaje']['archivo_no_disponible'])
                self.assertContains(respuesta, 'El PDF del ticket asociado no está disponible')
                self.assertEqual(descargar(dato)[0], 404)
            finally:
                respaldo.rename(ruta)

            OPERACION_PLANTA_LOG.objects.create(
                CI_NID=citacion, EP_NID=citacion.EP_NID, PL_NID=citacion.PL_NID, US_NID=self.user,
                OPL_CPASO='Ciclo Descarga', OPL_CPERFIL_RESPONSABLE='ASISTENTE C D', OPL_CESTADO='COMPLETADO',
            )
            self.generar(2, 'SAL', salida)
            self.confirmar(2, 'Pesaje Salida', historico=False)
            dato_sal = views._dato_ticket_pesaje(citacion, 'Pesaje Salida')
            metadata_sal = json.loads(dato_sal.DO_CVALOR)
            ruta_sal = Path(metadata_sal['ruta_real_pdf'])
            contenido_sal = ruta_sal.read_bytes()
            reloj.return_value = salida + timedelta(hours=10)
            # Mientras Pesaje Salida no se completa, se conserva la ventana de 8 horas.
            self.assertFalse(views._ticket_pesaje_obligatorio_guardado(citacion, 'Pesaje Salida'))
            self.finalizar(2, 'Pesaje Salida', False)
            cierre_sal = salida + timedelta(minutes=1)
            reloj.return_value = cierre_sal
            self.finalizar(2, 'Pesaje Salida', True)
            log_sal = OPERACION_PLANTA_LOG.objects.get(CI_NID=citacion, OPL_CPASO='Pesaje Salida')
            OPERACION_PLANTA_LOG.objects.filter(pk=log_sal.pk).update(OPL_FFECHAREGISTRO=cierre_sal)
            reloj.return_value = salida + timedelta(hours=10)
            self.assertFalse(views._ticket_pesaje_obligatorio_guardado(citacion, 'Pesaje Salida'))
            self.assertTrue(views._ticket_pesaje_obligatorio_guardado(citacion, 'Pesaje Salida', validar_en_cierre=True))
            self.assertEqual(ingreso_sap_sbh.peso_efectivo_kg(citacion), 20000)

            def consultar_sal():
                respuesta = cliente.get(url_detalle, {'_empresa_id': 2})
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                return next(p for p in respuesta.context['pasos'] if p['nombre'] == 'Pesaje Salida')['ticket_pesaje']

            sal = consultar_sal()
            self.assertTrue(sal['download_url'])
            self.assertFalse(sal['archivo_no_disponible'])
            self.assertFalse(sal['historico_bloqueado'])
            self.assertEqual(descargar(dato_sal), (200, contenido_sal))
            descarga_otra_empresa = cliente.get(reverse('ajax_operacion_planta_descargar_ticket_pesaje'),
                                                {'_empresa_id': 1, 'dato_id': dato_sal.pk})
            self.assertEqual(descarga_otra_empresa.status_code, 404)
            with patch.object(views, 'usuario_puede_leer_documento_operacion_planta', return_value=False), \
                 patch.object(views, '_puede_leer_documento_desde_proforma', return_value=False):
                self.assertEqual(descargar(dato_sal)[0], 403)
            tipo_original = dato_sal.CAMP_NID.CA_CTIPO
            CAMPO.objects.filter(pk=dato_sal.CAMP_NID_id).update(CA_CTIPO='ARCHIVO')
            _, adjuntos = views.obtener_datos_operacion_citacion(citacion)
            sal_adjuntos = [d for d in adjuntos if d.get('dato_operacion_id') == dato_sal.pk]
            self.assertEqual(len(sal_adjuntos), 1)
            self.assertIn(f'dato_id={dato_sal.pk}', sal_adjuntos[0]['download_url'])
            CAMPO.objects.filter(pk=dato_sal.CAMP_NID_id).update(CA_CTIPO=tipo_original)

            # El documento sigue disponible como evidencia si ya era inválido al cerrar.
            OPERACION_PLANTA_LOG.objects.filter(pk=log_sal.pk).update(OPL_FFECHAREGISTRO=salida + timedelta(hours=9))
            sal = consultar_sal()
            self.assertTrue(sal['historico_bloqueado'])
            self.assertFalse(sal['archivo_no_disponible'])
            self.assertTrue(sal['download_url'])
            with self.assertRaisesRegex(ValueError, 'Falta el ticket confirmado'):
                ingreso_sap_sbh.peso_efectivo_kg(citacion)
            OPERACION_PLANTA_LOG.objects.filter(pk=log_sal.pk).update(OPL_FFECHAREGISTRO=cierre_sal)

            # No se ofrece como evidencia de esta citación un ticket con identidad ajena.
            dato_sal.DO_CVALOR = json.dumps({**metadata_sal, 'citacion_id': self.camiones[1].CI_NID_id})
            dato_sal.save(update_fields=['DO_CVALOR'])
            self.assertFalse(consultar_sal()['download_url'])
            self.assertFalse(views._ticket_pesaje_obligatorio_guardado(citacion, 'Pesaje Salida', validar_en_cierre=True))
            dato_sal.DO_CVALOR = json.dumps(metadata_sal)
            dato_sal.save(update_fields=['DO_CVALOR'])
            respaldo_sal = ruta_sal.with_suffix('.tmp')
            ruta_sal.rename(respaldo_sal)
            try:
                sal = consultar_sal()
                self.assertTrue(sal['archivo_no_disponible'])
                self.assertFalse(sal['download_url'])
                self.assertEqual(descargar(dato_sal)[0], 404)
            finally:
                respaldo_sal.rename(ruta_sal)
            stack.enter_context(patch.object(ingreso_sap_sbh, 'registrar', side_effect=cierre_sap_simulado))
            stack.enter_context(patch.object(ingreso_sap_sbh, 'estado', return_value={
                'estado': 'CONFIRMADO', 'docentry': 123456, 'advertencias_fechas': [],
            }))
            url = reverse('ajax_operacion_planta_autorizar_salida', args=[citacion.pk])
            conformidad = cliente.post(url, {'_empresa_id': 2, 'accion': 'guardar_conformidad', 'recepcion_conforme': 'SI'})
            self.assertEqual(conformidad.status_code, 200, conformidad.content)
            autorizacion = cliente.post(url, {'_empresa_id': 2, 'recepcion_conforme': 'SI', 'ticket_validado': 'on'})
            self.assertEqual(autorizacion.status_code, 200, autorizacion.content)
            self.finalizar(2, 'Confirmar Salida', True)
            citacion.refresh_from_db()
            camion.refresh_from_db()
            dato.refresh_from_db()
            self.assertEqual(citacion.CI_CESTADO, 'TERMINADO')
            self.assertEqual(camion.CPA_CESTADO, CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA)
            self.assertEqual(json.loads(dato.DO_CVALOR), metadata)
            respuesta, paso = consultar_ent()
            self.assertFalse(paso['ticket_pesaje']['historico_bloqueado'])
            self.assertNotContains(respuesta, 'class="alert alert-warning mb-2 ticket-entrada-warning"')
            self.assertEqual(descargar(dato), (200, contenido))
            sal = consultar_sal()
            self.assertTrue(sal['download_url'])
            self.assertFalse(sal['historico_bloqueado'])
            self.assertEqual(descargar(dato_sal), (200, contenido_sal))
            _, adjuntos = views.obtener_datos_operacion_citacion(citacion)
            self.assertEqual(len([d for d in adjuntos if d.get('dato_operacion_id') == dato_sal.pk]), 1)

    @override_settings(QA_PESAJE_TERRAMAR=True)
    def test_flags_de_historicos_no_activan_peso_neto_manual(self):
        with patch.object(ingreso_sap_sbh, 'normalize_sap_environment', return_value='QA'), patch.dict(
            settings.DATABASES['default'], {'NAME': 'TERRAVIEW_QA'},
        ):
            self.assertFalse(ingreso_sap_sbh.qa_peso_manual_habilitado())
