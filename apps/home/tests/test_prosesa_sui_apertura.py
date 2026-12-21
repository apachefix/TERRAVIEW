"""SUI comun de Prosesa con conservacion de reportes por fila."""
import copy
import json
from unittest.mock import patch
from django.test import TestCase
from apps.home import views, apertura_lote_views as web
from apps.home.services import apertura_lote as apertura
from apps.home.models import DATO_OPERACION
from apps.home.tests import test_confirmar_sui_estanque as fixture

REQUISITO_REAL = apertura.requisito

class SuiProsesaTests(TestCase):
    setUpTestData = classmethod(fixture.ConfirmarSuiEstanqueTests.setUpTestData.__func__)
    crear_citacion = fixture.ConfirmarSuiEstanqueTests.crear_citacion
    request = fixture.ConfirmarSuiEstanqueTests.request
    datos = fixture.ConfirmarSuiEstanqueTests.datos
    confirmar = fixture.ConfirmarSuiEstanqueTests.confirmar
    estado = fixture.ConfirmarSuiEstanqueTests.estado
    dato = fixture.ConfirmarSuiEstanqueTests.dato

    def setUp(self):
        fixture.ConfirmarSuiEstanqueTests.setUp(self)
        self.secuencia.SE_CCODIGO = views.SECUENCIA_RECEPCION_PROSESA_PISO_1
        self.secuencia.save()

    def test_mismo_bloque_y_confirmacion_persistente_sin_consultar_sap(self):
        response = self.request(metodo='get')
        self.assertContains(response, 'id="sui-comun"')
        self.assertContains(response, 'id="confirmar-sui"')
        self.assertContains(response, 'data-conservar-sui-fila="true"')
        with patch.object(web, 'unidad_pedido', side_effect=AssertionError('Sin SAP al confirmar')):
            self.assertEqual(self.confirmar('000123').status_code, 200)
        self.assertEqual(self.estado(), {'sui_comun': '000123', 'sui_confirmado': True})
        self.assertEqual(apertura.cargar(self.citacion)['version'], 0)
        self.assertContains(self.request(metodo='get'), 'value="000123" readonly')
        self.assertEqual(self.confirmar('000123').status_code, 200)
        self.assertEqual(self.confirmar('OTRO').status_code, 400)

    def test_operacion_muestra_guia_real_apertura_y_sui_confirmado_al_releer(self):
        self.citacion.CI_CNUMERODOCUMENTO = '78543'
        self.citacion.save(update_fields=['CI_CNUMERODOCUMENTO'])
        self.assertEqual(self.confirmar('QA-SUI-OPERACION').status_code, 200)
        for _ in range(2):
            self.citacion.refresh_from_db()
            datos = views.datos_recepcion_sbh_operacion(self.citacion, views.detalle_operacional_dict(self.citacion))
            self.assertEqual(datos['Apertura de lote'], 'Sí')
            self.assertEqual(datos['Guía'], views.resolver_numero_guia_operacion(self.citacion))
            self.assertEqual(datos['SUI'], 'QA-SUI-OPERACION (común confirmado)')

    def test_operacion_reportes_por_lote_no_se_convierten_en_sui_comun(self):
        detalle = self.datos()
        detalle.pop('accion')
        detalle['version'] = 1
        detalle['grupos'] = detalle['grupos'][:2]
        for grupo, reporte in zip(detalle['grupos'], ['REPORTE-A', 'REPORTE-B']):
            grupo['filas'][0]['sui_reporte'] = reporte
        views.guardar_dato_operacion_codigo(self.citacion, apertura.CAMPO_APERTURA, json.dumps(detalle), self.actor)
        datos = views.datos_recepcion_sbh_operacion(self.citacion, views.detalle_operacional_dict(self.citacion))
        self.assertEqual(datos['SUI'], 'Registrado por lote')
        self.assertIn('REPORTE-A', datos['SUI / reportes por lote'])
        self.assertIn('REPORTE-B', datos['SUI / reportes por lote'])
        self.assertEqual(apertura.cargar(self.citacion), detalle)

    def test_operacion_apertura_no_y_sin_confirmar_no_consulta_sap(self):
        detalle = views.detalle_operacional_dict(self.citacion)
        for requerido, esperado in [(False, 'No'), (None, 'Sin confirmar')]:
            with patch.object(apertura, 'requisito', wraps=REQUISITO_REAL):
                datos = views.datos_recepcion_sbh_operacion(self.citacion, dict(detalle, requiere_apertura_lote=requerido))
            self.assertEqual(datos['Apertura de lote'], esperado)

    def test_obligatoriedad_y_maximo_30_como_estanque(self):
        for valor in ('', ' ', 'X' * 31, 123):
            with self.subTest(valor=valor):
                self.assertEqual(self.confirmar(valor).status_code, 400)
        response = self.request(self.datos())
        self.assertEqual(response.status_code, 400)
        self.assertIn(apertura.SUI_SIN_CONFIRMAR, json.loads(response.content)['message'])
        self.assertEqual(self.confirmar('0' * 30).status_code, 200)

    def test_sui_comun_solo_completa_filas_vacias(self):
        self.assertEqual(self.confirmar('SUI-COMUN-PROSESA').status_code, 200)
        datos = self.datos()
        datos['grupos'][0]['filas'][0]['sui_reporte'] = 'REPORTE-ANTERIOR'
        datos['grupos'][1]['filas'][0]['sui_reporte'] = ''
        original = copy.deepcopy(datos)
        response = self.request(datos)
        self.assertEqual(response.status_code, 200, response.content)
        guardado = apertura.cargar(self.citacion)
        self.assertEqual(guardado['grupos'][0]['filas'][0]['sui_reporte'], 'REPORTE-ANTERIOR')
        self.assertEqual(guardado['grupos'][1]['filas'][0]['sui_reporte'], 'SUI-COMUN-PROSESA')
        self.assertEqual(guardado['grupos'][2]['filas'][0]['sui_reporte'], original['grupos'][2]['filas'][0]['sui_reporte'])
        self.assertEqual(guardado['sui_comun'], 'SUI-COMUN-PROSESA')

    def test_confirmar_con_historicos_no_reescribe_lotes_y_reabrir_conserva_reportes(self):
        datos = self.datos()
        datos.pop('accion')
        datos['version'] = 1
        for i, grupo in enumerate(datos['grupos']):
            grupo.update(referencia='Lote ' + chr(65 + i), lotes_sap=[])
        registro = views.guardar_dato_operacion_codigo(self.citacion, apertura.CAMPO_APERTURA,
            json.dumps(datos), self.actor)
        anterior = registro.DO_CVALOR
        self.assertEqual(self.confirmar('SUI-COMUN-NUEVO').status_code, 200)
        registro.refresh_from_db()
        self.assertEqual(registro.DO_CVALOR, anterior)
        presentado = apertura.detalle_con_sui_comun(self.citacion, apertura.cargar(self.citacion))
        self.assertEqual(presentado['grupos'], datos['grupos'])
        response = self.request({**presentado, 'accion': 'guardar'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(apertura.cargar(self.citacion)['grupos'], datos['grupos'])
        self.assertEqual(apertura.cargar(self.citacion)['unidad'], datos['unidad'])


    def test_unidad_fija_mt_y_servidor_rechaza_otras_unidades(self):
        self.assertTrue(apertura.captura_en_mt(self.citacion))
        pagina = self.request(metodo='get')
        self.assertContains(pagina, 'data-unidad-fija-mt="true"')
        self.assertNotContains(pagina, 'id="unidad-captura"')
        self.assertEqual(self.confirmar().status_code, 200)
        for unidad in ('KG', 'kg', 'INVALIDA'):
            with self.subTest(unidad=unidad):
                self.assertEqual(self.request({**self.datos(), 'unidad': unidad}).status_code, 400)
        datos = self.datos()
        datos.pop('unidad', None)
        self.assertEqual(self.request(datos).status_code, 200)
        self.assertEqual(apertura.cargar(self.citacion)['unidad'], 'MT')

    def test_historicos_kg_mt_y_sin_unidad_no_se_reinterpretan(self):
        from decimal import Decimal
        for unidad in ('KG', 'MT', ''):
            with self.subTest(unidad=unidad):
                DATO_OPERACION.objects.filter(CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO=apertura.CAMPO_APERTURA).delete()
                datos = self.datos()
                datos.pop('accion')
                datos.update(version=1, unidad=unidad)
                for i, grupo in enumerate(datos['grupos']):
                    grupo.update(referencia='Lote ' + chr(65 + i), lotes_sap=[])
                datos['grupos'][0]['filas'][0]['cantidad'] = '10000.125'
                registro = views.guardar_dato_operacion_codigo(self.citacion,
                    apertura.CAMPO_APERTURA, json.dumps(datos), self.actor)
                original = registro.DO_CVALOR
                self.assertEqual(self.confirmar().status_code, 200)
                presentado = apertura.detalle_para_captura(self.citacion, apertura.cargar(self.citacion))
                self.assertEqual(presentado['grupos'][0]['filas'][0]['sui_reporte'],
                    datos['grupos'][0]['filas'][0]['sui_reporte'])
                esperado = Decimal('10.000125') if unidad == 'KG' else Decimal('10000.125')
                self.assertEqual(Decimal(presentado['grupos'][0]['filas'][0]['cantidad']), esperado)
                registro.refresh_from_db()
                self.assertEqual(registro.DO_CVALOR, original)
                respuesta = self.request({**presentado, 'accion': 'guardar'})
                if unidad:
                    self.assertEqual(respuesta.status_code, 200, respuesta.content)
                    reabierto = apertura.detalle_para_captura(self.citacion, apertura.cargar(self.citacion))
                    self.assertEqual(Decimal(reabierto['grupos'][0]['filas'][0]['cantidad']), esperado)
                    self.assertEqual(apertura.cargar(self.citacion)['unidad'], 'MT')
                else:
                    self.assertEqual(respuesta.status_code, 400)
                    registro.refresh_from_db()
                    self.assertEqual(registro.DO_CVALOR, original)
