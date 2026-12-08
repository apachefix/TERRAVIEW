"""SUI opcional solo en el registro de llegada de Recepcion SBH."""
from contextlib import ExitStack
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from django.test import RequestFactory, TestCase

from apps.home import views
from apps.home.models import CAMION_PATIO, CONDUCTOR, EMPRESA, SOCIONEGOCIO


class RegistroSuiOpcionalSbhTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_user(username='sui_opcional_test')
        for empresa_id in (1, 2):
            empresa = EMPRESA.objects.create(
                id=empresa_id, EP_CRAZONSOCIAL=f'Empresa {empresa_id}',
                EP_CRUT=f'{empresa_id}{empresa_id}-{empresa_id}', EP_CBASEDATOS='TEST',
                EP_CUSUARIOSBD='test', EP_CPORT='0',
            )
            transportista = SOCIONEGOCIO.objects.create(
                EP_NID=empresa, SN_CRAZONSOCIAL='Transporte prueba',
                SN_CRUT='76000000-0', SN_CTIPO='S', SN_BHABILITADO=True,
            )
            CONDUCTOR.objects.create(
                EP_NID=empresa, SN_NID=transportista, US_NID=cls.usuario,
                CON_CNOMBRE='Conductor', CON_CAPELLIDO='Prueba',
                CON_CRUT='12345678-5', CON_BHABILITADO=True,
            )

    def datos(self, empresa_id=2, tipo='IMPORTACION'):
        conductor = CONDUCTOR.objects.get(EP_NID_id=empresa_id)
        return {
            '_empresa_id': str(empresa_id), 'es_despacho': '0',
            'tipo_recepcion': tipo, 'transporte_a_cargo': 'TERRAMAR',
            'transportista': 'Transporte prueba', 'transportista_id': str(conductor.SN_NID_id),
            'conductor_id': str(conductor.pk), 'conductor': 'Conductor Prueba',
            'patente': 'SUI123', 'rut_conductor': '12345678-5',
            'telefono_codigo_pais': '+56', 'telefono_conductor': '912345678',
            'proveedor': 'Proveedor', 'cliente': 'Cliente', 'tipo_documento': 'GD',
            'numero_guia': '1234', 'insumo_declarado_guia': 'Aceite', 'bodega': 'T1',
            'fecha_vencimiento_producto': '01/08/2027',
            'archivos_documentos': SimpleUploadedFile(
                'guia.pdf', b'%PDF-1.4\nprueba', content_type='application/pdf',
            ),
        }

    def registrar(self, datos, empresa_id=2):
        request = RequestFactory().post('/camiones-patio/registrar/', datos)
        request.user = self.usuario
        with ExitStack() as stack:
            for nombre, valor in (
                ('Verificar_empresa', empresa_id),
                ('usuario_puede_registrar_camion_patio_empresa', True),
                ('_validar_carga_planificada_patio', (None, None)),
                ('_camion_prosesa_piso_1_ocupado_por_patente', None),
                ('_render_camiones_patio_registrar', HttpResponse(status=400)),
            ):
                stack.enter_context(patch.object(views, nombre, return_value=valor))
            for nombre in ('registrar_log_camion_no_planificado', 'notificar_camion_patio_nuevo'):
                stack.enter_context(patch.object(views, nombre))
            stack.enter_context(patch.object(views.CAMION_PATIO_ADJUNTO.objects, 'create'))
            stack.enter_context(patch.object(views.messages, 'success'))
            error = stack.enter_context(patch.object(views.messages, 'error'))
            sap = stack.enter_context(patch.object(views, 'send_goods_receipt_draft_to_sap'))
            response = views.CAMIONES_PATIO_REGISTRAR(request)
            sap.assert_not_called()
        return response, error

    def test_sbh_guarda_sui_vacio_ausente_o_con_espacios(self):
        for tipo in ('NACIONAL', 'IMPORTACION'):
            for valor in (None, '', '   '):
                with self.subTest(tipo=tipo, valor=valor):
                    datos = self.datos(tipo=tipo)
                    if valor is not None:
                        datos['sui'] = valor
                    response, error = self.registrar(datos)
                    self.assertEqual(response.status_code, 302, error.call_args)
                    camion = CAMION_PATIO.objects.latest('id')
                    camion.refresh_from_db()
                    self.assertEqual(camion.EP_NID_id, 2)
                    self.assertEqual(camion.CPA_CTIPO_RECEPCION, tipo)
                    self.assertEqual(camion.CPA_CSUI, '')
                    error.assert_not_called()

    def test_sbh_conserva_sui_informado_y_su_normalizacion(self):
        for tipo in ('NACIONAL', 'IMPORTACION'):
            with self.subTest(tipo=tipo):
                datos = self.datos(tipo=tipo)
                datos['sui'] = '  SUI-001  '
                response, error = self.registrar(datos)
                self.assertEqual(response.status_code, 302, error.call_args)
                self.assertEqual(CAMION_PATIO.objects.latest('id').CPA_CSUI, 'SUI-001')

    def test_sin_sui_sigue_exigiendo_vencimiento(self):
        for tipo in ('NACIONAL', 'IMPORTACION'):
            with self.subTest(tipo=tipo):
                datos = self.datos(tipo=tipo)
                datos['fecha_vencimiento_producto'] = ''
                response, error = self.registrar(datos)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(error.call_args.args[1], 'Debe ingresar fecha de vencimiento.')
                self.assertFalse(CAMION_PATIO.objects.exists())

    def test_sin_sui_sigue_exigiendo_documento_adjunto(self):
        datos = self.datos()
        datos.pop('archivos_documentos')
        response, error = self.registrar(datos)
        self.assertEqual(response.status_code, 400)
        self.assertIn('Debe adjuntar al menos un documento', error.call_args.args[1])
        self.assertFalse(CAMION_PATIO.objects.exists())

    def test_empresa_uno_conserva_sui_vacio_y_no_usa_documentos_sbh(self):
        for valor in (None, '', 'SUI-IGNORADO'):
            with self.subTest(valor=valor):
                datos = self.datos(empresa_id=1, tipo='INVALIDO')
                datos.pop('archivos_documentos')
                datos.pop('fecha_vencimiento_producto')
                if valor is not None:
                    datos['sui'] = valor
                response, error = self.registrar(datos, empresa_id=1)
                self.assertEqual(response.status_code, 302, error.call_args)
                camion = CAMION_PATIO.objects.latest('id')
                self.assertEqual(camion.EP_NID_id, 1)
                self.assertEqual(camion.CPA_CSUI, '')
                self.assertEqual(camion.CPA_CBODEGA, 'T1')
                self.assertEqual(camion.CPA_CTIPO_RECEPCION, '')

    def test_empresa_uno_sigue_exigiendo_bodega(self):
        datos = self.datos(empresa_id=1)
        datos['bodega'] = ''
        response, error = self.registrar(datos, empresa_id=1)
        self.assertEqual(response.status_code, 400)
        self.assertIn('Debe ingresar la bodega', error.call_args.args[1])
        self.assertFalse(CAMION_PATIO.objects.exists())

    def test_edicion_conserva_validacion_de_sui_para_importacion(self):
        with self.assertRaisesRegex(ValueError, 'Debe ingresar SUI.'):
            views._validar_documentos_compartidos_recepcion_sbh('IMPORTACION', '', '01082027')

    def test_html_sbh_sin_asterisco_y_empresa_uno_sin_campo_sui(self):
        self.client.force_login(self.usuario)
        for empresa_id in (1, 2):
            with self.subTest(empresa_id=empresa_id), patch.object(
                views, 'Verificar_empresa', return_value=empresa_id,
            ), patch.object(views, 'usuario_puede_registrar_camion_patio_empresa', return_value=True):
                response = self.client.get('/camiones-patio/registrar/')
                self.assertEqual(response.status_code, 200)
                if empresa_id == 2:
                    self.assertContains(response, '<label for="patio_sui">SUI</label>')
                    self.assertNotContains(response, 'patio_sui_requerido')
                    self.assertNotContains(response, 'Debe ingresar SUI.')
                    self.assertContains(response, "sui.prop('disabled', !mostrarSui).prop('required', false)")
                else:
                    self.assertNotContains(response, 'id="patio_sui"')
