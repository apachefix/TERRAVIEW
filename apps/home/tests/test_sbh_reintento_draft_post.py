"""#40321: reintento real por URL, middleware y cliente Django, sin red SAP."""
import json
import uuid
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection, transaction
from django.test import TransactionTestCase
from django.urls import resolve, reverse
from django.utils import timezone
from requests import HTTPError, Response

from apps.home import views
from apps.home.models import (
    CITACION, CITACION_DETALLE_OPERACIONAL, INGRESO_SAP_SBH, OPERACION_PLANTA_LOG,
    RESULTADO_CALIDAD_OPERACION, SYSLOGGER,
)
from apps.home.services import ingreso_sap_sbh as ingreso
from apps.home.tests import test_muestreo_patio as fixtures
from apps.home.tests.test_recepcion_borrador_sbh import SapSimulado
from apps.home.tests.test_sbh_transporte_borrador import columnas_nombre_transporte
from apps.integrations.sap_b1 import sap_recepcion as sap


class SapReintentoSimulado(SapSimulado):
    def __init__(self):
        super().__init__('MT')
        self.linea['ItemCode'] = '800104'
        self.docentry = 4090
        self.visible = True
        self.envios = []

    def get_json(self, path, context):
        if path == 'PurchaseOrders(7991)':
            return {'DocEntry': 7991, 'CardCode': 'P77620020', 'DocCurrency': 'USD',
                    'DiscountPercent': 0, 'DocumentLines': [dict(self.linea)]}
        if path == "Warehouses('TK03')":
            return {'WarehouseCode': 'TK03', 'Inactive': 'tNO'}
        if path.startswith('Drafts?') and 'Reference2 eq' in path and self.visible and self.draft:
            if self.draft['Reference2'] in path:
                return {'value': [{'DocEntry': self.docentry, 'DocNum': self.docentry}]}
        if '?' in path:
            return {'value': []}
        return super().get_json(path, context)

    def post_draft(self, payload):
        intento = INGRESO_SAP_SBH.objects.get(pk=90)
        self.envios.append((connection.in_atomic_block, connection.get_autocommit(),
                            intento.preparacion['borrador_estado'], intento.preparacion['borrador_payload']))
        if self.rechazar:
            respuesta = Response()
            respuesta.status_code = 400
            respuesta._content = b'{"error":{"code":-5002,"message":{"value":"Rechazo SAP simulado"}}}'
            raise HTTPError('Rechazo SAP simulado', response=respuesta)
        return super().post_draft(payload)


