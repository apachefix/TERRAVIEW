import json
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase, TestCase

from apps.home import views
from apps.home.models import CONDUCTOR, EMPRESA
from apps.home.conductor_utils import (
    DocumentoConductorInvalido,
    RutChilenoInvalido,
    normalizar_documento_para_validacion,
    normalizar_documento_conductor,
    normalizar_rut_chileno,
    validar_documento_conductor,
)


class RutChilenoTests(SimpleTestCase):
    def test_acepta_formatos_normalizables_y_calcula_dv(self):
        self.assertEqual(normalizar_rut_chileno('12.345.678-5'), '12345678-5')
        self.assertEqual(normalizar_rut_chileno('123456785'), '12345678-5')
        self.assertEqual(normalizar_rut_chileno('55.555.555-5'), '55555555-5')

    def test_rechaza_dv_incorrecto(self):
        with self.assertRaises(RutChilenoInvalido):
            normalizar_rut_chileno('12345678-4')

    def test_rechaza_rut_corto_sin_dv_y_texto(self):
        for rut in ('5', '12-3', '123-4', '12345678', 'texto arbitrario'):
            with self.subTest(rut=rut), self.assertRaises(RutChilenoInvalido):
                normalizar_rut_chileno(rut)

    def test_documento_conserva_formato_y_acepta_k_sin_checksum(self):
        for rut in ('10000013-K', '10000013-k', '10.000.013-K', '10.000.013-k'):
            with self.subTest(rut=rut):
                self.assertEqual(normalizar_documento_conductor(rut, '+56'), rut)

    def test_documento_rechaza_caracteres_y_blacklist_no_formato_pais(self):
        for rut in ('10000013-', '12345678', '11111-1', '<12345>'):
            with self.subTest(rut=rut), self.assertRaises(DocumentoConductorInvalido):
                normalizar_documento_conductor(rut, '+56')

    def test_documento_con_dv_numerico_conserva_formato(self):
        self.assertEqual(
            normalizar_documento_conductor('12.345.678-5', '+56'),
            '12.345.678-5',
        )

    def test_rut_reportado_se_acepta_sin_corregir_dv(self):
        self.assertEqual(normalizar_rut_chileno('15525911-6'), '15525911-6')
        for rut in ('15525911-K', '15525911-k', '15.525.911-K'):
            with self.subTest(rut=rut):
                self.assertEqual(normalizar_documento_conductor(rut, '+56'), rut)

    def test_matriz_permisiva_y_blacklist_central(self):
        for documento in (
            '38.504.699', '38504699', '123.456.789-09', '12345678909',
            '20-12345678-3', '19455116-9', '15525911-K', '15525911-k',
        ):
            for pais in ('+56', '+54', '+55', '+1'):
                with self.subTest(documento=documento, pais=pais):
                    self.assertEqual(normalizar_documento_conductor(documento, pais), documento)
        for documento in (
            '', '   ', '0', '000000', '11111-1', '55555-5',
            '999999999', '12345', '123456', '111.111.111-11',
            '<12345>', '12345;', '1234{5}', 'A' * 33,
        ):
            with self.subTest(documento=documento), self.assertRaises(DocumentoConductorInvalido):
                validar_documento_conductor(documento)
        self.assertEqual(normalizar_documento_para_validacion('11.111.111-1'), '111111111')
        self.assertEqual(normalizar_documento_para_validacion('000.000.000-00'), '00000000000')
        self.assertEqual(normalizar_documento_para_validacion(' AB/12-34 '), 'AB1234')
        self.assertEqual(validar_documento_conductor('ABCD1'), 'ABCD1')


