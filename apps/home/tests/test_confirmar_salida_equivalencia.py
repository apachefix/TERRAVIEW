from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from apps.home import views
from apps.home.models import (
    SOCIONEGOCIO, TARIFA_GLOBAL, RUTA, REGION, PROVINCIA, COMUNA,
    CITACION, CAMION_PATIO, SYSLOGGER, OPERACION_PLANTA_LOG as Log,
)
from apps.home.tests import test_muestreo_patio as fixtures


class ConfirmarSalidaEquivalenciaTests(TestCase):
    setUpTestData = classmethod(fixtures.MuestreoPatioTests.setUpTestData.__func__)
    crear_citacion = fixtures.MuestreoPatioTests.crear_citacion
    camion = fixtures.MuestreoPatioTests.camion
    etapa = fixtures.MuestreoPatioTests.etapa

    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('requests.sessions.Session.request', side_effect=AssertionError('HTTP/SAP prohibido')).start()
        patch('apps.home.sap_di_api._connect_hana', side_effect=AssertionError('HANA prohibido')).start()
        self.local = SOCIONEGOCIO.objects.create(EP_NID=self.empresas[2], SN_CTIPO='S',
            SN_CRUT='77061844-4', SN_CRAZONSOCIAL='TRANSPORTES SAEZ LIMITADA')
        self.legacy = SOCIONEGOCIO.objects.create(EP_NID=self.empresas[1], SN_CTIPO='S',
            SN_CRUT='77061844-4', SN_CRAZONSOCIAL='TRANSPORTES SAEZ LIMITADA')
        region = REGION.objects.create(RG_CNOMBRE='QA', RG_CCODIGO='QA')
        provincia = PROVINCIA.objects.create(RG_NID=region, PV_CNOMBRE='QA', PV_CCODIGO='QA')
        comuna = COMUNA.objects.create(PV_NID=provincia, COM_CNOMBRE='QA', COM_CCODIGO='QA')
        self.rutas = [RUTA.objects.create(EP_NID=self.empresas[2], RUT_CNOMBRE='Ruta QA '+str(i),
            RUT_CCODIGO=str(i), RG_NID_INICIO=region, RG_NID_TERMINO=region,
            PV_NID_INICIO=provincia, PV_NID_TERMINO=provincia, COM_NID_INICIO=comuna,
            COM_NID_TERMINO=comuna, RUT_NTIEMPOMAXIMOENTREGA=2, RUT_NTIEMPOESTADIAPLANTA=8)
            for i in (1, 2)]
        self.tarifa = TARIFA_GLOBAL.objects.create(EP_NID=self.empresas[2], SN_NID=self.legacy,
            RUT_NID=self.rutas[0], TAR_NVALOR=64041, TAR_CNOMBRETARIFA='Tarifa QA',
            TAR_CTIPOTARIFA='FLETE', TAR_CDIVISA='CLP')
        patch.object(views, 'Verificar_empresa', return_value=2).start()

    def preparar(self):
        self.citacion = self.crear_citacion(respuesta=False)
        self.etapa(5)
        self.citacion.CI_CESTADO = 'EN PROCESO'
        self.citacion.TAR_NID = self.tarifa
        self.citacion.RUT_NID = self.rutas[0]
        self.citacion.save()
        self.truck = self.camion(self.citacion)
        self.truck.transporte_a_cargo = 'TERRAMAR'
        self.truck.CPA_CTRANSPORTISTA_DECLARADO = self.local.SN_CRAZONSOCIAL
        self.truck.CPA_CRUT_TRANSPORTISTA = self.local.SN_CRUT
        self.truck.save()
        SYSLOGGER.objects.create(US_NID=self.actor, EP_NID_id=2, LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(self.citacion.pk))
        for nombre, _ in views.obtener_pasos_operacion_citacion(self.citacion)[1]:
            if nombre == views.PASO_CONFIRMAR_SALIDA:
                break
            Log.objects.create(CI_NID=self.citacion, EP_NID_id=2, PL_NID=self.plan,
                US_NID=self.actor, OPL_CPASO=nombre, OPL_CESTADO=Log.ESTADO_COMPLETADO)
        Log.objects.create(CI_NID=self.citacion, EP_NID_id=2, PL_NID=self.plan,
            US_NID=self.actor, OPL_CPASO='Habilitar Operacion Planta', OPL_CESTADO=Log.ESTADO_COMPLETADO)

    def post(self, usuario=None):
        self.client.force_login(usuario or self.usuarios['GUARDIA_PORTERIA'])
        return self.client.post(reverse('operacion_planta_guardar_paso', args=[self.citacion.pk]),
            {'paso':'Confirmar Salida', '_empresa_id':2})

    def verificar_valido(self):
        self.preparar()
        original = TARIFA_GLOBAL.objects.filter(pk=self.tarifa.pk).values().get()
        respuesta = self.post()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.citacion.refresh_from_db()
        self.truck.refresh_from_db()
        self.assertEqual(self.citacion.CI_CESTADO, views.CIT_TERMINADO)
        self.assertEqual(self.truck.CPA_CESTADO, CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA)
        repetido = self.post()
        self.assertIn(repetido.status_code, (200,409))
        self.assertEqual(Log.objects.filter(CI_NID=self.citacion, OPL_CPASO='Confirmar Salida').count(), 1)
        self.assertEqual(TARIFA_GLOBAL.objects.filter(pk=self.tarifa.pk).values().get(), original)

    def test_mismo_socio(self):
        self.tarifa.SN_NID = self.local
        self.tarifa.save()
        self.verificar_valido()

    def test_ids_distintos_reconocidos_por_recepcion(self):
        self.verificar_valido()

    def test_tarifa_no_aplicable_y_rut_distinto_no_cambian_estado(self):
        for caso in ('rut_distinto','rut_vacio','tarifa_empresa','tarifa_inhabilitada','ruta_distinta','ruta_inhabilitada','socio_inhabilitado'):
            with self.subTest(caso=caso):
                self.legacy.SN_CRUT = '76000000-0' if caso=='rut_distinto' else '' if caso=='rut_vacio' else self.local.SN_CRUT
                self.legacy.SN_BHABILITADO = caso!='socio_inhabilitado'
                self.legacy.save()
                self.tarifa.EP_NID = self.empresas[1] if caso=='tarifa_empresa' else self.empresas[2]
                self.tarifa.TAR_BHABILITADO = caso!='tarifa_inhabilitada'
                self.tarifa.RUT_NID = self.rutas[1] if caso=='ruta_distinta' else self.rutas[0]
                self.tarifa.save()
                self.rutas[0].RUT_BHABILITADO = caso!='ruta_inhabilitada'
                self.rutas[0].save()
                self.preparar()
                antes = CITACION.objects.filter(pk=self.citacion.pk).values().get()
                camion = CAMION_PATIO.objects.filter(pk=self.truck.pk).values().get()
                logs = Log.objects.filter(CI_NID=self.citacion).count()
                respuesta = self.post()
                self.assertEqual(respuesta.status_code, 409, respuesta.content)
                self.assertEqual(CITACION.objects.filter(pk=self.citacion.pk).values().get(), antes)
                self.assertEqual(CAMION_PATIO.objects.filter(pk=self.truck.pk).values().get(), camion)
                self.assertEqual(Log.objects.filter(CI_NID=self.citacion).count(), logs)

    def test_perfil_ajeno_no_confirma(self):
        self.preparar()
        self.assertEqual(self.post(self.cd).status_code, 403)
        self.assertFalse(Log.objects.filter(CI_NID=self.citacion, OPL_CPASO='Confirmar Salida').exists())
