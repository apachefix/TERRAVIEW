"""Reproduce #40279 e intento 89 después de Calidad con el POST real y SAP simulado."""
import json
import uuid
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import (CITACION, CITACION_DETALLE_OPERACIONAL, CITACION_DOCUMENTO,
    INGRESO_SAP_SBH, OPERACION_PLANTA_LOG, RESULTADO_CALIDAD_OPERACION, SYSLOGGER)
from apps.home.services import ingreso_sap_sbh as ingreso
from apps.home.tests import test_muestreo_patio as fixtures
from apps.home.tests.test_sbh_transporte_borrador import columnas_nombre_transporte
from apps.home.tests.test_recepcion_borrador_sbh import SapSimulado
from apps.integrations.sap_b1 import sap_recepcion as sap


class SapEstanqueSimulado(SapSimulado):
    def get_json(self, path, context):
        if path == 'PurchaseOrders(4134)':
            return {'DocEntry': 4134, 'CardCode': 'P77424780', 'DocCurrency': 'USD',
                    'DiscountPercent': 3, 'DocumentLines': [dict(self.linea)]}
        if path == "Warehouses('TK05')":
            return {'WarehouseCode': 'TK05', 'Inactive': 'tNO'}
        if '?' in path:
            return {'value': []}
        return super().get_json(path, context)