class ReintentoDraftEstanquePostTests(TransactionTestCase):
    camion = fixtures.MuestreoPatioTests.camion
    etapa = fixtures.MuestreoPatioTests.etapa
    log = fixtures.MuestreoPatioTests.log

    def setUp(self):
        fixtures.MuestreoPatioTests.setUpTestData.__func__(type(self))
        self.ci = self.citacion = CITACION.objects.create(
            id=40321, US_NID=self.actor, EP_NID=self.empresas[2], PL_NID=self.plan, SC_NID=self.secuencia,
            CI_FFECHACITACION=timezone.now(), CI_NCUPO=1, CI_CTIPO='RECEPCION', CI_CESTADO='EN PROCESO',
            CI_BMUESTREO_PATIO=False, CI_CTIPODOCUMENTO='GD', CI_CNUMERODOCUMENTO='60207')
        self.detalle = CITACION_DETALLE_OPERACIONAL.objects.create(
            CI_NID=self.ci, EP_NID=self.empresas[2], US_NID=self.actor, CDO_CORIGEN='planificacion',
            CDO_CALMACEN_DESTINO='SBH', CDO_CESTANQUE_DESTINO='TK03', CDO_CINSUMO='Insumo QA',
            CDO_CCODIGO_SAP='800104', CDO_CSAP_OPOR_ID='7991', CDO_CPEDIDO_SAP='10001287',
            CDO_CPROVEEDOR_CODIGO='P77620020', CDO_CTIPO_RECEPCION='IMPORTACION',
            CDO_BREQUIERE_APERTURA_LOTE=True)
        truck = self.camion(self.ci)
        self.nombre = 'Transportes de Carga y Servicios del Sur Limitada X'
        self.assertEqual(len(self.nombre), 51)
        truck.CPA_CTRANSPORTISTA_DECLARADO = self.nombre
        truck.CPA_CRUT_TRANSPORTISTA = '76054309-8'
        truck.CPA_CRUT_CONDUCTOR = '12345678-5'
        truck.CPA_CTELEFONO_CONDUCTOR = '912345678'
        truck.CPA_CCODIGO_PAIS_TELEFONO = '+56'
        truck.save()
        self.etapa(4)
        for evento in ('APRUEBA_AR', 'ENVIA_CD_NEXT', 'AUTORIZA_INGRESO_PLANTA'):
            SYSLOGGER.objects.create(US_NID=self.cd, EP_NID=self.empresas[2], LOG_COPERACION=evento, LOG_CADD1='40321')
        for paso, _ in views.obtener_pasos_operacion_citacion(self.ci)[1]:
            if paso == views.PASO_RESULTADO_CALIDAD:
                break
            self.log(paso)
        self.resultado = RESULTADO_CALIDAD_OPERACION.objects.create(
            CI_NID=self.ci, EP_NID_id=2, PL_NID=self.plan, US_NID=self.calidad,
            RCO_CESTADO='APROBADO', RCO_FINICIO=timezone.now())
        views.guardar_dato_operacion_codigo(self.ci, views.CAMPO_PESO_INFORMADO_GUIA, '22000', self.actor)
        views.guardar_dato_operacion_codigo(self.ci, 'PLAN_LINEA_PEDIDO_SAP',
            json.dumps({'docentry': '7991', 'item_code': '800104', 'line_num': 0}), self.actor)
        self.registro = INGRESO_SAP_SBH.objects.create(
            pk=90, CI_NID=self.ci, clave=uuid.uuid4(), estado='NUEVO',
            preparacion={'confirmado': True, 'fuentes': ingreso.fuentes(self.ci),
                         'usuario': self.cd.pk, 'destino_sap': ingreso.sap_destination(2),
                         'borrador_estado': 'NUEVO', 'borrador_error': 'El borrador requiere persistir el intento antes de SAP.'})
        self.remote = SapReintentoSimulado()
        stack = ExitStack()
        self.addCleanup(stack.close)
        config = SimpleNamespace(company_db='SBO_TST_SBH_USD', username='sim')
        for modulo in (sap, ingreso):
            stack.enter_context(patch.object(modulo, 'SapServiceLayerClient', return_value=self.remote))
            stack.enter_context(patch.object(modulo, 'load_config', return_value=config))
        stack.enter_context(patch.object(sap, '_draft_series', return_value=17))
        stack.enter_context(patch('apps.integrations.sap_b1.recepcion_valorizacion.configuracion_moneda',
            return_value={'moneda_local': 'USD', 'decimales': 2}))
        stack.enter_context(patch('apps.home.sap_di_api._rows', side_effect=self.hana))
        self.saldo = stack.enter_context(patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap',
            return_value={'DocEntry': 7991, 'ItemCode': '800104', 'LineNum': 0, 'unitMsr': 'MT',
                          'OpenQty': 100, 'LineStatus': 'O', 'DocStatus': 'O'}))
        self.client.force_login(self.cd)
        self.url = reverse('ajax_operacion_planta_reintentar_draft_sap_recepcion', args=[40321])
        self.assertIn('default', resolve(self.url).func._non_atomic_requests)
        self.assertEqual(views.obtener_paso_activo_operacion(self.ci)[0], views.PASO_RESULTADO_CALIDAD)

    def hana(self, sql, params, **kwargs):
        if '"SYS"."TABLE_COLUMNS"' in sql:
            return columnas_nombre_transporte(40, 40)
        if '"OPDN"' in sql:
            return []
        raise AssertionError('Consulta SAP inesperada: ' + sql)

    def reintentar(self):
        return self.client.post(self.url, {'_empresa_id': '2'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def verificar_intento(self, estado):
        self.registro.refresh_from_db()
        prep = self.registro.preparacion
        self.assertEqual(prep['borrador_estado'], estado, prep.get('borrador_error'))
        self.assertEqual(len(self.remote.envios), 1)
        self.assertEqual(self.remote.envios[0], (False, True, 'ENVIANDO', prep['borrador_payload']))
        self.assertNotIn('Comments', prep['borrador_payload'])
        self.assertEqual(prep['borrador_payload']['Reference2'], f'TV{self.ci.pk}')
        self.assertEqual(INGRESO_SAP_SBH.objects.filter(CI_NID=self.ci).count(), 1)
        self.assertIsNone(self.registro.docentry)
        self.assertEqual(views.obtener_paso_activo_operacion(self.ci)[0], views.PASO_RESULTADO_CALIDAD)

    def activar_importacion(self):
        from apps.home.services.sbh_ruta_calidad import CLIENTE_CALIDAD_OPCIONAL, variante_nueva
        self.ci.CI_CVARIANTE_SECUENCIA = variante_nueva(
            2, self.ci.CI_CTIPO, self.secuencia, self.detalle.CDO_CTIPO_RECEPCION,
            CLIENTE_CALIDAD_OPCIONAL,
        )
        self.assertIsNotNone(self.ci.CI_CVARIANTE_SECUENCIA)
        self.ci.save(update_fields=['CI_CVARIANTE_SECUENCIA'])
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.ci, OPL_CPASO=views.PASO_ANALISIS_CALIDAD).delete()
        self.resultado.delete()
        self.resultado, _ = views.asegurar_calidad_iniciada(self.ci, self.cd)
        self.registro.preparacion.pop('borrador_error')
        self.registro.save()
        self.assertEqual(views.obtener_paso_activo_operacion(self.ci)[0], views.PASO_RESULTADO_CALIDAD)

    def preparar_descarga(self):
        return self.client.post(reverse('ajax_operacion_planta_guardar_preparacion_descarga', args=[self.ci.pk]), {
            '_empresa_id': '2', 'sitio_descarga': 'Sitio 1', 'bomba_descarga': 'Bomba 1',
        })

    def aprobar(self, usuario):
        self.client.force_login(usuario)
        return self.client.post(reverse('ajax_operacion_planta_registrar_resultado_calidad', args=[self.ci.pk]),
                                {'_empresa_id': '2', 'resultado_calidad': 'APROBADO'})

    def test_importacion_pendiente_solo_cd_concilia_y_calidad_aprueba_tras_cierre(self):
        self.activar_importacion()
        self.assertEqual(self.resultado.RCO_CESTADO, 'PENDIENTE')
        self.assertNotIn('payload', self.registro.preparacion)
        self.assertEqual(self.aprobar(self.cd).status_code, 403)
        for usuario in (self.actor, self.calidad):
            self.client.force_login(usuario)
            self.assertEqual(self.reintentar().status_code, 403)
            self.assertFalse(views.contexto_reintento_manual_draft_sap_recepcion(self.ci, usuario)['habilitado'])
        self.client.force_login(self.cd)
        self.assertTrue(views.contexto_reintento_manual_draft_sap_recepcion(self.ci, self.cd)['habilitado'])
        self.assertEqual(self.preparar_descarga().status_code, 409)
        self.assertFalse(self.remote.envios)
        self.remote.perder_creacion = True
        self.remote.visible = False
        respuesta = self.reintentar()
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.verificar_intento('INCIERTO')
        self.assertEqual(self.preparar_descarga().status_code, 409)
        self.assertEqual(self.reintentar().status_code, 400)
        self.remote.visible = True
        conciliado = self.reintentar()
        self.assertEqual(conciliado.status_code, 200, conciliado.content)
        self.assertEqual(conciliado.json()['docentry'], 4090)
        self.verificar_intento('CONFIRMADO')
        self.assertEqual(self.reintentar().json()['docentry'], 4090)
        self.assertEqual(len(self.remote.posts), 1)
        self.resultado.refresh_from_db()
        self.assertEqual(self.resultado.RCO_CESTADO, 'PENDIENTE')
        respuesta = self.preparar_descarga()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(views.obtener_paso_activo_operacion(self.ci)[0], views.PASO_CICLO_DESCARGA)
        self.assertEqual(self.reintentar().status_code, 409)
        for nombre, _ in views.obtener_pasos_operacion_citacion(self.ci)[1]:
            if nombre == views.PASO_CICLO_DESCARGA or nombre in ('Pesaje Salida', 'Autorizar Salida', 'Confirmar Salida'):
                self.log(nombre)
        self.ci.CI_CESTADO = views.CIT_TERMINADO
        self.ci.CI_FFECHATERMINO = timezone.now()
        self.ci.save()
        cierre = self.ci.CI_FFECHATERMINO
        self.assertTrue(views.operacion_planta_esta_terminada(self.ci))
        self.assertIn('btn-resultado-calidad" data-resultado="APROBADO"', self.pantalla_importacion(self.calidad))
        with patch('apps.home.services.calidad_service.crear_borrador_sap_recepcion_por_calidad_aprobada') as envio:
            respuesta = self.aprobar(self.calidad)
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            self.assertEqual(self.aprobar(self.calidad).status_code, 409)
            envio.assert_not_called()
        self.ci.refresh_from_db()
        self.resultado.refresh_from_db()
        self.assertEqual(self.resultado.RCO_CESTADO, 'APROBADO')
        self.assertEqual(self.resultado.US_NID, self.calidad)
        self.assertIsNotNone(self.resultado.RCO_FCIERRE)
        self.assertEqual((self.ci.CI_CESTADO, self.ci.CI_FFECHATERMINO), (views.CIT_TERMINADO, cierre))
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.ci, OPL_CPASO=views.PASO_ANALISIS_CALIDAD).exists())
        self.assertEqual(len(self.remote.posts), 1)

    def test_importacion_aprobacion_anticipada_no_crea_ni_prepara_borrador(self):
        self.activar_importacion()
        with patch.object(ingreso, 'construir_borrador', side_effect=AssertionError('JSON prematuro')) as construir:
            respuesta = self.aprobar(self.calidad)
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            construir.assert_not_called()
        self.assertFalse(self.remote.envios)
        self.client.force_login(self.cd)
        self.assertEqual(self.reintentar().status_code, 200)
        self.verificar_intento('CONFIRMADO')

    def pantalla_importacion(self, usuario):
        self.client.force_login(usuario)
        respuesta = self.client.get(reverse('operacion_planta_citacion', args=[self.ci.pk]), {'_empresa_id': '2'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content[:250])
        return respuesta.content.decode()

    def test_importacion_panel_resultado_sap_y_perfiles(self):
        import re
        self.activar_importacion()
        for usuario in (self.cd, self.calidad, self.actor):
            html = self.pantalla_importacion(usuario)
            self.assertEqual('Creador borrador SAP' in html, usuario == self.cd)
            self.assertEqual('btn-resultado-calidad" data-resultado="APROBADO"' in html, usuario == self.calidad)
            for campo in ('sitio', 'bomba'):
                self.assertRegex(html, rf'prep-{campo}-descarga"[^>]*disabled')
        self.client.force_login(self.cd)
        self.assertEqual(self.reintentar().status_code, 200)
        html = self.pantalla_importacion(self.cd)
        self.assertIn('DocEntry <strong>4090</strong>', html)
        self.assertNotIn('Creador borrador SAP', html)
        self.assertIn('Calidad pendiente', html)
        for campo in ('sitio', 'bomba'):
            control = re.search(rf'prep-{campo}-descarga"[^>]*>', html)
            self.assertIsNotNone(control)
            self.assertNotIn('disabled', control.group())

    def test_historica_y_nacional_mantienen_el_control_de_analisis(self):
        from apps.home.services import sbh_ruta_calidad as ruta
        self.assertEqual(self.detalle.CDO_CTIPO_RECEPCION, 'IMPORTACION')
        self.assertIsNone(self.ci.CI_CVARIANTE_SECUENCIA)
        self.assertTrue(ingreso.requiere_calidad_planta(self.ci))
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.ci, OPL_CPASO=views.PASO_ANALISIS_CALIDAD).delete()
        self.resultado.RCO_CESTADO = 'PENDIENTE'
        self.resultado.save()
        self.assertEqual(views.obtener_paso_activo_operacion(self.ci)[0], views.PASO_ANALISIS_CALIDAD)
        self.assertEqual(self.reintentar().status_code, 409)
        self.assertFalse(self.remote.envios)
        self.assertIsNone(ruta.variante_nueva(
            1, 'RECEPCION', self.secuencia, 'IMPORTACION', ruta.CLIENTE_CALIDAD_OPCIONAL,
        ))
        self.detalle.CDO_CTIPO_RECEPCION = 'NACIONAL'
        self.detalle.save(update_fields=['CDO_CTIPO_RECEPCION'])
        self.ci.refresh_from_db()
        self.ci.CI_CVARIANTE_SECUENCIA = ruta.IMPORTACION_CALIDAD_OPCIONAL
        self.assertFalse(ruta.calidad_opcional(self.ci))
        self.assertEqual(views.obtener_paso_activo_operacion(self.ci)[0], views.PASO_ANALISIS_CALIDAD)
        self.assertFalse(views.contexto_reintento_manual_draft_sap_recepcion(self.ci, self.cd).get('manual_resultado'))

    def test_toma_completa_inicia_pendiente_sin_avance_ficticio(self):
        self.activar_importacion()
        self.resultado.delete()
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.ci, OPL_CPASO=views.PASO_TOMA_MUESTRA).delete()
        self.assertEqual(views.obtener_paso_activo_operacion(self.ci)[0], views.PASO_TOMA_MUESTRA)
        self.assertEqual(self.reintentar().status_code, 409)
        self.assertEqual(self.aprobar(self.calidad).status_code, 409)
        self.client.force_login(self.cd)
        with patch.object(views, '_finalizar_tiempo_toma_muestra', return_value={'fin_iso': timezone.now().isoformat()}):
            respuesta = self.client.post(reverse('operacion_planta_guardar_paso', args=[self.ci.pk]),
                                         {'paso': views.PASO_TOMA_MUESTRA, '_empresa_id': '2'},
                                         HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(respuesta.status_code, 200, respuesta.content[:350])
        self.assertEqual(views.obtener_paso_activo_operacion(self.ci)[0], views.PASO_RESULTADO_CALIDAD)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=self.ci).RCO_CESTADO, 'PENDIENTE')
        self.assertFalse(self.remote.envios)

    def test_docentry_sin_lectura_confirmada_no_permite_descargar(self):
        self.activar_importacion()
        self.registro.preparacion.update(borrador_estado='INCIERTO', borrador_docentry=4090)
        self.registro.save()
        estado = views.contexto_reintento_manual_draft_sap_recepcion(self.ci, self.cd)
        self.assertFalse(estado['draft_existente'])
        self.assertEqual(self.preparar_descarga().status_code, 409)
        ciclo = self.client.post(reverse('ajax_operacion_planta_iniciar_ciclo_descarga', args=[self.ci.pk]),
                                 {'_empresa_id': '2', 'tipo_descarga': 'Descarga Estanque'})
        self.assertEqual(ciclo.status_code, 409, ciclo.content)
        self.assertIsNone(views._leer_metadata_preparacion_descarga(self.ci))
        self.assertIsNone(views._leer_metadata_ciclo_descarga(self.ci))
        self.assertFalse(self.remote.envios)

    def test_importacion_rechazo_sap_conserva_bloqueo(self):
        self.activar_importacion()
        self.remote.rechazar = True
        self.assertEqual(self.reintentar().status_code, 400)
        self.assertEqual(self.preparar_descarga().status_code, 409)
        self.verificar_intento('INCIERTO')
        self.assertIn('Rechazo SAP simulado', views.error_borrador_estanque_sbh_para_avanzar(self.ci))

    def test_40321_post_real_persiste_intento_y_reutiliza_el_borrador(self):
        with patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': False}):
            respuesta = self.reintentar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json()['docentry'], 4090)
        self.assertFalse(respuesta.json()['reused'])
        self.verificar_intento('CONFIRMADO')
        aviso = respuesta.json()['aviso_transporte']
        self.assertIn('51 a 40 caracteres', aviso)
        self.assertIn('Portería', aviso)
        campo = 'U_NXNombreTransporte'
        self.assertEqual(self.remote.posts[0][campo], self.nombre[:40])
        self.assertEqual(self.registro.preparacion['payload'][campo], self.nombre)
        self.assertEqual(ingreso.sbh_transporte.cabecera(self.ci)[campo], self.nombre)
        linea = self.remote.posts[0]['DocumentLines'][0]
        self.assertEqual((linea['WarehouseCode'], linea['Quantity'], linea['BaseEntry']), ('TK03', 22, 7991))
        self.assertNotIn('BatchNumbers', linea)
        repetido = self.reintentar()
        self.assertEqual(repetido.status_code, 200, repetido.content)
        self.assertTrue(repetido.json()['reused'])
        self.assertEqual(repetido.json()['docentry'], 4090)
        self.assertEqual(repetido.json()['aviso_transporte'], aviso)
        self.assertEqual(len(self.remote.posts), 1)
        self.verificar_intento('CONFIRMADO')

    def test_post_con_atomic_requests_habilitado(self):
        with patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': True}):
            respuesta = self.reintentar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.verificar_intento('CONFIRMADO')

    def test_rechazo_persiste_error_y_prohibe_repetir_escritura(self):
        self.remote.rechazar = True
        self.assertEqual(self.reintentar().status_code, 400)
        self.verificar_intento('INCIERTO')
        self.assertIn('Rechazo SAP simulado', self.registro.preparacion['borrador_error'])
        self.assertFalse(self.registro.preparacion.get('borrador_docentry'))
        self.assertEqual(self.reintentar().status_code, 400)
        self.verificar_intento('INCIERTO')

    def test_respuesta_perdida_concilia_por_referencia_sin_otro_post(self):
        self.remote.perder_creacion = True
        self.remote.visible = False
        self.assertEqual(self.reintentar().status_code, 400)
        self.verificar_intento('INCIERTO')
        self.assertIn('Respuesta POST perdida', self.registro.preparacion['borrador_error'])
        self.assertEqual(self.reintentar().status_code, 400)
        self.verificar_intento('INCIERTO')
        self.remote.visible = True
        respuesta = self.reintentar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json()['docentry'], 4090)
        self.assertIn('51 a 40 caracteres', respuesta.json()['aviso_transporte'])
        self.assertTrue(respuesta.json()['reused'])
        self.verificar_intento('CONFIRMADO')
        self.assertEqual(len(self.remote.posts), 1)

    def test_archivada_sin_permiso_o_sin_calidad_no_envia(self):
        self.client.force_login(self.calidad)
        self.assertEqual(self.reintentar().status_code, 403)
        self.client.force_login(self.cd)
        CITACION.objects.filter(pk=40321).update(CI_BARCHIVADO=True)
        self.assertEqual(self.reintentar().status_code, 409)
        CITACION.objects.filter(pk=40321).update(CI_BARCHIVADO=False)
        self.resultado.RCO_CESTADO = 'PENDIENTE'
        self.resultado.save(update_fields=['RCO_CESTADO'])
        self.assertEqual(self.reintentar().status_code, 409)
        self.assertFalse(self.remote.envios)

    def test_sociedad_distinta_bloquea_el_envio(self):
        self.registro.preparacion['destino_sap']['company_db'] = 'OTRA_SOCIEDAD'
        self.registro.save(update_fields=['preparacion'])
        respuesta = self.reintentar()
        self.assertFalse(respuesta.json()['success'])
        self.assertEqual(respuesta.status_code, 400)
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.preparacion['destino_sap']['company_db'], 'OTRA_SOCIEDAD')
        self.assertFalse(self.remote.envios)

    def test_tk_distinto_del_confirmado_no_envia(self):
        self.registro.preparacion['codigo_estanque_confirmado'] = 'TK04'
        self.registro.save(update_fields=['preparacion'])
        respuesta = self.reintentar()
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn('estanque', respuesta.json()['message'])
        self.assertFalse(self.remote.envios)

    def test_archivo_entre_revision_y_reserva_bloquea_el_post(self):
        def consultar(*args, **kwargs):
            CITACION.objects.filter(pk=40321).update(CI_BARCHIVADO=True)
            return self.saldo.return_value
        self.saldo.side_effect = consultar
        respuesta = self.reintentar()
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn('vigente', respuesta.json()['message'])
        self.assertFalse(self.remote.envios)
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.preparacion['borrador_estado'], 'NUEVO')

    def test_servicio_sigue_rechazando_una_transaccion_exterior(self):
        with transaction.atomic(), self.assertRaisesRegex(ValueError, 'persistir el intento antes de SAP'):
            ingreso.generar_borrador(self.ci, self.cd, None)
        self.assertFalse(self.remote.envios)
