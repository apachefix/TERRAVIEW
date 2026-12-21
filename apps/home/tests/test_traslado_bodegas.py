import tempfile
import uuid
from datetime import timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.home import traslado_bodegas as tb, views
from apps.home.models import (
    CAMION_PATIO, CITACION_DOCUMENTO, COMUNA, CONDUCTOR, EMPRESA, OPERACION_PLANTA_LOG,
    ITEM, NOTIFICACION, PERFIL, PERFIL_USUARIO, PROVINCIA, REGION, RUTA, SOCIONEGOCIO,
    SYSLOGGER, TARIFA_GLOBAL, TRASLADO_BODEGA_COMENTARIO, TRASLADO_BODEGA_DETALLE,
    TRASLADO_BODEGA_UBICACION, USERS_EMPRESA,
)


class TrasladoBodegasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser('tb_admin', 'tb@example.com', 'test')
        cls.plan = User.objects.create_user('tb_plan', password='test')
        cls.guardia = User.objects.create_user('tb_guardia', password='test')
        cls.guardia_empresa_2 = User.objects.create_user('tb_guardia_empresa_2', password='test')
        cls.porteria = User.objects.create_user('tb_porteria', password='test')
        cls.interno = User.objects.create_user('tb_interno', password='test')
        cls.externo = User.objects.create_user('tb_externo', password='test')
        cls.consulta_no_autorizada = User.objects.create_user(
            'tb_consulta_no_autorizada', password='test',
        )
        cls.sin_permiso = User.objects.create_user('tb_sin_permiso', password='test')
        cls.empresa = EMPRESA.objects.create(
            id=1, EP_CRAZONSOCIAL='TERRAMAR', EP_CRUT='11-1',
            EP_CBASEDATOS='TEST', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        cls.empresa_2 = EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL='SBH', EP_CRUT='22-2',
            EP_CBASEDATOS='TEST2', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        cls.insumo = ITEM.objects.create(
            EP_NID=cls.empresa, IT_CCODIGO='500000', IT_CNOMBRE='HARINA DE PLUMA',
        )
        cls.insumo_fuera_catalogo = ITEM.objects.create(
            EP_NID=cls.empresa, IT_CCODIGO='999999', IT_CNOMBRE='NO AUTORIZADO',
        )
        cls.insumo_sbh = ITEM.objects.create(
            EP_NID=cls.empresa_2, IT_CCODIGO='500000', IT_CNOMBRE='PRODUCTO SBH',
        )
        perfiles = {}
        for codigo in ('PLAN', 'GUARDIA', 'GUARDIA_PORTERIA', 'ASISTENTE_BODEGA', 'ASISTENTE_BODEGA_EXTERNO'):
            perfiles[codigo] = PERFIL.objects.create(
                US_NID=cls.admin, PR_CCODIGO=codigo, PR_CNOMBRE=codigo,
                PR_BHABILITADO=True,
            )
        for usuario, codigo in (
            (cls.plan, 'PLAN'), (cls.guardia, 'GUARDIA'),
            (cls.porteria, 'GUARDIA_PORTERIA'), (cls.interno, 'ASISTENTE_BODEGA'),
            (cls.externo, 'ASISTENTE_BODEGA_EXTERNO'),
        ):
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfiles[codigo])
            USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=cls.empresa)
        PERFIL_USUARIO.objects.create(
            US_NID=cls.guardia_empresa_2, PR_NID=perfiles['GUARDIA'],
        )
        USERS_EMPRESA.objects.create(US_NID=cls.admin, EP_NID=cls.empresa)
        USERS_EMPRESA.objects.create(US_NID=cls.guardia_empresa_2, EP_NID=cls.empresa_2)
        USERS_EMPRESA.objects.create(US_NID=cls.consulta_no_autorizada, EP_NID=cls.empresa)
        USERS_EMPRESA.objects.create(US_NID=cls.sin_permiso, EP_NID=cls.empresa_2)
        cls.t1 = TRASLADO_BODEGA_UBICACION.objects.create(
            EP_NID=cls.empresa, TBU_CCODIGO='T1', TBU_CNOMBRE='T1', TBU_CAMBITO='PLANTA',
        )
        cls.t3 = TRASLADO_BODEGA_UBICACION.objects.create(
            EP_NID=cls.empresa, TBU_CCODIGO='T3', TBU_CNOMBRE='T3', TBU_CAMBITO='EXTERNO',
        )
        cls.transportista = SOCIONEGOCIO.objects.create(
            EP_NID=cls.empresa, SN_CRAZONSOCIAL='TRANSPORTES SAEZ LIMITADA', SN_CRUT='1-9',
            SN_CCODIGO_SAP='SAEZ01', SN_CTIPO='S', SN_BHABILITADO=True,
        )
        cls.conductor = CONDUCTOR.objects.create(
            EP_NID=cls.empresa, SN_NID=cls.transportista, US_NID=cls.admin,
            CON_CNOMBRE='Ana', CON_CAPELLIDO='Prueba', CON_CRUT='DOC-1',
            CON_CTELEFONO='987654321', CON_BHABILITADO=True,
        )
        region = REGION.objects.create(RG_CNOMBRE='Bio Bio', RG_CCODIGO='VIII')
        provincia = PROVINCIA.objects.create(RG_NID=region, PV_CNOMBRE='Concepcion', PV_CCODIGO='CON')
        comuna = COMUNA.objects.create(PV_NID=provincia, COM_CNOMBRE='Coronel', COM_CCODIGO='COR')
        ruta = RUTA.objects.create(
            EP_NID=cls.empresa, RG_NID_INICIO=region, PV_NID_INICIO=provincia,
            COM_NID_INICIO=comuna, RG_NID_TERMINO=region, PV_NID_TERMINO=provincia,
            COM_NID_TERMINO=comuna, RUT_NTIEMPOMAXIMOENTREGA=1,
            RUT_NTIEMPOESTADIAPLANTA=1, RUT_CNOMBRE='Coronel interno', RUT_CCODIGO='INT',
        )
        cls.tarifa = TARIFA_GLOBAL.objects.create(
            EP_NID=cls.empresa, RUT_NID=ruta, SN_NID=cls.transportista,
            US_NID=cls.admin, TAR_NVALOR=25000, TAR_CNOMBRETARIFA='Traslado interno',
            TAR_CTIPOTARIFA='FLETE', TAR_CDIVISA='CLP', TAR_BHABILITADO=True,
        )

    def datos(self, origen=None, destino=None, patente='TBTEST1'):
        origen = origen or self.t1
        destino = destino or self.t3
        origen_nombre = origen.TBU_CNOMBRE if isinstance(origen, TRASLADO_BODEGA_UBICACION) else str(origen)
        destino_nombre = destino.TBU_CNOMBRE if isinstance(destino, TRASLADO_BODEGA_UBICACION) else str(destino)
        origen_ambito = origen.TBU_CAMBITO if isinstance(origen, TRASLADO_BODEGA_UBICACION) else 'PLANTA'
        destino_ambito = destino.TBU_CAMBITO if isinstance(destino, TRASLADO_BODEGA_UBICACION) else 'EXTERNO'
        return {
            '_empresa_id': '1', 'idempotencia': str(uuid.uuid4()),
            'origen': origen_nombre, 'destino': destino_nombre,
            'origen_ambito': origen_ambito, 'destino_ambito': destino_ambito,
            'fecha': (timezone.localdate() + timedelta(days=1)).isoformat(), 'hora': '10:00',
            'contenedor': 'CONT-1', 'insumo_item_id': self.insumo.id,
            'conductor': self.conductor.id,
            'celular': '987654321', 'patente': patente,
            'transportista': self.transportista.id, 'tarifa': self.tarifa.id,
            'observacion': 'Mover por espacio',
        }

    def crear(self, origen=None, destino=None, patente='TBTEST1'):
        self.client.force_login(self.plan)
        respuesta = self.client.post(reverse('traslado_bodegas_registro'), self.datos(origen, destino, patente))
        self.assertEqual(respuesta.status_code, 302, respuesta.content[:1000])
        return TRASLADO_BODEGA_DETALLE.objects.get(TBD_CPATENTE=patente)

    def test_planificacion_conserva_identidad_contractual_del_transportista(self):
        detalle = self.crear(patente='TBCONT1')
        self.assertEqual(detalle.CI_NID.PRO_NID_id, detalle.SN_TRANSPORTISTA_NID_id)
        self.assertEqual(detalle.CI_NID.PRO_NID_id, detalle.CI_NID.TAR_NID.SN_NID_id)

    def avanzar_hasta_carga(self, detalle):
        usuarios = {
            tb.PERFIL_GUARDIA: self.guardia,
            tb.PERFIL_PORTERIA: self.porteria,
            tb.PERFIL_BODEGA_INTERNA: self.interno,
            tb.PERFIL_BODEGA_EXTERNA: self.externo,
        }
        self.client.force_login(self.guardia)
        respuesta = self.client.post(
            reverse('traslado_bodegas_confirmar_llegada', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(respuesta.status_code, 302)
        while (actual := tb.paso_actual(detalle))[0] != tb.PASO_CARGA:
            if detalle.origen_ambito == TRASLADO_BODEGA_UBICACION.AMBITO_PLANTA and actual[0] in (tb.PASO_CONTROL_PATIO, tb.PASO_PORTERIA_INICIAL):
                fila = next(item for item in views._serializar_camiones_control_patio(1)
                            if item['citacion_id'] == detalle.CI_NID_id)
                if actual[0] == tb.PASO_CONTROL_PATIO:
                    self.assertEqual(fila['estado_operacional'], 'llamado_planta')
                else:
                    self.assertEqual(fila['estado_operacional'], 'salida_hacia_planta')
                    self.assertEqual(fila['zona'], 'entrada_salida')
                    self.assertEqual(fila['estado_operacional_usuario'], self.guardia.username)
            self.client.force_login(usuarios[actual[2]])
            respuesta = self.client.post(
                reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
                {'_empresa_id': 1, 'observacion': f'OK {actual[1]}'},
            )
            self.assertEqual(respuesta.status_code, 302, actual)
        return actual, usuarios[actual[2]]

    def test_menu_y_creacion_planta_externa_sin_pesajes(self):
        self.client.force_login(self.plan)
        respuesta = self.client.get(reverse('traslado_bodegas_registro'), {'_empresa_id': 1})
        self.assertContains(respuesta, 'Traslado entre bodegas')
        self.assertContains(respuesta, 'Planificar traslado entre bodegas')
        self.assertContains(respuesta, 'type="text" maxlength="256" class="form-control" id="origen" name="origen"', html=False)
        self.assertContains(respuesta, 'id="origen_ambito" name="origen_ambito"', html=False)
        self.assertContains(respuesta, 'id="insumo_item_id" name="insumo_item_id"', html=False)
        self.assertContains(respuesta, '500000 &mdash; HARINA DE PLUMA', html=True)
        self.assertNotContains(respuesta, '/api/sap/productos/')
        self.assertContains(respuesta, reverse('ajax_transportistas_ingreso_camion'))
        self.assertContains(
            respuesta,
            f'data-transportista="{self.transportista.id}"',
            html=False,
        )
        self.assertContains(respuesta, 'tarifa.disabled = !sn;', html=False)
        detalle = self.crear()
        self.assertEqual(detalle.CI_NID.SC_NID.SE_CCODIGO, tb.SECUENCIA_CODIGO)
        self.assertEqual(detalle.CI_NID.TAR_NID, self.tarifa)
        self.assertEqual(detalle.SN_TRANSPORTISTA_NID, self.transportista)
        self.assertEqual(detalle.IT_NID, self.insumo)
        self.assertEqual(detalle.TBD_CITEM_CODE, '500000')
        self.assertEqual(detalle.TBD_CINSUMO, 'HARINA DE PLUMA')
        self.assertEqual(detalle.insumo_display, '500000 — HARINA DE PLUMA')
        self.assertEqual(detalle.TBD_CORIGEN, 'T1')
        self.assertEqual(detalle.TBD_CDESTINO, 'T3')
        nombres = [nombre for _, nombre, _ in tb.pasos(detalle)]
        self.assertFalse(any('Pesaje' in nombre or 'MOP' in nombre for nombre in nombres))
        self.assertIn('Autorizar salida hacia T3', nombres)
        self.assertIn(
            (tb.PASO_CIERRE, 'Confirmar retiro y cerrar traslado', tb.PERFIL_PORTERIA),
            tb.pasos(detalle),
        )

    def test_creacion_externa_planta_invierte_responsables_y_cruce(self):
        detalle = self.crear(self.t3, self.t1, 'TBTEST2')
        pasos = tb.pasos(detalle)
        self.assertIn((tb.PASO_CARGA, 'Carga Conforme - T3', tb.PERFIL_BODEGA_EXTERNA), pasos)
        self.assertIn((tb.PASO_CRUCE, 'Autorizar ingreso a Planta / T1', tb.PERFIL_PORTERIA), pasos)
        self.assertIn((tb.PASO_DESCARGA, 'Descarga Conforme - T1', tb.PERFIL_BODEGA_INTERNA), pasos)
        self.assertIn(
            (tb.PASO_CIERRE, 'Confirmar retiro y cerrar traslado', tb.PERFIL_PORTERIA),
            pasos,
        )

    def test_origen_destino_iguales_rechazado(self):
        self.client.force_login(self.plan)
        respuesta = self.client.post(reverse('traslado_bodegas_registro'), self.datos('T1', '  t1  '))
        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(respuesta, 'debe ser distinta', status_code=400)
        self.assertFalse(TRASLADO_BODEGA_DETALLE.objects.exists())

    def test_insumo_fuera_del_catalogo_terramar_es_rechazado(self):
        self.client.force_login(self.plan)
        datos = self.datos()
        datos['insumo_item_id'] = self.insumo_fuera_catalogo.id
        respuesta = self.client.post(reverse('traslado_bodegas_registro'), datos)
        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(respuesta, 'catálogo de Recepción Terramar', status_code=400)
        self.assertFalse(TRASLADO_BODEGA_DETALLE.objects.exists())

    def test_insumo_de_empresa_dos_es_rechazado(self):
        self.client.force_login(self.plan)
        datos = self.datos()
        datos['insumo_item_id'] = self.insumo_sbh.id
        respuesta = self.client.post(reverse('traslado_bodegas_registro'), datos)
        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(respuesta, 'catálogo de Recepción Terramar', status_code=400)
        self.assertFalse(TRASLADO_BODEGA_DETALLE.objects.exists())

    def test_ubicacion_manual_se_persiste_con_trim_y_ambito_explicito(self):
        detalle = self.crear('  T1  ', '  Bodega externa Coronel  ', 'TBMANUAL1')
        self.assertEqual(detalle.TBD_CORIGEN, 'T1')
        self.assertEqual(detalle.TBD_CDESTINO, 'Bodega externa Coronel')
        self.assertEqual(detalle.TBD_CORIGEN_AMBITO, 'PLANTA')
        self.assertEqual(detalle.TBD_CDESTINO_AMBITO, 'EXTERNO')
        self.assertIsNone(detalle.TBU_ORIGEN_NID_id)
        self.assertIsNone(detalle.TBU_DESTINO_NID_id)

    def test_busqueda_remota_transportista_por_nombre_rut_y_codigo(self):
        self.client.force_login(self.plan)
        for termino in ('Saez', '1-9', 'SAEZ01'):
            respuesta = self.client.get(reverse('ajax_transportistas_ingreso_camion'), {
                '_empresa_id': 1, 'estricto_empresa': '1', 'q': termino,
            })
            self.assertEqual(respuesta.status_code, 200)
            resultado = respuesta.json()['results'][0]
            self.assertEqual(resultado['socionegocio_id'], self.transportista.id)
            self.assertIn('TRANSPORTES SAEZ LIMITADA', resultado['text'])

    def test_historico_con_catalogo_sigue_renderizando(self):
        detalle = self.crear(patente='TBHIST1')
        TRASLADO_BODEGA_DETALLE.objects.filter(pk=detalle.pk).update(
            TBD_CORIGEN='', TBD_CDESTINO='',
            TBD_CORIGEN_AMBITO='', TBD_CDESTINO_AMBITO='',
            IT_NID=None, TBD_CITEM_CODE='', TBD_CINSUMO='Insumo libre histórico',
            TBU_ORIGEN_NID=self.t1, TBU_DESTINO_NID=self.t3,
        )
        self.client.force_login(self.plan)
        respuesta = self.client.get(reverse('traslado_bodegas_registro'), {'_empresa_id': 1})
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'TBHIST1')
        self.assertContains(respuesta, '<td>T1</td>', html=True)
        self.assertContains(respuesta, '<td>T3</td>', html=True)
        self.assertContains(respuesta, 'Insumo libre histórico')

    def test_empresa_dos_y_usuario_sin_perfil_no_ganan_acceso(self):
        self.client.force_login(self.sin_permiso)
        self.assertEqual(self.client.get(reverse('traslado_bodegas_registro'), {'_empresa_id': 2}).status_code, 403)
        self.assertFalse(tb.usuario_puede_ver(self.sin_permiso))

    def test_guardia_asocia_una_vez_y_patente_permanece_ocupada(self):
        detalle = self.crear(patente='TBLOCK1')
        self.client.force_login(self.guardia)
        operacion = self.client.get(
            reverse('traslado_bodegas_operacion', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(operacion.status_code, 200)
        self.assertContains(operacion, 'Llegada Patio')
        self.assertContains(operacion, 'Confirmar llegada y asociar cami&oacute;n', html=True)
        respuesta = self.client.post(reverse('traslado_bodegas_confirmar_llegada', args=[detalle.CI_NID_id]), {'_empresa_id': 1})
        self.assertEqual(respuesta.status_code, 302)
        camion = CAMION_PATIO.objects.get(CI_NID=detalle.CI_NID)
        self.assertEqual(camion.CPA_CESTADO, CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        self.assertEqual(CAMION_PATIO.objects.filter(CI_NID=detalle.CI_NID).count(), 1)
        self.assertEqual(tb.paso_actual(detalle)[0], tb.PASO_SOLICITAR)
        self.assertTrue(tb.usuario_tiene_pendiente(self.interno))
        self.assertTrue(NOTIFICACION.objects.filter(
            USER_RECEIVER_ID=self.interno,
            NOT_CCONTENIDO__contains=f'Traslado #{detalle.CI_NID_id}',
        ).exists())
        segunda_confirmacion = self.client.post(
            reverse('traslado_bodegas_confirmar_llegada', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(segunda_confirmacion.status_code, 403)
        self.assertEqual(CAMION_PATIO.objects.filter(CI_NID=detalle.CI_NID).count(), 1)

    def test_guardia_sin_empresa_uno_no_abre_ni_confirma_llegada(self):
        detalle = self.crear(patente='TBNOCOMP1')
        self.client.force_login(self.guardia_empresa_2)
        url_operacion = reverse('traslado_bodegas_operacion', args=[detalle.CI_NID_id])
        self.assertEqual(self.client.get(url_operacion, {'_empresa_id': 1}).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse('traslado_bodegas_confirmar_llegada', args=[detalle.CI_NID_id]),
                {'_empresa_id': 1},
            ).status_code,
            403,
        )
        self.assertFalse(CAMION_PATIO.objects.filter(CI_NID=detalle.CI_NID).exists())

    def test_estado_camion_y_control_flota_identifican_traslado(self):
        detalle = self.crear(patente='TBSTATE1')
        self.client.force_login(self.guardia)
        planificado = self.client.get(
            reverse('estado_camion_ajax'),
            {'_empresa_id': 1, 'patente': 'TBSTATE1'},
        )
        self.assertEqual(planificado.status_code, 200)
        self.assertEqual(planificado.json()['tipo_resultado'], 'TRASLADO_BODEGAS_PLANIFICADO')
        self.client.post(
            reverse('traslado_bodegas_confirmar_llegada', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        activo = self.client.get(
            reverse('estado_camion_ajax'),
            {'_empresa_id': 1, 'patente': 'TBSTATE1'},
        )
        self.assertEqual(activo.status_code, 200)
        self.assertEqual(activo.json()['tipo_resultado'], 'PROCESO_ACTIVO')
        self.assertEqual(activo.json()['data']['origen'], 'T1')
        self.assertEqual(activo.json()['data']['destino'], 'T3')
        control = views._serializar_camiones_control_patio(1)
        camion = next(item for item in control if item['citacion_id'] == detalle.CI_NID_id)
        self.assertTrue(camion['estado_operacional'].startswith('traslado_'))
        self.assertIn('MOVIMIENTO', camion['estado_operacional_visible'])

    def test_bodega_interna_y_externa_consultan_control_sin_mutaciones(self):
        detalle = self.crear(patente='TBCONTROL1')
        self.client.force_login(self.guardia)
        self.client.post(
            reverse('traslado_bodegas_confirmar_llegada', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        camion = CAMION_PATIO.objects.get(CI_NID=detalle.CI_NID)

        for usuario in (self.interno, self.externo):
            with self.subTest(usuario=usuario.username):
                self.assertTrue(tb.usuario_puede_consultar_control_camion(usuario, 1))
                self.assertFalse(views.usuario_puede_modificar_camion_patio_objeto(usuario, camion))
                self.assertFalse(views.usuario_puede_eliminar_camion_patio(usuario, 1))
                self.client.force_login(usuario)
                respuesta = self.client.get(
                    reverse('camiones_patio_control'), {'_empresa_id': 1},
                )
                self.assertEqual(respuesta.status_code, 200)
                self.assertFalse(respuesta.context['puede_retirar_camion_patio'])
                self.assertContains(respuesta, 'Control de cami&oacute;n', html=True)
                self.assertNotContains(respuesta, 'id="btnRetirarControlCamion"', html=False)
                intento_edicion = self.client.post(
                    reverse('camion_patio_actualizar', args=[camion.id]),
                    {'_empresa_id': 1, 'patente': 'ALTERADA'},
                )
                self.assertEqual(intento_edicion.status_code, 403)
                camion.refresh_from_db()
                self.assertEqual(camion.CPA_CPATENTE, 'TBCONTROL1')

    def test_usuario_sin_perfil_de_traslado_no_consulta_control(self):
        self.client.force_login(self.consulta_no_autorizada)
        self.assertFalse(
            tb.usuario_puede_consultar_control_camion(self.consulta_no_autorizada, 1),
        )
        respuesta = self.client.get(
            reverse('camiones_patio_control_data'), {'_empresa_id': 1},
        )
        self.assertEqual(respuesta.status_code, 403)

    def test_traslado_planificado_clasifica_producto_y_no_planificado_conserva_zona(self):
        detalle = self.crear(patente='TBZONA1')
        self.client.force_login(self.guardia)
        self.client.post(
            reverse('traslado_bodegas_confirmar_llegada', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        camion = CAMION_PATIO.objects.select_related(
            'CI_NID', 'CI_NID__PL_NID', 'CI_NID__SC_NID',
            'CI_NID__detalle_traslado_bodega',
        ).get(CI_NID=detalle.CI_NID)
        serializado = next(
            item for item in views._serializar_camiones_control_patio(1)
            if item['id'] == camion.id
        )
        self.assertTrue(serializado['es_planificado'])
        self.assertEqual(serializado['planificacion_visible'], 'Planificado')
        self.assertEqual(serializado['zona'], views.PATIO_CONTROL_ZONA_HARINA)
        self.assertNotEqual(serializado['zona'], views.PATIO_CONTROL_ZONA_NO_PLANIFICADOS)
        self.assertIn('MOVIMIENTO', serializado['estado_operacional_visible'])

        no_planificado = CAMION_PATIO.objects.create(
            EP_NID=self.empresa, CPA_CPATENTE='SINPLAN1',
            CPA_CNOMBRE_CONDUCTOR='Sin planificación',
            CPA_CTIPO_DOCUMENTO=CAMION_PATIO.TIPO_DOCUMENTO_GUIA_DESPACHO,
            CPA_CESTADO=CAMION_PATIO.ESTADO_EN_REVISION_RECEPCION,
            US_GUARDIA_ID=self.guardia,
        )
        self.assertFalse(views._camion_patio_es_planificado(no_planificado))
        self.assertEqual(
            views._zona_patio_control_camion(no_planificado),
            views.PATIO_CONTROL_ZONA_NO_PLANIFICADOS,
        )

        zonas = views._estadisticas_zonas_control(
            views._serializar_camiones_control_patio(1),
        )
        harina = next(zona for zona in zonas if zona['zona'] == views.PATIO_CONTROL_ZONA_HARINA)
        no_plan = next(
            zona for zona in zonas
            if zona['zona'] == views.PATIO_CONTROL_ZONA_NO_PLANIFICADOS
        )
        self.assertEqual(harina['ocupados'], 1)
        self.assertEqual(no_plan['ocupados'], 1)
        self.assertEqual(harina['disponibles'], harina['capacidad'] - harina['ocupados'])

    def test_seguimiento_muestra_origen_destino_insumo_y_responsable(self):
        detalle = self.crear(patente='TBTRACK1')
        self.client.force_login(self.guardia)
        self.client.post(
            reverse('traslado_bodegas_confirmar_llegada', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.client.force_login(self.interno)
        respuesta = self.client.get(reverse('seguimiento_operacional'), {'_empresa_id': 1})
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context['camiones'], respuesta.context)
        self.assertContains(respuesta, 'TBTRACK1')
        self.assertContains(respuesta, '500000 — HARINA DE PLUMA')
        self.assertContains(respuesta, 'T1 &rarr; T3', html=True)
        self.assertContains(respuesta, tb.PERFIL_BODEGA_INTERNA)

    @override_settings(MEDIA_ROOT=tempfile.gettempdir())
    def test_carga_separa_comentario_documento_y_finalizacion_con_guia_obligatoria(self):
        detalle = self.crear(patente='TBREV1')
        actual, responsable = self.avanzar_hasta_carga(detalle)
        self.assertEqual(responsable, self.interno)
        self.client.force_login(responsable)
        vista = self.client.get(
            reverse('traslado_bodegas_operacion', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertContains(vista, 'Guardar comentario')
        self.assertContains(vista, 'FINALIZAR CARGA CONFORME')
        notificacion_carga = NOTIFICACION.objects.get(
            USER_RECEIVER_ID=self.interno,
            NOT_CCONTENIDO=f'Traslado #{detalle.CI_NID_id}: pendiente {actual[1]}.',
            NOT_BREAD=False,
        )
        completados_antes = OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=detalle.CI_NID,
            OPL_CPASO=actual[1],
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        ).count()

        respuesta = self.client.post(
            reverse('traslado_bodegas_guardar_comentario', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1, 'observacion': 'Carga revisada, falta guía'},
        )
        self.assertEqual(respuesta.status_code, 302)
        comentario = TRASLADO_BODEGA_COMENTARIO.objects.get(
            TBD_NID=detalle, TBC_CPASO=tb.PASO_CARGA,
        )
        self.assertEqual(comentario.TBC_COBSERVACION, 'Carga revisada, falta guía')
        self.assertEqual(comentario.US_NID, responsable)
        self.assertEqual(tb.paso_actual(detalle)[0], tb.PASO_CARGA)
        notificacion_carga.refresh_from_db()
        self.assertFalse(notificacion_carga.NOT_BREAD)
        self.assertEqual(
            OPERACION_PLANTA_LOG.objects.filter(
                CI_NID=detalle.CI_NID,
                OPL_CPASO=actual[1],
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            ).count(),
            completados_antes,
        )

        respuesta = self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1}, follow=True,
        )
        self.assertContains(respuesta, tb.MENSAJE_GUIA_CARGA_REQUERIDA)
        self.assertEqual(tb.paso_actual(detalle)[0], tb.PASO_CARGA)

        self.client.force_login(self.externo)
        self.assertEqual(self.client.post(
            reverse('traslado_bodegas_guardar_comentario', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1, 'observacion': 'Intento no autorizado'},
        ).status_code, 403)
        self.assertEqual(self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        ).status_code, 403)
        self.client.force_login(responsable)

        respuesta = self.client.post(
            reverse('traslado_bodegas_subir_documento', args=[detalle.CI_NID_id]),
            {'tipo': 'GUIA', 'archivo': SimpleUploadedFile('guia-carga.pdf', b'%PDF-1.4')},
        )
        self.assertEqual(respuesta.status_code, 302)
        guia = CITACION_DOCUMENTO.objects.get(
            CI_NID=detalle.CI_NID,
            CD_CTIPO=CITACION_DOCUMENTO.TIPO_TRASLADO_GUIA,
        )
        self.assertEqual(guia.CD_CORIGEN, tb.ORIGEN_DOCUMENTO_OPERACION)
        self.assertEqual(guia.CD_CETAPA, tb.PASO_CARGA)
        self.assertTrue(guia.CD_BACTIVO)
        self.assertEqual(tb.paso_actual(detalle)[0], tb.PASO_CARGA)

        notificaciones_antes = NOTIFICACION.objects.filter(
            USER_RECEIVER_ID=self.porteria,
            NOT_CCONTENIDO__contains=f'Traslado #{detalle.CI_NID_id}',
        ).count()
        respuesta = self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(tb.paso_actual(detalle)[0], tb.PASO_CRUCE)
        notificacion_carga.refresh_from_db()
        self.assertTrue(notificacion_carga.NOT_BREAD)
        log = OPERACION_PLANTA_LOG.objects.get(
            CI_NID=detalle.CI_NID,
            OPL_CPASO=actual[1],
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        self.assertEqual(log.OPL_COBSERVACION, 'Carga revisada, falta guía')
        self.assertEqual(
            NOTIFICACION.objects.filter(
                USER_RECEIVER_ID=self.porteria,
                NOT_CCONTENIDO__contains=f'Traslado #{detalle.CI_NID_id}',
            ).count(),
            notificaciones_antes + 1,
        )
        self.assertTrue(SYSLOGGER.objects.filter(
            LOG_COPERACION='GUARDA_COMENTARIO_TB', LOG_CADD1=str(detalle.CI_NID_id),
        ).exists())

    @override_settings(MEDIA_ROOT=tempfile.gettempdir())
    def test_descarga_externa_planta_tambien_separa_revision_y_reutiliza_guia(self):
        detalle = self.crear(self.t3, self.t1, patente='TBREV2')
        actual, responsable = self.avanzar_hasta_carga(detalle)
        self.assertEqual(responsable, self.externo)
        self.client.force_login(self.externo)
        self.client.post(
            reverse('traslado_bodegas_subir_documento', args=[detalle.CI_NID_id]),
            {'tipo': 'GUIA', 'archivo': SimpleUploadedFile('guia-externa.pdf', b'%PDF-1.4')},
        )
        self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(tb.paso_actual(detalle)[0], tb.PASO_CRUCE)
        self.client.force_login(self.porteria)
        self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        actual_descarga = tb.paso_actual(detalle)
        self.assertEqual(actual_descarga[0], tb.PASO_DESCARGA)
        self.assertEqual(actual_descarga[2], tb.PERFIL_BODEGA_INTERNA)

        self.client.force_login(self.interno)
        respuesta = self.client.get(
            reverse('traslado_bodegas_operacion', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertContains(respuesta, 'guia-externa.pdf')
        self.assertContains(respuesta, 'FINALIZAR DESCARGA CONFORME')
        self.client.post(
            reverse('traslado_bodegas_guardar_comentario', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1, 'observacion': 'Descarga conforme'},
        )
        self.assertEqual(tb.paso_actual(detalle)[0], tb.PASO_DESCARGA)
        self.client.post(
            reverse('traslado_bodegas_subir_documento', args=[detalle.CI_NID_id]),
            {'tipo': 'ENTREGA', 'archivo': SimpleUploadedFile('entrega.pdf', b'%PDF-1.4')},
        )
        self.assertEqual(tb.paso_actual(detalle)[0], tb.PASO_DESCARGA)
        self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(tb.paso_actual(detalle)[0], tb.PASO_CIERRE)
        log = OPERACION_PLANTA_LOG.objects.get(
            CI_NID=detalle.CI_NID,
            OPL_CPASO=actual_descarga[1],
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        self.assertEqual(log.OPL_COBSERVACION, 'Descarga conforme')

    @override_settings(MEDIA_ROOT=tempfile.gettempdir())
    def test_multiperfil_bodega_interna_y_externa_suma_permisos(self):
        detalle = self.crear(self.t1, self.t3, patente='TBMULTI1')
        self.avanzar_hasta_carga(detalle)
        self.client.force_login(self.interno)
        self.client.post(
            reverse('traslado_bodegas_subir_documento', args=[detalle.CI_NID_id]),
            {'tipo': 'GUIA', 'archivo': SimpleUploadedFile('guia-multi.pdf', b'%PDF-1.4')},
        )
        self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.client.force_login(self.porteria)
        self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        actual = tb.paso_actual(detalle)
        self.assertEqual(actual[0], tb.PASO_DESCARGA)
        self.assertEqual(actual[2], tb.PERFIL_BODEGA_EXTERNA)

        self.client.force_login(self.interno)
        solo_lectura = self.client.get(
            reverse('traslado_bodegas_operacion', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertContains(solo_lectura, 'Paso disponible en modo lectura')
        self.assertNotContains(solo_lectura, 'FINALIZAR DESCARGA CONFORME')
        self.assertEqual(self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        ).status_code, 403)

        perfil_externo = PERFIL.objects.get(PR_CCODIGO=tb.PERFIL_BODEGA_EXTERNA)
        PERFIL_USUARIO.objects.create(US_NID=self.interno, PR_NID=perfil_externo)
        self.assertTrue(tb.usuario_puede_paso(self.interno, detalle, actual))
        multiperfil = self.client.get(
            reverse('traslado_bodegas_operacion', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertContains(multiperfil, 'Guardar comentario')
        self.assertContains(multiperfil, 'FINALIZAR DESCARGA CONFORME')
        self.assertTrue(PERFIL_USUARIO.objects.filter(
            US_NID=self.interno,
            PR_NID__PR_CCODIGO=tb.PERFIL_BODEGA_INTERNA,
            PE_BHABILITADO=True,
        ).exists())
        self.assertFalse(USERS_EMPRESA.objects.filter(
            US_NID=self.interno, EP_NID_id=2,
        ).exists())

    @override_settings(MEDIA_ROOT=tempfile.gettempdir())
    def test_cierre_final_siempre_corresponde_a_guardia_porteria(self):
        detalle = self.crear(self.t1, self.t3, patente='TBCIERRE1')
        self.avanzar_hasta_carga(detalle)
        self.client.force_login(self.interno)
        self.client.post(
            reverse('traslado_bodegas_subir_documento', args=[detalle.CI_NID_id]),
            {'tipo': 'GUIA', 'archivo': SimpleUploadedFile('guia-cierre.pdf', b'%PDF-1.4')},
        )
        self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.client.force_login(self.porteria)
        self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.client.force_login(self.externo)
        self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1, 'observacion': 'Descarga terminada'},
        )

        cierre = tb.paso_actual(detalle)
        self.assertEqual(cierre, (
            tb.PASO_CIERRE,
            'Confirmar retiro y cerrar traslado',
            tb.PERFIL_PORTERIA,
        ))
        detalle.refresh_from_db()
        detalle.CI_NID.refresh_from_db()
        camion = CAMION_PATIO.objects.get(CI_NID=detalle.CI_NID)
        self.assertEqual(detalle.TBD_CESTADO, TRASLADO_BODEGA_DETALLE.ESTADO_ACTIVO)
        self.assertEqual(detalle.CI_NID.CI_CESTADO, 'EN PROCESO')
        self.assertIn(camion.CPA_CESTADO, CAMION_PATIO.ESTADOS_ACTIVOS)
        contenido = f'Traslado #{detalle.CI_NID_id}: pendiente {cierre[1]}.'
        self.assertTrue(NOTIFICACION.objects.filter(
            USER_RECEIVER_ID=self.porteria,
            NOT_CCONTENIDO=contenido,
            NOT_BREAD=False,
        ).exists())
        self.assertFalse(NOTIFICACION.objects.filter(
            USER_RECEIVER_ID=self.guardia,
            NOT_CCONTENIDO=contenido,
            NOT_BREAD=False,
        ).exists())
        self.assertTrue(tb.usuario_tiene_pendiente(self.porteria))
        self.assertFalse(tb.usuario_tiene_pendiente(self.guardia))

        self.client.force_login(self.guardia)
        solo_lectura = self.client.get(
            reverse('traslado_bodegas_operacion', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertContains(solo_lectura, 'Paso disponible en modo lectura')
        self.assertEqual(self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        ).status_code, 403)
        camion.refresh_from_db()
        self.assertIn(camion.CPA_CESTADO, CAMION_PATIO.ESTADOS_ACTIVOS)

        self.client.force_login(self.porteria)
        habilitado = self.client.get(
            reverse('traslado_bodegas_operacion', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertContains(habilitado, 'Finalizar Confirmar retiro y cerrar traslado')
        respuesta = self.client.post(
            reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1, 'observacion': 'Retiro físico confirmado'},
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertIsNone(tb.paso_actual(detalle))
        detalle.refresh_from_db()
        detalle.CI_NID.refresh_from_db()
        camion.refresh_from_db()
        self.assertEqual(detalle.TBD_CESTADO, TRASLADO_BODEGA_DETALLE.ESTADO_COMPLETADO)
        self.assertEqual(detalle.CI_NID.CI_CESTADO, 'TERMINADO')
        self.assertIsNotNone(detalle.CI_NID.CI_FFECHATERMINO)
        self.assertEqual(camion.CPA_CESTADO, CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA)

    @override_settings(MEDIA_ROOT=tempfile.gettempdir())
    def test_documento_carga_y_cierre_liberan_patente(self):
        detalle = self.crear(patente='TBCLOSE1')
        self.client.force_login(self.guardia)
        self.client.post(reverse('traslado_bodegas_confirmar_llegada', args=[detalle.CI_NID_id]), {'_empresa_id': 1})
        usuarios = {
            tb.PERFIL_GUARDIA: self.guardia, tb.PERFIL_PORTERIA: self.porteria,
            tb.PERFIL_BODEGA_INTERNA: self.interno, tb.PERFIL_BODEGA_EXTERNA: self.externo,
        }
        documento_subido = False
        while (actual := tb.paso_actual(detalle)):
            if actual[0] == tb.PASO_CARGA and not documento_subido:
                self.client.force_login(usuarios[actual[2]])
                respuesta = self.client.post(
                    reverse('traslado_bodegas_subir_documento', args=[detalle.CI_NID_id]),
                    {'tipo': 'GUIA', 'archivo': SimpleUploadedFile('guia.pdf', b'%PDF-1.4')},
                )
                self.assertEqual(respuesta.status_code, 302)
                documento_subido = True
            self.client.force_login(usuarios[actual[2]])
            respuesta = self.client.post(
                reverse('traslado_bodegas_completar_paso', args=[detalle.CI_NID_id]),
                {'_empresa_id': 1, 'observacion': f'OK {actual[1]}'},
            )
            self.assertEqual(respuesta.status_code, 302, actual)
            detalle.refresh_from_db()
        self.assertTrue(documento_subido)
        self.assertTrue(CITACION_DOCUMENTO.objects.filter(CI_NID=detalle.CI_NID).exists())
        self.assertEqual(detalle.TBD_CESTADO, TRASLADO_BODEGA_DETALLE.ESTADO_COMPLETADO)
        detalle.CI_NID.refresh_from_db()
        self.assertEqual(detalle.CI_NID.CI_CESTADO, 'TERMINADO')
        self.assertEqual(
            CAMION_PATIO.objects.get(CI_NID=detalle.CI_NID).CPA_CESTADO,
            CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA,
        )

    def test_post_manipulado_de_otro_perfil_es_rechazado(self):
        detalle = self.crear(patente='TBPERM1')
        self.client.force_login(self.interno)
        respuesta = self.client.post(reverse('traslado_bodegas_confirmar_llegada', args=[detalle.CI_NID_id]))
        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=detalle.CI_NID).exists())

