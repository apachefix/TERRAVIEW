from pathlib import Path
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.home import views
from apps.home.context_processors import empresa_context
from apps.home.models import EMPRESA, PERFIL, PERFIL_USUARIO, USERS_EMPRESA


class AsistenteCdEmpresaAutorizadaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa_terramar = cls._crear_empresa(1, 'TERRAMAR CHILE')
        cls.empresa_aceites = cls._crear_empresa(2, 'ACEITES SBH')

        cls.asistente_sbh = get_user_model().objects.create_user(
            'asistente_cd_sbh_test', password='test-pass'
        )
        cls.perfil_asistente_cd = PERFIL.objects.create(
            US_NID=cls.asistente_sbh,
            PR_CCODIGO='ASISTENTE_CD',
            PR_CNOMBRE='ASISTENTE CD',
            PR_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=cls.asistente_sbh,
            PR_NID=cls.perfil_asistente_cd,
            PE_BHABILITADO=True,
        )
        USERS_EMPRESA.objects.create(
            US_NID=cls.asistente_sbh, EP_NID=cls.empresa_aceites
        )

        cls.asistente_legacy = get_user_model().objects.create_user(
            'Asistente_bodega_test', password='test-pass'
        )
        PERFIL_USUARIO.objects.create(
            US_NID=cls.asistente_legacy,
            PR_NID=cls.perfil_asistente_cd,
            PE_BHABILITADO=True,
        )
        USERS_EMPRESA.objects.create(
            US_NID=cls.asistente_legacy, EP_NID=cls.empresa_terramar
        )

        cls.usuario_multiempresa = get_user_model().objects.create_user(
            'otro_perfil_multiempresa_test', password='test-pass'
        )
        cls.otro_perfil = PERFIL.objects.create(
            US_NID=cls.usuario_multiempresa,
            PR_CCODIGO='OTRO_PERFIL',
            PR_CNOMBRE='Otro perfil',
            PR_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=cls.usuario_multiempresa,
            PR_NID=cls.otro_perfil,
            PE_BHABILITADO=True,
        )
        USERS_EMPRESA.objects.create(
            US_NID=cls.usuario_multiempresa, EP_NID=cls.empresa_terramar
        )
        USERS_EMPRESA.objects.create(
            US_NID=cls.usuario_multiempresa, EP_NID=cls.empresa_aceites
        )

    @staticmethod
    def _crear_empresa(pk, nombre):
        return EMPRESA.objects.create(
            id=pk,
            EP_CRAZONSOCIAL=nombre,
            EP_CRUT=f'{pk}-9',
            EP_CBASEDATOS=f'empresa_{pk}',
            EP_CUSUARIOSBD='test',
            EP_CPORT='5432',
        )

    def _request(self, path='/', params=None, user=None, empresa_sesion=None):
        request = RequestFactory().get(path, params or {})
        request.user = user or self.asistente_sbh
        request.session = self.client.session
        if empresa_sesion is not None:
            request.session['empresa_id'] = empresa_sesion
        request.resolver_match = SimpleNamespace(url_name='home')
        return request

    def test_selector_y_menu_solo_exponen_empresa_2(self):
        request = self._request(empresa_sesion=1)

        contexto = empresa_context(request)
        menu = render_to_string(
            'includes/component-navbar-inner.html', contexto, request=request
        )

        self.assertEqual(
            [relacion.EP_NID_id for relacion in contexto['empresas_usuario']], [2]
        )
        self.assertEqual(contexto['empresa_activa'].id, 2)
        self.assertEqual(request.session['empresa_id'], 2)
        self.assertIn('_empresa_id=2', menu)
        self.assertNotIn('_empresa_id=1', menu)

    def test_url_empresa_1_es_rechazada_y_repara_sesion_vieja(self):
        self.client.force_login(self.asistente_sbh)
        session = self.client.session
        session['empresa_id'] = 1
        session.save()

        response = self.client.get('/', {'_empresa_id': 1})

        self.assertRedirects(
            response, reverse('seleccionar_empresa'), fetch_redirect_response=False
        )
        self.assertEqual(self.client.session['empresa_id'], 2)

    def test_cambiar_empresa_rechaza_empresa_1_y_repara_sesion(self):
        self.client.force_login(self.asistente_sbh)
        session = self.client.session
        session['empresa_id'] = 1
        session.save()

        response = self.client.get(reverse('cambiar_empresa', args=[1]))

        self.assertRedirects(
            response, reverse('seleccionar_empresa'), fetch_redirect_response=False
        )
        self.assertEqual(self.client.session['empresa_id'], 2)

    def test_contexto_con_url_empresa_1_no_deja_contexto_parcial(self):
        request = self._request(params={'_empresa_id': 1}, empresa_sesion=1)

        contexto = empresa_context(request)

        self.assertEqual(contexto['empresa_activa'].id, 2)
        self.assertEqual(request.session['empresa_id'], 2)

    def test_camiones_patio_empresa_1_no_entra_a_terramar(self):
        self.client.force_login(self.asistente_sbh)
        session = self.client.session
        session['empresa_id'] = 1
        session.save()

        response = self.client.get(reverse('camiones_patio_list'), {'_empresa_id': 1})

        self.assertRedirects(response, '/', fetch_redirect_response=False)
        self.assertEqual(self.client.session['empresa_id'], 2)

    def test_mapa_operacional_empresa_1_tambien_es_rechazado(self):
        self.client.force_login(self.asistente_sbh)

        response = self.client.get(reverse('dashboard_grafico'), {'_empresa_id': 1})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.session['empresa_id'], 2)
        response_aceites = self.client.get(
            reverse('dashboard_grafico'), {'_empresa_id': 2}
        )
        self.assertEqual(response_aceites.status_code, 200)

    def test_endpoint_ajax_no_consulta_catalogo_de_empresa_1(self):
        self.client.force_login(self.asistente_sbh)

        response = self.client.get(
            reverse('buscar_proveedores'), {'empresa_id': 1, 'q': 'proveedor'}
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['items'], [])
        self.assertEqual(self.client.session['empresa_id'], 2)

    def test_operacion_empresa_1_se_bloquea_antes_de_buscar_citacion(self):
        self.client.force_login(self.asistente_sbh)

        response = self.client.get(
            reverse('operacion_planta_citacion', args=[999999]),
            {'_empresa_id': 1},
        )

        self.assertRedirects(response, '/', fetch_redirect_response=False)
        self.assertEqual(self.client.session['empresa_id'], 2)

    def test_empresa_2_conserva_acceso_operacion(self):
        self.client.force_login(self.asistente_sbh)

        response = self.client.get(
            reverse('operacion_planta_citacion', args=[999999]),
            {'_empresa_id': 2},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.session['empresa_id'], 2)
        self.assertTrue(
            views.usuario_puede_acceder_operacion_planta_empresa(
                self.asistente_sbh, 2
            )
        )
        self.assertFalse(
            views.usuario_puede_acceder_operacion_planta_empresa(
                self.asistente_sbh, 1
            )
        )

    def test_session_storage_no_puede_seleccionar_empresa_no_autorizada(self):
        template = Path(
            'apps/templates/includes/navigation.html'
        ).read_text(encoding='utf-8')

        self.assertIn(
            'if (!empresasAutorizadas.includes(empresaIdNormalizada))', template
        )
        self.assertIn("sessionStorage.removeItem('empresa_ventana_id')", template)

    def test_asistente_legacy_empresa_1_conserva_acceso(self):
        self.client.force_login(self.asistente_legacy)

        response = self.client.get(
            reverse('operacion_planta_citacion', args=[999999]),
            {'_empresa_id': 1},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.session['empresa_id'], 1)
        self.assertTrue(
            views.usuario_puede_acceder_operacion_planta_empresa(
                self.asistente_legacy, 1
            )
        )
        self.assertEqual(
            self.client.get(
                reverse('dashboard_grafico'), {'_empresa_id': 1}
            ).status_code,
            200,
        )

    def test_otro_perfil_multiempresa_conserva_selector(self):
        self.client.force_login(self.usuario_multiempresa)

        response = self.client.get(reverse('seleccionar_empresa'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'TERRAMAR CHILE')
        self.assertContains(response, 'Aceites SBH')
        self.assertNotIn('empresa_id', self.client.session)
