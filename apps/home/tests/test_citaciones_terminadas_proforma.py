from datetime import datetime

from django.db import connection
from django.template.loader import get_template, render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home.general_postgres import (
    get_list_citaciones_proforma,
    get_list_citaciones_terminadas_proforma,
)
from apps.home.models import (
    CAMPO,
    CAMION_PATIO,
    CITACION,
    CITACION_DESPACHO_DETALLE,
    CITACION_PROFORMA,
    DATO_OPERACION,
    EMPRESA,
    ETAPA,
    PERFIL_USUARIO,
    PROFORMA,
    SYSLOGGER,
    USERS_EMPRESA,
)
from apps.home.tests.test_iniciar_proforma import IniciarProformaFixtureMixin


class CitacionesTerminadasProformaTests(IniciarProformaFixtureMixin, TestCase):
    def setUp(self):
        self.crear_datos_base()
        self.camion.CPA_CTRANSPORTISTA_DECLARADO = 'TRANSPORTES SAEZ LIMITADA'
        self.camion.save(update_fields=['CPA_CTRANSPORTISTA_DECLARADO'])
        self.client.force_login(self.user)

    def _requiere_postgresql(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Los selectores usan SQL específico de PostgreSQL.')

    def _ids_pendientes(self, empresa=None):
        filas = get_list_citaciones_terminadas_proforma(
            fecha_desde=None,
            fecha_hasta=None,
            tipo_citacion=None,
            empresa=empresa or self.empresa.pk,
        )
        return [fila[0] for fila in filas or []]

    def _ids_iniciadas(self):
        filas = get_list_citaciones_proforma(
            proveedor=None,
            fecha_desde=None,
            fecha_hasta=None,
            tipo_citacion=None,
            empresa=self.empresa.pk,
        )
        return [fila[0] for fila in filas or []]

    def _crear_despacho(self, transportista='TRANSPORTES SAEZ LIMITADA'):
        citacion = CITACION.objects.create(
            US_NID=self.user,
            EP_NID=self.empresa,
            PL_NID=self.citacion.PL_NID,
            SC_NID=self.citacion.SC_NID,
            CI_FFECHAREGISTRO=self.citacion.CI_FFECHAREGISTRO,
            CI_FFECHACITACION=self.citacion.CI_FFECHACITACION,
            CI_NCUPO=2,
            CI_CTIPO='DESPACHO',
            CI_CESTADO='TERMINADO',
            CI_BHABILITADO=True,
            CI_BCONFORME=False,
        )
        camion = self.crear_camion(citacion, 'TERRAMAR', patente='DESP02')
        camion.CPA_CTRANSPORTISTA_DECLARADO = transportista
        camion.save(update_fields=['CPA_CTRANSPORTISTA_DECLARADO'])
        return citacion

    def _ids_pantalla(self, tipo=None, **filtros):
        parametros = dict(filtros)
        if tipo:
            parametros['tipo'] = tipo
        respuesta = self.client.get(
            reverse('proforma_citaciones_terminadas'), parametros,
        )
        self.assertEqual(respuesta.status_code, 200)
        return respuesta, [fila[0] for fila in respuesta.context['object_list']]

    def test_empresa_1_corta_citaciones_anteriores_al_12_de_noviembre(self):
        self._requiere_postgresql()
        self.empresa, _ = EMPRESA.objects.get_or_create(
            pk=1,
            defaults={
                'EP_CRAZONSOCIAL': 'Empresa 1 prueba',
                'EP_CRUT': f'TERRAMAR-{self.token}',
                'EP_CBASEDATOS': 'db_terramar',
                'EP_CUSUARIOSBD': 'db_user',
                'EP_CPORT': '5432',
            },
        )
        USERS_EMPRESA.objects.get_or_create(US_NID=self.user, EP_NID=self.empresa)
        self.citacion.EP_NID = self.empresa
        self.citacion.save(update_fields=['EP_NID'])
        self.camion.EP_NID = self.empresa
        self.camion.save(update_fields=['EP_NID'])

        for tipo in ('RECEPCION', 'DESPACHO'):
            self.citacion.CI_CTIPO = tipo
            for dia, visible in ((11, False), (12, True), (13, True)):
                with self.subTest(tipo=tipo, dia=dia):
                    self.citacion.CI_FFECHACITACION = timezone.make_aware(
                        datetime(2026, 11, dia, 16, 15)
                    )
                    self.citacion.save(update_fields=['CI_CTIPO', 'CI_FFECHACITACION'])
                    respuesta, ids = self._ids_pantalla(
                        tipo, _empresa_id=self.empresa.pk,
                    )
                    self.assertEqual(self.citacion.pk in ids, visible)
                    self.assertEqual(
                        bool(respuesta.context['lstTransportistas']), visible,
                    )

    def test_empresa_2_conserva_citaciones_anteriores_al_corte(self):
        self._requiere_postgresql()
        otra_empresa, _ = EMPRESA.objects.get_or_create(
            pk=2,
            defaults={
                'EP_CRAZONSOCIAL': 'Empresa 2 prueba',
                'EP_CRUT': f'SBH-{self.token}',
                'EP_CBASEDATOS': 'db_sbh',
                'EP_CUSUARIOSBD': 'db_user',
                'EP_CPORT': '5432',
            },
        )
        USERS_EMPRESA.objects.get_or_create(US_NID=self.user, EP_NID=otra_empresa)
        self.citacion.EP_NID = otra_empresa
        self.citacion.CI_FFECHACITACION = timezone.make_aware(
            datetime(2026, 11, 11, 16, 15)
        )
        self.citacion.save(update_fields=['EP_NID', 'CI_FFECHACITACION'])
        self.camion.EP_NID = otra_empresa
        self.camion.save(update_fields=['EP_NID'])

        for tipo in ('RECEPCION', 'DESPACHO'):
            with self.subTest(tipo=tipo):
                self.citacion.CI_CTIPO = tipo
                self.citacion.save(update_fields=['CI_CTIPO'])
                _, ids = self._ids_pantalla(
                    tipo, _empresa_id=otra_empresa.pk,
                )
                self.assertIn(self.citacion.pk, ids)

    def test_solo_recepciones_aparecen_en_recepcion(self):
        self._requiere_postgresql()
        recepcion, ids_recepcion = self._ids_pantalla()
        _, ids_despacho = self._ids_pantalla('DESPACHO')

        self.assertEqual(ids_recepcion, [self.citacion.pk])
        self.assertEqual(ids_despacho, [])
        self.assertEqual(recepcion.context['tipo_citacion'], 'RECEPCION')

    def test_solo_despachos_aparecen_en_despacho(self):
        self._requiere_postgresql()
        self.citacion.CI_CTIPO = 'DESPACHO'
        self.citacion.save(update_fields=['CI_CTIPO'])
        _, ids_recepcion = self._ids_pantalla('RECEPCION')
        _, ids_despacho = self._ids_pantalla('DESPACHO')

        self.assertEqual(ids_recepcion, [])
        self.assertEqual(ids_despacho, [self.citacion.pk])

    def test_transportista_compartido_se_separa_y_seleccion_no_persiste(self):
        self._requiere_postgresql()
        despacho = self._crear_despacho()
        filtros = {'transportista': 'TRANSPORTES SAEZ LIMITADA'}

        recepcion, ids_recepcion = self._ids_pantalla('RECEPCION', **filtros)
        despacho_respuesta, ids_despacho = self._ids_pantalla('DESPACHO', **filtros)

        self.assertEqual(ids_recepcion, [self.citacion.pk])
        self.assertEqual(ids_despacho, [despacho.pk])
        self.assertContains(
            recepcion, f'name="citacion_ids[]" value="{self.citacion.pk}"',
        )
        self.assertNotContains(recepcion, 'data-tipo="DESPACHO"')
        self.assertContains(
            despacho_respuesta, f'name="citacion_ids[]" value="{despacho.pk}"',
        )
        self.assertContains(despacho_respuesta, 'data-tipo="DESPACHO"')
        self.assertNotContains(despacho_respuesta, 'data-tipo="RECEPCION"')
        self.assertContains(despacho_respuesta, 'id="seleccionar-visibles"')
        self.assertNotContains(despacho_respuesta, 'checked="checked"')
        self.assertIn('checkbox.dataset.tipo === primera.tipo',
                      get_template('home/PROFORMA/proforma_citaciones_terminadas.html').template.source)

    def test_catalogo_transportistas_respeta_tipo_activo(self):
        self._requiere_postgresql()
        self._crear_despacho('TRANSPORTE SOLO DESPACHO')

        recepcion, _ = self._ids_pantalla('RECEPCION')
        despacho, _ = self._ids_pantalla('DESPACHO')

        self.assertEqual(
            [fila[0] for fila in recepcion.context['lstTransportistas']],
            ['TRANSPORTES SAEZ LIMITADA'],
        )
        self.assertEqual(
            [fila[0] for fila in despacho.context['lstTransportistas']],
            ['TRANSPORTE SOLO DESPACHO'],
        )

    def test_guia_recepcion_proviene_de_citacion_si_patio_no_tiene_numero(self):
        self._requiere_postgresql()
        self.citacion.CI_CNUMERODOCUMENTO = '1123'
        self.citacion.save(update_fields=['CI_CNUMERODOCUMENTO'])

        respuesta, _ = self._ids_pantalla('RECEPCION')

        self.assertEqual(respuesta.context['object_list'][0][3], '1123')
        self.assertContains(respuesta, '<td>1123</td>', html=True)

    def test_guia_despacho_usa_numero_de_citacion_si_no_hay_dato_operacional(self):
        self._requiere_postgresql()
        despacho = self._crear_despacho()
        despacho.CI_CNUMERODOCUMENTO = '855444'
        despacho.save(update_fields=['CI_CNUMERODOCUMENTO'])

        respuesta, _ = self._ids_pantalla('DESPACHO')

        self.assertEqual(respuesta.context['object_list'][0][3], '855444')
        self.assertContains(respuesta, '<td>855444</td>', html=True)

    def test_guia_despacho_empresa_1_prioriza_campo_estructurado(self):
        self._requiere_postgresql()
        despacho = self._crear_despacho()
        despacho.CI_CNUMERODOCUMENTO = 'LEGACY-855444'
        despacho.save(update_fields=['CI_CNUMERODOCUMENTO'])
        CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID=despacho,
            EP_NID=self.empresa,
            US_NID=self.user,
            CDD_CGUIA='41062',
        )

        respuesta, _ = self._ids_pantalla('DESPACHO')

        self.assertEqual(respuesta.context['object_list'][0][3], '41062')
        self.assertContains(respuesta, '<td>41062</td>', html=True)

    def test_despacho_historico_con_guia_estructurada_null_sigue_visible(self):
        self._requiere_postgresql()
        despacho = self._crear_despacho()
        CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID=despacho,
            EP_NID=self.empresa,
            US_NID=self.user,
            CDD_CGUIA=None,
        )

        respuesta, ids = self._ids_pantalla('DESPACHO')

        self.assertIn(despacho.pk, ids)
        fila = next(fila for fila in respuesta.context['object_list'] if fila[0] == despacho.pk)
        self.assertEqual(fila[3], '')

    def test_guia_despacho_usa_campo_operacional_38_como_fallback(self):
        self._requiere_postgresql()
        despacho = self._crear_despacho()
        campo, _ = CAMPO.objects.get_or_create(
            pk=38,
            defaults={
                'EP_NID': self.empresa,
                'CA_CTIPO': 'TEXTO',
                'CA_CCODIGO': 'CI_CNUMERODOCUMENTO',
                'CA_CETIQUETA': 'NUMERO GUIA DESPACHO',
            },
        )
        etapa = ETAPA.objects.create(
            EP_NID=self.empresa,
            ET_CTIPO='OPERACION',
            ET_CCODIGO='DOCUMENTACION',
            ET_CNOMBRE='Documentación',
            ET_NCANTIDADMAXIMA=1,
        )
        DATO_OPERACION.objects.create(
            US_NID=self.user,
            EP_NID=self.empresa,
            SC_NID=despacho.SC_NID,
            ET_NID=etapa,
            CAMP_NID=campo,
            CI_NID=despacho,
            DO_CVALOR=' 45678 ',
        )

        respuesta, _ = self._ids_pantalla('DESPACHO')

        self.assertEqual(respuesta.context['object_list'][0][3], '45678')

    def test_despacho_sin_numero_real_mantiene_guia_vacia(self):
        self._requiere_postgresql()
        despacho = self._crear_despacho()
        campo, _ = CAMPO.objects.get_or_create(
            pk=261,
            defaults={
                'EP_NID': self.empresa,
                'CA_CTIPO': 'ARCHIVO',
                'CA_CCODIGO': 'DESP_TERR_GUIA_SALIDA',
                'CA_CETIQUETA': 'Guía de despacho',
            },
        )
        etapa = ETAPA.objects.create(
            EP_NID=self.empresa,
            ET_CTIPO='OPERACION',
            ET_CCODIGO='DOCUMENTACION',
            ET_CNOMBRE='Documentación',
            ET_NCANTIDADMAXIMA=1,
        )
        DATO_OPERACION.objects.create(
            US_NID=self.user,
            EP_NID=self.empresa,
            SC_NID=despacho.SC_NID,
            ET_NID=etapa,
            CAMP_NID=campo,
            CI_NID=despacho,
            DO_CVALOR='{"nombre": "SE.jpeg", "ruta": "guia-adjunta.jpeg"}',
        )

        respuesta, _ = self._ids_pantalla('DESPACHO')

        self.assertEqual(respuesta.context['object_list'][0][3], '')

    def test_url_recepcion_con_empresa_muestra_solo_recepciones(self):
        self._requiere_postgresql()
        self._crear_despacho()
        respuesta = self.client.get(
            reverse('proforma_citaciones_terminadas'),
            {'tipo': 'RECEPCION', '_empresa_id': self.empresa.pk},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(
            respuesta, 'home/PROFORMA/proforma_citaciones_terminadas.html',
        )
        self.assertEqual(
            [fila[0] for fila in respuesta.context['object_list']],
            [self.citacion.pk],
        )
        self.assertContains(respuesta, 'aria-current="page">Recepci&oacute;n')

    def test_url_despacho_con_empresa_muestra_solo_despachos(self):
        self._requiere_postgresql()
        despacho = self._crear_despacho()
        respuesta = self.client.get(
            reverse('proforma_citaciones_terminadas'),
            {'tipo': 'DESPACHO', '_empresa_id': self.empresa.pk},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(
            respuesta, 'home/PROFORMA/proforma_citaciones_terminadas.html',
        )
        self.assertEqual(
            [fila[0] for fila in respuesta.context['object_list']],
            [despacho.pk],
        )
        self.assertContains(respuesta, 'aria-current="page">Despacho')

    def test_pestanas_usan_ruta_absoluta_y_conservan_empresa_sin_duplicarla(self):
        self._requiere_postgresql()
        ruta = reverse('proforma_citaciones_terminadas')
        respuesta = self.client.get(
            ruta, {'tipo': 'RECEPCION', '_empresa_id': self.empresa.pk},
        )
        html = respuesta.content.decode()

        for tipo in ('RECEPCION', 'DESPACHO'):
            self.assertIn(
                f'href="{ruta}?tipo={tipo}&amp;_empresa_id={self.empresa.pk}"',
                html,
            )
        self.assertNotIn('href="/?tipo=DESPACHO', html)
        self.assertNotIn(f'&amp;empresa={self.empresa.pk}', html)

    def test_pestanas_preservan_filtros_y_empresa_al_alternar(self):
        self._requiere_postgresql()
        ruta = reverse('proforma_citaciones_terminadas')
        respuesta = self.client.get(ruta, {
            'tipo': 'RECEPCION',
            '_empresa_id': self.empresa.pk,
            'fecha_desde': '2026-01-01',
            'fecha_hasta': '2026-12-31',
            'transportista': 'TRANSPORTES SAEZ LIMITADA',
        })

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, f'href="{ruta}?tipo=DESPACHO&amp;')
        self.assertIn(f'_empresa_id={self.empresa.pk}', respuesta.context['tab_query'])
        self.assertIn('fecha_desde=2026-01-01', respuesta.context['tab_query'])
        self.assertIn('fecha_hasta=2026-12-31', respuesta.context['tab_query'])
        self.assertIn('transportista=TRANSPORTES+SAEZ+LIMITADA',
                      respuesta.context['tab_query'])
        self.assertNotIn('empresa=', respuesta.context['tab_query'])

    def test_menu_pro_cit_muestra_dos_colas_antes_de_consultas(self):
        request = RequestFactory().get('/')
        request.user = self.user

        html = render_to_string(
            'includes/component-navbar-inner.html',
            {'request': request},
            request=request,
        )

        self.assertIn('Citaciones terminadas', html)
        self.assertIn('>Lista de Proformas</a>', html)
        self.assertLess(html.index('>Proformas</span>'), html.index('<label>Consultas</label>'))
        self.assertNotIn('>Extras</a>', html)
        self.assertNotIn('>Manual</a>', html)
        self.assertNotIn('>Borradores</a>', html)

    def test_usuario_sin_pro_cit_no_ve_menu_ni_accede_por_url(self):
        PERFIL_USUARIO.objects.filter(US_NID=self.user).update(
            PE_BHABILITADO=False,
        )
        request = RequestFactory().get('/')
        request.user = self.user

        html = render_to_string(
            'includes/component-navbar-inner.html',
            {'request': request},
            request=request,
        )
        respuesta = self.client.get(reverse('proforma_citaciones_terminadas'))

        self.assertNotIn('Citaciones terminadas', html)
        self.assertEqual(respuesta.status_code, 403)

    def test_pendiente_terramar_aparece_y_luego_pasa_a_iniciadas(self):
        self._requiere_postgresql()

        respuesta_lista = self.client.get(
            reverse('proforma_citaciones_terminadas')
        )

        self.assertEqual(respuesta_lista.status_code, 200)
        self.assertContains(respuesta_lista, str(self.citacion.pk))
        self.assertContains(respuesta_lista, 'CONTINUAR CON BORRADOR')
        self.assertContains(respuesta_lista, 'citacion_ids[]')
        detalle_operacional = reverse(
            'proforma_terramar_citacion_operacional', args=[self.citacion.pk]
        )
        self.assertContains(respuesta_lista, detalle_operacional)
        self.assertNotContains(
            respuesta_lista, reverse('cit_listone', args=[self.citacion.pk])
        )
        self.assertIn(self.citacion.pk, self._ids_pendientes())
        self.assertNotIn(self.citacion.pk, self._ids_iniciadas())

        respuesta_inicio = self.client.post(
            reverse('citacion_iniciar_proforma', args=[self.citacion.pk]),
            {'return_to': 'proforma_citaciones_terminadas'},
        )

        self.assertRedirects(
            respuesta_inicio,
            reverse('proforma_citaciones_terminadas'),
            fetch_redirect_response=False,
        )
        self.citacion.refresh_from_db()
        self.assertTrue(self.citacion.CI_BCONFORME)
        self.assertNotIn(self.citacion.pk, self._ids_pendientes())
        self.assertIn(self.citacion.pk, self._ids_iniciadas())
        self.assertEqual(PROFORMA.objects.count(), 0)
        self.assertEqual(CITACION_PROFORMA.objects.count(), 0)

    def test_inicio_desde_lista_sigue_siendo_idempotente(self):
        url = reverse('citacion_iniciar_proforma', args=[self.citacion.pk])
        datos = {'return_to': 'proforma_citaciones_terminadas'}

        primera = self.client.post(url, datos)
        segunda = self.client.post(url, datos)

        self.assertEqual(primera.status_code, 302)
        self.assertEqual(segunda.status_code, 302)
        self.assertEqual(
            SYSLOGGER.objects.filter(
                LOG_COPERACION='INICIAR_PROFORMA',
            ).count(),
            1,
        )
        self.assertEqual(PROFORMA.objects.count(), 0)
        self.assertEqual(CITACION_PROFORMA.objects.count(), 0)

    def test_transporte_cliente_y_estado_en_proceso_no_aparecen(self):
        self._requiere_postgresql()

        self.camion.transporte_a_cargo = 'CLIENTE'
        self.camion.save(update_fields=['transporte_a_cargo'])
        self.assertNotIn(self.citacion.pk, self._ids_pendientes())

        self.camion.transporte_a_cargo = 'TERRAMAR'
        self.camion.save(update_fields=['transporte_a_cargo'])
        self.citacion.CI_CESTADO = 'EN PROCESO'
        self.citacion.save(update_fields=['CI_CESTADO'])
        self.assertNotIn(self.citacion.pk, self._ids_pendientes())

    def test_empresa_no_asignada_es_rechazada_y_aislada(self):
        self._requiere_postgresql()
        otra_empresa = EMPRESA.objects.create(
            EP_CRAZONSOCIAL='Empresa no asignada',
            EP_CRUT=f'OTRA-{self.token}',
            EP_CBASEDATOS='db_otra',
            EP_CUSUARIOSBD='db_user',
            EP_CPORT='5432',
        )

        respuesta = self.client.post(
            reverse('proforma_citaciones_terminadas'),
            {'empresa': otra_empresa.pk},
        )

        self.assertEqual(respuesta.status_code, 403)
        self.assertNotIn(self.citacion.pk, self._ids_pendientes(otra_empresa.pk))

    def test_selector_no_usa_flete_legacy_y_exige_un_camion_asociado(self):
        self._requiere_postgresql()

        self.assertEqual(self.citacion.CI_CTIPO_FLETE, 'Flete Cliente')
        self.assertIn(self.citacion.pk, self._ids_pendientes())

        self.crear_camion(self.citacion, 'TERRAMAR', patente='TEST02')
        self.assertNotIn(self.citacion.pk, self._ids_pendientes())

        CAMION_PATIO.objects.filter(
            CI_NID=self.citacion,
            CPA_CPATENTE='TEST02',
        ).delete()
        self.assertIn(self.citacion.pk, self._ids_pendientes())

    def test_detalle_individual_conserva_iniciar_proforma(self):
        contenido = get_template('home/CITACION/cit_listone.html').template.source

        self.assertIn('INICIAR PROFORMA', contenido)
        self.assertIn("url 'citacion_iniciar_proforma'", contenido)
