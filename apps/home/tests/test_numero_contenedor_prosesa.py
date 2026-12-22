import json
import uuid
from unittest.mock import patch

from django.db import transaction
from django.test import TestCase
from apps.home import views
from apps.home.services import apertura_lote as apertura
from apps.home.models import DATO_OPERACION, CITACION_ITEM, ITEM
from apps.home.tests import test_transferencia_sbh_peso_revision as fixture
from apps.home.tests.test_revision_estanque_sbh_peso_mt import modal_en_chrome


class NumeroContenedorProsesaTests(TestCase):
    setUpTestData = classmethod(fixture.TransferenciaSbhPesoRevisionTests.setUpTestData.__func__)
    request = fixture.TransferenciaSbhPesoRevisionTests.request

    def setUp(self):
        consulta = patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap', return_value={
            'DocEntry': 6618, 'ItemCode': '800099', 'LineNum': 0, 'DocStatus': 'O',
            'LineStatus': 'O', 'OpenQty': '100', 'unitMsr': 'MT',
        })
        consulta.start()
        self.addCleanup(consulta.stop)
        self.secuencia.SE_CCODIGO = 'RECEPCION_PROSESA_PISO_1'
        self.secuencia.save()
        self.detalle.CDO_CBL_CONTENEDOR = 'HEREDADO'
        self.detalle.CDO_CBL = 'BL-PLAN'
        self.detalle.CDO_CTIPO_RECEPCION = 'NACIONAL'
        self.detalle.CDO_CPEDIDO_SAP = 'QA-PEDIDO'
        self.detalle.CDO_CPROVEEDOR_CODIGO = 'QA-PROVEEDOR'
        self.detalle.CDO_CPRODUCTOR = 'Proveedor QA'
        self.detalle.CDO_CALMACEN_DESTINO = 'PROSESA'
        self.detalle.CDO_CESTANQUE_DESTINO = 'PROSESA_PISO'
        self.detalle.save()
        item = ITEM.objects.create(EP_NID=self.empresa, IT_CCODIGO='QA', IT_CNOMBRE='QA')
        CITACION_ITEM.objects.create(CI_NID=self.citacion, EP_NID=self.empresa, IT_NID=item)
        no_red = patch('requests.sessions.Session.request', side_effect=AssertionError('Integracion externa prohibida'))
        no_red.start()
        self.addCleanup(no_red.stop)

    def revision(self):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            r = views.PLANIFICACION_CITACION_REVISION_ASISTENTE(self.request(self.ar, 'get'), self.citacion.pk)
        self.assertEqual(r.status_code, 200, r.content)
        return json.loads(r.content)

    def aprobar(self, numero, *, bl='', lote=''):
        peso = '25' if views.unidad_peso_guia_revision_recepcion(self.citacion) == 'MT' else '25000'
        with patch.object(views, 'Verificar_empresa', return_value=2):
            return views.APROBAR_CAMION_ASISTENTE(self.request(self.ar, data={
                'numero_contenedor': numero, 'lote_contenedor': lote, 'bl': bl,
                'peso_informado_guia': peso, 'datos_validados': 'true',
            }), self.citacion.pk)

    def test_vacio_bloquea_servidor_y_no_persiste_con_ambas_modalidades(self):
        for apertura in (False, True):
            for numero in ('', '   ', 'A' * 129):
                with self.subTest(apertura=apertura, numero=numero):
                    self.detalle.CDO_BREQUIERE_APERTURA_LOTE = apertura
                    self.detalle.save()
                    r = self.aprobar(numero)
                    self.assertEqual(r.status_code, 400)
                    respuesta = json.loads(r.content)
                    self.assertEqual(respuesta['field'], 'numero_contenedor')
                    if not numero.strip():
                        self.assertEqual(respuesta['message'], 'Ingrese el número de contenedor')
                    self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
                        CAMP_NID__CA_CCODIGO=views.CAMPO_NUMERO_CONTENEDOR_PROSESA).exists())

    def test_confirmado_persiste_separado_y_piso2_recupera_por_guia(self):
        for apertura in (False, True):
            with self.subTest(apertura=apertura), transaction.atomic():
                self.detalle.CDO_BREQUIERE_APERTURA_LOTE = apertura
                self.detalle.save()
                inicial = self.revision()
                self.assertTrue(inicial['requiere_numero_contenedor_prosesa'])
                self.assertEqual(inicial['campos_validacion']['numero_contenedor'], '')
                r = self.aprobar('  TLLU3391353  ')
                self.assertEqual(r.status_code, 200, r.content)
                dato = DATO_OPERACION.objects.get(CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO=views.CAMPO_NUMERO_CONTENEDOR_PROSESA)
                self.assertEqual(dato.DO_CVALOR, 'TLLU3391353')
                self.assertEqual(dato.US_NID_id, self.ar.pk)
                self.assertIsNotNone(dato.DO_FFECHAREGISTRO)
                reabierto = self.revision()
                self.assertEqual(reabierto['campos_validacion']['numero_contenedor'], 'TLLU3391353')
                self.assertEqual(reabierto['validacion_asistente']['Número de contenedor'], 'TLLU3391353')
                self.assertEqual(views.resolver_contenedor_prosesa_piso_1(self.citacion)[0], 'TLLU3391353')
                self.detalle.refresh_from_db()
                self.assertEqual(self.detalle.CDO_CBL_CONTENEDOR, 'HEREDADO')
                self.assertEqual(self.detalle.CDO_CBL, 'BL-PLAN')
                self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO='SAP_LOTE_INGRESO_PROSESA_PISO1').exists())
                self.citacion.CI_CESTADO = views.ESTADO_PROSESA_ESPERANDO_RETIRO
                self.citacion.save(update_fields=['CI_CESTADO'])
                origen, datos = views.cargar_snapshot_prosesa_piso_2('GUIA-TEST')
                self.assertEqual(origen.pk, self.citacion.pk)
                self.assertEqual(datos['contenedor'], 'TLLU3391353')
                with patch.object(views, 'Verificar_empresa', return_value=2):
                    respuesta = views.PROSESA_PISO_2_CARGAR_ORIGEN(self.request(self.ar, 'get', {'guia': 'GUIA-TEST'}))
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                self.assertEqual(json.loads(respuesta.content)['datos']['contenedor'], 'TLLU3391353')
                transaction.set_rollback(True)

    def test_modal_chrome_bloquea_vacio_envia_confirmado_y_reabre(self):
        casos = []
        for apertura in (False, True):
            self.detalle.CDO_BREQUIERE_APERTURA_LOTE = apertura
            self.detalle.save()
            data = self.revision()
            casos.extend([
                {'data': data, 'entrada': '25'}, {'data': data, 'entrada': '25', 'numeroContenedor': 'TLLU3391353'},
            ])
        resultados = modal_en_chrome(casos)
        self.assertTrue(resultados[0]['contenedorRequired'])
        for posicion in (0, 2):
            self.assertTrue(resultados[posicion]['contenedorErrorVisible'])
            self.assertEqual(resultados[posicion]['contenedorError'], 'Ingrese el número de contenedor')
            self.assertEqual(resultados[posicion]['contenedorInvalido'], 'true')
        for posicion in (1, 3):
            self.assertFalse(resultados[posicion]['contenedorErrorVisible'])
        self.assertTrue(resultados[0]['bloqueado'])
        self.assertIsNone(resultados[0]['enviado'])
        self.assertFalse(resultados[1]['bloqueado'])
        self.assertEqual(resultados[1]['enviado']['numero_contenedor'], 'TLLU3391353')
        self.assertTrue(resultados[2]['bloqueado'])
        self.assertIsNone(resultados[2]['enviado'])
        self.assertFalse(resultados[3]['bloqueado'])
        self.assertEqual(resultados[3]['enviado']['numero_contenedor'], 'TLLU3391353')
        self.assertEqual(self.aprobar('TLLU3391353').status_code, 200)
        reabierto = modal_en_chrome([{'data': self.revision()}])[0]
        self.assertEqual(reabierto['numeroContenedor'], 'TLLU3391353')

    def test_apertura_guardada_y_cancelada_conserva_borrador_y_separa_identificadores(self):
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        self.detalle.save()
        inicial = self.revision()
        self.assertEqual(inicial['campos_validacion']['numero_contenedor'], '')
        self.assertTrue(inicial['apertura_lote']['url'])
        apertura.confirmar_sui(self.citacion, self.ar, 'SUI-QA')
        filas = [{'id': str(uuid.uuid4()), 'sui_reporte': 'REPORTE-QA', 'sernapesca': 'SERNA-QA',
                  'cantidad': '25', 'elaboracion': '2026-06-15', 'vencimiento': '2027-05-15'}]
        with patch('apps.home.sap_di_api.consultar_catalogo_sernapesca', return_value=[
            {'Code': 'SERNA-QA', 'Name': 'Producto QA', 'Canceled': 'N'},
        ]):
            apertura.guardar(self.citacion, self.ar, {'version': 0, 'numero_guia': 'GUIA-TEST',
                'unidad': 'MT', 'grupos': [{'id': str(uuid.uuid4()), 'filas': filas}]}, 'MT')
        guardado = apertura.cargar(self.citacion)
        despues = self.revision()
        self.assertEqual(despues['campos_validacion']['numero_contenedor'], '')
        self.assertEqual(despues['apertura_lote']['resumen']['grupos'], 1)
        casos = [{'data': inicial, 'regresoData': regreso, 'entrada': '25',
            'numeroContenedor': 'TLLU3391353', 'bl': 'BL-QA', 'lote': 'LOTE-QA'} for regreso in (inicial, despues)]
        casos.append({**casos[-1], 'numeroContenedor': ''})
        resultados = modal_en_chrome(casos)
        for resultado in resultados[:2]:
            self.assertEqual(resultado['numeroContenedor'], 'TLLU3391353')
            self.assertEqual(resultado['enviado']['numero_contenedor'], 'TLLU3391353')
            self.assertEqual(resultado['enviado']['bl'], 'BL-QA')
            self.assertEqual(resultado['enviado']['lote_contenedor'], 'LOTE-QA')
            self.assertEqual(resultado['enviado']['peso_informado_guia'], '25000')
            self.assertTrue(resultado['borradorConsumido'])
        self.assertIn('1 grupos', resultados[1]['resumenApertura'])
        self.assertTrue(resultados[2]['bloqueado'])
        self.assertTrue(resultados[2]['contenedorErrorVisible'])
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=views.CAMPO_NUMERO_CONTENEDOR_PROSESA).exists())
        respuesta = self.aprobar('TLLU3391353', bl='BL-QA', lote='LOTE-QA')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(apertura.cargar(self.citacion), guardado)
        bl = DATO_OPERACION.objects.get(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=apertura.CAMPO_BL_REVISION)
        self.assertEqual(json.loads(bl.DO_CVALOR)['bl'], 'BL-QA')
        self.assertEqual(apertura.lote_contenedor_explicito_revision(self.citacion), 'LOTE-QA')
        self.assertEqual(views.resolver_contenedor_prosesa_piso_1(self.citacion)[0], 'TLLU3391353')
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO='SAP_LOTE_INGRESO_PROSESA_PISO1').exists())

    def test_otras_secuencias_no_exigen_numero(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_BODEGA_EXTERNA'
        self.secuencia.save()
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = False
        self.detalle.save()
        self.assertFalse(self.revision()['requiere_numero_contenedor_prosesa'])
        self.assertEqual(self.aprobar('').status_code, 200)

    def test_piso2_oculta_peso_en_chrome_independiente_de_apertura(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_PROSESA_PISO_2'
        self.secuencia.save()
        casos = []
        for apertura in (False, True):
            self.detalle.CDO_BREQUIERE_APERTURA_LOTE = apertura
            self.detalle.save()
            data = self.revision()
            self.assertTrue(data['es_prosesa_piso_2'])
            self.assertFalse(data['requiere_peso_informado_guia'])
            self.assertEqual(views.unidad_peso_guia_revision_recepcion(self.citacion), '')
            casos.append({'data': data})
        for resultado in modal_en_chrome(casos):
            self.assertIsNone(resultado['visible'])
            self.assertFalse(resultado['required'])
            self.assertFalse(resultado['bloqueado'])
            self.assertEqual(resultado['enviado']['peso_informado_guia'], '')

    def test_piso1_sigue_exigiendo_peso_con_y_sin_apertura(self):
        for apertura in (False, True):
            self.detalle.CDO_BREQUIERE_APERTURA_LOTE = apertura
            self.detalle.save()
            self.assertTrue(self.revision()['requiere_peso_informado_guia'])
            with patch.object(views, 'Verificar_empresa', return_value=2):
                response = views.APROBAR_CAMION_ASISTENTE(self.request(self.ar, data={
                    'numero_contenedor': 'TLLU3391353', 'datos_validados': 'true',
                }), self.citacion.pk)
            self.assertEqual(response.status_code, 400)
            self.assertIn('peso informado', json.loads(response.content)['message'])
            self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
                CAMP_NID__CA_CCODIGO=views.CAMPO_PESO_INFORMADO_GUIA).exists())
