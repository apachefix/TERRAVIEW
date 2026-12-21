from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse

from apps.home import views
from apps.home.models import EMPRESA, PERFIL, PERFIL_USUARIO, USERS_EMPRESA
from apps.home.templatetags import permission_filters


class VistaAlcanzada(Exception):
    pass


class PermisosAsistenteBodegaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.propietario = User.objects.create_user('owner_perfiles_bodega')
        cls.terramar = EMPRESA.objects.create(
            id=1,
            EP_CRAZONSOCIAL='TERRAMAR CHILE',
            EP_CRUT='1-9',
            EP_CBASEDATOS='terramar_test',
            EP_CUSUARIOSBD='test',
            EP_CPORT='5432',
        )
        cls.sbh = EMPRESA.objects.create(
            id=2,
            EP_CRAZONSOCIAL='ACEITES SBH',
            EP_CRUT='2-7',
            EP_CBASEDATOS='sbh_test',
            EP_CUSUARIOSBD='test',
            EP_CPORT='5432',
        )
        cls.perfil_bodega = PERFIL.objects.create(
            US_NID=cls.propietario,
            PR_CCODIGO='ASISTENTE_BODEGA',
            PR_CNOMBRE='Asistente Bodega',
            PR_BHABILITADO=True,
        )
        cls.perfil_calidad = PERFIL.objects.create(
            US_NID=cls.propietario,
            PR_CCODIGO='CALIDAD',
            PR_CNOMBRE='Calidad',
            PR_BHABILITADO=True,
        )
        cls.bodega = User.objects.create_user('CVALENZUELA_TEST', password='test')
        USERS_EMPRESA.objects.create(US_NID=cls.bodega, EP_NID=cls.terramar)
        PERFIL_USUARIO.objects.create(
            US_NID=cls.bodega,
            PR_NID=cls.perfil_bodega,
            PE_BHABILITADO=True,
        )
        cls.bodega_sbh = User.objects.create_user('BODEGA_SBH_TEST', password='test')
        USERS_EMPRESA.objects.create(US_NID=cls.bodega_sbh, EP_NID=cls.sbh)
        PERFIL_USUARIO.objects.create(
            US_NID=cls.bodega_sbh,
            PR_NID=cls.perfil_bodega,
            PE_BHABILITADO=True,
        )
        cls.calidad = User.objects.create_user('CALIDAD_TEST', password='test')
        USERS_EMPRESA.objects.create(US_NID=cls.calidad, EP_NID=cls.terramar)
        PERFIL_USUARIO.objects.create(
            US_NID=cls.calidad,
            PR_NID=cls.perfil_calidad,
            PE_BHABILITADO=True,
        )

    def activar(self, usuario, empresa_id):
        self.client.force_login(usuario)
        session = self.client.session
        session['empresa_id'] = empresa_id
        session.save()

    def request(self, path='/', *, method='get', usuario=None, empresa_id=1):
        request = getattr(RequestFactory(), method)(path)
        request.user = usuario or self.bodega
        request.session = {'empresa_id': empresa_id}
        request.resolver_match = resolve(path.split('?')[0])
        request._messages = FallbackStorage(request)
        return request

    def test_a_inicio_y_ver_planta_permitidos(self):
        self.activar(self.bodega, 1)

        self.assertRedirects(self.client.get(reverse('home')), reverse('dashboard_grafico') + '?_empresa_id=1')
        self.assertEqual(self.client.get(reverse('dashboard_grafico')).status_code, 200)

    def test_b_c_d_h_i_j_menu_operativo_visible_y_sin_administracion(self):
        request = self.request()

        html = render_to_string('includes/component-navbar-inner.html', request=request)
        self.assertNotIn('Panel principal', html)

        for texto in (
            'Ver planta',
            'Ingreso de cami&oacute;n',
            'Control de cami&oacute;n',
            'Recepci&oacute;n',
            'Despacho',
            'Operaci&oacute;n Planta',
            'Seguimiento Operacional',
            'Biblioteca de citaciones',
            'Estado del cami&oacute;n',
            'Trazabilidad',
        ):
            self.assertIn(texto, html)
        for texto in ('Proveedor', 'Cliente', 'Calendario', 'Proformas', 'Configuraci&oacute;n'):
            self.assertNotIn(f'>{texto}<', html)

    def test_b_d_h_i_j_backends_de_consulta_permitidos(self):
        self.activar(self.bodega, 1)

        respuestas = (
            self.client.get(reverse('pla_listall'), {'tipo': 'RECEPCION', '_empresa_id': 1}),
            self.client.get(reverse('cit_listall_recepciones'), {
                'contexto': 'operacion_planta',
                'tipo': 'RECEPCION',
                '_empresa_id': 1,
            }),
            self.client.get(reverse('seguimiento_operacional'), {'_empresa_id': 1}),
            self.client.get(reverse('expediente_citacion_list'), {'_empresa_id': 1}),
            self.client.get(reverse('estado_camion_ajax'), {'patente': 'SINMATCH', '_empresa_id': 1}),
            self.client.get(reverse('trazabilidad_buscar'), {'_empresa_id': 1}),
        )

        self.assertTrue(all(response.status_code == 200 for response in respuestas))

    def test_f_url_notificacion_supera_bloqueo_de_planificacion(self):
        request = self.request(
            '/pla_listone/1310?citacion=38798&evento=asistente_bodega',
        )

        with patch.object(views, 'Verificar_empresa', return_value=1), patch.object(
            views.EMPRESA.objects,
            'filter',
            side_effect=VistaAlcanzada,
        ) as empresa_filter:
            views.PLANIFICACION_LISTONE(request, 1310)

        empresa_filter.assert_called_once_with(pk=1)

    def test_c_g_preoperacional_terramar_permite_modal_y_avance(self):
        self.assertTrue(views.usuario_es_asistente_bodega_empresa(self.bodega, 1))
        self.assertTrue(
            views.usuario_puede_paso_operacion(
                self.bodega,
                views.PERFILES_TERRAMAR_ASISTENTE_BODEGA,
            )
        )
        self.assertIn(
            views.PERFIL_TERRAMAR_ASISTENTE_BODEGA_CANONICO,
            dict(views.PASOS_RECEPCION_TERRAMAR)['Ciclo Descarga'],
        )
        self.assertIn(
            views.PERFIL_TERRAMAR_ASISTENTE_BODEGA_CANONICO,
            dict(views.PASOS_DESPACHO_TERRAMAR)[views.PASO_CICLO_CARGA_TERRAMAR],
        )

    def test_d_e_acceso_operacion_y_guardado_llegan_a_la_citacion(self):
        request_get = self.request('/operacion-planta/38798/')
        request_post = self.request(
            '/operacion-planta/38798/guardar-paso/',
            method='post',
        )

        with patch.object(views, 'Verificar_empresa', return_value=1), patch.object(
            views.CITACION.objects,
            'select_related',
            side_effect=VistaAlcanzada,
        ):
            with self.assertRaises(VistaAlcanzada):
                views.OPERACION_PLANTA_CITACION(request_get, 38798)
            with self.assertRaises(VistaAlcanzada):
                views.OPERACION_PLANTA_GUARDAR_PASO(request_post, 38798)

    def test_k_empresa_incorrecta_no_habilita_perfil_22(self):
        self.assertFalse(views.usuario_es_asistente_bodega_empresa(self.bodega_sbh, 2))
        self.assertFalse(permission_filters.es_asistente_bodega_empresa(self.bodega_sbh, 2))
        self.assertFalse(views.usuario_puede_acceder_operacion_planta_empresa(self.bodega_sbh, 2))

        request = self.request(usuario=self.bodega_sbh, empresa_id=2)
        html = render_to_string('includes/component-navbar-inner.html', request=request)
        self.assertNotIn('Ingreso de cami&oacute;n', html)
        self.assertNotIn('Operaci&oacute;n Planta', html)

    def test_l_otro_perfil_no_supera_bloqueo_planificacion(self):
        request = self.request(usuario=self.calidad)

        with patch.object(views, 'Verificar_empresa', return_value=1):
            response = views.PLANIFICACION_LISTONE(request, 1310)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')

    def test_m_no_recibe_acciones_exclusivas_de_otros_perfiles(self):
        for responsables in (
            ['CALIDAD'],
            ['OPERADOR ROMANA'],
            ['SALA CONTROL'],
            ['GUARDIA'],
            ['GUARDIA PORTERIA'],
            ['ASISTENTE RECEPCION'],
            ['ASISTENTE DESPACHO'],
            ['PLANIFICADOR'],
        ):
            with self.subTest(responsables=responsables):
                self.assertFalse(
                    views.usuario_puede_paso_operacion(self.bodega, responsables)
                )