class ReconfirmacionDocumentalEstanqueTests(TransactionTestCase):
    camion = fixtures.MuestreoPatioTests.camion
    etapa = fixtures.MuestreoPatioTests.etapa
    log = fixtures.MuestreoPatioTests.log

    def setUp(self):
        fixtures.MuestreoPatioTests.setUpTestData.__func__(type(self))
        self.citacion = CITACION.objects.create(id=40279, US_NID=self.actor, EP_NID=self.empresas[2],
            PL_NID=self.plan, SC_NID=self.secuencia, CI_FFECHACITACION=timezone.now(), CI_NCUPO=1,
            CI_CTIPO='RECEPCION', CI_CESTADO='EN PROCESO', CI_BMUESTREO_PATIO=False,
            CI_CTIPODOCUMENTO='GD', CI_CNUMERODOCUMENTO='525022')
        self.detalle = CITACION_DETALLE_OPERACIONAL.objects.create(CI_NID=self.citacion,
            EP_NID=self.empresas[2], US_NID=self.actor, CDO_CORIGEN='planificacion',
            CDO_CALMACEN_DESTINO='SBH', CDO_CESTANQUE_DESTINO='TK05', CDO_CINSUMO='Aceite QA',
            CDO_CCODIGO_SAP='950041', CDO_CSAP_OPOR_ID='4134', CDO_CPEDIDO_SAP='10000702',
            CDO_CPROVEEDOR_CODIGO='P77424780', CDO_CTIPO_RECEPCION='IMPORTACION', CDO_BREQUIERE_APERTURA_LOTE=False)
        self.truck = self.camion(self.citacion)
        self.truck.CPA_CTRANSPORTISTA_DECLARADO = 'PUESTO EN PLANTA'
        self.truck.CPA_CRUT_CONDUCTOR = '12345678-5'
        self.truck.CPA_CTELEFONO_CONDUCTOR = '912345678'
        self.truck.CPA_CCODIGO_PAIS_TELEFONO = '+56'
        self.truck.CPA_CRUT_TRANSPORTISTA = ''
        self.truck.save()
        self.etapa(4)
        for evento in ('APRUEBA_AR', 'ENVIA_CD_NEXT', 'AUTORIZA_INGRESO_PLANTA'):
            SYSLOGGER.objects.create(US_NID=self.cd, EP_NID=self.empresas[2], LOG_COPERACION=evento,
                                     LOG_CADD1=str(self.citacion.pk))
        for paso, _ in views.obtener_pasos_operacion_citacion(self.citacion)[1]:
            if paso == views.PASO_RESULTADO_CALIDAD:
                break
            self.log(paso)
        self.resultado = RESULTADO_CALIDAD_OPERACION.objects.create(CI_NID=self.citacion, EP_NID_id=2,
            PL_NID=self.plan, US_NID=self.calidad, RCO_CESTADO='APROBADO', RCO_FINICIO=timezone.now())
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '26600', self.actor)
        views.guardar_dato_operacion_codigo(self.citacion, 'PLAN_LINEA_PEDIDO_SAP',
            json.dumps({'docentry': '4134', 'item_code': '950041', 'line_num': 0}), self.actor)
        CITACION_DOCUMENTO.objects.create(CI_NID=self.citacion, EP_NID=self.empresas[2],
            CD_CTIPO=CITACION_DOCUMENTO.TIPO_GUIA, CD_CRUTA_ARCHIVO='guia-525022.pdf',
            CD_CNOMBRE_ARCHIVO='guia-525022.pdf', US_SUBE_NID=self.actor)
        self.registro = INGRESO_SAP_SBH.objects.create(id=89, CI_NID=self.citacion, clave=uuid.uuid4(),
            estado='NUEVO', preparacion={'confirmado': True, 'fuentes': ingreso.fuentes(self.citacion),
                'usuario': self.cd.pk, 'destino_sap': ingreso.sap_destination(2), 'borrador_estado': 'NUEVO',
                'borrador_error': 'Falta RUT del transportista.'})
        self.truck.CPA_CRUT_TRANSPORTISTA = '76054309-8'
        self.truck.save(update_fields=['CPA_CRUT_TRANSPORTISTA'])
        self.remote = SapEstanqueSimulado('MT')
        self.remote.linea['ItemCode'] = '950041'
        self.remote.docentry = 4089
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        config = SimpleNamespace(company_db='SBO_TST_SBH_USD', username='sim')
        for objeto in (sap, ingreso):
            self.stack.enter_context(patch.object(objeto, 'SapServiceLayerClient', return_value=self.remote))
            self.stack.enter_context(patch.object(objeto, 'load_config', return_value=config))
        self.stack.enter_context(patch.object(sap, '_draft_series', return_value=17))
        self.stack.enter_context(patch('apps.integrations.sap_b1.recepcion_valorizacion.configuracion_moneda',
            return_value={'moneda_local': 'USD', 'decimales': 2}))
        self.stack.enter_context(patch('apps.home.sap_di_api._rows', side_effect=self.leer_hana))
        self.stack.enter_context(patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap',
            return_value={'DocEntry': 4134, 'ItemCode': '950041', 'LineNum': 0, 'unitMsr': 'MT',
                          'OpenQty': 50, 'LineStatus': 'O', 'DocStatus': 'O'}))
        self.client.force_login(self.cd)
        self.url = reverse('pla_citacion_estanque', args=[40279])
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_RESULTADO_CALIDAD)

    def leer_hana(self, sql, params, **kwargs):
        if '"SYS"."TABLE_COLUMNS"' in sql:
            return columnas_nombre_transporte(80, 80)
        if '"OPDN"' in sql:
            return []
        raise AssertionError('Consulta HANA inesperada: ' + sql)

    def renovar(self, **datos):
        return self.client.post(self.url, {'accion': 'renovar_confirmacion_documental', 'almacen': 'SBH',
            'estanque': 'TK05', 'documentos_revisados': '1', **datos})

    def test_40279_reconfirma_y_crea_un_borrador_sin_repetir_calidad(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        datos = respuesta.json()
        self.assertTrue(datos['estanque_confirmado'])
        self.assertFalse(datos['confirmacion_documental_vigente'])
        self.assertTrue(datos['puede_renovar_confirmacion_documental'])
        self.assertTrue(datos['enviado_siguiente'])
        self.assertFalse(datos['puede_editar'])
        self.assertFalse(datos['puede_avanzar'])
        self.assertEqual(datos['estanque_destino'], 'TK05')
        etapa = self.citacion.ETAPA_ACTUAL.pk
        logs = list(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).values_list('pk', flat=True))
        clave = self.registro.clave
        original = self.remote.post_draft
        def enviar(payload):
            self.assertFalse(connection.in_atomic_block)
            self.assertTrue(ingreso.confirmacion_documental_vigente(self.citacion))
            return original(payload)
        self.remote.post_draft = enviar
        respuesta = self.renovar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.registro.refresh_from_db()
        self.assertEqual((self.registro.pk, self.registro.clave), (89, clave))
        self.assertEqual(self.registro.preparacion['borrador_estado'], 'CONFIRMADO', self.registro.preparacion)
        self.assertEqual(self.registro.preparacion['borrador_docentry'], 4089)
        self.assertEqual(len(self.remote.posts), 1)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['WarehouseCode'], 'TK05')
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 26.6)
        self.assertEqual(self.remote.draft['U_NXRutTransporte'], '76054309-8')
        self.citacion.refresh_from_db()
        self.assertEqual(self.citacion.ETAPA_ACTUAL.pk, etapa)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_RESULTADO_CALIDAD)
        self.assertEqual(list(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion).values_list('pk', flat=True)), logs)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=self.citacion).count(), 1)
        self.assertEqual(RESULTADO_CALIDAD_OPERACION.objects.get(pk=self.resultado.pk).RCO_CESTADO, 'APROBADO')
        self.assertEqual(self.renovar().status_code, 409)
        self.assertEqual(len(self.remote.posts), 1)
        self.assertFalse(self.client.get(self.url).json()['puede_renovar_confirmacion_documental'])

    def test_rechaza_destino_documentos_peso_y_rut_invalidos(self):
        for datos in ({'estanque': 'TK06'}, {'almacen': 'CANOPY'}, {'documentos_revisados': ''}):
            with self.subTest(datos=datos):
                self.assertNotEqual(self.renovar(**datos).status_code, 200)
        self.truck.CPA_CRUT_TRANSPORTISTA = 'INVALIDO'
        self.truck.save(update_fields=['CPA_CRUT_TRANSPORTISTA'])
        respuesta = self.renovar()
        self.assertEqual(respuesta.status_code, 409)
        self.assertIn('RUT del transportista', respuesta.json()['message'])
        self.truck.CPA_CRUT_TRANSPORTISTA = '76054309-8'
        self.truck.save(update_fields=['CPA_CRUT_TRANSPORTISTA'])
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '0', self.actor)
        self.assertNotEqual(self.renovar().status_code, 200)
        self.assertFalse(self.remote.posts)
        self.detalle.refresh_from_db()
        self.assertEqual(self.detalle.CDO_CESTANQUE_DESTINO, 'TK05')

    def test_no_renueva_con_borrador_o_envio_incierto(self):
        for estado, docentry in (('ENVIANDO', None), ('INCIERTO', None), ('CONFIRMADO', 4089)):
            with self.subTest(estado=estado):
                prep = {**self.registro.preparacion, 'borrador_estado': estado, 'borrador_docentry': docentry}
                INGRESO_SAP_SBH.objects.filter(pk=89).update(preparacion=prep)
                self.assertEqual(self.renovar().status_code, 409)
                self.assertFalse(self.client.get(self.url).json()['puede_renovar_confirmacion_documental'])
                self.assertFalse(self.remote.posts)

    def test_solo_asistente_cd_autorizado(self):
        self.client.force_login(self.calidad)
        self.assertEqual(self.renovar().status_code, 403)
        self.assertFalse(self.remote.posts)