class BusquedaDocumentoConductorTests(TestCase):
    def test_busca_mismo_documento_con_distintos_separadores_sin_checksum(self):
        empresa = EMPRESA.objects.create(
            EP_CRAZONSOCIAL='Empresa de prueba', EP_CRUT='12345678-9',
            EP_CBASEDATOS='test', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        conductor = CONDUCTOR.objects.create(
            EP_NID=empresa, CON_CNOMBRE='Conductor', CON_CAPELLIDO='Prueba',
            CON_CRUT='15.525.911-k',
        )
        encontrado = views._resolver_conductor_maestro_por_identidad(
            'Conductor Prueba', '15525911-K',
        )
        self.assertEqual(encontrado, conductor)


class RegistroDocumentoConductorMaestroTests(SimpleTestCase):
    def _registrar(self, empresa_id, documento_maestro, documento_formulario):
        datos = {
            '_empresa_id': str(empresa_id), 'es_despacho': '0',
            'transporte_a_cargo': 'TERRAMAR', 'transportista': 'Transportes prueba',
            'transportista_id': '777', 'conductor': 'ABRAHAM BELLO',
            'conductor_id': '10487', 'patente': 'ABCD12',
            'rut_conductor': documento_formulario,
            'telefono_codigo_pais': '+56', 'telefono_conductor': '912345678',
            'proveedor': 'Proveedor prueba', 'cliente': 'Cliente prueba',
            'tipo_documento': 'GD', 'numero_guia': '1234',
            'insumo_declarado_guia': 'Aceite', 'tipo_recepcion': 'NACIONAL',
            'fecha_vencimiento_producto': '01/08/2027',
        }
        if empresa_id == views.ID_ACEITES_SBH:
            datos['archivos_documentos'] = SimpleUploadedFile(
                'ingreso.pdf', b'%PDF-1.4\nprueba', content_type='application/pdf',
            )
        request = RequestFactory().post('/camiones-patio/registrar/', datos)
        request.user = SimpleNamespace(username='asistente', is_superuser=False)
        maestro = SimpleNamespace(
            id=10487, CON_CNOMBRE='ABRAHAM', CON_CAPELLIDO='BELLO',
            CON_CRUT=documento_maestro,
        )
        conductor_query = MagicMock()
        conductor_query.first.return_value = maestro
        transportista_query = MagicMock()
        transportista_query.filter.return_value.first.return_value = SimpleNamespace(
            SN_CRAZONSOCIAL='Transportes prueba',
        )
        crear_camion = MagicMock(return_value=SimpleNamespace(id=91, CPA_CPATENTE='ABCD12'))
        error = MagicMock()
        parches = (
            patch.object(views, 'Verificar_empresa', return_value=empresa_id),
            patch.object(views, 'usuario_puede_registrar_camion_patio_empresa', return_value=True),
            patch.object(views.EMPRESA.objects, 'filter', return_value=MagicMock(
                first=MagicMock(return_value=SimpleNamespace(id=empresa_id)),
            )),
            patch.object(views, '_validar_carga_planificada_patio', return_value=(None, None)),
            patch.object(views, 'queryset_transportistas_validos_ingreso_camion', return_value=transportista_query),
            patch.object(views.CONDUCTOR.objects, 'filter', return_value=conductor_query),
            patch.object(views, 'normalize_international_phone', return_value={
                'country_code': '+56', 'local_number': '912345678',
            }),
            patch.object(views.transaction, 'atomic', return_value=nullcontext()),
            patch.object(views.CAMION_PATIO.objects, 'create', crear_camion),
            patch.object(views.CAMION_PATIO_ADJUNTO.objects, 'create'),
            patch.object(views, 'registrar_log_camion_no_planificado'),
            patch.object(views, '_render_camiones_patio_registrar', return_value=SimpleNamespace(status_code=400)),
            patch.object(views.messages, 'success'),
            patch.object(views.messages, 'error', error),
            patch.object(views, 'redirect', return_value=SimpleNamespace(status_code=302)),
        )
        with ExitStack() as stack:
            for parche in parches:
                stack.enter_context(parche)
            response = views.CAMIONES_PATIO_REGISTRAR(request)
        return response, crear_camion, error, maestro

    def test_ambas_empresas_persisten_documento_del_formulario_con_maestro_valido(self):
        for empresa_id in (views.ID_TERRAMAR, views.ID_ACEITES_SBH):
            with self.subTest(empresa_id=empresa_id):
                response, crear, _, _ = self._registrar(
                    empresa_id, '18.433.557-3', '18.433.557-3',
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(crear.call_args.kwargs['CPA_CRUT_CONDUCTOR'], '18.433.557-3')

    def test_ambas_empresas_aceptan_documento_manual_si_maestro_es_ficticio_o_vacio(self):
        for empresa_id in (views.ID_TERRAMAR, views.ID_ACEITES_SBH):
            for documento_maestro in ('55555555-5', ''):
                with self.subTest(empresa_id=empresa_id, documento_maestro=documento_maestro):
                    response, crear, _, maestro = self._registrar(
                        empresa_id, documento_maestro, '10.000.013-k',
                    )
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(crear.call_args.kwargs['CPA_CRUT_CONDUCTOR'], '10.000.013-k')
                    self.assertEqual(maestro.CON_CRUT, documento_maestro)

    def test_ambas_empresas_bloquean_documento_vacio_o_blacklist(self):
        for empresa_id in (views.ID_TERRAMAR, views.ID_ACEITES_SBH):
            for documento, mensaje in (
                ('', 'Debe ingresar el documento del conductor.'),
                ('55555-5', 'Documento del conductor no permitido.'),
            ):
                with self.subTest(empresa_id=empresa_id, documento=documento):
                    response, crear, error, _ = self._registrar(
                        empresa_id, '55555555-5', documento,
                    )
                    self.assertEqual(response.status_code, 400)
                    crear.assert_not_called()
                    self.assertEqual(error.call_args.args[1], mensaje)

    def test_ajax_precarga_documento_real_y_oculta_placeholder_en_ambas_empresas(self):
        for empresa_id in (views.ID_TERRAMAR, views.ID_ACEITES_SBH):
            for documento_maestro, esperado in (
                ('18.433.557-3', '18.433.557-3'),
                ('55555555-5', None),
            ):
                with self.subTest(empresa_id=empresa_id, documento_maestro=documento_maestro):
                    request = RequestFactory().get('/ajax/conductores-ingreso-camion/', {'q': 'ABRAHAM'})
                    request.user = SimpleNamespace(is_superuser=True)
                    conductor = SimpleNamespace(
                        id=10487, CON_CNOMBRE='ABRAHAM', CON_CAPELLIDO='BELLO',
                        CON_CRUT=documento_maestro, CON_CTELEFONO='912345678',
                        CON_CCODIGO_PAIS_TELEFONO='+56',
                    )
                    consulta = MagicMock()
                    consulta.filter.return_value = consulta
                    consulta.order_by.return_value = [conductor]
                    with patch.object(views, 'Verificar_empresa', return_value=empresa_id), patch.object(
                        views.CONDUCTOR.objects, 'filter', return_value=consulta,
                    ), patch.object(
                        views, 'obtener_camiones_inequivocos_por_conductor', return_value={},
                    ), patch.object(
                        views, 'obtener_camiones_transportista_ingreso', return_value=[],
                    ):
                        response = views.AJAX_CONDUCTORES_INGRESO_CAMION(request)
                    self.assertEqual(response.status_code, 200)
                    resultado = json.loads(response.content)['results'][0]
                    self.assertEqual(resultado['conductor_id'], 10487)
                    self.assertEqual(resultado['rut'], esperado)

    def test_formulario_precarga_y_deja_documento_editable_para_ambas_empresas(self):
        template = (
            Path(__file__).resolve().parents[3]
            / 'apps/templates/home/CAMION_PATIO/registrar.html'
        ).read_text(encoding='utf-8')
        campo = template.split('id="patio_rut_conductor"', 1)[1].split('>', 1)[0]
        self.assertIn('required', campo)
        self.assertNotIn('disabled', campo)
        self.assertNotIn('readonly', campo)
        self.assertIn("$('#patio_rut_conductor').val(item.rut || '')", template)
        self.assertIn(".prop('disabled', bloquearDatosManual)", template)


class EdicionConductorMaestroPatioTests(SimpleTestCase):
    def setUp(self):
        self.conductor = SimpleNamespace(
            id=10523, CON_CNOMBRE='HUMBERTO URRIZA', CON_CAPELLIDO='',
            CON_CRUT='19455116-9', CON_BHABILITADO=True,
        )
        self.camion = SimpleNamespace(
            CON_NID_id=10523, transporte_a_cargo='TERRAMAR',
            CPA_CTRANSPORTISTA_DECLARADO='TRANSPORTES BRETTI LIMITADA',
            CPA_CNOMBRE_CONDUCTOR='HUMBERTO URRIZA', CPA_CRUT_CONDUCTOR='19455116-9',
            CPA_CTELEFONO_CONDUCTOR='', CPA_CCODIGO_PAIS_TELEFONO='',
            CPA_CPATENTE='SRXS8D', CPA_CPROVEEDOR_DECLARADO='', CPA_CCLIENTE_DECLARADO='',
            CPA_CNUMERO_GUIA='', CPA_CINSUMO_DECLARADO_GUIA='', CPA_COBSERVACION='',
            CPA_CBL='', CPA_CLOTE_CONTENEDOR='',
        )

    def post(self, **cambios):
        datos = {
            'conductor_id': '10523', 'transporte_a_cargo': 'TERRAMAR',
            'transportista': 'TRANSPORTES BRETTI LIMITADA', 'conductor': 'HUMBERTO URRIZA',
            'rut_conductor': '19455116-9', 'telefono_conductor': '923989118',
            'telefono_codigo_pais': '+56', 'patente': 'SRXS8D',
        }
        datos.update(cambios)
        return datos

    def normalizar(self, post):
        with (
            patch.object(views, '_es_camion_despacho_sbh_patio', return_value=True),
            patch.object(views, '_es_camion_recepcion_sbh_patio', return_value=False),
        ):
            return views._normalizar_datos_edicion_camion_patio(post, self.camion)

    def test_editar_solo_telefono_y_pais_conserva_fk(self):
        with patch.object(
            views, '_resolver_conductor_snapshot_camion_patio', return_value=self.conductor,
        ) as resolver:
            datos = self.normalizar(self.post())
        self.assertIs(datos['CON_NID'], self.conductor)
        self.assertEqual(datos['CPA_CTELEFONO_CONDUCTOR'], '923989118')
        self.assertEqual(datos['CPA_CCODIGO_PAIS_TELEFONO'], '+56')
        resolver.assert_called_once_with(self.camion)

    def test_cambiar_nombre_y_rut_vuelve_a_resolver_maestro(self):
        nuevo = SimpleNamespace(id=77)
        with (
            patch.object(
                views, '_resolver_conductor_snapshot_camion_patio',
                return_value=self.conductor,
            ),
            patch.object(
                views, '_resolver_conductor_maestro_por_identidad', return_value=nuevo,
            ) as resolver,
        ):
            datos = self.normalizar(self.post(
                conductor='ANA PEREZ', rut_conductor='12.345.678-5', conductor_id='77',
            ))
        self.assertIs(datos['CON_NID'], nuevo)
        resolver.assert_called_once_with('ANA PEREZ', '12.345.678-5', '77')

    def test_backend_rechaza_rut_invalido_sin_confiar_en_js(self):
        with self.assertRaisesMessage(
            ValueError,
            'Documento del conductor no permitido.',
        ):
            self.normalizar(self.post(rut_conductor='55555-5'))

    def test_edicion_acepta_k_minuscula_y_conserva_formato(self):
        self.camion.CPA_CRUT_CONDUCTOR = '10.000.013-k'
        self.conductor.CON_CRUT = '10000013-K'
        with patch.object(
            views, '_resolver_conductor_snapshot_camion_patio', return_value=self.conductor,
        ):
            datos = self.normalizar(self.post(rut_conductor='10000013-k'))
        self.assertEqual(datos['CPA_CRUT_CONDUCTOR'], '10000013-k')

    def test_documento_no_chileno_no_usa_modulo_11(self):
        self.assertEqual(
            views._normalizar_documento_conductor_camion_patio(
                '20-12345678-3', '+54',
            ),
            '20-12345678-3',
        )


class EdicionDespachoTerramarPatioTests(SimpleTestCase):
    def test_corrige_rut_sin_exigir_campos_de_recepcion_ausentes(self):
        camion = SimpleNamespace(
            EP_NID_id=views.ID_TERRAMAR, CON_NID_id=None,
            transporte_a_cargo='Cliente', CPA_CPATENTE='JXBH60',
            CPA_CTRANSPORTISTA_DECLARADO='Transporte Alvaros',
            CPA_CNOMBRE_CONDUCTOR='Francisco Chandías', CPA_CRUT_CONDUCTOR='',
            CPA_CCODIGO_PAIS_TELEFONO='+56', CPA_CTELEFONO_CONDUCTOR='923989752588',
            CPA_CPROVEEDOR_DECLARADO='', CPA_CCLIENTE_DECLARADO='Ewos',
            CPA_CNUMERO_GUIA='', CPA_CINSUMO_DECLARADO_GUIA='',
            CPA_COBSERVACION='', CPA_CBL='', CPA_CLOTE_CONTENEDOR='',
        )
        with (
            patch.object(views, '_es_camion_despacho_sbh_patio', return_value=False),
            patch.object(views, '_es_camion_despacho_patio', return_value=True),
            patch.object(views, '_es_camion_recepcion_sbh_patio', return_value=False),
            patch.object(views, '_resolver_conductor_snapshot_camion_patio', return_value=None),
            patch.object(views, '_resolver_conductor_maestro_por_identidad', return_value=None),
        ):
            datos = views._normalizar_datos_edicion_camion_patio(
                {'rut_conductor': '10.000.013-k'}, camion,
            )
        self.assertEqual(datos['CPA_CRUT_CONDUCTOR'], '10.000.013-k')
        self.assertEqual(datos['CPA_CPATENTE'], 'JXBH60')
        self.assertEqual(datos['CPA_CNOMBRE_CONDUCTOR'], 'Francisco Chandías')
        self.assertEqual(datos['CPA_CNUMERO_GUIA'], '')


class RegistroRecepcionServicioDocumentoTests(SimpleTestCase):
    def test_registro_servicio_sbh_usa_misma_regla_sin_checksum(self):
        request = RequestFactory().post('/recepcion-servicio/registro/', {
            'nombre_conductor': 'Conductor Prueba',
            'rut_conductor': '15525911-K',
            'codigo_pais': '+55',
            'telefono_conductor': '912345678',
        })
        with patch.object(views, 'normalize_international_phone', return_value={
            'country_code': '+55', 'local_number': '912345678',
        }):
            _, documento, _ = views._validar_datos_conductor_recepcion_servicio(request)
        self.assertEqual(documento, '15525911-K')


class ValidacionAsociacionRutPatioTests(SimpleTestCase):
    def test_rut_invalido_planificado_no_se_colapsa_en_error_conductor(self):
        camion = SimpleNamespace(
            EP_NID_id=views.ID_ACEITES_SBH,
            CPA_CNOMBRE_CONDUCTOR='HUMBERTO URRIZA', CPA_CRUT_CONDUCTOR='55555-5',
            CPA_CCODIGO_PAIS_TELEFONO='+56', CPA_CTELEFONO_CONDUCTOR='923989118',
            CPA_CTRANSPORTISTA_DECLARADO='TRANSPORTES BRETTI LIMITADA',
            trazabilidad_planificacion=SimpleNamespace(CPTR_BCARGADO_DESDE_PLANIFICACION=True),
        )
        transportista = SimpleNamespace(
            EP_NID_id=views.ID_ACEITES_SBH, SN_BHABILITADO=True, SN_CTIPO='S',
            SN_CRAZONSOCIAL='TRANSPORTES BRETTI LIMITADA', SN_CRUT='76123456-7',
        )
        with patch.object(
            views, '_resolver_transportista_snapshot_camion_patio', return_value=transportista,
        ):
            resultado = views._validar_datos_asociacion_camion_despacho_sbh(camion, aplicar=True)
        self.assertFalse(resultado['valido'])
        self.assertIn(
            'Documento del conductor no permitido.',
            resultado['errores'],
        )
        self.assertNotIn('Debe seleccionar un conductor válido del maestro.', resultado['errores'])

    def test_sbh_no_rechaza_checksum_si_los_demas_requisitos_se_cumplen(self):
        camion = SimpleNamespace(
            EP_NID_id=views.ID_ACEITES_SBH,
            CPA_CNOMBRE_CONDUCTOR='Conductor Prueba',
            CPA_CRUT_CONDUCTOR='15525911-K',
            CPA_CCODIGO_PAIS_TELEFONO='+56',
            CPA_CTELEFONO_CONDUCTOR='912345678',
            CPA_CTRANSPORTISTA_DECLARADO='Transportes Prueba',
        )
        conductor = SimpleNamespace(CON_CNOMBRE='Conductor Prueba')
        transportista = SimpleNamespace(
            EP_NID_id=views.ID_ACEITES_SBH, SN_BHABILITADO=True,
            SN_CTIPO='S', SN_CRAZONSOCIAL='Transportes Prueba',
            SN_CRUT='76123456-7',
        )
        with (
            patch.object(views, '_resolver_conductor_snapshot_camion_patio', return_value=conductor),
            patch.object(views, '_resolver_transportista_snapshot_camion_patio', return_value=transportista),
        ):
            resultado = views._validar_datos_asociacion_camion_despacho_sbh(
                camion, aplicar=True,
            )
        self.assertTrue(resultado['valido'], resultado['errores'])


class ModalRutPatioTests(SimpleTestCase):
    def test_modal_conserva_id_y_usa_validacion_documental_basica(self):
        ruta = Path(__file__).resolve().parents[3] / 'apps/templates/home/CAMION_PATIO/patio_modal_js.html'
        contenido = ruta.read_text(encoding='utf-8')
        self.assertIn('name="conductor_id"', contenido)
        self.assertIn('function patioDocumentoValidoBasico', contenido)
        self.assertNotIn('dvEsperado', contenido)
        self.assertIn('type="text" inputmode="text"', contenido)
        self.assertIn('Documento del conductor inválido.', contenido)
        self.assertIn('!camion.es_despacho_patio', contenido)
        self.assertIn('!patioValidarDocumentoEdicion()', contenido)
        self.assertIn("response.code === 'RUT_CONDUCTOR_INVALIDO'", contenido)
        self.assertIn("title: 'No asociado'", contenido)

class AsociacionRutBackendTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(username='asistente')

    def ejecutar(self, rut, codigo_pais='+56', empresa_id=views.ID_ACEITES_SBH):
        solicitudes = MagicMock()
        solicitudes.filter.return_value.exists.return_value = False
        camion = SimpleNamespace(
            id=125, pk=125, EP_NID_id=empresa_id,
            CI_NID_id=None,
            CPA_CESTADO=views.CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION,
            CPA_CRUT_CONDUCTOR=rut,
            CPA_CCODIGO_PAIS_TELEFONO=codigo_pais,
            solicitudes_no_planificado=solicitudes,
        )
        request = self.factory.post(
            '/camiones-patio/125/asociar/',
            {'_empresa_id': str(empresa_id), 'citacion_id': '38711'},
        )
        request.user = self.user
        consulta = MagicMock()
        consulta.select_related.return_value.prefetch_related.return_value.get.return_value = camion
        with (
            patch.object(views, 'Verificar_empresa', return_value=empresa_id),
            patch.object(views.transaction, 'atomic', return_value=nullcontext()),
            patch.object(views.CAMION_PATIO.objects, 'select_for_update', return_value=consulta),
            patch.object(views, 'usuario_puede_asociar_camion_patio', return_value=True),
            patch.object(views, '_asociar_camion_patio_a_citacion') as asociar,
        ):
            response = views.CAMION_PATIO_ASOCIAR(request, camion.id)
        return response, json.loads(response.content), camion, asociar

    def test_post_directo_bloquea_documentos_invalidos_sin_mutar_estado(self):
        for rut in ('5', '1', '55', '123', '123-4', '12345678', '55555-5', '12345;'):
            with self.subTest(rut=rut):
                response, contenido, camion, asociar = self.ejecutar(rut)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(contenido['code'], 'RUT_CONDUCTOR_INVALIDO')
                self.assertEqual(
                    contenido['message'],
                    'Documento del conductor no permitido.'
                    if rut in ('12345678', '55555-5')
                    else 'Documento del conductor inválido.',
                )
                self.assertIsNone(camion.CI_NID_id)
                self.assertEqual(camion.CPA_CESTADO, views.CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION)
                asociar.assert_not_called()

    def test_terramar_sin_documento_o_blacklist_no_asocia(self):
        for rut, mensaje in (
            ('', 'Debe ingresar el documento del conductor.'),
            ('55555-5', 'Documento del conductor no permitido.'),
            ('12345;', 'Documento del conductor inválido.'),
        ):
            with self.subTest(rut=rut):
                response, contenido, camion, asociar = self.ejecutar(
                    rut, empresa_id=views.ID_TERRAMAR,
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(contenido['message'], mensaje)
                self.assertIsNone(camion.CI_NID_id)
                asociar.assert_not_called()

    def test_validador_comun_acepta_k_valida_y_exime_extranjero_de_modulo_11(self):
        for empresa in (views.ID_TERRAMAR, views.ID_ACEITES_SBH):
            with self.subTest(empresa=empresa):
                self.assertEqual(
                    views._validar_rut_operacional_camion_patio(SimpleNamespace(
                        EP_NID_id=empresa, CPA_CRUT_CONDUCTOR='10.000.013-k',
                        CPA_CCODIGO_PAIS_TELEFONO='+56',
                    ))['rut_normalizado'],
                    '10.000.013-k',
                )
        extranjero = views._validar_rut_operacional_camion_patio(SimpleNamespace(
            CPA_CRUT_CONDUCTOR='20-12345678-3', CPA_CCODIGO_PAIS_TELEFONO='+54',
        ))
        self.assertTrue(extranjero['valido'])
        self.assertEqual(extranjero['rut_normalizado'], '20-12345678-3')

    def test_validador_transaccional_acepta_rut_valido(self):
        resultado = views._validar_rut_operacional_camion_patio(
            SimpleNamespace(CPA_CRUT_CONDUCTOR='12.345.678-5')
        )
        self.assertTrue(resultado['valido'])
        self.assertEqual(resultado['rut_normalizado'], '12.345.678-5')


class PersistenciaRutCorregidoEndpointTests(SimpleTestCase):
    def test_editar_datos_persiste_rut_normalizado_y_fk(self):
        caso = EdicionConductorMaestroPatioTests(methodName='test_editar_solo_telefono_y_pais_conserva_fk')
        caso.setUp()
        camion = caso.camion
        camion.CON_NID = None
        camion.CON_NID_id = None
        camion.id = camion.pk = 125
        camion.EP_NID_id = views.ID_ACEITES_SBH
        camion.EP_NID = SimpleNamespace(id=views.ID_ACEITES_SBH)
        camion.save = MagicMock()
        request = RequestFactory().post(
            '/camiones-patio/125/actualizar/',
            caso.post(rut_conductor='12.345.678-5'),
        )
        request.user = SimpleNamespace(username='asistente')
        consulta = MagicMock()
        consulta.prefetch_related.return_value.get.return_value = camion
        with (
            patch.object(views, 'Verificar_empresa', return_value=views.ID_ACEITES_SBH),
            patch.object(views.CAMION_PATIO.objects, 'select_related', return_value=consulta),
            patch.object(views, 'usuario_puede_modificar_camion_patio_objeto', return_value=True),
            patch.object(views, '_camion_patio_bloqueado_para_edicion', return_value=False),
            patch.object(views, '_es_camion_despacho_sbh_patio', return_value=True),
            patch.object(views, '_es_camion_recepcion_sbh_patio', return_value=False),
            patch.object(views, '_resolver_conductor_snapshot_camion_patio', return_value=caso.conductor),
            patch.object(views, 'registrar_log_camion_no_planificado'),
            patch.object(
                views, '_detalle_camion_patio_response',
                return_value=views.JsonResponse({'success': True}),
            ),
        ):
            response = views.CAMION_PATIO_ACTUALIZAR(request, camion.id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(camion.CPA_CRUT_CONDUCTOR, '12.345.678-5')
        self.assertIs(camion.CON_NID, caso.conductor)
        campos_guardados = camion.save.call_args.kwargs['update_fields']
        self.assertIn('CPA_CRUT_CONDUCTOR', campos_guardados)
        self.assertIn('CON_NID', campos_guardados)
        self.assertIn('CPA_FFECHAACTUALIZACION', campos_guardados)

    def test_editar_datos_persiste_k_normalizada_y_la_visualizacion_la_conserva(self):
        caso = EdicionConductorMaestroPatioTests(
            methodName='test_editar_solo_telefono_y_pais_conserva_fk'
        )
        caso.setUp()
        caso.conductor.CON_CRUT = '10000013-K'
        camion = caso.camion
        camion.CPA_CRUT_CONDUCTOR = '10.000.013-k'
        camion.CON_NID = caso.conductor
        camion.id = camion.pk = 126
        camion.EP_NID_id = views.ID_ACEITES_SBH
        camion.EP_NID = SimpleNamespace(id=views.ID_ACEITES_SBH)
        camion.save = MagicMock()
        request = RequestFactory().post(
            '/camiones-patio/126/actualizar/',
            caso.post(rut_conductor='10.000.013-k'),
        )
        request.user = SimpleNamespace(username='asistente')
        consulta = MagicMock()
        consulta.prefetch_related.return_value.get.return_value = camion
        with (
            patch.object(views, 'Verificar_empresa', return_value=views.ID_ACEITES_SBH),
            patch.object(views.CAMION_PATIO.objects, 'select_related', return_value=consulta),
            patch.object(views, 'usuario_puede_modificar_camion_patio_objeto', return_value=True),
            patch.object(views, '_camion_patio_bloqueado_para_edicion', return_value=False),
            patch.object(views, '_es_camion_despacho_sbh_patio', return_value=True),
            patch.object(views, '_es_camion_recepcion_sbh_patio', return_value=False),
            patch.object(views, '_resolver_conductor_snapshot_camion_patio', return_value=caso.conductor),
            patch.object(views, 'registrar_log_camion_no_planificado'),
            patch.object(
                views, '_detalle_camion_patio_response',
                side_effect=lambda actualizado, request: views.JsonResponse({
                    'success': True,
                    'rut_conductor': actualizado.CPA_CRUT_CONDUCTOR,
                }),
            ),
        ):
            response = views.CAMION_PATIO_ACTUALIZAR(request, camion.id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(camion.CPA_CRUT_CONDUCTOR, '10.000.013-k')
        self.assertEqual(json.loads(response.content)['rut_conductor'], '10.000.013-k')

class PrioridadSnapshotOperacionalTests(SimpleTestCase):
    def test_corregir_rut_conserva_fk_aunque_maestro_tenga_rut_antiguo(self):
        caso = EdicionConductorMaestroPatioTests(methodName='test_editar_solo_telefono_y_pais_conserva_fk')
        caso.setUp()
        caso.conductor.CON_CRUT = '123-4'
        with patch.object(
            views, '_resolver_conductor_snapshot_camion_patio', return_value=caso.conductor,
        ):
            datos = caso.normalizar(caso.post(rut_conductor='12.345.678-5'))
        self.assertEqual(datos['CPA_CRUT_CONDUCTOR'], '12.345.678-5')
        self.assertIs(datos['CON_NID'], caso.conductor)
        self.assertEqual(caso.conductor.CON_CRUT, '123-4')

    def test_precarga_no_sobrescribe_snapshot_corregido_con_planificacion(self):
        camion = SimpleNamespace(
            CPA_CNOMBRE_CONDUCTOR='HUMBERTO URRIZA',
            CPA_CRUT_CONDUCTOR='12345678-5',
            CPA_CCODIGO_PAIS_TELEFONO='+56',
            CPA_CTELEFONO_CONDUCTOR='923989118',
            CPA_CTRANSPORTISTA_DECLARADO='TRANSPORTES BRETTI LIMITADA',
        )
        with patch.object(views, '_resolver_conductor_snapshot_camion_patio') as resolver:
            datos = views._datos_precarga_camion_patio(camion)
        self.assertEqual(datos['rut_conductor'], '12345678-5')
        resolver.assert_not_called()
