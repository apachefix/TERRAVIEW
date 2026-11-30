import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone

from apps.home import views


class RegistroLlegadaDespachoTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.usuario = SimpleNamespace(
            id=7,
            pk=7,
            username='guardia',
            is_authenticated=True,
            is_active=True,
            is_superuser=False,
        )

    def _registrar(self, empresa_id, candidatos, *, enviar_citacion):
        es_terramar = empresa_id == views.ID_TERRAMAR
        url = (
            '/estado-camion/registrar-ingreso-despacho-terramar/'
            if es_terramar else
            '/estado-camion/registrar-ingreso-despacho-sbh/'
        )
        datos_post = {'patente': 'ABC1223'}
        if enviar_citacion:
            datos_post['citacion_id'] = str(candidatos[0].id)
        request = self.factory.post(url, datos_post)
        request.user = self.usuario
        empresa = SimpleNamespace(id=empresa_id)
        camion = SimpleNamespace(
            id=501,
            CI_NID_id=None,
            CPA_CESTADO=views.CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION,
        )
        traza = {}
        buscador = (
            'buscar_despachos_terramar_cercanos_sin_ingreso'
            if es_terramar else
            'buscar_despachos_sbh_cercanos_sin_ingreso'
        )
        payload = {
            'patente': 'ABC1223',
            'conductor': 'JOSE BARRA',
            'rut_conductor': '',
            'telefono': '',
            'codigo_pais': '+56',
            'empresa_transporte': 'TRANSPORTES SAEZ LIMITADA',
            'transporte_a_cargo': 'TERRAMAR',
            'cliente': 'CLIENTE',
            'producto': 'PRODUCTO',
            'salida_documento': 'FE',
        }
        vista = (
            views.estado_camion_registrar_ingreso_despacho_terramar
            if es_terramar else
            views.estado_camion_registrar_ingreso_despacho_sbh
        )
        vista = getattr(vista, '__wrapped__', vista)
        with (
            patch.object(views, 'Verificar_empresa', return_value=empresa_id),
            patch.object(views, 'usuario_es_guardia', return_value=True),
            patch.object(views, '_camion_patio_activo_por_patente', return_value=None),
            patch.object(views, buscador, return_value=candidatos),
            patch.object(views, '_payload_planificacion_despacho_terramar', return_value=payload),
            patch.object(views, '_datos_planificacion_despacho_sbh', return_value=payload),
            patch.object(views.EMPRESA.objects, 'get', return_value=empresa),
            patch.object(
                views, 'exigir_modalidad_transporte',
                return_value=SimpleNamespace(modalidad='TERRAMAR'),
            ),
            patch.object(views.CAMION_PATIO.objects, 'create', return_value=camion) as crear_camion,
            patch.object(
                views.CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects,
                'create',
                side_effect=lambda **kwargs: traza.update(kwargs),
            ),
            patch.object(views, 'registrar_log_camion_no_planificado'),
        ):
            response = vista(request)
        return response, (crear_camion.call_args.kwargs if crear_camion.called else None), traza

    @staticmethod
    def _citacion(pk, empresa_id):
        planificacion = SimpleNamespace(id=1310)
        return SimpleNamespace(
            id=pk,
            PL_NID=planificacion,
            PL_NID_id=planificacion.id,
            CON_NID=None,
            CI_CTIPODOCUMENTO='FE',
            EP_NID_id=empresa_id,
        )

    def _assert_un_candidato(self, empresa_id):
        citacion = self._citacion(38798, empresa_id)
        response, camion, traza = self._registrar(
            empresa_id, [citacion], enviar_citacion=True,
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(camion['CI_NID'])
        self.assertIs(traza['CI_NID'], citacion)
        self.assertIs(traza['PL_NID'], citacion.PL_NID)
        self.assertEqual(traza['CPTR_CRESULTADO_BUSQUEDA'], 'GUARDIA_MATCH')
        self.assertTrue(traza['CPTR_BCARGADO_DESDE_PLANIFICACION'])

    def _assert_multiples(self, empresa_id):
        candidatos = [
            self._citacion(38798, empresa_id),
            self._citacion(38800, empresa_id),
        ]
        response, camion, traza = self._registrar(
            empresa_id, candidatos, enviar_citacion=False,
        )
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIsNone(camion)
        self.assertEqual(traza, {})
        respuesta = json.loads(response.content)
        self.assertEqual(respuesta['code'], 'MULTIPLES_PLANIFICACIONES')
        self.assertFalse(respuesta['success'])

    def test_terramar_un_candidato_registra_match(self):
        self._assert_un_candidato(views.ID_TERRAMAR)

    def test_terramar_multiples_no_crea_camion(self):
        self._assert_multiples(views.ID_TERRAMAR)

    def test_sbh_un_candidato_registra_match(self):
        self._assert_un_candidato(views.ID_ACEITES_SBH)

    def test_sbh_multiples_no_crea_camion(self):
        self._assert_multiples(views.ID_ACEITES_SBH)


class EstadoCamionDespachoContratoTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.usuario = SimpleNamespace(
            id=7,
            pk=7,
            username='guardia',
            is_authenticated=True,
            is_active=True,
            is_superuser=False,
        )

    def test_frontend_omite_citacion_id_cuando_hay_multiples(self):
        template = (
            Path(__file__).resolve().parents[2]
            / 'templates/includes/navigation.html'
        ).read_text(encoding='utf-8')
        inicio = template.index('function registrarIngresoDespachoSbh(datos)')
        fin = template.index('function derivarIngresoEstadoCamion', inicio)
        funcion = template[inicio:fin]
        self.assertIn('var payload = {patente: datos.patente};', funcion)
        self.assertIn('if (candidatos.length === 1)', funcion)
        self.assertIn('payload.citacion_id = candidatos[0].citacion_id;', funcion)
        self.assertIn('data: payload', funcion)
        self.assertNotIn("citacion_id: ''", funcion)

        inicio_modal = template.index("if (datos.tipo_resultado === 'PLANIFICACION_ENCONTRADA'")
        fin_modal = template.index("if (datos.tipo_resultado === 'CITACION_VIGENTE')", inicio_modal)
        modal = template[inicio_modal:fin_modal]
        self.assertIn("candidatos.slice(0, 1)", modal)
        self.assertIn('candidatosVisibles.forEach', modal)

    def test_datos_planificados_no_excluyen_despacho_terramar(self):
        citacion = SimpleNamespace(
            id=38798,
            EP_NID_id=views.ID_TERRAMAR,
            CI_CTIPO=views.CIT_DESPACHO,
            CI_FFECHACITACION=timezone.now(),
            CI_BHABILITADO=True,
            CI_BARCHIVADO=False,
            CI_CESTADO='Despacho Programado',
            CI_FFECHAINICIO=None,
            CI_FFECHATERMINO=None,
            PL_NID_id=1310,
            PL_NID=SimpleNamespace(PL_BARCHIVADO=False),
            SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR'),
            ETAPA_ACTUAL=SimpleNamespace(),
        )
        sin_camion = MagicMock()
        sin_camion.exists.return_value = False
        sin_log = MagicMock()
        sin_log.exists.return_value = False
        sin_detalle = MagicMock()
        sin_detalle.first.return_value = None
        sin_solicitud = MagicMock()
        sin_solicitud.exists.return_value = False
        sin_dato_ingreso = MagicMock()
        sin_dato_ingreso.exclude.return_value.exclude.return_value.exists.return_value = False
        parches = (
            patch.object(views, 'es_recepcion_new_jersey_p2', return_value=False),
            patch.object(views.CAMION_PATIO.objects, 'filter', return_value=sin_camion),
            patch.object(views.SYSLOGGER.objects, 'filter', return_value=sin_log),
            patch.object(views.DETALLE_SECUENCIA.objects, 'filter', return_value=sin_detalle),
            patch.object(views.DATO_OPERACION.objects, 'filter', return_value=sin_dato_ingreso),
            patch.object(views, 'obtener_valores_ingreso_camion', return_value={
                'patente': 'ABC1223', 'conductor': 'JOSE BARRA', 'transportista': 'TRANSPORTES SAEZ',
            }),
            patch.object(views.CAMION_PATIO_NO_PLANIFICADO.objects, 'filter', return_value=sin_solicitud),
            patch.object(views, 'es_citacion_despacho_sbh', return_value=False),
            patch.object(views, 'obtener_etapa_actual_operacional_citacion', return_value='Despacho Programado'),
            patch.object(views, '_citaciones_por_patente_operacional', return_value=[citacion]),
            patch.object(views, '_estado_citacion_no_vigente', return_value=False),
            patch.object(views, '_salida_confirmada_citacion', return_value=False),
            patch.object(views, '_citacion_tiene_proceso_operacional_iniciado', return_value=False),
        )
        iniciados = [item.start() for item in parches]
        try:
            self.assertTrue(views.citacion_disponible_para_asociar_camion_patio(citacion))
            citacion.SC_NID.SE_CCODIGO = 'DESPACHO_TERRAMAR_BODEGA_EXTERNA'
            self.assertTrue(views.citacion_disponible_para_asociar_camion_patio(citacion))
            self.assertEqual(
                views.buscar_despachos_terramar_cercanos_sin_ingreso('ABC1223', views.ID_TERRAMAR),
                [citacion],
            )
            request = self.factory.get('/estado-camion/', {'patente': 'ABC1223'})
            request.user = self.usuario
            with (
                patch.object(views, 'Verificar_empresa', return_value=views.ID_TERRAMAR),
                patch.object(views, '_camion_patio_activo_por_patente', return_value=None),
                patch.object(views.rs, 'pendientes_por_patente', return_value=[]),
                patch.object(views.EMPRESA.objects, 'filter', return_value=SimpleNamespace(
                    first=lambda: SimpleNamespace(id=views.ID_TERRAMAR),
                )),
                patch.object(views, '_payload_planificacion_despacho_terramar', return_value={
                    'citacion_id': citacion.id,
                }),
                patch.object(views, 'registrar_log_camion_no_planificado'),
                patch.object(views, 'usuario_es_guardia', return_value=True),
            ):
                response = views.estado_camion_ajax(request)
            payload = json.loads(response.content)
            self.assertEqual(payload['tipo_resultado'], 'PLANIFICACION_ENCONTRADA')
            self.assertEqual(payload['data']['candidatos'][0]['citacion_id'], citacion.id)
            self.assertTrue(payload['data']['puede_registrar_ingreso'])
            self.assertEqual(payload['data']['registro_url'], '/estado-camion/registrar-ingreso-despacho-terramar/')
            citacion.CI_FFECHAINICIO = timezone.now()
            self.assertFalse(views.citacion_disponible_para_asociar_camion_patio(citacion))
            citacion.CI_FFECHAINICIO = None
            sin_dato_ingreso.exclude.return_value.exclude.return_value.exists.return_value = True
            self.assertFalse(views.citacion_disponible_para_asociar_camion_patio(citacion))
            sin_dato_ingreso.exclude.return_value.exclude.return_value.exists.return_value = False
            citacion.SC_NID.SE_CCODIGO = 'RECEPCION_TERRAMAR_BODEGA_EXTERNA'
            citacion.CI_CTIPO = views.CIT_RECEPCION
            self.assertFalse(views.citacion_disponible_para_asociar_camion_patio(citacion))
        finally:
            for item in reversed(parches):
                item.stop()

    def test_conductor_maestro_planificado_no_equivale_a_dato_ingreso(self):
        citacion = SimpleNamespace(
            CI_CTIPO=views.CIT_DESPACHO,
            CON_NID=SimpleNamespace(CON_CNOMBRE='JUAN', CON_CAPELLIDO='MALDONADO', CON_CTELEFONO=''),
            CA_NID=None,
        )
        with patch.object(views, 'obtener_datos_operacion_citacion', return_value=({}, None)):
            valores = views.obtener_valores_ingreso_camion(citacion)
        self.assertEqual(valores['conductor'], 'JUAN MALDONADO')
        self.assertEqual(valores['patente'], '')

    def test_bodega_externa_aparece_en_candidatas_del_camion_pendiente(self):
        citacion = SimpleNamespace(
            id=38848, EP_NID_id=views.ID_TERRAMAR, CI_CTIPO=views.CIT_DESPACHO,
            SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR_BODEGA_EXTERNA'),
        )
        camion = SimpleNamespace(
            id=501, EP_NID_id=views.ID_TERRAMAR,
            EP_NID=SimpleNamespace(id=views.ID_TERRAMAR), CI_NID=None,
            trazabilidad_planificacion=SimpleNamespace(CI_NID=citacion),
        )
        queryset = MagicMock()
        queryset.prefetch_related.return_value.filter.return_value.exclude.return_value.exclude.return_value.order_by.return_value.__getitem__.return_value = [citacion]
        item = {
            'id': citacion.id, 'es_citacion_aprobada': False, 'score': 1,
            'diferencia_horas': 0, 'fecha_planificacion_orden': '',
        }
        with (
            patch.object(views, '_solicitud_no_planificado_visible', return_value=None),
            patch.object(views.CAMION_PATIO.objects, 'filter') as patios,
            patch.object(views.CITACION.objects, 'select_related', return_value=queryset),
            patch.object(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True),
            patch.object(views, '_serializar_citacion_patio', return_value=item),
        ):
            patios.return_value.values_list.return_value = []
            candidatas = views._citaciones_disponibles_para_patio(camion)
        self.assertEqual([fila['id'] for fila in candidatas], [38848])
        self.assertFalse(views._es_camion_despacho_terramar_principal(camion))

    def test_busqueda_terramar_conserva_la_citacion_mas_cercana_primero(self):
        ahora = timezone.now()
        lejana = SimpleNamespace(id=38800, CI_FFECHACITACION=ahora + timedelta(hours=3))
        cercana = SimpleNamespace(id=38798, CI_FFECHACITACION=ahora + timedelta(minutes=20))
        with (
            patch.object(views, '_citaciones_por_patente_operacional', return_value=[lejana, cercana]),
            patch.object(views, 'es_citacion_despacho_terramar', return_value=True),
            patch.object(views, '_estado_citacion_no_vigente', return_value=False),
            patch.object(views, '_salida_confirmada_citacion', return_value=False),
            patch.object(views, '_citacion_tiene_proceso_operacional_iniciado', return_value=False),
            patch.object(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True),
        ):
            encontrados = views.buscar_despachos_terramar_cercanos_sin_ingreso(
                'ABC1223', views.ID_TERRAMAR,
            )
        self.assertEqual([item.id for item in encontrados], [38798, 38800])

    def test_guardia_deriva_terramar_multiple_a_asistente_despacho(self):
        traza = SimpleNamespace(
            CI_NID_id=None,
            CI_NID=None,
            PL_NID_id=None,
            PL_NID=None,
            CPTR_CRESULTADO_BUSQUEDA='GUARDIA_MULTIPLE',
        )
        empresa = SimpleNamespace(id=views.ID_TERRAMAR)
        camion = SimpleNamespace(
            id=501,
            EP_NID_id=views.ID_TERRAMAR,
            EP_NID=empresa,
            CI_NID_id=None,
            CI_NID=None,
            CPA_CTIPO_RECEPCION='',
            CPA_CESTADO=views.CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION,
            CPA_CPATENTE='ABC1223',
            trazabilidad_planificacion=traza,
        )
        consulta = MagicMock()
        consulta.select_related.return_value.get.return_value = camion
        logs = MagicMock()
        logs.exists.return_value = False
        request = self.factory.post('/camiones-patio/501/derivar/', {'_empresa_id': '1'})
        request.user = self.usuario
        with (
            patch.object(views, 'usuario_tiene_perfil_guardia_derivacion', return_value=True),
            patch.object(views, 'Verificar_empresa', return_value=views.ID_TERRAMAR),
            patch.object(views, '_usuario_tiene_acceso_empresa', return_value=True),
            patch.object(views.CAMION_PATIO.objects, 'select_for_update', return_value=consulta),
            patch.object(views, 'usuario_es_guardia_porteria', return_value=False),
            patch.object(views.SYSLOGGER.objects, 'filter', return_value=logs),
            patch.object(views, '_usuarios_asistente_despacho_empresa', return_value=[SimpleNamespace(id=8)]),
            patch.object(views, '_usuarios_asistente_recepcion_empresa') as recepcion,
            patch.object(views, 'notificar_camion_patio_asistente_despacho', return_value=1) as notificar,
            patch.object(views, 'registrar_log_camion_no_planificado'),
        ):
            vista = getattr(views.CAMION_PATIO_DERIVAR, '__wrapped__', views.CAMION_PATIO_DERIVAR)
            response = vista(request, camion.id)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['responsable'], 'ASISTENTE_DESPACHO')
        notificar.assert_called_once()
        recepcion.assert_not_called()
        self.assertTrue(views._es_camion_despacho_terramar_principal(camion))

    def test_guardia_deriva_bodega_externa_a_asistente_despacho(self):
        citacion = SimpleNamespace(
            id=38848, EP_NID_id=views.ID_TERRAMAR, CI_CTIPO=views.CIT_DESPACHO,
            SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR_BODEGA_EXTERNA'),
        )
        traza = SimpleNamespace(
            CI_NID_id=citacion.id, CI_NID=citacion, PL_NID_id=1331,
            CPTR_CRESULTADO_BUSQUEDA='GUARDIA_MATCH',
        )
        camion = SimpleNamespace(
            id=501, EP_NID_id=views.ID_TERRAMAR,
            EP_NID=SimpleNamespace(id=views.ID_TERRAMAR),
            CI_NID_id=None, CI_NID=None, CPA_CTIPO_RECEPCION='',
            CPA_CESTADO=views.CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION,
            CPA_CPATENTE='VFZH22', trazabilidad_planificacion=traza,
        )
        consulta = MagicMock()
        consulta.select_related.return_value.get.return_value = camion
        logs = MagicMock()
        logs.exists.return_value = False
        request = self.factory.post('/camiones-patio/501/derivar/', {'_empresa_id': '1'})
        request.user = self.usuario
        with (
            patch.object(views, 'usuario_tiene_perfil_guardia_derivacion', return_value=True),
            patch.object(views, 'Verificar_empresa', return_value=views.ID_TERRAMAR),
            patch.object(views, '_usuario_tiene_acceso_empresa', return_value=True),
            patch.object(views.CAMION_PATIO.objects, 'select_for_update', return_value=consulta),
            patch.object(views, 'usuario_es_guardia_porteria', return_value=False),
            patch.object(views.SYSLOGGER.objects, 'filter', return_value=logs),
            patch.object(views, '_usuarios_asistente_despacho_empresa', return_value=[SimpleNamespace(id=1891)]),
            patch.object(views, '_usuarios_asistente_recepcion_empresa') as recepcion,
            patch.object(views, 'notificar_camion_patio_asistente_despacho', return_value=1) as notificar,
            patch.object(views, 'registrar_log_camion_no_planificado'),
        ):
            vista = getattr(views.CAMION_PATIO_DERIVAR, '__wrapped__', views.CAMION_PATIO_DERIVAR)
            response = vista(request, camion.id)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['responsable'], 'ASISTENTE_DESPACHO')
        notificar.assert_called_once_with(camion, self.usuario, origen='Guardia / Derivar ingreso')
        recepcion.assert_not_called()
        self.assertFalse(views._es_camion_despacho_terramar_principal(camion))

    def test_notificacion_bodega_externa_usa_perfil_y_url_de_empresa_1(self):
        empresa = SimpleNamespace(id=views.ID_TERRAMAR)
        camion = SimpleNamespace(
            id=501, EP_NID_id=views.ID_TERRAMAR, EP_NID=empresa,
            CPA_CPATENTE='VFZH22', CPA_CNOMBRE_CONDUCTOR='JUAN MALDONADO',
            CPA_CTRANSPORTISTA_DECLARADO='TRANSPORTES', CPA_FFECHALLEGADA=timezone.now(),
            trazabilidad_planificacion=SimpleNamespace(CI_NID_id=38848, PL_NID_id=1331),
        )
        destinatarios = [SimpleNamespace(id=1891), SimpleNamespace(id=1900)]
        notificaciones = MagicMock()
        notificaciones.exists.return_value = False
        with (
            patch.object(views, '_usuarios_asistente_despacho_empresa', return_value=destinatarios) as perfiles,
            patch.object(views.NOTIFICACION.objects, 'filter', return_value=notificaciones),
            patch.object(views, 'crear_notificacion_interna') as crear,
        ):
            cantidad = views.notificar_camion_patio_asistente_despacho(
                camion, self.usuario, origen='Guardia / Derivar ingreso',
            )
        self.assertEqual(cantidad, 2)
        perfiles.assert_called_once_with(views.ID_TERRAMAR, usuario_excluir=self.usuario)
        self.assertEqual([call.kwargs['USER_RECEIVER_ID'].id for call in crear.call_args_list], [1891, 1900])
        self.assertTrue(all(
            call.kwargs['NOT_CURL'] == '/camiones-patio/?_empresa_id=1&camion_patio=501'
            for call in crear.call_args_list
        ))

