from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch
from django.test import TransactionTestCase, RequestFactory
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from apps.home import views
from apps.home.models import CAMION_PATIO, CONDUCTOR, SOCIONEGOCIO, DATO_OPERACION
from apps.home.services.sbh_transporte import resolver_rut_ingreso, cabecera
from apps.home.tests import test_ingreso_sap_sbh as fixtures


class RutIngresoTests(TransactionTestCase):
    crear_citacion=fixtures.IngresoSbhTests.crear_citacion
    camion=fixtures.IngresoSbhTests.camion
    etapa=fixtures.IngresoSbhTests.etapa
    derivar=fixtures.IngresoSbhTests.derivar

    def setUp(self):
        fixtures.IngresoSbhTests.setUp(self)
        self.maestro=SOCIONEGOCIO.objects.create(EP_NID_id=2,SN_CRAZONSOCIAL='Transportista sintético',SN_CRUT='76000000-0',SN_CTIPO='S',SN_BHABILITADO=True)
        self.conductor=CONDUCTOR.objects.create(EP_NID_id=2,SN_NID=self.maestro,US_NID=self.actor,
            CON_CNOMBRE='Conductor',CON_CAPELLIDO='Prueba',CON_CRUT='12345678-5')

    def registrar(self, cargo, rut, patente='QA1111', seleccionado=True):
        datos={'transporte_a_cargo':cargo,'empresa_transporte':'Transporte manual',
            'transportista':self.maestro.SN_CRAZONSOCIAL,'transportista_id':str(self.maestro.pk),
            'conductor_id':str(self.conductor.pk),'conductor':'Conductor Prueba','conductor_nombre_manual':'Conductor Prueba',
            'rut_transportista':rut,'rut_conductor':'12345678-5','patente':patente,
            'telefono_conductor':'912345678','telefono_codigo_pais':'+56','proveedor':'Proveedor sintético',
            'cliente':'Cliente sintético','tipo_documento':'GD','numero_guia':'123','insumo_declarado_guia':'Producto sintético',
            'tipo_recepcion':'NACIONAL','fecha_produccion':'01012026','fecha_vencimiento_producto':'01012027',
            'archivos_documentos':SimpleUploadedFile('guia.pdf',b'%PDF-1.4\n',content_type='application/pdf')}
        if not seleccionado:
            datos.pop('transportista_id')
        request=RequestFactory().post('/',datos)
        request.user=self.actor
        with ExitStack() as stack:
            stack.enter_context(patch.object(views,'Verificar_empresa',return_value=2))
            stack.enter_context(patch.object(views,'usuario_puede_registrar_camion_patio_empresa',return_value=True))
            stack.enter_context(patch.object(views,'_validar_carga_planificada_patio',return_value=(None,None)))
            stack.enter_context(patch.object(views,'_camion_prosesa_piso_1_ocupado_por_patente',return_value=None))
            stack.enter_context(patch.object(views.CAMION_PATIO_ADJUNTO.objects,'create'))
            stack.enter_context(patch.object(views.messages,'success'))
            error=stack.enter_context(patch.object(views.messages,'error'))
            stack.enter_context(patch.object(views,'_render_camiones_patio_registrar',return_value=HttpResponse(status=400)))
            response=views.CAMIONES_PATIO_REGISTRAR(request)
            return response, error.call_args

    def test_registro_reapertura_asociacion_y_cabecera_ambos_cargos(self):
        for cargo, maestro_rut, informado, seleccionado in [('TERRAMAR','76000000-0','12345678-5',True),
                ('TERRAMAR','','76.000.000-0',True),('CLIENTE','76000000-0','12345678-5',True),
                ('CLIENTE','','76.000.000-0',True),('CLIENTE','','76.000.000-0',False)]:
            with self.subTest(cargo=cargo, maestro=maestro_rut):
                self.maestro.SN_CRUT=maestro_rut
                self.maestro.save(update_fields=['SN_CRUT'])
                response,error=self.registrar(cargo,informado,seleccionado=seleccionado)
                self.assertEqual(response.status_code,302,error)
                camion=CAMION_PATIO.objects.filter(CI_NID__isnull=True).latest('id')
                camion.refresh_from_db()
                self.assertEqual(camion.CPA_CRUT_TRANSPORTISTA,'76000000-0')
                self.assertEqual(views._serializar_camion_patio(camion)['rut_transportista'],'76000000-0')
                request=RequestFactory().get('/')
                request.user=self.actor
                with patch.object(views,'render',side_effect=lambda request,template,context,status:context):
                    contexto=views._render_camiones_patio_registrar(request,2)
                reabierto=next(t for t in contexto['camiones_pendientes'] if t.pk==camion.pk)
                self.assertEqual(reabierto.CPA_CRUT_TRANSPORTISTA,'76000000-0')
                ci=self.crear_citacion()
                camion.CI_NID=ci
                camion.save(update_fields=['CI_NID'])
                views._copiar_datos_camion_patio_a_citacion(camion,ci,self.actor)
                self.assertEqual(DATO_OPERACION.objects.get(CI_NID=ci,CAMP_NID__CA_CCODIGO='ING_RUT_TRANSPORTISTA').DO_CVALOR,'76000000-0')
                self.assertEqual(cabecera(ci)['U_NXRutTransporte'],'76000000-0')
                self.maestro.refresh_from_db()
                self.assertEqual(self.maestro.SN_CRUT,maestro_rut)

    def test_faltante_invalido_y_maestro_invalido_rechazados(self):
        for cargo in ('TERRAMAR','CLIENTE'):
            for rut in ('','12345678-0'):
                self.maestro.SN_CRUT=''
                self.maestro.save(update_fields=['SN_CRUT'])
                before=CAMION_PATIO.objects.count()
                response,error=self.registrar(cargo,rut)
                self.assertEqual(response.status_code,400,error)
                self.assertIn('transportista',error.args[1])
                self.assertEqual(CAMION_PATIO.objects.count(),before)
        with self.assertRaises(ValueError):
            resolver_rut_ingreso('76000000-0',SimpleNamespace(SN_CRUT='12345678-0'))
