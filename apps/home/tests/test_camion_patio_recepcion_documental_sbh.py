from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase, TestCase

from apps.home import views
from apps.home.models import CAMION_PATIO, EMPRESA


class RegistroDocumentalRecepcionSbhTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.usuario = SimpleNamespace(username='ASISTENTE_RECEPCION', is_superuser=False)

    def _datos(self, tipo='NACIONAL', es_despacho='0'):
        return {
            '_empresa_id': '2',
            'es_despacho': es_despacho,
            'tipo_recepcion': tipo,
            'transporte_a_cargo': 'TERRAMAR',
            'transportista': 'Transporte prueba',
            'transportista_id': '777',
            'rut_transportista': '76000000-0',
            'conductor': 'Conductor prueba',
            'conductor_id': '55',
            'patente': 'ABCD12',
            'rut_conductor': '19455116-9',
            'telefono_codigo_pais': '+56',
            'telefono_conductor': '912345678',
            'proveedor': 'Proveedor prueba',
            'cliente': 'Cliente prueba',
            'tipo_documento': 'GD',
            'numero_guia': '1234',
            'insumo_declarado_guia': 'Aceite',
            'cda': 'CDA001',
            'di': 'DI001',
            'bl': 'BL001',
            'nave_naviera': 'MSC',
            'lote_contenedor': 'MSNU999999',
            'fecha_produccion': '01/08/2026',
            'fecha_vencimiento_producto': '01/08/2027',
            'sui': 'SUI001',
            'observacion': '',
        }

    def _ejecutar(self, datos, *, con_documento=True, fallar_adjunto=False, documentos=None):
        datos = dict(datos)
        if datos.get('transporte_a_cargo') == 'CLIENTE':
            datos.pop('transportista_id', None)
        if con_documento:
            datos['archivos_documentos'] = documentos or SimpleUploadedFile(
                'ingreso.pdf', b'%PDF-1.4\nprueba', content_type='application/pdf',
            )
        request = self.factory.post('/camiones-patio/registrar/', datos)
        request.user = self.usuario
        empresa = SimpleNamespace(id=2)
        camion = SimpleNamespace(id=91, CPA_CPATENTE=datos.get('patente', ''))
        create_mock = MagicMock(return_value=camion)
        render_mock = MagicMock(return_value=SimpleNamespace(status_code=400))
        error_mock = MagicMock()
        adjunto_mock = MagicMock(side_effect=OSError('fallo de almacenamiento') if fallar_adjunto else None)
        trazabilidad_mock = MagicMock()
        log_mock = MagicMock()
        notificacion_mock = MagicMock()
        self.efectos = SimpleNamespace(
            adjunto=adjunto_mock, trazabilidad=trazabilidad_mock,
            log=log_mock, notificacion=notificacion_mock,
        )
        transportista_sbh = MagicMock(SN_CRAZONSOCIAL='Transporte prueba', SN_CRUT='76000000-0')
        maestro_transportistas = MagicMock()
        maestro_transportistas.filter.return_value.first.return_value = transportista_sbh
        conductor_maestro = SimpleNamespace(
            CON_CNOMBRE='Conductor',
            CON_CAPELLIDO='prueba',
            CON_CRUT='19455116-9',
        )
        maestro_conductores = MagicMock()
        maestro_conductores.first.return_value = conductor_maestro
        parches = (
            patch.object(views, 'usuario_puede_registrar_camion_patio', return_value=True),
            patch.object(views, 'Verificar_empresa', return_value=2),
            patch.object(views.EMPRESA.objects, 'filter', return_value=MagicMock(first=MagicMock(return_value=empresa))),
            patch.object(views, '_validar_carga_planificada_patio', return_value=(None, None)),
            patch.object(views, 'exigir_modalidad_transporte', side_effect=lambda **datos: SimpleNamespace(modalidad=datos['modalidad'])),
            patch.object(views, '_camion_prosesa_piso_1_ocupado_por_patente', return_value=None),
            patch.object(views, 'queryset_transportistas_validos_ingreso_camion', return_value=maestro_transportistas),
            patch.object(views.CONDUCTOR.objects, 'filter', return_value=maestro_conductores),
            patch.object(views, 'normalize_international_phone', return_value={'country_code': '+56', 'local_number': '912345678'}),
            patch.object(views.transaction, 'atomic', return_value=nullcontext()),
            patch.object(views.CAMION_PATIO.objects, 'create', create_mock),
            patch.object(views.CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects, 'create', trazabilidad_mock),
            patch.object(views.CAMION_PATIO_ADJUNTO.objects, 'create', adjunto_mock),
            patch.object(views, 'registrar_log_camion_no_planificado', log_mock),
            patch.object(views, 'notificar_camion_patio_nuevo', notificacion_mock),
            patch.object(views, '_render_camiones_patio_registrar', render_mock),
            patch.object(views.messages, 'success'),
            patch.object(views.messages, 'error', error_mock),
            patch.object(views, 'redirect', return_value=SimpleNamespace(status_code=302)),
            patch.object(views, 'send_goods_receipt_draft_to_sap'),
        )
        with ExitStack() as stack:
            for parche in parches:
                stack.enter_context(parche)
            response = views.CAMIONES_PATIO_REGISTRAR(request)
        return response, create_mock, error_mock

    def test_campos_nuevos_pertenecen_a_camion_patio(self):
        esperados = {
            'CPA_CTIPO_RECEPCION': 20,
            'CPA_CCDA': 128,
            'CPA_CDI': 128,
            'CPA_CNAVE_NAVIERA': 256,
            'CPA_CFECHAPRODUCCION': 8,
            'CPA_CSUI': 128,
        }
        for nombre, longitud in esperados.items():
            with self.subTest(nombre=nombre):
                campo = CAMION_PATIO._meta.get_field(nombre)
                self.assertEqual(campo.max_length, longitud)
                self.assertTrue(campo.blank)
                self.assertTrue(campo.null)

    def test_tipo_vacio_e_invalido_se_rechazan_con_mensaje_exacto(self):
        casos = (
            ('', 'Debe seleccionar si la recepción es Nacional o Importación.'),
            ('IMPORTADO', 'Tipo de recepción inválido.'),
        )
        for valor, mensaje in casos:
            with self.subTest(valor=valor):
                response, create_mock, error_mock = self._ejecutar(self._datos(tipo=valor))
                self.assertEqual(response.status_code, 400)
                create_mock.assert_not_called()
                self.assertEqual(error_mock.call_args.args[1], mensaje)

    def test_nacional_fecha_produccion_opcional_y_sui_persistido(self):
        datos = self._datos(tipo='NACIONAL')
        datos['fecha_produccion'] = ''

        response, create_mock, _ = self._ejecutar(datos)

        self.assertEqual(response.status_code, 302)
        guardado = create_mock.call_args.kwargs
        self.assertEqual(guardado['CPA_CFECHAPRODUCCION'], '')
        self.assertEqual(guardado['CPA_CSUI'], 'SUI001')

    def test_nacional_persiste_compartidos_y_limpia_solo_campos_exclusivos(self):
        datos = self._datos(tipo='NACIONAL')
        response, create_mock, _ = self._ejecutar(datos)
        self.assertEqual(response.status_code, 302)
        guardado = create_mock.call_args.kwargs
        self.assertEqual(guardado['CPA_CTIPO_RECEPCION'], 'NACIONAL')
        self.assertEqual(guardado['CPA_CLOTE_CONTENEDOR'], 'MSNU999999')
        for campo in ('CPA_CCDA', 'CPA_CDI', 'CPA_CNAVE_NAVIERA', 'CPA_CBL'):
            self.assertEqual(guardado[campo], '')
        self.assertEqual(guardado['CPA_CFECHAPRODUCCION'], '01082026')
        self.assertEqual(guardado['CPA_CFECHAVENCIMIENTOPRODUCTO'], '01082027')
        self.assertEqual(guardado['CPA_CSUI'], 'SUI001')

    def test_nacional_acepta_sui_vacio_o_ausente(self):
        for omitir in (False, True):
            with self.subTest(omitir=omitir):
                datos = self._datos(tipo='NACIONAL')
                if omitir:
                    datos.pop('sui')
                else:
                    datos['sui'] = ''
                response, create_mock, _ = self._ejecutar(datos)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(create_mock.call_args.kwargs['CPA_CSUI'], '')

    def test_nacional_sin_sui_y_sin_documento_no_crea_ingreso_ni_efectos(self):
        datos = self._datos(tipo='NACIONAL')
        datos.pop('sui')
        response, create_mock, error_mock = self._ejecutar(datos, con_documento=False)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            error_mock.call_args.args[1],
            'Debe adjuntar al menos un documento antes de registrar el camión.',
        )
        create_mock.assert_not_called()
        self.efectos.adjunto.assert_not_called()
        self.efectos.trazabilidad.assert_not_called()
        self.efectos.log.assert_not_called()
        self.efectos.notificacion.assert_not_called()

    def test_nacional_rechaza_fecha_vencimiento_vacia(self):
        datos = self._datos(tipo='NACIONAL')
        datos['fecha_vencimiento_producto'] = ''

        response, create_mock, error_mock = self._ejecutar(datos)

        self.assertEqual(response.status_code, 400)
        create_mock.assert_not_called()
        self.assertEqual(error_mock.call_args.args[1], 'Debe ingresar fecha de vencimiento.')

    def test_cliente_sin_empresa_transporte_se_rechaza(self):
        datos = self._datos(tipo='NACIONAL')
        datos.update({
            'transporte_a_cargo': 'CLIENTE',
            'conductor_nombre_manual': 'JUAN PEREZ',
            'empresa_transporte': '',
        })

        response, create_mock, error_mock = self._ejecutar(datos)

        self.assertEqual(response.status_code, 400)
        create_mock.assert_not_called()
        self.assertEqual(
            error_mock.call_args.args[1],
            'Debe ingresar la empresa de transporte.',
        )

    def test_cliente_persiste_empresa_transporte_manual_real(self):
        datos = self._datos(tipo='NACIONAL')
        datos.update({
            'transporte_a_cargo': 'CLIENTE',
            'conductor_nombre_manual': 'JUAN PEREZ',
            'empresa_transporte': '  TRANSPORTES   PRUEBA LTDA  ',
        })

        response, create_mock, _ = self._ejecutar(datos)

        self.assertEqual(response.status_code, 302)
        guardado = create_mock.call_args.kwargs
        self.assertEqual(guardado['transporte_a_cargo'], 'CLIENTE')
        self.assertEqual(
            guardado['CPA_CTRANSPORTISTA_DECLARADO'],
            'TRANSPORTES PRUEBA LTDA',
        )
        self.assertNotEqual(guardado['CPA_CTRANSPORTISTA_DECLARADO'], 'CLIENTE')
        self.assertEqual(guardado['CPA_CNOMBRE_CONDUCTOR'], 'JUAN PEREZ')
        self.assertIsNone(guardado['CON_NID'])

    def test_cliente_chileno_registra_documento_con_k_sin_cambiar_formato(self):
        datos = self._datos(tipo='NACIONAL')
        datos.update({
            'transporte_a_cargo': 'CLIENTE',
            'conductor_nombre_manual': 'JUAN PEREZ',
            'empresa_transporte': 'TRANSPORTES PRUEBA LTDA',
            'rut_conductor': '10.000.013-k',
            'telefono_codigo_pais': '+56',
        })

        response, create_mock, _ = self._ejecutar(datos)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            create_mock.call_args.kwargs['CPA_CRUT_CONDUCTOR'],
            '10.000.013-k',
        )

    def test_cliente_chileno_rechaza_blacklist_con_mensaje_claro(self):
        datos = self._datos(tipo='NACIONAL')
        datos.update({
            'transporte_a_cargo': 'CLIENTE',
            'conductor_nombre_manual': 'JUAN PEREZ',
            'empresa_transporte': 'TRANSPORTES PRUEBA LTDA',
            'rut_conductor': '55555-5',
            'telefono_codigo_pais': '+56',
        })

        response, create_mock, error_mock = self._ejecutar(datos)

        self.assertEqual(response.status_code, 400)
        create_mock.assert_not_called()
        self.assertEqual(
            error_mock.call_args.args[1],
            'Documento del conductor no permitido.',
        )

    def test_cliente_no_chileno_conserva_documento_sin_modulo_11(self):
        datos = self._datos(tipo='NACIONAL')
        datos.update({
            'transporte_a_cargo': 'CLIENTE',
            'conductor_nombre_manual': 'JUAN PEREZ',
            'empresa_transporte': 'TRANSPORTES PRUEBA LTDA',
            'rut_conductor': '20-12345678-3',
            'telefono_codigo_pais': '+54',
        })

        response, create_mock, _ = self._ejecutar(datos)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            create_mock.call_args.kwargs['CPA_CRUT_CONDUCTOR'],
            '20-12345678-3',
        )

    def test_cliente_no_acepta_cliente_como_nombre_de_transportista(self):
        datos = self._datos(tipo='NACIONAL')
        datos.update({
            'transporte_a_cargo': 'CLIENTE',
            'conductor_nombre_manual': 'JUAN PEREZ',
            'empresa_transporte': 'Cliente',
        })

        response, create_mock, error_mock = self._ejecutar(datos)

        self.assertEqual(response.status_code, 400)
        create_mock.assert_not_called()
        self.assertEqual(
            error_mock.call_args.args[1],
            'Debe ingresar la empresa de transporte.',
        )

    def test_terramar_conserva_transportista_del_maestro(self):
        response, create_mock, _ = self._ejecutar(self._datos(tipo='NACIONAL'))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            create_mock.call_args.kwargs['CPA_CTRANSPORTISTA_DECLARADO'],
            'Transporte prueba',
        )

    def test_frontend_expone_input_manual_solo_para_cliente_recepcion(self):
        template = (
            Path(__file__).resolve().parents[3]
            / 'apps/templates/home/CAMION_PATIO/registrar.html'
        ).read_text(encoding='utf-8')

        self.assertIn('name="empresa_transporte"', template)
        self.assertIn('id="bloque_transporte_cliente"', template)
        self.assertIn('Empresa de transporte *', template)
        self.assertIn(
            "const requerida = !esDespachoPatio() && !esTransporteTerramarPatio();",
            template,
        )
        self.assertIn(
            "this.setCustomValidity('Debe ingresar la empresa de transporte.');",
            template,
        )
        self.assertIn(
            'type="text" inputmode="text"',
            template,
        )
        self.assertIn('placeholder="Documento del conductor"', template)

    def test_importacion_persiste_datos_y_fechas_normalizadas(self):
        datos = self._datos(tipo='importacion')
        datos['cda'] = ''
        response, create_mock, _ = self._ejecutar(datos)
        self.assertEqual(response.status_code, 302)
        guardado = create_mock.call_args.kwargs
        self.assertEqual(guardado['CPA_CTIPO_RECEPCION'], 'IMPORTACION')
        self.assertEqual(guardado['CPA_CCDA'], '')
        self.assertEqual(guardado['CPA_CDI'], 'DI001')
        self.assertEqual(guardado['CPA_CBL'], 'BL001')
        self.assertEqual(guardado['CPA_CNAVE_NAVIERA'], 'MSC')
        self.assertEqual(guardado['CPA_CLOTE_CONTENEDOR'], 'MSNU999999')
        self.assertEqual(guardado['CPA_CFECHAPRODUCCION'], '01082026')
        self.assertEqual(guardado['CPA_CFECHAVENCIMIENTOPRODUCTO'], '01082027')
        self.assertEqual(guardado['CPA_CSUI'], 'SUI001')

    def test_importacion_fecha_produccion_opcional(self):
        datos = self._datos(tipo='IMPORTACION')
        datos['fecha_produccion'] = ''

        response, create_mock, _ = self._ejecutar(datos)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(create_mock.call_args.kwargs['CPA_CFECHAPRODUCCION'], '')

    def test_importacion_rechaza_vencimiento_vacio(self):
        for campo, mensaje in (
            ('fecha_vencimiento_producto', 'Debe ingresar fecha de vencimiento.'),
        ):
            with self.subTest(campo=campo):
                datos = self._datos(tipo='IMPORTACION')
                datos[campo] = ''
                response, create_mock, error_mock = self._ejecutar(datos)
                self.assertEqual(response.status_code, 400)
                create_mock.assert_not_called()
                self.assertEqual(error_mock.call_args.args[1], mensaje)

    def test_importacion_con_sui_y_sin_documento_no_crea_ingreso(self):
        response, create_mock, error_mock = self._ejecutar(
            self._datos(tipo='IMPORTACION'), con_documento=False,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            error_mock.call_args.args[1],
            'Debe adjuntar al menos un documento antes de registrar el camión.',
        )
        create_mock.assert_not_called()
        self.efectos.trazabilidad.assert_not_called()
        self.efectos.notificacion.assert_not_called()

    def test_importacion_con_sui_y_documento_guarda_ambos(self):
        response, create_mock, _ = self._ejecutar(self._datos(tipo='IMPORTACION'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(create_mock.call_args.kwargs['CPA_CSUI'], 'SUI001')
        self.efectos.adjunto.assert_called_once()

    def test_carga_multiple_conserva_todos_los_pdf(self):
        documentos = [
            SimpleUploadedFile(nombre, b'%PDF-1.4\nprueba', content_type='application/pdf')
            for nombre in ('guia.pdf', 'certificado.pdf')
        ]
        response, _, _ = self._ejecutar(
            self._datos(tipo='NACIONAL'), documentos=documentos,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.efectos.adjunto.call_count, 2)

    def test_fallo_persistencia_documento_no_ejecuta_efectos_posteriores(self):
        with self.assertRaises(OSError):
            self._ejecutar(self._datos(tipo='NACIONAL'), fallar_adjunto=True)
        self.efectos.log.assert_not_called()
        self.efectos.notificacion.assert_not_called()

    def test_nuevo_registro_rechaza_extranjero_historico(self):
        response, create_mock, error_mock = self._ejecutar(
            self._datos(tipo='EXTRANJERO')
        )

        self.assertEqual(response.status_code, 400)
        create_mock.assert_not_called()
        self.assertEqual(error_mock.call_args.args[1], 'Tipo de recepción inválido.')

    def test_despacho_no_exige_tipo_y_conserva_bl_contenedor(self):
        datos = self._datos(tipo='', es_despacho='1')
        response, create_mock, _ = self._ejecutar(datos)
        self.assertEqual(response.status_code, 302)
        guardado = create_mock.call_args.kwargs
        self.assertEqual(guardado['CPA_CTIPO_RECEPCION'], '')
        self.assertEqual(guardado['CPA_CBL'], 'BL001')
        self.assertEqual(guardado['CPA_CLOTE_CONTENEDOR'], 'MSNU999999')
        self.assertEqual(guardado['CPA_CFECHAPRODUCCION'], '')
        self.assertEqual(guardado['CPA_CFECHAVENCIMIENTOPRODUCTO'], '')

    def test_template_contiene_selector_y_limpieza_de_exclusivos(self):
        ruta = Path(views.__file__).parents[1] / 'templates' / 'home' / 'CAMION_PATIO' / 'registrar.html'
        contenido = ruta.read_text(encoding='utf-8')
        for identificador in (
            'patio_tipo_recepcion', 'patio_cda', 'patio_di', 'patio_bl',
            'patio_nave_naviera', 'patio_lote_contenedor', 'patio_fecha_produccion',
            'patio_fecha_vencimiento_producto', 'patio_sui',
        ):
            self.assertIn(f'id="{identificador}"', contenido)
        selector_operacion = contenido.split('id="patio_es_despacho"', 1)[1].split('</select>', 1)[0]
        self.assertIn('Tipo de operaci&oacute;n *', contenido)
        self.assertIn('<option value="0"', selector_operacion)
        self.assertIn('>Recepción</option>', selector_operacion)
        self.assertIn('<option value="1"', selector_operacion)
        self.assertIn('>Despacho</option>', selector_operacion)

        selector_recepcion = contenido.split('id="patio_tipo_recepcion"', 1)[1].split('</select>', 1)[0]
        self.assertIn('<option value="NACIONAL"', selector_recepcion)
        self.assertIn('<option value="IMPORTACION"', selector_recepcion)
        self.assertNotIn('<option value="EXTRANJERO"', selector_recepcion)
        self.assertIn("const esImportacion = tipo === 'IMPORTACION' || tipo === 'EXTRANJERO';", contenido)
        self.assertNotIn('patio_fecha_produccion_requerida', contenido)
        self.assertIn("fechaProduccion.prop('required', false)", contenido)
        self.assertIn("fechaVencimiento.prop('required', esRecepcionSbh && tieneTipo)", contenido)
        self.assertIn("const mostrarSui = esRecepcionSbh && esImportacion", contenido)
        self.assertIn("$('#bloque_sui_patio').toggleClass('d-none', !mostrarSui)", contenido)
        self.assertIn("sui.prop('disabled', !mostrarSui).prop('required', false)", contenido)
        self.assertIn("sui[0].setCustomValidity('')", contenido)
        self.assertIn("selectorTipo.prop('disabled', !esRecepcionSbh).prop('required', esRecepcionSbh)", contenido)
        self.assertIn("camposExtranjeros.add(bl).val('')", contenido)
        self.assertNotIn("camposExtranjeros.add(bl).add(contenedor).val('')", contenido)
        self.assertNotIn("const camposExtranjeros = $('#patio_cda, #patio_di, #patio_nave_naviera, #patio_sui')", contenido)
        self.assertNotIn('patio_sui_requerido', contenido)
        self.assertNotIn("this.setCustomValidity('Debe ingresar SUI.')", contenido)
        self.assertIn("this.setCustomValidity('Debe ingresar fecha de vencimiento.')", contenido)
        self.assertIn("$('#archivos_documentos').prop('required', requiereDocumentos)", contenido)
        self.assertIn('!archivosDocumentosAcumulados.files.length', contenido)
        self.assertIn('Debe adjuntar al menos un documento antes de registrar el camión.', contenido)
        self.assertIn(".prop('required', false)", contenido)


class RegistroDocumentalRecepcionSbhRollbackTests(TestCase):
    def test_error_guardando_adjunto_revierte_camion_real_en_bd_de_prueba(self):
        EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL='SBH prueba', EP_CRUT='22-2',
            EP_CBASEDATOS='TEST', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        usuario = get_user_model().objects.create_user(username='patio_sbh_prueba')
        datos = RegistroDocumentalRecepcionSbhTests()._datos(tipo='NACIONAL')
        datos.update({
            'transporte_a_cargo': 'CLIENTE',
            'conductor_nombre_manual': 'Conductor prueba',
            'empresa_transporte': 'Transportes prueba',
            'sui': '',
            'archivos_documentos': SimpleUploadedFile(
                'ingreso.pdf', b'%PDF-1.4\nprueba', content_type='application/pdf',
            ),
        })
        datos.pop('transportista_id')
        request = RequestFactory().post('/camiones-patio/registrar/', datos)
        request.user = usuario
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'usuario_puede_registrar_camion_patio_empresa', return_value=True,
        ), patch.object(
            views, '_validar_carga_planificada_patio', return_value=(None, None),
        ), patch.object(
            views, 'normalize_international_phone',
            return_value={'country_code': '+56', 'local_number': '912345678'},
        ), patch.object(
            views.CAMION_PATIO_ADJUNTO.objects, 'create', side_effect=OSError('sin almacenamiento'),
        ), patch.object(views, 'registrar_log_camion_no_planificado') as log_mock, patch.object(
            views, 'notificar_camion_patio_nuevo',
        ) as notificacion_mock:
            with self.assertRaises(OSError):
                views.CAMIONES_PATIO_REGISTRAR(request)
        self.assertFalse(CAMION_PATIO.objects.filter(EP_NID_id=2, CPA_CPATENTE='ABCD12').exists())
        log_mock.assert_not_called()
        notificacion_mock.assert_not_called()


class SerializacionDocumentalRecepcionSbhTests(SimpleTestCase):
    def test_datos_documentales_se_reconstruyen_desde_camion_patio(self):
        camion = SimpleNamespace(
            id=91, CPA_CESTADO='PENDIENTE_ASOCIACION', CPA_CPATENTE='ABCD12',
            transporte_a_cargo='TERRAMAR', get_transporte_a_cargo_display=lambda: 'Terramar',
            CPA_CNOMBRE_CONDUCTOR='Conductor', CPA_CRUT_CONDUCTOR='11111111-1',
            CPA_CCODIGO_PAIS_TELEFONO='+56', CPA_CTELEFONO_CONDUCTOR='912345678',
            CPA_CTRANSPORTISTA_DECLARADO='Transporte', CPA_CRUT_TRANSPORTISTA='76000000-0',
            CPA_CPROVEEDOR_DECLARADO='Proveedor',
            CPA_CINSUMO_DECLARADO_GUIA='Aceite', CPA_CTIPO_RECEPCION='EXTRANJERO',
            CPA_CCDA='CDA001', CPA_CDI='DI001', CPA_CNAVE_NAVIERA='MSC',
            CPA_CFECHAPRODUCCION='01082026', CPA_CFECHAVENCIMIENTOPRODUCTO='01082027',
            CPA_CSUI='SUI001', CPA_CCLIENTE_DECLARADO='Cliente', CPA_CNUMERO_GUIA='1234',
            CPA_CBL='BL001', CPA_CLOTE_CONTENEDOR='MSNU999999', CPA_COBSERVACION='',
            US_GUARDIA_ID=SimpleNamespace(username='asistente'),
            CPA_FFECHALLEGADA=views.timezone.now(), CI_NID_id=None,
        )
        with patch.object(views, '_solicitud_no_planificado_visible', return_value=None), patch.object(
            views, '_camion_patio_bloqueado_para_edicion', return_value=False
        ):
            data = views._serializar_camion_patio(camion)
        self.assertEqual(data['tipo_recepcion'], 'EXTRANJERO')
        self.assertEqual(data['tipo_recepcion_label'], 'Extranjero')
        self.assertEqual(data['cda'], 'CDA001')
        self.assertEqual(data['di'], 'DI001')
        self.assertEqual(data['nave_naviera'], 'MSC')
        self.assertEqual(data['fecha_produccion'], '01082026')
        self.assertEqual(data['fecha_vencimiento'], '01082027')
        self.assertEqual(data['sui'], 'SUI001')
        self.assertEqual(data['bl'], 'BL001')
        self.assertEqual(data['lote_contenedor'], 'MSNU999999')
