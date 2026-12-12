import copy
import json
import uuid
from unittest.mock import patch
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.home import apertura_lote_views as web, sap_di_api, views
from apps.home.models import DATO_OPERACION, ETAPA_LOG
from apps.home.services import apertura_lote as apertura
from apps.home.tests import test_muestreo_patio as fixtures


class AperturaLoteRegistroTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.MuestreoPatioTests.setUpTestData.__func__(cls)

    crear_citacion = fixtures.MuestreoPatioTests.crear_citacion

    def setUp(self):
        self.citacion = self.crear_citacion()
        ETAPA_LOG.objects.create(
            CI_NID=self.citacion, EP_NID_id=2, SC_NID=self.secuencia,
            ET_NID=self.etapas[1], US_INICIO_ID=self.actor, EL_FFECHAINICIO=timezone.now())
        self.sap = patch.object(apertura, 'requisito', return_value=True).start()
        self.catalogo = patch.object(
            sap_di_api, 'consultar_catalogo_sernapesca',
            side_effect=lambda codigos: [{'Code': c, 'Name': f'Producto {c}', 'Canceled': 'N'} for c in codigos],
        ).start()
        patch.object(web, 'unidad_pedido', return_value='MT').start()
        patch.object(views, 'Verificar_empresa', return_value=2).start()
        self.addCleanup(patch.stopall)
        patch('requests.sessions.Session.request', side_effect=AssertionError('SAP externo prohibido')).start()
        # Estas regresiones parten de un SUI confirmado antes de editar lotes.
        apertura.confirmar_sui(self.citacion, self.actor, 'SUI-COMUN')

    def detalle(self):
        return {'version': 0, 'numero_guia': '123', 'sui_comun': 'SUI-COMUN', 'unidad': 'MT', 'grupos': [
            {'id': str(uuid.uuid4()), 'filas': [
                {'id': str(uuid.uuid4()), 'sui_reporte': 'SUI-' + codigo,
                 'sernapesca': codigo,
                 'cantidad': cantidad, 'elaboracion': '2026-11-01', 'vencimiento': '2027-11-01'}
                for codigo, cantidad in [('SERNA-A', '1.125'), ('SERNA-B', '2.250001')]]}
            for _ in range(3)]}

    def request(self, datos=None, usuario=None, plan_id=None, metodo='post', query=None):
        url = reverse('sbh_apertura_lote', args=[plan_id or self.plan.pk, self.citacion.pk])
        factory = RequestFactory()
        request = factory.get(url, query or {}) if metodo == 'get' else factory.post(url, json.dumps(datos or {}), content_type='application/json')
        request.user = usuario or self.actor
        request.session = {}
        return web.ventana(request, plan_id or self.plan.pk, self.citacion.pk)

    def test_guarda_reabre_tres_grupos_filas_y_decimales_sin_escribir_sap(self):
        datos = {**self.detalle(), 'accion': 'guardar'}
        respuesta = self.request(datos)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        guardado = apertura.cargar(self.citacion)
        self.assertEqual([g['referencia'] for g in guardado['grupos']], ['Lote A', 'Lote B', 'Lote C'])
        self.assertEqual(guardado['grupos'][0]['filas'][1]['cantidad'], '2.250001')
        self.assertEqual(guardado['grupos'][0]['filas'][1]['sernapesca'], 'SERNA-B')
        self.assertEqual(guardado['unidad'], 'MT')
        self.assertContains(self.request(metodo='get'), 'Lote C')
        self.assertContains(self.request(metodo='get'), '+ Agregar lote')
        self.assertEqual(self.request(datos).status_code, 400)
        self.assertEqual(apertura.cargar(self.citacion), guardado)
        guardado['grupos'].pop(1)
        guardado['grupos'][0]['filas'].pop()
        resultado = self.request({**guardado, 'accion': 'guardar'})
        self.assertEqual(resultado.status_code, 200)
        self.assertEqual([g['referencia'] for g in apertura.cargar(self.citacion)['grupos']], ['Lote A', 'Lote C'])

    def test_estanque_guarda_sin_unidad_y_conserva_historico_desconocido(self):
        datos = {**self.detalle(), 'accion': 'guardar'}
        del datos['unidad']
        respuesta = self.request(datos)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(apertura.cargar(self.citacion)['unidad'], 'MT')
        self.assertEqual(self.request({**datos, 'unidad': 'KG'}).status_code, 400)
        registro = DATO_OPERACION.objects.get(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=apertura.CAMPO_APERTURA)
        registro.DO_CVALOR = json.dumps({**json.loads(registro.DO_CVALOR), 'unidad': ''})
        registro.save(update_fields=['DO_CVALOR'])
        pagina = self.request(metodo='get')
        self.assertContains(pagina, 'Las cantidades históricas no tienen unidad confirmada.')
        self.assertNotContains(pagina, 'id="unidad-captura"')

    def test_catalogo_vigente_guarda_codigos_exactos_y_muestra_descripciones(self):
        datos = self.detalle()
        for grupo in datos['grupos']:
            grupo['filas'][0]['sernapesca'] = ' 44799 '
            grupo['filas'][1]['sernapesca'] = '44852'
        self.catalogo.side_effect = None
        self.catalogo.return_value = [
            {'Code': '44799', 'Name': 'Producto A', 'Canceled': 'N'},
            {'Code': '44852', 'Name': 'Producto B', 'Canceled': 'N'},
        ]
        respuesta = self.request({**datos, 'accion': 'guardar'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.catalogo.assert_called_once_with(['44799', '44852'])
        guardado = apertura.cargar(self.citacion)
        self.assertEqual([f['sernapesca'] for f in guardado['grupos'][0]['filas']], ['44799', '44852'])
        self.assertEqual(guardado['productos_sernapesca'], {'44799': 'Producto A', '44852': 'Producto B'})
        self.assertContains(self.request(metodo='get'), 'Producto A')
        self.catalogo.assert_called_once()

    def test_catalogo_rechaza_inexistente_y_cancelado_sin_guardar_ninguna_fila(self):
        self.assertEqual(self.request({**self.detalle(), 'accion': 'guardar'}).status_code, 200)
        anterior = apertura.cargar(self.citacion)
        datos = copy.deepcopy(anterior)
        datos['grupos'][1]['filas'][0]['sernapesca'] = '448852'
        datos['grupos'][2]['filas'][1]['sernapesca'] = '000123'
        self.catalogo.reset_mock()
        self.catalogo.side_effect = None
        self.catalogo.return_value = [
            {'Code': 'SERNA-A', 'Name': 'Vigente A', 'Canceled': 'N'},
            {'Code': 'SERNA-B', 'Name': 'Vigente B', 'Canceled': 'N'},
            {'Code': '44852', 'Name': 'Parecido, no sustituir', 'Canceled': 'N'},
            {'Code': '000123', 'Name': 'Cancelado', 'Canceled': 'Y'},
        ]
        respuesta = self.request({**datos, 'accion': 'guardar'})
        self.assertEqual(respuesta.status_code, 400)
        self.catalogo.assert_called_once_with(['SERNA-A', 'SERNA-B', '448852', '000123'])
        errores = json.loads(respuesta.content)['errores_sernapesca']
        self.assertEqual([e['fila_id'] for e in errores], [
            datos['grupos'][1]['filas'][0]['id'], datos['grupos'][2]['filas'][1]['id'],
        ])
        self.assertIn('Lote B, fila 1: el código de producto Sernapesca 448852 no existe en SAP.', errores[0]['mensaje'])
        self.assertIn('Lote C, fila 2: el código de producto Sernapesca 000123 está cancelado en SAP.', errores[1]['mensaje'])
        self.assertEqual(apertura.cargar(self.citacion), anterior)

    def test_catalogo_sin_conexion_no_marca_codigo_como_invalido(self):
        self.catalogo.side_effect = sap_di_api.SapDiApiError('Sin conexión')
        respuesta = self.request({**self.detalle(), 'accion': 'guardar'})
        self.assertEqual(respuesta.status_code, 503)
        self.assertEqual(json.loads(respuesta.content), {'message': 'No se pudo validar el catálogo Sernapesca en SAP'})
        self.assertEqual(apertura.cargar(self.citacion)['version'], 0)

    def test_no_requiere_apertura_y_no_consulta_catalogo(self):
        self.sap.return_value = False
        self.assertEqual(self.request({**self.detalle(), 'accion': 'guardar'}).status_code, 409)
        self.catalogo.assert_not_called()

    def test_fila_invalida_no_sobrescribe_guardado_ni_genera_codigo(self):
        from apps.home.services import apertura_lote_nomenclatura as nomenclatura
        guardado_http = self.request({**self.detalle(), 'accion': 'guardar'})
        self.assertEqual(guardado_http.status_code, 200)
        anterior = apertura.cargar(self.citacion)
        invalido = copy.deepcopy(anterior)
        invalido['grupos'][2]['filas'][1]['vencimiento'] = ''
        with patch.object(nomenclatura, 'correlativo', side_effect=AssertionError('No consultar correlativo')) as correlativo, \
             patch.object(web, 'SapServiceLayerClient') as cliente:
            respuesta = self.request({**invalido, 'accion': 'guardar'})
            self.assertEqual(respuesta.status_code, 400)
            self.assertIn('Lote C, fila 2', json.loads(respuesta.content)['message'])
            self.assertIn('Fecha de vencimiento', json.loads(respuesta.content)['message'])
            self.assertEqual(apertura.cargar(self.citacion), anterior)
            self.assertContains(self.request(metodo='get'), 'Lote C')
            correlativo.assert_not_called()
            cliente.assert_not_called()

    def test_sin_configuracion_exige_sernapesca_y_no_muestra_sap(self):
        datos = self.detalle()
        datos['sui_comun'] = ''
        DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=apertura.CAMPO_SUI_CONFIRMADO).delete()
        with patch.object(views, 'detalle_operacional_dict', return_value={'codigo': '800034'}):
            pagina = self.request(metodo='get')
            self.assertContains(pagina, 'value="800034" readonly')
            self.assertNotContains(pagina, 'Preparar lotes en borrador SAP')
            self.assertNotContains(pagina, 'Previsualizar SAP')
            respuesta = self.request({**datos, 'accion': 'guardar'})
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn('Confirma el SUI', json.loads(respuesta.content)['message'])
        self.assertIn('SUI', json.loads(respuesta.content)['message'])
        self.assertEqual(apertura.cargar(self.citacion)['version'], 0)
    def test_condicion_heredada_se_lee_del_detalle_operacional(self):
        operacional = self.citacion.detalle_operacional
        operacional.CDO_BREQUIERE_APERTURA_LOTE = False
        operacional.save(update_fields=['CDO_BREQUIERE_APERTURA_LOTE'])
        self.assertIs(views.detalle_operacional_dict(self.citacion)['requiere_apertura_lote'], False)

    def test_no_requerido_desconocido_etapa_rol_empresa_y_plan(self):
        for requisito in (False, None):
            self.sap.return_value = requisito
            self.assertEqual(self.request(metodo='get').status_code, 409)
            self.assertEqual(self.request(metodo='get', query={'accion': 'preview'}).status_code, 409)
            self.assertEqual(self.request({**self.detalle(), 'accion': 'guardar'}).status_code, 409)
        self.sap.return_value = True
        for usuario in (self.sin_rol, self.calidad, self.cd):
            self.assertEqual(self.request(self.detalle(), usuario=usuario).status_code, 403)
        ETAPA_LOG.objects.filter(CI_NID=self.citacion).update(ET_NID=self.etapas[2])
        self.assertEqual(self.request(metodo='get').status_code, 403)
        self.citacion.EP_NID_id = 1
        self.assertFalse(apertura.aplica(self.citacion))
        with patch.object(views, 'Verificar_empresa', return_value=1):
            self.assertEqual(self.request(metodo='get').status_code, 403)
        from django.http import Http404
        with self.assertRaises(Http404):
            self.request(metodo='get', plan_id=self.plan.pk + 999999)

    def test_campos_obligatorios_y_fechas(self):
        datos = self.detalle()
        casos = [('sui_reporte', '', 'SUI'), ('sernapesca', '', 'Producto Sernapesca'),
                 ('cantidad', '', 'Cantidad por lote'), ('cantidad', '-1', 'Cantidad por lote'),
                 ('cantidad', '0', 'Cantidad por lote'), ('cantidad', 'NaN', 'Cantidad por lote'),
                 ('cantidad', '0.0000001', 'Cantidad por lote'),
                 ('elaboracion', '', 'Fecha de elaboración'),
                 ('vencimiento', '', 'Fecha de vencimiento'),
                 ('vencimiento', '2026-01-01', 'Fecha de vencimiento'),
                 ('elaboracion', '2026-02-30', 'Fecha de elaboración')]
        for campo, valor, etiqueta in casos:
            copia = copy.deepcopy(datos)
            copia['grupos'][1]['filas'][1][campo] = valor
            with self.subTest(campo=campo, valor=valor), self.assertRaises(ValidationError) as error:
                apertura.validar(copia)
            self.assertIn('Lote B, fila 2', str(error.exception))
            self.assertIn(etiqueta, str(error.exception))
        for guia in ('', 'archivo.pdf', 'a/b'):
            copia = copy.deepcopy(datos)
            copia['numero_guia'] = guia
            with self.assertRaisesMessage(ValidationError, 'Número de guía proveedor'):
                apertura.validar(copia)
        copia = copy.deepcopy(datos)
        copia['grupos'] = []
        with self.assertRaisesMessage(ValidationError, 'al menos un lote'):
            apertura.validar(copia)
        copia = copy.deepcopy(datos)
        copia['grupos'][0]['filas'] = []
        with self.assertRaisesMessage(ValidationError, 'Lote A, fila 1'):
            apertura.validar(copia)
    def test_confirmaciones_solo_servidor_y_reintento_sap_bloqueado(self):
        datos = self.detalle()
        datos['grupos'][0]['lotes_sap'] = ['CODIGO_INYECTADO']
        self.assertEqual(self.request({**datos, 'accion': 'guardar'}).status_code, 200)
        guardado = apertura.cargar(self.citacion)
        self.assertEqual(guardado['grupos'][0]['lotes_sap'], [])
        # Simula una confirmación previamente conciliada para verificar conservación.
        guardado['grupos'][0]['lotes_sap'] = ['LOTE_CONFIRMADO_QA']
        registro = DATO_OPERACION.objects.get(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=apertura.CAMPO_APERTURA)
        registro.DO_CVALOR = json.dumps(guardado)
        registro.save(update_fields=['DO_CVALOR'])
        for _ in range(2):
            self.assertEqual(self.request({'accion': 'sap', 'version': guardado['version']}).status_code, 410)
        self.assertEqual(apertura.cargar(self.citacion), guardado)
        copia = copy.deepcopy(guardado)
        copia['grupos'].pop(0)
        self.assertEqual(self.request({**copia, 'accion': 'guardar'}).status_code, 400)
        self.assertEqual(self.request({**guardado, 'accion': 'guardar'}).status_code, 200)
        self.assertEqual(apertura.cargar(self.citacion)['grupos'][0]['lotes_sap'], ['LOTE_CONFIRMADO_QA'])

    def test_guia_nunca_toma_nombre_archivo_ni_sui(self):
        self.citacion.CI_CNUMERODOCUMENTO = 'guia.pdf'
        self.citacion.save(update_fields=['CI_CNUMERODOCUMENTO'])
        numero, _, sernapesca = web.datos_ventana(self.citacion)
        self.assertEqual(numero, '')
        self.assertEqual(sernapesca, '')

    def test_revision_real_incluye_indicadores_y_boton_solo_requerido(self):
        for requerido, etiqueta in ((True, 'Sí'), (False, 'No'), (None, 'Sin información')):
            self.sap.return_value = requerido
            request = RequestFactory().get('/')
            request.user = self.actor
            request.session = {}
            respuesta = views.PLANIFICACION_CITACION_REVISION_ASISTENTE(request, self.citacion.pk)
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            datos = json.loads(respuesta.content)
            self.assertEqual(datos['apertura_lote']['requerida'], etiqueta)
            self.assertEqual(bool(datos['apertura_lote']['url']), requerido is True)
            self.assertEqual(datos['apertura_lote']['muestreo'], 'Sí')
            self.assertNotIn('trazabilidad', datos['apertura_lote'])

    def test_acciones_sap_retiradas_sin_envios_ni_cambios(self):
        self.request({**self.detalle(), 'accion': 'guardar'})
        antes = list(DATO_OPERACION.objects.filter(CI_NID=self.citacion).values())
        pagina = self.request(metodo='get')
        self.assertNotContains(pagina, 'previsualizar-sap')
        self.assertNotContains(pagina, 'crear-sap')
        self.assertNotContains(pagina, 'Código de lote SAP')
        self.assertEqual(self.request(metodo='get', query={'accion': 'preview'}).status_code, 410)
        self.assertEqual(self.request({'accion': 'sap', 'version': 1}).status_code, 410)
        self.assertEqual(list(DATO_OPERACION.objects.filter(CI_NID=self.citacion).values()), antes)
        self.assertEqual(apertura.resultados(self.citacion), [])
    def test_historial_anterior_se_conserva_sin_mostrarlo_en_captura(self):
        self.assertEqual(apertura.resumen(self.citacion)['estado'], 'Sin registrar')
        self.request({**self.detalle(), 'accion': 'guardar'})
        detalle = apertura.cargar(self.citacion)
        confirmaciones = [{'grupo_id': grupo['id'], 'fila_ids': [fila['id'] for fila in grupo['filas']],
                           'codigos': ['CODIGO-QA-' + str(numero)]}
                          for numero, grupo in enumerate(detalle['grupos'])]
        argumentos = {'intento_id': str(uuid.uuid4()), 'estado': 'confirmado',
                      'payload': {'DocumentLines': [], 'Authorization': 'SECRETO'},
                      'respuesta': {'DocEntry': 456, 'token': 'SECRETO'}, 'confirmaciones': confirmaciones}
        for _ in range(2):
            apertura.registrar_resultado(self.citacion, self.actor, **argumentos)
        self.assertEqual(len(apertura.resultados(self.citacion)), 1)
        self.assertEqual(apertura.resumen(self.citacion),
                         {'estado': 'Datos de lotes guardados en TerraView', 'grupos': 3})
        pagina = self.request(metodo='get')
        self.assertNotContains(pagina, 'DocEntry 456')
        self.assertNotContains(pagina, 'SECRETO')
        self.assertEqual(self.request({**detalle, 'accion': 'guardar'}).status_code, 200)
        self.assertEqual(len(apertura.resultados(self.citacion)), 1)
        detalle = apertura.cargar(self.citacion)
        detalle['grupos'].pop()
        self.assertEqual(self.request({**detalle, 'accion': 'guardar'}).status_code, 400)
    def test_historial_de_respuestas_anteriores_se_conserva(self):
        self.request({**self.detalle(), 'accion': 'guardar'})
        for estado in ('rechazado', 'no_confirmado'):
            apertura.registrar_resultado(self.citacion, self.actor, intento_id=uuid.uuid4(),
                estado=estado, payload={'DocumentLines': []}, respuesta={'error': 'Fallo simulado'})
        self.assertEqual(apertura.resumen(self.citacion)['estado'], 'Datos de lotes guardados en TerraView')
        self.assertNotContains(self.request(metodo='get'), 'Respuesta no confirmada')
        detalle = apertura.cargar(self.citacion)
        self.assertEqual(self.request({**detalle, 'accion': 'guardar'}).status_code, 200)
        self.assertEqual(len(apertura.resultados(self.citacion)), 2)
    def test_volver_url_misma_citacion_y_sin_modificar_etapa(self):
        etapa = self.citacion.ETAPA_ACTUAL.pk
        respuesta = self.request(metodo='get')
        self.assertContains(respuesta, 'Terminar y volver')
        self.assertContains(respuesta, 'revision_citacion=' + str(self.citacion.pk))
        self.assertContains(respuesta, 'revision_seccion=validacion')
        self.assertEqual(self.citacion.ETAPA_ACTUAL.pk, etapa)
        self.assertEqual(apertura.resultados(self.citacion), [])

    def test_confirmacion_parcial_permite_editar_solo_filas_pendientes(self):
        self.request({**self.detalle(), 'accion': 'guardar'})
        detalle = apertura.cargar(self.citacion)
        grupo = detalle['grupos'][0]
        apertura.registrar_resultado(self.citacion, self.actor, intento_id=uuid.uuid4(),
            estado='confirmado', payload={'DocumentLines': []}, respuesta={'DocEntry': 789},
            confirmaciones=[{'grupo_id': grupo['id'], 'fila_ids': [grupo['filas'][0]['id']], 'codigos': ['CODIGO-CONFIRMADO']}])
        self.assertEqual(apertura.resumen(self.citacion)['estado'], 'Datos de lotes guardados en TerraView')
        detalle['grupos'][0]['filas'][1]['sernapesca'] = 'PEND-EDIT'
        self.assertEqual(self.request({**detalle, 'accion': 'guardar'}).status_code, 200)
        detalle = apertura.cargar(self.citacion)
        detalle['grupos'][0]['filas'][0]['cantidad'] = '999'
        self.assertEqual(self.request({**detalle, 'accion': 'guardar'}).status_code, 400)
        self.assertEqual(len(apertura.resultados(self.citacion)), 1)

    def cinco_filas(self):
        datos = self.detalle()
        grupo = datos['grupos'][0]
        grupo['filas'] = [
            {'id': str(uuid.uuid4()), 'sui_reporte': f'SUI-{numero}', 'sernapesca': f'SERNA-{numero}',
             'cantidad': cantidad, 'elaboracion': f'2026-11-{numero:02d}', 'vencimiento': f'2027-11-{numero:02d}'}
            for numero, cantidad in enumerate(('4.001', '5.002', '6.003', '3.004', '4.750'), start=1)]
        datos['grupos'] = [grupo]
        return datos

    def test_cinco_filas_22760_mt_preserva_detalle_y_bloquea_perdida_de_atributos(self):
        from decimal import Decimal
        datos = self.cinco_filas()
        datos['unidad'] = 'MT'
        identidad = {'docentry': 6979, 'item_code': '800034', 'line_num': 3, 'unidad': 'MT'}
        with patch.object(web, 'unidad_pedido', return_value=identidad):
            self.assertEqual(self.request({**datos, 'accion': 'guardar'}).status_code, 200)
        guardado = apertura.cargar(self.citacion)
        analisis = apertura.analizar_detalle(guardado)
        self.assertEqual(Decimal(analisis['total']), Decimal('22.760'))
        self.assertEqual(analisis['unidad'], 'MT')
        self.assertEqual(analisis['grupos'][0]['atributos_distintos'], 5)
        self.assertTrue(analisis['grupos'][0]['requiere_mapeo_detallado'])
        self.assertEqual(len(analisis['grupos'][0]['filas']), 5)
        asignaciones = [{'fila_id': fila['id'], 'batch_number': f'SAP-SIMULADO-{numero}', 'cantidad': fila['cantidad']}
                        for numero, fila in enumerate(guardado['grupos'][0]['filas'])]
        self.assertEqual(apertura.validar_asignaciones(guardado, asignaciones, '22.760'), Decimal('22.760'))
        primera = asignaciones[0]
        repartidas = [{**primera, 'cantidad': '2.000'},
                      {**primera, 'cantidad': '2.001', 'batch_number': 'SAP-SIMULADO-ADICIONAL'}, *asignaciones[1:]]
        self.assertEqual(apertura.validar_asignaciones(guardado, repartidas, '22.760'), Decimal('22.760'))
        with self.assertRaises(ValidationError):
            apertura.validar_asignaciones(guardado, [*asignaciones, primera], '22.760')
        with self.assertRaises(ValidationError):
            apertura.validar_asignaciones(guardado, asignaciones, '22.761')
        with self.assertRaises(ValidationError):
            apertura.validar_asignaciones(guardado, asignaciones[:-1], '22.760')
        mismo_lote = [{**asignacion, 'batch_number': 'SAP-SIMULADO-UNICO'} for asignacion in asignaciones]
        with self.assertRaises(ValidationError):
            apertura.validar_asignaciones(guardado, mismo_lote, '22.760')
        with patch.object(views, 'detalle_operacional_dict', return_value={'codigo': '800034', 'docentry': '6979'}):
            preview = apertura.construir_payload(self.citacion, guardado)
        linea = preview['payload']['DocumentLines'][0]
        self.assertEqual(linea['BaseLine'], 3)
        self.assertEqual(linea['BaseEntry'], 6979)
        self.assertEqual(linea['Quantity'], 22.76)
        self.assertNotIn('BatchNumbers', linea)
        self.assertNotIn('U_SUI', linea)
        self.assertFalse(preview['ready_for_post'])

    def test_preview_reutiliza_borrador_identificado_sin_duplicar_ingreso(self):
        from apps.integrations.sap_b1 import sap_recepcion as technical
        self.request({**self.detalle(), 'accion': 'guardar'})
        detalle = apertura.cargar(self.citacion)
        detalle['pedido_sap'] = {'docentry': 6979, 'item_code': '800034', 'line_num': 3}
        borrador = {'sent': True, 'docentry': 888, 'request_json': {'CardCode': 'PROV-SIMULADO', 'DocumentLines': [
            {'LineNum': 1, 'ItemCode': '800034', 'BaseEntry': 6979, 'BaseLine': 3, 'WarehouseCode': 'BODEGA-SIMULADA'}]}}
        with patch.object(technical, 'get_goods_receipt_draft_guide_status', return_value=borrador), \
             patch.object(views, 'detalle_operacional_dict', return_value={'codigo': '800034', 'docentry': '6979'}):
            preview = apertura.construir_payload(self.citacion, detalle)
        self.assertEqual((preview['method'], preview['endpoint']), ('PATCH', '/Drafts(888)'))
        self.assertEqual(preview['payload']['DocumentLines'][0]['LineNum'], 1)
        self.assertEqual(preview['payload']['CardCode'], 'PROV-SIMULADO')
        self.assertFalse(preview['ready_for_post'])

    def test_sap_bloqueado_reintentos_no_crean_documentos_ni_historial(self):
        self.request({**self.detalle(), 'accion': 'guardar'})
        detalle = apertura.cargar(self.citacion)
        for _ in range(2):
            self.assertEqual(self.request({'accion': 'sap', 'version': detalle['version']}).status_code, 410)
        self.assertEqual(apertura.cargar(self.citacion), detalle)
        self.assertEqual(apertura.resultados(self.citacion), [])

    def test_new_jersey_conserva_su_integracion_fuera_de_la_apertura_sbh(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        self.citacion.refresh_from_db()
        self.assertFalse(apertura.aplica(self.citacion))
        self.assertEqual(self.request(metodo='get').status_code, 403)

    def test_docentry_anterior_no_confirma_nueva_apertura(self):
        self.request({**self.detalle(), 'accion': 'guardar'})
        parametros = {'intento_id': uuid.uuid4(), 'payload': {'DocumentLines': []},
                      'respuesta': {'DocEntry': 888}, 'tipo_documento': 'Drafts'}
        with self.assertRaises(ValidationError):
            apertura.registrar_resultado(self.citacion, self.actor, estado='confirmado', **parametros)
        apertura.registrar_resultado(self.citacion, self.actor, estado='preparado', **parametros)
        self.assertEqual(apertura.resumen(self.citacion)['estado'], 'Datos de lotes guardados en TerraView')
        self.assertNotContains(self.request(metodo='get'), 'DocEntry del borrador 888')
        self.assertEqual(apertura.resultados(self.citacion)[0]['payload'], parametros['payload'])


class AperturaUnidadSapTests(SimpleTestCase):
    def test_catalogo_usa_sociedad_configurada_y_parametros_de_texto(self):
        with patch.object(sap_di_api, 'get_sap_company_db', return_value='SBH_CONFIGURADA') as sociedad, \
             patch.object(sap_di_api, '_rows', return_value=[]) as leer:
            sap_di_api.consultar_catalogo_sernapesca(['44799', '000123', "A'B"])
        sociedad.assert_called_once_with(2)
        sql, parametros = leer.call_args.args
        self.assertIn('FROM "SBH_CONFIGURADA"."@SPITM"', sql)
        self.assertIn('WHERE "Code" IN (?, ?, ?)', sql)
        self.assertNotIn("A'B", sql)
        self.assertEqual(parametros, ['44799', '000123', "A'B"])

    def test_requisito_heredado_si_y_no_sin_consulta_sap(self):
        from apps.home import sap_di_api
        detalle = {'codigo': 'SKU-QA', 'requiere_apertura_lote': False}
        with patch.object(sap_di_api, 'consultar_apertura_lote_resumen_sbh') as consultar:
            self.assertIs(apertura.requisito(SimpleNamespace(), detalle), False)
            self.assertIs(apertura.requisito(SimpleNamespace(), {**detalle, 'requiere_apertura_lote': True}), True)
            consultar.assert_not_called()

    def test_resultado_depura_secretos_en_objetos_y_texto(self):
        depurado = apertura.depurar({'respuesta': {'Set-Cookie': 'SECRETO', 'password': 'SECRETO'},
            'mensaje': '''{"password": "SECRETO", "token":"SECRETO"} Bearer SECRETO'''})
        self.assertNotIn('SECRETO', json.dumps(depurado))

    def test_lee_unidad_linea_pedido_sin_conversion_y_rechaza_ambiguedad(self):
        from apps.home import sap_di_api
        with patch.object(sap_di_api, '_configured_hana_schema', return_value='QA'), \
             patch.object(web, 'load_config', return_value=SimpleNamespace(company_db='QA')), \
             patch.object(views, 'detalle_operacional_dict', return_value={'codigo': 'ITEM'}), \
             patch.object(web.technical, '_latest_detail', return_value=None), \
             patch.object(web.technical, '_resolve_doc_entry', return_value=123), \
             patch.object(web, 'SapServiceLayerClient') as client:
            instancia = client.return_value
            instancia.get_json.return_value = {'DocumentLines': [
                {'ItemCode': 'ITEM', 'LineNum': 0, 'UoMCode': 'UNIDAD_REAL'}]}
            self.assertEqual(web.unidad_pedido(object()), 'UNIDAD_REAL')
            instancia.get_json.assert_called_once_with('PurchaseOrders(123)', 'Unidad apertura lote SBH')
            instancia.get_json.return_value['DocumentLines'].append({'ItemCode': 'ITEM', 'LineNum': 1, 'UoMCode': 'OTRA'})
            self.assertEqual(web.unidad_pedido(object()), '')
            instancia.post_purchase_delivery_note.assert_not_called()

    def test_configuracion_ajena_qa_bloquea_antes_de_conectar(self):
        from apps.home import sap_di_api
        with patch.object(sap_di_api, '_configured_hana_schema', return_value='QA'), \
             patch.object(web, 'load_config', return_value=SimpleNamespace(company_db='OTRA')), \
             patch.object(web, 'SapServiceLayerClient') as client:
            with self.assertRaises(ValueError):
                web.unidad_pedido(object())
            client.assert_not_called()
