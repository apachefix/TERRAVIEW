import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from django.test import RequestFactory, SimpleTestCase

from apps.home import views


class VentanaTemporalPendienteIngresoTests(SimpleTestCase):
    def setUp(self):
        self.zona = ZoneInfo('America/Santiago')
        self.lunes = datetime(2026, 10, 19, 12, 0, tzinfo=self.zona)

    def citacion(self, fecha=None, **cambios):
        datos = {
            'id': 38821,
            'EP_NID_id': views.ID_TERRAMAR,
            'CI_FFECHACITACION': fecha or self.lunes,
            'CI_BHABILITADO': True,
            'CI_BARCHIVADO': False,
            'CI_CESTADO': 'Despacho Programado',
            'CI_FFECHATERMINO': None,
            'CI_CTIPO': views.CIT_DESPACHO,
            'PL_NID_id': 1320,
            'PL_NID': SimpleNamespace(PL_BARCHIVADO=False),
            'SC_NID': SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR'),
            'ETAPA_ACTUAL': SimpleNamespace(),
        }
        datos.update(cambios)
        return SimpleNamespace(**datos)

    def test_planificada_viernes_sigue_vigente_el_lunes(self):
        viernes = datetime(2026, 10, 16, 12, 0, tzinfo=self.zona)

        self.assertTrue(views._fecha_citacion_en_ventana_pendiente_ingreso(
            self.citacion(viernes), self.lunes,
        ))

    def test_planificada_viernes_sigue_vigente_el_martes(self):
        viernes = datetime(2026, 10, 16, 12, 0, tzinfo=self.zona)
        martes = datetime(2026, 10, 20, 12, 0, tzinfo=self.zona)

        self.assertTrue(views._fecha_citacion_en_ventana_pendiente_ingreso(
            self.citacion(viernes), martes,
        ))

    def test_guardia_terramar_encuentra_planificacion_de_viernes_el_lunes(self):
        viernes = datetime(2026, 10, 16, 12, 0, tzinfo=self.zona)
        citacion = self.citacion(viernes)
        vacio = MagicMock()
        vacio.exists.return_value = False

        with (
            patch.object(views, 'es_citacion_recepcion_terramar', return_value=False),
            patch.object(views, 'es_citacion_despacho_terramar', return_value=True),
            patch.object(views.CAMION_PATIO.objects, 'filter', return_value=[]),
            patch.object(views.ETAPA_LOG.objects, 'filter', return_value=vacio),
            patch.object(views.OPERACION_PLANTA_LOG.objects, 'filter', return_value=vacio),
        ):
            self.assertTrue(views._citacion_terramar_disponible_para_llegada(
                citacion, self.lunes,
            ))

    def test_ventana_expira_despues_de_siete_dias(self):
        fecha_antigua = self.lunes - timedelta(days=7, seconds=1)

        self.assertFalse(views._fecha_citacion_en_ventana_pendiente_ingreso(
            self.citacion(fecha_antigua), self.lunes,
        ))

    def test_citacion_abierta_dentro_de_ventana_es_asociable(self):
        vacio = MagicMock()
        vacio.exists.return_value = False
        detalle = MagicMock()
        detalle.first.return_value = None
        citacion = self.citacion()

        with (
            patch.object(views, 'es_recepcion_new_jersey_p2', return_value=False),
            patch.object(views, '_fecha_citacion_en_ventana_pendiente_ingreso', return_value=True),
            patch.object(views.CAMION_PATIO.objects, 'filter', return_value=vacio),
            patch.object(views.SYSLOGGER.objects, 'filter', return_value=vacio),
            patch.object(views.DETALLE_SECUENCIA.objects, 'filter', return_value=detalle),
            patch.object(views.CAMION_PATIO_NO_PLANIFICADO.objects, 'filter', return_value=vacio),
            patch.object(views, 'obtener_valores_ingreso_camion', return_value={}),
            patch.object(views, 'es_citacion_despacho_sbh', return_value=False),
            patch.object(views, 'es_citacion_despacho_terramar_principal', return_value=True),
            patch.object(views, 'obtener_etapa_actual_operacional_citacion', return_value='Despacho Programado'),
        ):
            self.assertTrue(views.citacion_disponible_para_asociar_camion_patio(citacion))

    def test_finalizada_archivada_plan_archivado_o_asociada_no_aparece(self):
        abierta = self.citacion()
        finalizada = self.citacion(CI_FFECHATERMINO=self.lunes)
        archivada = self.citacion(CI_BARCHIVADO=True)
        plan_archivado = self.citacion(PL_NID=SimpleNamespace(PL_BARCHIVADO=True))

        def buscar(citacion, proceso_iniciado=False):
            with (
                patch.object(views, '_citaciones_por_patente_operacional', return_value=[citacion]),
                patch.object(views, '_fecha_citacion_en_ventana_pendiente_ingreso', return_value=True),
                patch.object(views, '_estado_citacion_no_vigente', return_value=False),
                patch.object(views, '_salida_confirmada_citacion', return_value=False),
                patch.object(views, '_citacion_tiene_proceso_operacional_iniciado', return_value=proceso_iniciado),
            ):
                return views.buscar_citacion_vigente_sin_ingreso_por_patente('GFRR45', 1)

        self.assertEqual(buscar(finalizada), [])
        self.assertEqual(buscar(archivada), [])
        self.assertEqual(buscar(plan_archivado), [])
        self.assertEqual(buscar(abierta, proceso_iniciado=True), [])

    def test_busquedas_especificas_respetan_empresa(self):
        self.assertEqual(
            views.buscar_despachos_sbh_cercanos_sin_ingreso('GFRR45', views.ID_TERRAMAR),
            [],
        )
        self.assertEqual(
            views.buscar_despachos_terramar_cercanos_sin_ingreso('GFRR45', views.ID_ACEITES_SBH),
            [],
        )

    def test_estado_camion_informa_citacion_pendiente_con_numero(self):
        citacion = self.citacion()
        citacion.EP_NID = SimpleNamespace(EP_CRAZONSOCIAL='TERRAMAR CHILE')
        citacion.PL_NID_id = 1320
        request = RequestFactory().get('/estado-camion/', {'patente': 'GFRR45'})
        request.user = SimpleNamespace(is_authenticated=True, is_superuser=False)
        empresa = MagicMock()
        empresa.first.return_value = citacion.EP_NID

        with (
            patch.object(views, 'Verificar_empresa', return_value=views.ID_TERRAMAR),
            patch.object(views, '_camion_patio_activo_por_patente', return_value=None),
            patch.object(views, 'buscar_despachos_sbh_cercanos_sin_ingreso', return_value=[]),
            patch.object(views.rs, 'pendientes_por_patente', return_value=[]),
            patch.object(views, 'buscar_despachos_terramar_cercanos_sin_ingreso', return_value=[citacion]),
            patch.object(views, '_payload_planificacion_despacho_terramar', return_value={'citacion_id': 38821}),
            patch.object(views, 'usuario_es_guardia', return_value=True),
            patch.object(views, 'registrar_log_camion_no_planificado'),
            patch.object(views.EMPRESA.objects, 'filter', return_value=empresa),
        ):
            response = views.estado_camion_ajax(request)

        payload = json.loads(response.content)
        self.assertEqual(payload['tipo_resultado'], 'PLANIFICACION_ENCONTRADA')
        self.assertIn('citacion #38821 pendiente de ingreso', payload['data']['mensaje'])

