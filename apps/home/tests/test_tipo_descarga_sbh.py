import json
import re
from contextlib import ExitStack
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import DATO_OPERACION, OPERACION_PLANTA_LOG


class TipoDescargaSbhTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from apps.home.tests.test_operacion_planta_ciclo_descarga_permisos import CicloDescargaPermisosTests
        CicloDescargaPermisosTests.setUpTestData.__func__(cls)
        from apps.home.models import PERFIL, PERFIL_USUARIO, USERS_EMPRESA
        for user, codigo, nombre in ((cls.sala, 'SALA_CONTROL', 'SALA CONTROL'),
                                     (cls.asistente, 'ASISTENTE_CD', 'ASISTENTE C D'),
                                     (cls.romana, 'OPERADOR_ROMANA', 'OPERADOR ROMANA')):
            USERS_EMPRESA.objects.create(US_NID=user, EP_NID=cls.empresa)
            perfil = PERFIL.objects.create(US_NID=user, PR_CCODIGO=codigo, PR_CNOMBRE=nombre, PR_BHABILITADO=True)
            PERFIL_USUARIO.objects.create(US_NID=user, PR_NID=perfil, PE_BHABILITADO=True)

    def setUp(self):
        from apps.home.tests.test_operacion_planta_ciclo_descarga_permisos import CicloDescargaPermisosTests
        CicloDescargaPermisosTests.setUp(self)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('requests.sessions.Session.request', side_effect=AssertionError('SAP/HTTP externo bloqueado')))
        self.stack.enter_context(patch('apps.home.sap_di_api._connect_hana', side_effect=AssertionError('HANA bloqueado')))
        self.stack.enter_context(patch.object(views, 'Verificar_empresa', return_value=2))
        self.stack.enter_context(patch.object(views, 'citacion_habilitada_operacion', return_value=True))
        self.client.force_login(self.asistente)

    def cambiar_flujo(self, codigo, nombre=None):
        self.secuencia.SE_CCODIGO = codigo
        self.secuencia.SE_CNOMBRE = nombre or codigo.replace('_', ' ')
        self.secuencia.save(update_fields=['SE_CCODIGO', 'SE_CNOMBRE'])

    def pagina(self):
        response = self.client.get(reverse('operacion_planta_citacion', args=[self.citacion.pk]))
        self.assertEqual(response.status_code, 200, response.content[:500])
        return response

    def opciones_y_inicio(self, response):
        html = response.content.decode()
        options = re.findall(r'<button\b[^>]*class="[^"]*op-cycle-option\b[^"]*"[^>]*>', html)
        start = re.search(r'<button\b[^>]*class="[^"]*\bbtn-iniciar-ciclo-descarga\b[^"]*"[^>]*>', html)
        return options, start.group() if start else ''

    def assert_unica(self, response, codigo):
        options, start = self.opciones_y_inicio(response)
        self.assertEqual(len(options), 1, options)
        self.assertIn('data-tipo-descarga="' + codigo + '"', options[0])
        self.assertIn('is-selected', options[0])
        self.assertTrue(start)
        self.assertNotIn('disabled', start)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO='INICIA_DESCARGA').exists())
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=views.CAMPO_CICLO_DESCARGA).exists())

    def post(self, tipo):
        with patch.object(views, '_obtener_citacion_operacion_planta_ajax', return_value=(self.citacion, None)):
            return self.client.post(reverse('ajax_operacion_planta_iniciar_ciclo_descarga', args=[self.citacion.pk]), {'tipo_descarga': tipo, '_empresa_id': '2'})

    def test_estanque_calidad_planta_solo_estanque_y_no_inicia_al_renderizar(self):
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        self.assert_unica(self.pagina(), 'Descarga Estanque')

    def test_estanque_calidad_patio_misma_opcion_sin_inicio_automatico(self):
        self.citacion.CI_BMUESTREO_PATIO = True
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        with patch.object(views.sbh_ruta_calidad, 'estado', return_value={'aplica': True, 'aprobada': True}):
            self.assert_unica(self.pagina(), 'Descarga Estanque')

    def test_flujo_registrado_prevalece_sobre_nombre_y_ruta_calidad(self):
        for patio in (True, False, None):
            self.citacion.CI_BMUESTREO_PATIO = patio
            opciones = views.opciones_tipos_ciclo_descarga('RECEPCION TRASVASIJE', self.citacion)
            self.assertEqual([o['codigo'] for o in opciones], ['Descarga Estanque'])

    def test_trasvasije_solo_tipo_existente_y_guarda_su_codigo(self):
        self.cambiar_flujo('RECEPCION_TRASVASIJE')
        self.assert_unica(self.pagina(), views.TIPO_DESCARGA_INICIO_TRASVASIJE)
        response = self.post(views.TIPO_DESCARGA_INICIO_TRASVASIJE)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['metadata']['tipo_descarga'], 'Inicio Trasvasije')
        self.assertEqual(response.json()['metadata']['tipo_descarga_codigo'], 'INICIO_TRASVASIJE')

    def test_patio_lf_usa_solo_su_tipo_en_ambas_variantes(self):
        for codigo in ('RECEPCION_PATIO_LF_CON_CALIDAD', 'RECEPCION_PATIO_LF_SIN_CALIDAD'):
            with self.subTest(codigo=codigo):
                self.cambiar_flujo(codigo)
                self.assert_unica(self.pagina(), 'Descarga Patio LF')

    def test_transferencia_y_destinos_estanque_conservan_tipo_estanque(self):
        for codigo in ('RECEPCION_TRANSFERENCIA_SBH', 'RECEPCION_ESTANQUES_SBH_ALMACENAJE', 'RECEPCION_CONTENEDOR_DE_PISO_A_ESTANQUE'):
            self.cambiar_flujo(codigo)
            self.assertEqual([o['codigo'] for o in views.opciones_tipos_ciclo_descarga('Nombre alternativo', self.citacion)], ['Descarga Estanque'])

    def test_desconocido_no_usa_nombre_fallback_y_muestra_aviso_con_inicio_bloqueado(self):
        self.cambiar_flujo('SIN_ASIGNACION_TEST', 'RECEPCION ESTANQUE SBH')
        response = self.pagina()
        options, start = self.opciones_y_inicio(response)
        self.assertEqual(options, [])
        self.assertTrue(start)
        self.assertIn('disabled', start)
        self.assertContains(response, 'No hay un tipo de descarga definido')
        self.assertContains(response, 'No se puede iniciar la descarga.')

    def test_post_tipos_manipulados_se_rechazan_sin_escrituras(self):
        before = (DATO_OPERACION.objects.count(), OPERACION_PLANTA_LOG.objects.count())
        for tipo in ('Envio Bodega Externa', 'INICIO_TRASVASIJE', 'Descarga en Cisterna', 'Descarga Patio LF', '', 'OTRO'):
            with self.subTest(tipo=tipo):
                response = self.post(tipo)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertFalse(response.json()['success'])
                self.assertEqual((DATO_OPERACION.objects.count(), OPERACION_PLANTA_LOG.objects.count()), before)

    def test_post_flujo_sin_asignacion_rechaza_incluso_tipo_generico_valido(self):
        self.cambiar_flujo('SIN_ASIGNACION_TEST', 'RECEPCION ESTANQUE SBH')
        response = self.post('Descarga Estanque')
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('flujo registrado', response.json()['message'])

    def test_post_correcto_sigue_requiriendo_inicio_explicito(self):
        self.assert_unica(self.pagina(), 'Descarga Estanque')
        response = self.post('Descarga Estanque')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['ciclo_descarga']['en_proceso'])
        self.assertEqual(response.json()['metadata']['tipo_descarga_codigo'], 'Descarga Estanque')

    def test_etapa_inactiva_no_habilita_inicio_y_servidor_rechaza(self):
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO__in=['Toma de muestra', 'Analisis y calidad', 'Resultado Calidad']).delete()
        options, start = self.opciones_y_inicio(self.pagina())
        self.assertEqual(len(options), 1)
        self.assertIn('disabled', options[0])
        self.assertEqual(start, '')
        self.assertEqual(self.post('Descarga Estanque').status_code, 409)

    def test_perfil_ajeno_no_recibe_inicio_y_servidor_rechaza(self):
        self.client.force_login(self.romana)
        options, start = self.opciones_y_inicio(self.pagina())
        self.assertEqual(start, '')
        self.assertIn('disabled', options[0])
        self.assertEqual(self.post('Descarga Estanque').status_code, 403)

    def test_ciclo_historico_no_se_reescribe_ni_reinterpreta(self):
        metadata = {'tipo_descarga': 'Descarga en Cisterna', 'tipo_descarga_codigo': 'Descarga en Cisterna',
                    'tipo_descarga_label': 'Descarga en Cisterna', 'inicio_descarga': timezone.now().isoformat()}
        views._guardar_metadata_ciclo_descarga(self.citacion, self.sala, metadata)
        before = list(DATO_OPERACION.objects.filter(CI_NID=self.citacion).values_list('pk', 'DO_CVALOR'))
        response = self.pagina()
        self.assertContains(response, 'Tipo: Descarga en Cisterna')
        self.assertEqual(list(DATO_OPERACION.objects.filter(CI_NID=self.citacion).values_list('pk', 'DO_CVALOR')), before)
        self.assertEqual(views._payload_ciclo_descarga(self.citacion)['tipo_descarga_codigo'], 'Descarga en Cisterna')
        options, start = self.opciones_y_inicio(response)
        self.assertTrue(all('disabled' in option for option in options))
        self.assertEqual(start, '')

    def test_empresa_1_conserva_lista_y_no_tiene_preseleccion_sbh(self):
        self.citacion.EP_NID_id = 1
        for nombre in ('RECEPCION ESTANQUE SBH', 'RECEPCION TRASVASIJE'):
            opciones = views.opciones_tipos_ciclo_descarga(nombre, self.citacion)
            self.assertEqual(len(opciones), 4)
            self.assertFalse(any(o.get('predeterminada') for o in opciones))
        opciones = views.opciones_tipos_ciclo_descarga('RECEPCION_TERRAMAR', self.citacion)
        self.assertEqual([o['codigo'] for o in opciones], ['PROCESO_DESCARGA_TERRAMAR'])
        self.assertFalse(opciones[0].get('predeterminada'))
