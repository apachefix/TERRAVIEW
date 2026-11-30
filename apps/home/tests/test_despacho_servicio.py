import tempfile
import uuid
import json
import re
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.home import despacho_servicio as ds, recepcion_servicio as rs, sap_di_api, views
from apps.home.models import (
    CAMION_PATIO, CAMION_PATIO_TRAZABILIDAD_PLANIFICACION, CITACION_ARCHIVO,
    CITACION_DOCUMENTO, CITACION_ITEM, DATO_OPERACION,
    DESPACHO_SERVICIO_DETALLE, EMPRESA, ETAPA_LOG, NOTIFICACION,
    OPERACION_PLANTA_LOG, PERFIL, PERFIL_USUARIO, PERMISO,
    RECEPCION_SERVICIO_DETALLE, SECUENCIA, SOCIONEGOCIO, SYSLOGGER,
    TARIFA_GLOBAL, USERS_EMPRESA, USUARIO_SOCIONEGOCIO, VISTA,
)


class DespachoServicioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser('ds_admin', 'ds_admin@example.com', 'test')
        cls.plan = User.objects.create_user('ds_plan', password='test')
        cls.guardia = User.objects.create_user('ds_guardia', password='test')
        cls.guardia_legacy = User.objects.create_user('Guardia', password='test')
        cls.guardia_porteria = User.objects.create_user('ds_guardia_porteria', password='test')
        cls.romana = User.objects.create_user('ds_romana', password='test')
        cls.romana_segundo = User.objects.create_user('ds_romana_2', password='test')
        cls.bodega = User.objects.create_user('ds_bodega', password='test')
        cls.bodega_2 = User.objects.create_user('ds_bodega_2', password='test')
        cls.documentos = User.objects.create_user('ds_documentos', password='test')
        cls.servicio_sbh = User.objects.create_user('ds_servicio_sbh', password='test')
        cls.empresa_1 = EMPRESA.objects.create(
            id=1, EP_CRAZONSOCIAL='TERRAMAR', EP_CRUT='11-1',
            EP_CBASEDATOS='TEST1', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        cls.empresa_2 = EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL='SBH', EP_CRUT='22-2',
            EP_CBASEDATOS='TEST2', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        perfiles = {}
        for codigo in ('PLAN', 'GUARDIA', 'GUARDIA_PORTERIA', 'OPERADOR_ROMANA',
                       'ENCARGADO_BODEGA', 'ASISTENTE_CD', 'ASISTENTE_DESPACHO', ds.PERFIL_SERVICIO_SBH):
            perfiles[codigo] = PERFIL.objects.create(
                US_NID=cls.admin, PR_CCODIGO=codigo, PR_CNOMBRE=codigo.replace('_', ' '),
                PR_BHABILITADO=True,
            )
        for usuario, codigo, empresas in (
            (cls.plan, 'PLAN', (cls.empresa_1, cls.empresa_2)),
            (cls.guardia, 'GUARDIA', (cls.empresa_1, cls.empresa_2)),
            (cls.guardia_porteria, 'GUARDIA_PORTERIA', (cls.empresa_1, cls.empresa_2)),
            (cls.romana, 'OPERADOR_ROMANA', (cls.empresa_1, cls.empresa_2)),
            (cls.romana_segundo, 'OPERADOR_ROMANA', (cls.empresa_1,)),
            (cls.bodega, 'ENCARGADO_BODEGA', (cls.empresa_1,)),
            (cls.bodega_2, 'ASISTENTE_CD', (cls.empresa_2,)),
            (cls.documentos, 'ASISTENTE_DESPACHO', (cls.empresa_1, cls.empresa_2)),
            (cls.servicio_sbh, ds.PERFIL_SERVICIO_SBH, (cls.empresa_2,)),
        ):
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfiles[codigo], PE_BHABILITADO=True)
            for empresa in empresas:
                USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=empresa)
        USERS_EMPRESA.objects.create(US_NID=cls.admin, EP_NID=cls.empresa_1)
        USERS_EMPRESA.objects.create(US_NID=cls.admin, EP_NID=cls.empresa_2)
        USERS_EMPRESA.objects.create(US_NID=cls.guardia_legacy, EP_NID=cls.empresa_1)
        USERS_EMPRESA.objects.create(US_NID=cls.guardia_legacy, EP_NID=cls.empresa_2)
        cls.cliente_1 = SOCIONEGOCIO.objects.create(
            EP_NID=cls.empresa_1, SN_CCODIGO_SAP='C1', SN_CRAZONSOCIAL='Cliente Terramar',
            SN_CRUT='11111111-1', SN_CTIPO='C', SN_BHABILITADO=True,
        )
        cls.cliente_2 = SOCIONEGOCIO.objects.create(
            EP_NID=cls.empresa_2, SN_CCODIGO_SAP='C2', SN_CRAZONSOCIAL='Cliente SBH',
            SN_CRUT='22222222-2', SN_CTIPO='C', SN_BHABILITADO=True,
        )
        cls.transportista_1 = SOCIONEGOCIO.objects.create(
            EP_NID=cls.empresa_1, SN_CCODIGO_SAP='T1',
            SN_CRAZONSOCIAL='Transportista Maestro Terramar',
            SN_CRUT='76123456-7', SN_CTIPO='S', SN_BHABILITADO=True,
        )
        cls.transportista_2 = SOCIONEGOCIO.objects.create(
            EP_NID=cls.empresa_2, SN_CCODIGO_SAP='T2',
            SN_CRAZONSOCIAL='Transportista Maestro SBH',
            SN_CRUT='76234567-8', SN_CTIPO='S', SN_BHABILITADO=True,
        )

    def setUp(self):
        def clientes(empresa_id, q=None, *, cardcode=None):
            datos = {
                1: {'CardCode': 'C1', 'CardName': 'Cliente Terramar', 'LicTradNum': '11111111-1'},
                2: {'CardCode': 'C2', 'CardName': 'Cliente SBH', 'LicTradNum': '22222222-2'},
            }
            fila = datos[empresa_id]
            return [fila] if cardcode == fila['CardCode'] or (q and q.lower() in fila['CardName'].lower()) else []
        self.sap_mock = patch.object(ds, 'consultar_clientes_maestro_sap', side_effect=clientes)
        self.sap_mock.start()
        self.addCleanup(self.sap_mock.stop)

    def planificar(
        self, empresa=None, cliente=None, patente='DSVC10', usuario=None,
        tipo='DESPUNTE', transportista_tipo='MANUAL',
        transportista_nombre='Transporte externo', transportista_rut='76.999.999-9',
        transportista_maestro=None,
    ):
        empresa = empresa or self.empresa_1
        cliente = cliente or (self.cliente_1 if empresa.id == 1 else self.cliente_2)
        self.client.force_login(usuario or self.plan)
        datos = {
            '_empresa_id': empresa.id, 'idempotencia': str(uuid.uuid4()),
            'tipo_servicio': tipo, 'cliente_cardcode': cliente.SN_CCODIGO_SAP,
            'patente': patente, 'nombre_chofer': 'Chofer Servicio',
            'transportista_tipo': transportista_tipo,
            'transportista_manual_nombre': transportista_nombre,
            'transportista_manual_rut': transportista_rut,
            'fecha': (timezone.localdate() + timedelta(days=1)).isoformat(),
            'hora': '10:30', 'observacion': 'Salida programada',
        }
        if transportista_maestro:
            datos['transportista_maestro_id'] = str(transportista_maestro.id)
        return self.client.post(reverse('despacho_servicio_registro'), datos)

    def crear_detalle(self, empresa=None, patente='DSVC10'):
        respuesta = self.planificar(empresa=empresa, patente=patente)
        self.assertEqual(respuesta.status_code, 302, respuesta.content)
        return DESPACHO_SERVICIO_DETALLE.objects.latest('id')

    def test_detalle_planificacion_despacho_servicio_sin_citacion_item(self):
        detalle = self.crear_detalle(patente='DSNOITEM')
        citacion = detalle.CI_NID
        citacion.CI_CESTADO = views.CIT_TERMINADO
        citacion.CI_FFECHATERMINO = timezone.now()
        citacion.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO'])
        self.assertFalse(CITACION_ITEM.objects.filter(CI_NID=citacion).exists())
        cantidad_antes = CITACION_ITEM.objects.count()
        self.client.force_login(self.admin)

        with patch.object(views, 'obtener_clientes_aceite', return_value=[]):
            respuesta = self.client.get(
                reverse('pla_listone', args=[citacion.PL_NID_id]),
                {'_empresa_id': self.empresa_1.id},
            )

        self.assertEqual(respuesta.status_code, 200, respuesta.content[:1000])
        self.assertContains(respuesta, str(citacion.id))
        self.assertContains(respuesta, 'Despunte')
        self.assertEqual(CITACION_ITEM.objects.count(), cantidad_antes)

    def activar(self, detalle):
        self.client.force_login(self.guardia_porteria)
        return self.client.post(
            reverse('despacho_servicio_confirmar_ingreso', args=[detalle.CI_NID_id]),
            {'_empresa_id': detalle.EP_NID_id, 'patente': detalle.DSD_CPATENTE},
        )

    def log(self, detalle, paso):
        return OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.admin, EP_NID=detalle.EP_NID,
            PL_NID=detalle.CI_NID.PL_NID, CI_NID=detalle.CI_NID,
            OPL_CPASO=paso, OPL_CPERFIL_RESPONSABLE='TEST',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )

    def test_transportista_manual_es_explicito_persistente_y_no_contamina_maestros(self):
        socios_antes = SOCIONEGOCIO.objects.count()
        usuarios_socios_antes = USUARIO_SOCIONEGOCIO.objects.count()
        tarifas_antes = TARIFA_GLOBAL.objects.count()

        respuesta = self.planificar(
            patente='DSMAN10', transportista_nombre='Transportes Externos Ejemplo SpA',
            transportista_rut='76.123.456-7',
        )

        self.assertEqual(respuesta.status_code, 302, respuesta.content)
        detalle = DESPACHO_SERVICIO_DETALLE.objects.get(DSD_CPATENTE='DSMAN10')
        self.assertEqual(detalle.DSD_CTIPO_TRANSPORTISTA, 'MANUAL')
        self.assertEqual(detalle.DSD_CTRANSPORTISTA, 'Transportes Externos Ejemplo SpA')
        self.assertEqual(detalle.DSD_CRUT_TRANSPORTISTA, '76.123.456-7')
        self.assertIsNone(detalle.DSD_TRANSPORTISTA_NID)
        self.assertEqual(SOCIONEGOCIO.objects.count(), socios_antes)
        self.assertEqual(USUARIO_SOCIONEGOCIO.objects.count(), usuarios_socios_antes)
        self.assertEqual(TARIFA_GLOBAL.objects.count(), tarifas_antes)
        self.assertTrue(SYSLOGGER.objects.filter(
            LOG_COPERACION='PLANIF_DS_TRANSPORTE', LOG_CADD1=str(detalle.CI_NID_id),
            LOG_CADD2='MANUAL', LOG_CDESCRIPCION__contains='Transportes Externos Ejemplo SpA',
        ).exists())
        self.assertEqual(detalle.CI_NID.SC_NID.SE_CCODIGO, ds.SECUENCIA_CODIGO)

    def test_transportista_manual_exige_nombre_en_backend(self):
        cantidad = DESPACHO_SERVICIO_DETALLE.objects.count()
        respuesta = self.planificar(patente='DSMAN11', transportista_nombre='   ')
        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(
            respuesta, 'Debe ingresar el nombre del transportista externo/manual.',
            status_code=400,
        )
        self.assertEqual(DESPACHO_SERVICIO_DETALLE.objects.count(), cantidad)

    def test_transportista_maestro_valido_se_asocia_y_el_ajeno_se_rechaza(self):
        valida = self.planificar(
            patente='DSMAE10', transportista_tipo='MAESTRO',
            transportista_maestro=self.transportista_1,
        )
        self.assertEqual(valida.status_code, 302, valida.content)
        detalle = DESPACHO_SERVICIO_DETALLE.objects.get(DSD_CPATENTE='DSMAE10')
        self.assertEqual(detalle.DSD_CTIPO_TRANSPORTISTA, 'MAESTRO')
        self.assertEqual(detalle.DSD_TRANSPORTISTA_NID, self.transportista_1)
        self.assertEqual(detalle.DSD_CTRANSPORTISTA, self.transportista_1.SN_CRAZONSOCIAL)
        self.assertEqual(self.activar(detalle).status_code, 200)
        self.assertEqual(
            CAMION_PATIO.objects.get(CI_NID=detalle.CI_NID).CPA_CTRANSPORTISTA_DECLARADO,
            self.transportista_1.SN_CRAZONSOCIAL,
        )

        invalida = self.planificar(
            patente='DSMAE11', transportista_tipo='MAESTRO',
            transportista_maestro=self.transportista_2,
        )
        self.assertEqual(invalida.status_code, 400)
        self.assertContains(
            invalida,
            'La empresa de transporte no pertenece al maestro habilitado de la empresa activa.',
            status_code=400,
        )
        self.assertFalse(DESPACHO_SERVICIO_DETALLE.objects.filter(DSD_CPATENTE='DSMAE11').exists())

    def test_manual_llega_a_camion_patio_y_supera_validacion_operacional(self):
        detalle = self.crear_detalle(patente='DSMAN12')
        respuesta = self.activar(detalle)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        camion = CAMION_PATIO.objects.get(CI_NID=detalle.CI_NID)
        self.assertEqual(camion.CPA_CTRANSPORTISTA_DECLARADO, 'Transporte externo')
        self.assertEqual(camion.transporte_a_cargo, 'TERRAMAR')
        self.assertTrue(views.exigir_citacion_camiones_validos(detalle.CI_NID, bloquear=False))
        self.assertTrue(DATO_OPERACION.objects.filter(
            CI_NID=detalle.CI_NID, CAMP_NID__CA_CCODIGO='ING_TIPO_TRANSPORTISTA',
            DO_CVALOR='Externo / Manual',
        ).exists())

    def test_formulario_listado_y_detalles_muestran_transportista_manual(self):
        self.client.force_login(self.plan)
        formulario = self.client.get(reverse('despacho_servicio_registro'), {'_empresa_id': 1})
        self.assertEqual(formulario.status_code, 200)
        self.assertContains(formulario, 'name="transportista_tipo"')
        self.assertContains(formulario, 'Externo / Manual')

        detalle = self.crear_detalle(patente='DSMAN13')
        listado = self.client.get(reverse('despacho_servicio_registro'), {
            '_empresa_id': 1, 'estado': 'PENDIENTES',
        })
        self.assertContains(listado, 'Transporte externo')
        self.assertContains(listado, '76.999.999-9')
        self.assertContains(listado, 'Externo / Manual')

        self.assertEqual(self.activar(detalle).status_code, 200)
        self.client.force_login(self.admin)
        operacion = self.client.get(
            reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(operacion.status_code, 200, operacion.content[:1000])
        self.assertContains(operacion, 'Transporte externo')
        self.assertContains(operacion, 'Externo / Manual')
        citacion = self.client.get(
            reverse('cit_listone', args=[detalle.CI_NID_id]), {'_empresa_id': 1},
        )
        self.assertEqual(citacion.status_code, 200, citacion.content[:1000])
        self.assertContains(citacion, 'Tipo de transportista:')
        self.assertContains(citacion, 'Externo / Manual')

    def test_perfil_servicio_sbh_menu_planificacion_y_cliente_sap(self):
        self.client.force_login(self.servicio_sbh)
        respuesta = self.client.get(reverse('despacho_servicio_registro'), {'_empresa_id': 2})
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context['puede_planificar'])
        html = respuesta.content.decode('utf-8')
        self.assertIn('pcoded-mtext">Servicios</span>', html)
        self.assertIn('pcoded-mtext">Operaci&oacute;n Planta</span>', html)
        self.assertIn('despacho-servicio', html.lower())
        self.assertNotIn('recepcion-servicio/registro', html.lower())
        self.assertNotIn('pcoded-mtext">Planificaciones</span>', html)
        self.assertEqual(self.client.get(reverse('api_sap_despacho_servicio_clientes'), {
            '_empresa_id': 2, 'q': 'Cliente',
        }).status_code, 200)
        for indice, (codigo, _) in enumerate(DESPACHO_SERVICIO_DETALLE.TipoServicio.choices):
            with self.subTest(tipo=codigo):
                creada = self.planificar(empresa=self.empresa_2, usuario=self.servicio_sbh,
                                        patente=f'SBHS{indice}10', tipo=codigo)
                self.assertEqual(creada.status_code, 302, creada.content)
        self.assertEqual(DESPACHO_SERVICIO_DETALLE.objects.filter(
            EP_NID_id=2, US_NID=self.servicio_sbh,
        ).count(), len(DESPACHO_SERVICIO_DETALLE.TipoServicio.choices))

    def test_perfil_servicio_sbh_no_da_recepcion_empresa_1_ni_planificacion_general(self):
        self.client.force_login(self.servicio_sbh)
        self.assertFalse(views.usuario_es_planificador(self.servicio_sbh))
        self.assertFalse(ds.usuario_es_servicio_sbh(self.servicio_sbh, 1))
        self.assertFalse(views.usuario_puede_operar_operacion_planta(self.servicio_sbh, 1))
        self.assertEqual(self.client.get(reverse('despacho_servicio_registro'), {'_empresa_id': 1}).status_code, 403)
        self.assertEqual(self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 2, 'section': 'planificacion',
        }).status_code, 403)
        self.assertEqual(self.planificar(empresa=self.empresa_1, usuario=self.servicio_sbh).status_code, 403)
        self.client.force_login(self.servicio_sbh)
        self.assertEqual(self.client.post(reverse('crear_planificacion_citacion'), {
            '_empresa_id': 2,
        }).status_code, 403)
        self.assertFalse(ds.usuario_puede_paso(self.servicio_sbh, 2, ds.PASO_PESAJE_ENTRADA))
        self.assertFalse(ds.usuario_puede_paso(self.servicio_sbh, 2, ds.PASO_PESAJE_SALIDA))
        self.assertFalse(ds.usuario_puede_paso(self.servicio_sbh, 2, ds.PASO_DOCUMENTO))
        self.assertFalse(ds.usuario_puede_paso(self.servicio_sbh, 2, ds.PASO_CONFIRMAR_SALIDA))
        self.assertTrue(ds.usuario_puede_paso(self.servicio_sbh, 2, ds.PASO_CARGA))

    def test_perfil_servicio_sbh_indicador_notificacion_y_multi_perfil(self):
        detalle = self.crear_detalle(self.empresa_2, patente='SBHN14')
        self.assertEqual(self.activar(detalle).status_code, 200)
        self.assertFalse(views.usuario_tiene_acciones_operacion_planta(self.servicio_sbh, 2))
        self.log(detalle, ds.PASO_PESAJE_ENTRADA)
        ds.transicion(detalle.CI_NID, self.romana, ds.PASO_PESAJE_ENTRADA)
        self.assertTrue(NOTIFICACION.objects.filter(
            USER_RECEIVER_ID=self.servicio_sbh, EP_NID_id=2,
            NOT_CCONTENIDO=ds._contenido_paso(detalle.CI_NID, ds.PASO_CARGA),
        ).exists())
        self.assertTrue(views.usuario_tiene_acciones_operacion_planta(self.servicio_sbh, 2))
        self.client.force_login(self.servicio_sbh)
        operacion = self.client.get(reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]),
                                   {'_empresa_id': 2})
        self.assertEqual(operacion.status_code, 200)
        self.assertTrue(operacion.context['operacion_planta_tiene_pendiente'])
        self.assertTrue(operacion.context['operacion_planta_indicador_visible'])
        paso_carga = next(p for p in operacion.context['pasos'] if p['nombre'] == ds.PASO_CARGA)
        self.assertTrue(paso_carga['puede_editar'])
        self.assertEqual(paso_carga['responsable'], 'Servicio SBH')
        self.assertFalse(views.usuario_tiene_acciones_operacion_planta(self.servicio_sbh, 1))
        PERFIL_USUARIO.objects.create(
            US_NID=self.servicio_sbh,
            PR_NID=PERFIL.objects.get(PR_CCODIGO='ASISTENTE_DESPACHO'),
            PE_BHABILITADO=True,
        )
        self.assertTrue(ds.usuario_puede_paso(self.servicio_sbh, 2, ds.PASO_CARGA))
        self.assertTrue(ds.usuario_puede_paso(self.servicio_sbh, 2, ds.PASO_DOCUMENTO))

    def test_perfil_servicio_sbh_exige_perfil_habilitado_y_empresa(self):
        self.assertTrue(ds.usuario_es_servicio_sbh(self.servicio_sbh, 2))
        relacion = PERFIL_USUARIO.objects.get(US_NID=self.servicio_sbh)
        relacion.PE_BHABILITADO = False
        relacion.save(update_fields=['PE_BHABILITADO'])
        self.assertFalse(ds.usuario_es_servicio_sbh(self.servicio_sbh, 2))
        self.assertFalse(ds.usuario_puede_paso(self.servicio_sbh, 2, ds.PASO_CARGA))
        relacion.PE_BHABILITADO = True
        relacion.save(update_fields=['PE_BHABILITADO'])
        relacion.PR_NID.PR_BHABILITADO = False
        relacion.PR_NID.save(update_fields=['PR_BHABILITADO'])
        self.assertFalse(ds.usuario_es_servicio_sbh(self.servicio_sbh, 2))
        relacion.PR_NID.PR_BHABILITADO = True
        relacion.PR_NID.save(update_fields=['PR_BHABILITADO'])
        USERS_EMPRESA.objects.filter(US_NID=self.servicio_sbh, EP_NID_id=2).delete()
        self.assertFalse(ds.usuario_es_servicio_sbh(self.servicio_sbh, 2))

    def test_a_b_m_n_o_menu_y_planificacion_aislada(self):
        detalle = self.crear_detalle()
        self.assertEqual(detalle.CLI_NID_id, self.cliente_1.id)
        self.assertEqual(detalle.CI_NID.SN_NID_id, self.cliente_1.id)
        self.assertIsNone(detalle.CI_NID.PRO_NID_id)
        self.assertEqual(detalle.CI_NID.CI_CTIPO, 'DESPACHO')
        self.assertEqual(detalle.CI_NID.SC_NID.SE_CCODIGO, ds.SECUENCIA_CODIGO)
        self.assertFalse(RECEPCION_SERVICIO_DETALLE.objects.filter(CI_NID=detalle.CI_NID).exists())
        self.assertEqual(len(ds.pasos_operacion(detalle.CI_NID)), 5)
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse('despacho_servicio_registro'), {'_empresa_id': 1})
        self.assertContains(respuesta, 'Servicios · Despacho')
        self.assertContains(respuesta, 'Cliente Terramar')
        navegacion = respuesta.content.decode('utf-8')
        self.assertIn('pcoded-mtext">Servicios</span>', navegacion)
        self.assertIn('btn-confirmar-ingreso-servicio', navegacion)
        self.assertIn('Confirmar ingreso', navegacion)
        self.assertNotIn('pcoded-mtext">Recepción Servicio</span>', navegacion)
        submenu = re.search(
            r'pcoded-mtext">Servicios</span></a>\s*<ul class="pcoded-submenu">(.*?)</ul>',
            navegacion, re.S,
        )
        self.assertIsNotNone(submenu)
        self.assertEqual(len(re.findall(r'<li>', submenu.group(1))), 2)
        self.assertIn('Recepci&oacute;n', submenu.group(1))
        self.assertIn('Despacho', submenu.group(1))

    def test_c_d_k_l_guardia_bandeja_y_empresas(self):
        detalle_1 = self.crear_detalle(patente='DSVC11')
        detalle_2 = self.crear_detalle(self.empresa_2, patente='DSVC22')
        self.client.force_login(self.guardia_porteria)
        for busqueda in (str(detalle_1.CI_NID_id), detalle_1.DSD_CPATENTE):
            encontrada = self.client.get(reverse('estado_camion_ajax'), {
                '_empresa_id': 1, 'patente': busqueda,
            })
            self.assertEqual(encontrada.status_code, 200)
            self.assertEqual(encontrada.json().get('tipo_resultado'), 'DESPACHO_SERVICIO_PLANIFICADO')
            self.assertTrue(encontrada.json()['data']['puede_confirmar_ingreso'])
            self.assertEqual(
                encontrada.json()['data']['candidatos'][0]['confirmar_ingreso_url'],
                reverse('despacho_servicio_confirmar_ingreso', args=[detalle_1.CI_NID_id]),
            )
        self.assertEqual(self.activar(detalle_1).status_code, 200)
        detalle_1.CI_NID.refresh_from_db()
        self.assertEqual(detalle_1.CI_NID.CI_CESTADO, 'EN PROCESO')
        self.assertIsNotNone(detalle_1.CI_NID.CI_FFECHAINICIO)
        self.assertEqual(ds.estado(detalle_1), 'ACTIVA')
        camion = CAMION_PATIO.objects.get(CI_NID=detalle_1.CI_NID)
        self.assertEqual(camion.CPA_CESTADO, CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        self.assertEqual(camion.CPA_CTIPO_RECEPCION, ds.SECUENCIA_CODIGO)
        self.assertEqual(camion.US_GUARDIA_ID, self.guardia_porteria)
        self.assertTrue(SYSLOGGER.objects.filter(
            EP_NID_id=1, LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(detalle_1.CI_NID_id), US_NID=self.guardia_porteria,
        ).exists())
        self.assertTrue(ETAPA_LOG.objects.filter(
            CI_NID=detalle_1.CI_NID, ET_NID__ET_CNOMBRE=ds.PASO_PESAJE_ENTRADA,
            EL_FFECHAFIN__isnull=True,
        ).exists())
        self.assertEqual(ds.perfiles_paso(1, ds.PASO_PESAJE_ENTRADA), ['OPERADOR_ROMANA'])
        repetida = self.activar(detalle_1)
        self.assertEqual(repetida.status_code, 409, repetida.content)
        self.assertEqual(CAMION_PATIO.objects.filter(CI_NID=detalle_1.CI_NID).count(), 1)
        self.assertEqual([x['detalle'].id for x in ds.listar(1, 'ACTIVOS')], [detalle_1.id])
        self.assertEqual(ds.listar(2, 'ACTIVOS'), [])
        self.assertEqual(self.activar(detalle_2).status_code, 200)
        self.assertEqual([x['detalle'].id for x in ds.listar(2, 'ACTIVOS')], [detalle_2.id])
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse('cit_listall_recepciones'), {
            'contexto': 'operacion_planta', 'tipo': 'SERVICIO', '_empresa_id': 1,
        })
        self.assertEqual(respuesta.status_code, 200)
        ids = [item.id for item in respuesta.context['object_list']]
        self.assertIn(detalle_1.CI_NID_id, ids)
        self.assertNotIn(detalle_2.CI_NID_id, ids)
        detalle_operacion = self.client.get(
            reverse('operacion_planta_citacion', args=[detalle_1.CI_NID_id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(detalle_operacion.status_code, 200, detalle_operacion.content[:1000])
        self.assertContains(detalle_operacion, 'Cliente Terramar')
        normal = self.client.get(reverse('cit_listall_recepciones'), {
            'contexto': 'operacion_planta', 'tipo': 'DESPACHO', '_empresa_id': 1,
        })
        self.assertNotIn(detalle_1.CI_NID_id, [x.id for x in normal.context['object_list']])

    def test_ingreso_guardia_ambas_empresas_para_todos_los_tipos_de_servicio(self):
        for empresa in (self.empresa_1, self.empresa_2):
            for indice, (codigo, nombre) in enumerate(DESPACHO_SERVICIO_DETALLE.TipoServicio.choices):
                with self.subTest(empresa=empresa.id, tipo=codigo):
                    patente = f'SVC{empresa.id}{indice}14'
                    respuesta = self.planificar(empresa=empresa, patente=patente, tipo=codigo)
                    self.assertEqual(respuesta.status_code, 302, respuesta.content)
                    detalle = DESPACHO_SERVICIO_DETALLE.objects.get(EP_NID=empresa, DSD_CPATENTE=patente)
                    self.client.force_login(self.guardia_porteria)
                    encontrada = self.client.get(reverse('estado_camion_ajax'), {'_empresa_id': empresa.id, 'patente': patente})
                    self.assertEqual(encontrada.status_code, 200, encontrada.content)
                    self.assertEqual(encontrada.json()['tipo_resultado'], 'DESPACHO_SERVICIO_PLANIFICADO')
                    self.assertTrue(encontrada.json()['data']['puede_confirmar_ingreso'])
                    ingreso = self.activar(detalle)
                    self.assertEqual(ingreso.status_code, 200, ingreso.content)
                    detalle.CI_NID.refresh_from_db()
                    self.assertEqual(detalle.CI_NID.CI_CESTADO, 'EN PROCESO')
                    self.assertIsNotNone(detalle.CI_NID.CI_FFECHAINICIO)
                    camion = CAMION_PATIO.objects.get(CI_NID=detalle.CI_NID)
                    self.assertEqual((camion.CPA_CPATENTE, camion.CPA_CESTADO),
                                     (patente, CAMION_PATIO.ESTADO_ASOCIADO_CITACION))
                    self.assertEqual(camion.CPA_CPRODUCTO_DECLARADO, nombre)
                    self.assertEqual(camion.US_GUARDIA_ID, self.guardia_porteria)
                    self.assertTrue(CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.filter(
                        CPA_NID=camion, CI_NID=detalle.CI_NID, PL_NID=detalle.CI_NID.PL_NID,
                        EP_NID=empresa, US_NID=self.guardia_porteria,
                    ).exists())
                    self.assertTrue(ETAPA_LOG.objects.filter(
                        CI_NID=detalle.CI_NID, ET_NID__ET_CNOMBRE=ds.PASO_PESAJE_ENTRADA,
                        EL_FFECHAFIN__isnull=True,
                    ).exists())
                    self.assertTrue(SYSLOGGER.objects.filter(
                        EP_NID=empresa, LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
                        LOG_CADD1=str(detalle.CI_NID_id), US_NID=self.guardia_porteria,
                    ).exists())
                    self.assertTrue(NOTIFICACION.objects.filter(
                        EP_NID=empresa, USER_RECEIVER_ID=self.romana,
                        NOT_CCONTENIDO=f'Despacho Servicio #{detalle.CI_NID_id}: pendiente {ds.PASO_PESAJE_ENTRADA}.',
                    ).exists())
                    self.assertEqual(self.activar(detalle).status_code, 409)
                    self.assertEqual(CAMION_PATIO.objects.filter(CI_NID=detalle.CI_NID).count(), 1)

    def test_ingreso_no_cruza_empresa_de_la_citacion(self):
        detalle = self.crear_detalle(self.empresa_1, patente='AAAA14')
        self.client.force_login(self.guardia_porteria)
        respuesta = self.client.post(
            reverse('despacho_servicio_confirmar_ingreso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 2, 'patente': 'AAAA14'},
        )
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        detalle.CI_NID.refresh_from_db()
        self.assertEqual(detalle.CI_NID.CI_CESTADO, ds.ESTADO_PLANIFICADA)
        self.assertFalse(CAMION_PATIO.objects.filter(CI_NID=detalle.CI_NID).exists())

    def test_guardia_solo_empresa_2_no_puede_ingresar_citacion_empresa_1(self):
        detalle = self.crear_detalle(self.empresa_1, patente='AAAA14')
        USERS_EMPRESA.objects.filter(US_NID=self.guardia_porteria, EP_NID=self.empresa_1).delete()
        self.client.force_login(self.guardia_porteria)
        respuesta = self.client.post(
            reverse('despacho_servicio_confirmar_ingreso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1, 'patente': 'AAAA14'},
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.content)
        detalle.CI_NID.refresh_from_db()
        self.assertEqual(detalle.CI_NID.CI_CESTADO, ds.ESTADO_PLANIFICADA)
        self.assertFalse(CAMION_PATIO.objects.filter(CI_NID=detalle.CI_NID).exists())

    def test_ingreso_rechaza_recepcion_y_despacho_normal(self):
        detalle = self.crear_detalle(self.empresa_2, patente='DSPNDS')
        citacion = detalle.CI_NID
        normal = SECUENCIA.objects.create(
            EP_NID=self.empresa_2, US_NID=self.admin, SE_CTIPO='DESPACHO',
            SE_CCODIGO='DESPACHO_NORMAL_TEST', SE_CNOMBRE='Despacho normal',
            SE_BHABILITADO=True,
        )
        self.client.force_login(self.guardia_porteria)
        for tipo, secuencia in (('RECEPCION', citacion.SC_NID), ('DESPACHO', normal)):
            with self.subTest(tipo=tipo, secuencia=secuencia.SE_CCODIGO):
                citacion.CI_CTIPO = tipo
                citacion.SC_NID = secuencia
                citacion.save(update_fields=['CI_CTIPO', 'SC_NID'])
                respuesta = self.activar(detalle)
                self.assertEqual(respuesta.status_code, 404, respuesta.content)
                self.assertFalse(CAMION_PATIO.objects.filter(CI_NID=citacion).exists())

    def test_guardia_patio_y_usuario_sin_permiso_no_activan_despacho_servicio(self):
        detalle = self.crear_detalle(patente='DSPDEN')
        self.assertFalse(views.usuario_puede_confirmar_ingreso_despacho_servicio(self.guardia_legacy, 1))
        self.client.force_login(self.guardia)
        encontrada = self.client.get(reverse('estado_camion_ajax'), {
            '_empresa_id': 1, 'patente': detalle.DSD_CPATENTE,
        })
        self.assertEqual(encontrada.status_code, 200)
        self.assertFalse(encontrada.json()['data']['puede_confirmar_ingreso'])
        denegada = self.client.post(
            reverse('despacho_servicio_confirmar_ingreso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 1, 'patente': detalle.DSD_CPATENTE},
        )
        self.assertEqual(denegada.status_code, 403, denegada.content)
        detalle.CI_NID.refresh_from_db()
        self.assertEqual(detalle.CI_NID.CI_CESTADO, ds.ESTADO_PLANIFICADA)
        self.assertFalse(CAMION_PATIO.objects.filter(CI_NID=detalle.CI_NID).exists())

    def test_asistente_despacho_ve_servicio_activo_sin_filtro_de_recepcion(self):
        detalle = self.crear_detalle(patente='DSVC-ASD')
        self.assertEqual(self.activar(detalle).status_code, 200)

        self.client.force_login(self.documentos)
        response = self.client.get(reverse('cit_listall_recepciones'), {
            'contexto': 'operacion_planta', 'tipo': 'SERVICIO', '_empresa_id': 1,
        })

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            detalle.CI_NID_id,
            [item.id for item in response.context['object_list']],
        )

    def test_guardia_porteria_sin_empresa_activa_no_puede_confirmar(self):
        detalle = self.crear_detalle(self.empresa_2, patente='DSPEMP')
        USERS_EMPRESA.objects.filter(US_NID=self.guardia_porteria, EP_NID=self.empresa_2).delete()
        self.client.force_login(self.guardia_porteria)
        respuesta = self.client.post(
            reverse('despacho_servicio_confirmar_ingreso', args=[detalle.CI_NID_id]),
            {'_empresa_id': 2, 'patente': detalle.DSD_CPATENTE},
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.content)
        detalle.CI_NID.refresh_from_db()
        self.assertEqual(detalle.CI_NID.CI_CESTADO, ds.ESTADO_PLANIFICADA)

    def test_guardia_porteria_exige_usuario_perfil_y_asignacion_habilitados(self):
        asignacion = PERFIL_USUARIO.objects.get(
            US_NID=self.guardia_porteria,
            PR_NID__PR_CCODIGO='GUARDIA_PORTERIA',
        )
        asignacion.PE_BHABILITADO = False
        asignacion.save(update_fields=['PE_BHABILITADO'])
        self.assertFalse(views.usuario_puede_confirmar_ingreso_despacho_servicio(self.guardia_porteria, 1))

        asignacion.PE_BHABILITADO = True
        asignacion.save(update_fields=['PE_BHABILITADO'])
        asignacion.PR_NID.PR_BHABILITADO = False
        asignacion.PR_NID.save(update_fields=['PR_BHABILITADO'])
        self.assertFalse(views.usuario_puede_confirmar_ingreso_despacho_servicio(self.guardia_porteria, 1))

        asignacion.PR_NID.PR_BHABILITADO = True
        asignacion.PR_NID.save(update_fields=['PR_BHABILITADO'])
        self.guardia_porteria.is_active = False
        self.guardia_porteria.save(update_fields=['is_active'])
        self.assertFalse(views.usuario_puede_confirmar_ingreso_despacho_servicio(self.guardia_porteria, 1))

    def test_e_f_g_h_i_ticket_bodega_documento_y_cierre(self):
        detalle = self.crear_detalle(patente='DSVC33')
        self.assertEqual(self.activar(detalle).status_code, 200)
        self.assertTrue(views._es_pesaje_entrada_objetivo(detalle.CI_NID))
        self.assertEqual(detalle.CI_NID.ETAPA_ACTUAL.ET_CNOMBRE, ds.PASO_PESAJE_ENTRADA)
        self.client.force_login(self.admin)
        url_paso = reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id])
        sin_ticket = self.client.post(url_paso, {
            '_empresa_id': 1, 'paso': ds.PASO_PESAJE_ENTRADA,
        })
        self.assertEqual(sin_ticket.status_code, 400)
        with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True):
            entrada = self.client.post(url_paso, {'_empresa_id': 1, 'paso': ds.PASO_PESAJE_ENTRADA})
        self.assertEqual(entrada.status_code, 200, entrada.content)
        self.assertEqual(detalle.CI_NID.ETAPA_ACTUAL.ET_CNOMBRE, ds.PASO_CARGA)
        sin_observacion = self.client.post(url_paso, {'_empresa_id': 1, 'paso': ds.PASO_CARGA})
        self.assertEqual(sin_observacion.status_code, 400)
        carga = self.client.post(url_paso, {'_empresa_id': 1, 'paso': ds.PASO_CARGA, 'observacion': 'Carga conforme'})
        self.assertEqual(carga.status_code, 200, carga.content)
        sin_ticket_salida = self.client.post(url_paso, {'_empresa_id': 1, 'paso': ds.PASO_PESAJE_SALIDA})
        self.assertEqual(sin_ticket_salida.status_code, 400)
        with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True), patch.object(
            views, '_ticket_salida_despacho_servicio_valido', return_value=True,
        ), patch.object(views, '_ticket_mop_guardado_valido') as validar_mop:
            salida = self.client.post(url_paso, {'_empresa_id': 1, 'paso': ds.PASO_PESAJE_SALIDA})
        self.assertEqual(salida.status_code, 200, salida.content)
        self.assertTrue(salida.json()['success'])
        validar_mop.assert_not_called()
        with patch.object(views, '_ticket_salida_despacho_servicio_valido', return_value=True):
            sin_documento = self.client.post(url_paso, {'_empresa_id': 1, 'paso': ds.PASO_CONFIRMAR_SALIDA})
        self.assertEqual(sin_documento.status_code, 409)
        url_doc = reverse('operacion_planta_despacho_servicio_documento', args=[detalle.CI_NID_id])
        sin_guia = self.client.post(url_doc, {
            '_empresa_id': 1, 'tipo_documento': 'GUIA_DESPACHO', 'numero_documento': 'G-1',
        })
        self.assertEqual(sin_guia.status_code, 400)
        with tempfile.TemporaryDirectory() as carpeta, patch.object(views, 'EXPEDIENTE_CITACION_ROOT', carpeta), patch.object(views, '_ticket_salida_despacho_servicio_valido', return_value=True):
            guia = self.client.post(url_doc, {
                '_empresa_id': 1, 'tipo_documento': 'GUIA_DESPACHO', 'numero_documento': 'G-1',
                'guia': SimpleUploadedFile('guia.pdf', b'%PDF-1.4 prueba', content_type='application/pdf'),
            })
            self.assertEqual(guia.status_code, 302, guia.content)
            self.assertTrue(CITACION_DOCUMENTO.objects.filter(CI_NID=detalle.CI_NID, CD_CTIPO='GUIA', CD_BACTIVO=True).exists())
        with patch.object(views, '_ticket_salida_despacho_servicio_valido', return_value=True):
            cierre = self.client.post(url_paso, {'_empresa_id': 1, 'paso': ds.PASO_CONFIRMAR_SALIDA})
        self.assertEqual(cierre.status_code, 200, cierre.content)
        detalle.CI_NID.refresh_from_db()
        self.assertEqual(detalle.CI_NID.CI_CESTADO, 'TERMINADO')
        self.assertEqual(ds.estado(detalle), 'COMPLETADA')
        self.assertEqual(ds.listar(1, 'ACTIVOS'), [])

    def test_empresa_2_responsables_operan_sin_mezclar_bodega(self):
        detalle = self.crear_detalle(self.empresa_2, patente='DSVC44')
        self.assertEqual(self.activar(detalle).status_code, 200)
        url_paso = reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id])
        self.client.force_login(self.romana)
        with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True):
            entrada = self.client.post(url_paso, {'_empresa_id': 2, 'paso': ds.PASO_PESAJE_ENTRADA})
        self.assertEqual(entrada.status_code, 200, entrada.content)
        self.client.force_login(self.bodega)
        denegada = self.client.post(url_paso, {'_empresa_id': 2, 'paso': ds.PASO_CARGA, 'observacion': 'No autorizado'})
        self.assertIn(denegada.status_code, (400, 403))
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=detalle.CI_NID, OPL_CPASO=ds.PASO_CARGA).exists())
        self.client.force_login(self.bodega_2)
        anterior = self.client.post(url_paso, {'_empresa_id': 2, 'paso': ds.PASO_CARGA, 'observacion': 'Carga antigua'})
        self.assertEqual(anterior.status_code, 403)
        self.client.force_login(self.servicio_sbh)
        carga = self.client.post(url_paso, {'_empresa_id': 2, 'paso': ds.PASO_CARGA, 'observacion': 'Carga SBH conforme'})
        self.assertEqual(carga.status_code, 200, carga.content)
        self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=detalle.CI_NID, OPL_CPASO=ds.PASO_CARGA,
            OPL_CPERFIL_RESPONSABLE=ds.PERFIL_SERVICIO_SBH,
        ).exists())

    def test_romana_multiperfil_puede_pesar_y_actualiza_indicadores_empresa_1(self):
        detalle = self.crear_detalle(self.empresa_1, patente='ROMA14')
        self.assertEqual(self.activar(detalle).status_code, 200)
        PERFIL_USUARIO.objects.create(
            US_NID=self.romana,
            PR_NID=PERFIL.objects.get(PR_CCODIGO='PLAN'),
            PE_BHABILITADO=True,
        )
        self.assertTrue(ds.usuario_puede_paso(self.romana, 1, ds.PASO_PESAJE_ENTRADA))
        citacion = detalle.CI_NID
        contexto = views.construir_contexto_permisos_operacion_planta(self.romana, 1)
        self.assertTrue(views.requiere_accion_operacion_planta(citacion, self.romana, 1, permisos_contexto=contexto))
        self.assertEqual(citacion.nombre_paso_activo, ds.PASO_PESAJE_ENTRADA)
        self.assertTrue(views.usuario_tiene_acciones_operacion_planta(self.romana, 1))

        self.client.force_login(self.romana)
        detalle_ui = self.client.get(reverse('operacion_planta_citacion', args=[citacion.id]), {'_empresa_id': 1})
        self.assertEqual(detalle_ui.status_code, 200, detalle_ui.content[:500])
        paso = next(p for p in detalle_ui.context['pasos'] if p['nombre'] == ds.PASO_PESAJE_ENTRADA)
        self.assertTrue(paso['puede_editar'])
        self.assertEqual(paso['solo_lectura_msg'], '')
        listado = self.client.get(reverse('cit_listall_recepciones'), {
            'contexto': 'operacion_planta', 'tipo': 'SERVICIO', '_empresa_id': 1,
        })
        self.assertEqual(listado.status_code, 200)
        fila = next(item for item in listado.context['object_list'] if item.id == citacion.id)
        self.assertTrue(fila.requiere_accion_usuario)
        self.assertTrue(listado.context['operacion_planta_tiene_pendiente'])

        with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True):
            respuesta = self.client.post(reverse('operacion_planta_guardar_paso', args=[citacion.id]), {
                '_empresa_id': 1, 'paso': ds.PASO_PESAJE_ENTRADA,
            })
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, OPL_CPASO=ds.PASO_PESAJE_ENTRADA,
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        ).exists())
        citacion.refresh_from_db()
        self.assertFalse(views.requiere_accion_operacion_planta(citacion, self.romana, 1))
        self.assertEqual(citacion.nombre_paso_activo, ds.PASO_CARGA)

    def test_romana_puede_pesaje_salida_sin_mop_en_ambas_empresas(self):
        for empresa, usuario_carga in ((self.empresa_1, self.bodega), (self.empresa_2, self.servicio_sbh)):
            with self.subTest(empresa=empresa.id):
                detalle = self.crear_detalle(empresa, patente=f'ROMAS{empresa.id}')
                self.assertEqual(self.activar(detalle).status_code, 200)
                url_paso = reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id])
                self.client.force_login(self.romana)
                with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True):
                    entrada = self.client.post(url_paso, {
                        '_empresa_id': empresa.id, 'paso': ds.PASO_PESAJE_ENTRADA,
                    })
                self.assertEqual(entrada.status_code, 200, entrada.content)
                self.client.force_login(usuario_carga)
                carga = self.client.post(url_paso, {
                    '_empresa_id': empresa.id, 'paso': ds.PASO_CARGA,
                    'observacion': 'Carga conforme',
                })
                self.assertEqual(carga.status_code, 200, carga.content)

                self.client.force_login(self.romana)
                self.assertTrue(ds.usuario_puede_paso(self.romana, empresa.id, ds.PASO_PESAJE_SALIDA))
                vista = self.client.get(reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]), {
                    '_empresa_id': empresa.id,
                })
                self.assertEqual(vista.status_code, 200, vista.content[:500])
                paso = next(p for p in vista.context['pasos'] if p['nombre'] == ds.PASO_PESAJE_SALIDA)
                self.assertTrue(paso['activo'])
                self.assertTrue(paso['puede_editar'])
                self.assertEqual(paso['solo_lectura_msg'], '')
                self.assertTrue(paso['puede_obtener_ticket_pesaje'])
                self.assertFalse(paso['ticket_mop']['requerido'])
                self.assertNotIn('<div class="operacion-ticket-mop', vista.content.decode('utf-8'))

                with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True), patch.object(
                    views, '_ticket_salida_despacho_servicio_valido', return_value=True,
                ), patch.object(views, '_ticket_mop_guardado_valido') as validar_mop:
                    salida = self.client.post(url_paso, {
                        '_empresa_id': empresa.id, 'paso': ds.PASO_PESAJE_SALIDA,
                    })
                self.assertEqual(salida.status_code, 200, salida.content)
                validar_mop.assert_not_called()
                self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
                    CI_NID=detalle.CI_NID, OPL_CPASO=ds.PASO_PESAJE_SALIDA,
                    OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
                ).exists())
                detalle.CI_NID.refresh_from_db()
                self.assertFalse(views.requiere_accion_operacion_planta(detalle.CI_NID, self.romana, empresa.id))
                self.assertEqual(detalle.CI_NID.nombre_paso_activo, ds.PASO_DOCUMENTO)

    def _congelar_salida_para_reemplazo(self, detalle, ruta):
        citacion = detalle.CI_NID
        campo = views._obtener_campo_ticket_pesaje(citacion, 'SAL', self.romana)
        return DATO_OPERACION.objects.create(
            US_NID=self.romana, EP_NID=detalle.EP_NID,
            SC_NID=citacion.SC_NID, ET_NID=citacion.ETAPA_ACTUAL,
            CAMP_NID=campo, CI_NID=citacion, DO_NPESO=1000,
            DO_FFECHAREGISTRO=timezone.now(),
            DO_CVALOR=json.dumps({
                'folio': 'QA-123', 'peso_neto': 1000,
                'ruta_real_pdf': str(ruta), 'nombre_archivo_pdf': ruta.name,
                'tipo_ticket': 'SAL', 'paso_operacion': 'Pesaje Salida',
                'citacion_id': citacion.id, 'patente': detalle.DSD_CPATENTE,
                'fecha_hora_ticket': '2026-10-24T10:00:00',
            }),
        )

    @override_settings(QA_PESAJE=True)
    def test_qa_reemplaza_com_sal_servicio_sin_mop_ni_cambiar_etapas(self):
        for empresa in (self.empresa_1, self.empresa_2):
            with self.subTest(empresa=empresa.id), tempfile.TemporaryDirectory() as carpeta:
                detalle = self.crear_detalle(empresa, patente=f'QAAS{empresa.id}')
                self.assertEqual(self.activar(detalle).status_code, 200)
                url_paso = reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id])
                self.client.force_login(self.romana)
                with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True):
                    self.assertEqual(self.client.post(url_paso, {
                        '_empresa_id': empresa.id, 'paso': ds.PASO_PESAJE_ENTRADA,
                    }).status_code, 200)
                self.client.force_login(self.bodega if empresa.id == 1 else self.servicio_sbh)
                self.assertEqual(self.client.post(url_paso, {
                    '_empresa_id': empresa.id, 'paso': ds.PASO_CARGA,
                    'observacion': 'Carga conforme',
                }).status_code, 200)
                ruta = Path(carpeta) / f'COM_SAL_QAAS{empresa.id}_26_10_24_10_00.pdf'
                ruta.write_bytes(b'%PDF-1.4')
                dato = self._congelar_salida_para_reemplazo(detalle, ruta)
                campo_mop = views._obtener_campo_ticket_mop_despacho_terramar(detalle.CI_NID, self.romana)
                mop_ajeno = DATO_OPERACION.objects.create(
                    US_NID=self.romana, EP_NID=detalle.EP_NID,
                    SC_NID=detalle.CI_NID.SC_NID, ET_NID=detalle.CI_NID.ETAPA_ACTUAL,
                    CAMP_NID=campo_mop, CI_NID=detalle.CI_NID,
                    DO_CVALOR=json.dumps({'nombre': 'MOP_ajeno.pdf'}),
                )
                self.client.force_login(self.romana)
                with patch.object(views, '_ruta_ticket_permitida', return_value=True):
                    vista = self.client.get(
                        reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]),
                        {'_empresa_id': empresa.id},
                    )
                self.assertEqual(vista.status_code, 200, vista.content[:500])
                boton = re.search(r'<button[^>]*class="[^"]*btn-reemplazar-ticket-salida', vista.content.decode('utf-8'))
                paso_vista = next(p for p in vista.context['pasos'] if p['nombre'] == ds.PASO_PESAJE_SALIDA)
                self.assertIsNotNone(boton, {
                    'activo': paso_vista['activo'], 'puede_editar': paso_vista['puede_editar'],
                    'ticket': paso_vista['ticket_pesaje'], 'qa': vista.context['qa_habilitado'],
                })
                self.assertNotIn('<div class="operacion-ticket-mop', vista.content.decode('utf-8'))
                etapas_antes = list(ETAPA_LOG.objects.filter(
                    CI_NID=detalle.CI_NID,
                ).values_list('id', 'EL_FFECHAFIN'))
                respuesta = self.client.post(reverse('ajax_operacion_planta_reemplazar_ticket_salida'), {
                    '_empresa_id': empresa.id, 'citacion_id': detalle.CI_NID_id,
                    'dato_id': dato.id,
                })
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                self.assertFalse(DATO_OPERACION.objects.filter(pk=dato.id).exists())
                self.assertTrue(DATO_OPERACION.objects.filter(pk=mop_ajeno.id).exists())
                self.assertTrue(ruta.exists())
                self.assertTrue(SYSLOGGER.objects.filter(
                    LOG_COPERACION='REEMPLAZO_TICKET_QA', LOG_CADD1=str(detalle.CI_NID_id),
                    LOG_CADD2=ruta.name, US_NID=self.romana,
                ).exists())
                self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
                    CI_NID=detalle.CI_NID, OPL_CPASO=ds.PASO_PESAJE_SALIDA,
                ).exists())
                self.assertEqual(list(ETAPA_LOG.objects.filter(
                    CI_NID=detalle.CI_NID,
                ).values_list('id', 'EL_FFECHAFIN')), etapas_antes)
                with patch.object(views, '_ruta_ticket_permitida', return_value=True):
                    vista_sin_ticket = self.client.get(
                        reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]),
                        {'_empresa_id': empresa.id},
                    )
                paso = next(p for p in vista_sin_ticket.context['pasos'] if p['nombre'] == ds.PASO_PESAJE_SALIDA)
                self.assertTrue(paso['puede_obtener_ticket_pesaje'])
                self.assertIsNone(paso['ticket_pesaje'])
                with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', carpeta), \
                     patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', carpeta):
                    sin_alternativa = self.client.get(reverse('ajax_operacion_planta_obtener_ticket_pesaje'), {
                        '_empresa_id': empresa.id, 'citacion_id': detalle.CI_NID_id,
                        'paso_nombre': ds.PASO_PESAJE_SALIDA,
                    })
                self.assertEqual(sin_alternativa.status_code, 404)
                self.assertIn('otro ticket', sin_alternativa.json()['msg'])
                nueva_ruta = Path(carpeta) / f'COM_SAL_QAAS{empresa.id}_26_10_23_10_00.pdf'
                nueva_ruta.write_bytes(b'%PDF-1.4')
                with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', carpeta), \
                     patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', carpeta), \
                     patch.object(views, '_extraer_datos_ticket_pesaje', return_value={
                         'folio': 'QA-456', 'peso_neto': 1200, 'observacion': '',
                     }), patch.object(views, '_copiar_ticket_local_si_necesario', return_value=str(nueva_ruta)), \
                     patch.object(views, '_ruta_ticket_permitida', return_value=True):
                    nuevo_ticket = self.client.get(reverse('ajax_operacion_planta_obtener_ticket_pesaje'), {
                        '_empresa_id': empresa.id, 'citacion_id': detalle.CI_NID_id,
                        'paso_nombre': ds.PASO_PESAJE_SALIDA,
                    })
                self.assertEqual(nuevo_ticket.status_code, 200, nuevo_ticket.content)
                self.assertEqual(nuevo_ticket.json()['nombre_archivo_pdf'], nueva_ruta.name)
                self.assertTrue(DATO_OPERACION.objects.filter(
                    CI_NID=detalle.CI_NID,
                    CAMP_NID__CA_CCODIGO='OP_TICKET_PESAJE_SAL',
                ).exists())

    @override_settings(QA_PESAJE=False)
    def test_sin_qa_reemplazo_salida_visible_y_solo_romana_puede_usarlo(self):
        with tempfile.TemporaryDirectory() as carpeta:
            detalle = self.crear_detalle(patente='QAAS03')
            self.assertEqual(self.activar(detalle).status_code, 200)
            url_paso = reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id])
            self.client.force_login(self.romana)
            with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True):
                self.assertEqual(self.client.post(url_paso, {
                    '_empresa_id': 1, 'paso': ds.PASO_PESAJE_ENTRADA,
                }).status_code, 200)
            self.client.force_login(self.bodega)
            self.assertEqual(self.client.post(url_paso, {
                '_empresa_id': 1, 'paso': ds.PASO_CARGA,
                'observacion': 'Carga conforme',
            }).status_code, 200)
            ruta = Path(carpeta) / 'COM_SAL_QAAS03_26_10_24_10_00.pdf'
            ruta.write_bytes(b'%PDF-1.4')
            dato = self._congelar_salida_para_reemplazo(detalle, ruta)
            self.client.force_login(self.romana)
            with patch.object(views, '_ruta_ticket_permitida', return_value=True):
                vista = self.client.get(
                    reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]),
                    {'_empresa_id': 1},
                )
            self.assertEqual(vista.status_code, 200)
            boton = re.search(r'<button[^>]*class="[^"]*btn-reemplazar-ticket-salida', vista.content.decode('utf-8'))
            self.assertIsNotNone(boton)
            self.assertIn('btn-eliminar-ticket-salida', vista.content.decode('utf-8'))
            self.client.force_login(self.bodega)
            denegado = self.client.post(reverse('ajax_operacion_planta_reemplazar_ticket_salida'), {
                '_empresa_id': 1, 'citacion_id': detalle.CI_NID_id, 'dato_id': dato.id,
            })
            self.assertEqual(denegado.status_code, 403)
            self.assertTrue(DATO_OPERACION.objects.filter(pk=dato.id).exists())
            self.client.force_login(self.romana)
            respuesta = self.client.post(reverse('ajax_operacion_planta_reemplazar_ticket_salida'), {
                '_empresa_id': 1, 'citacion_id': detalle.CI_NID_id, 'dato_id': dato.id,
            })
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            self.assertFalse(DATO_OPERACION.objects.filter(pk=dato.id).exists())
            self.assertTrue(ruta.exists())
            self.assertTrue(SYSLOGGER.objects.filter(
                LOG_COPERACION='REEMPLAZA_TICKET_SAL', LOG_CADD1=str(detalle.CI_NID_id),
            ).exists())
            nombre_nuevo = 'COM_SAL_QAAS03_' + timezone.localdate().strftime('%y_%m_%d') + '_10_00.pdf'
            ruta_nueva = Path(carpeta) / nombre_nuevo
            ruta_nueva.write_bytes(b'%PDF-1.4')
            with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', carpeta), \
                 patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', carpeta), \
                 patch.object(views, '_extraer_datos_ticket_pesaje', return_value={
                     'folio': 'SAL-456', 'peso_neto': 1200, 'observacion': '',
                 }), patch.object(views, '_copiar_ticket_local_si_necesario', return_value=str(ruta_nueva)), \
                 patch.object(views, '_ruta_ticket_permitida', return_value=True):
                nuevo_ticket = self.client.get(reverse('ajax_operacion_planta_obtener_ticket_pesaje'), {
                    '_empresa_id': 1, 'citacion_id': detalle.CI_NID_id,
                    'paso_nombre': ds.PASO_PESAJE_SALIDA,
                })
            self.assertEqual(nuevo_ticket.status_code, 200, nuevo_ticket.content)
            self.assertIn('download_url', nuevo_ticket.json())
            guardado = DATO_OPERACION.objects.get(pk=nuevo_ticket.json()['dato_id'])
            self.assertEqual(guardado.CI_NID_id, detalle.CI_NID_id)
            self.assertEqual(guardado.CAMP_NID.CA_CCODIGO, 'OP_TICKET_PESAJE_SAL')
            self.assertEqual(json.loads(guardado.DO_CVALOR)['tipo_ticket'], 'SAL')

    @override_settings(QA_PESAJE=False)
    def test_eliminar_salida_desvincula_solo_ticket_seleccionado(self):
        with tempfile.TemporaryDirectory() as carpeta:
            detalle = self.crear_detalle(patente='QAAS04')
            self.assertEqual(self.activar(detalle).status_code, 200)
            url_paso = reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id])
            self.client.force_login(self.romana)
            with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True):
                self.assertEqual(self.client.post(url_paso, {
                    '_empresa_id': 1, 'paso': ds.PASO_PESAJE_ENTRADA,
                }).status_code, 200)
            self.client.force_login(self.bodega)
            self.assertEqual(self.client.post(url_paso, {
                '_empresa_id': 1, 'paso': ds.PASO_CARGA,
                'observacion': 'Carga conforme',
            }).status_code, 200)
            ruta_anterior = Path(carpeta) / 'COM_SAL_QAAS04_26_10_24_10_00.pdf'
            ruta_actual = Path(carpeta) / 'COM_SAL_QAAS04_26_10_24_11_00.pdf'
            ruta_anterior.write_bytes(b'%PDF-1.4')
            ruta_actual.write_bytes(b'%PDF-1.4')
            anterior = self._congelar_salida_para_reemplazo(detalle, ruta_anterior)
            actual = self._congelar_salida_para_reemplazo(detalle, ruta_actual)
            self.client.force_login(self.romana)
            obsoleto = self.client.post(reverse('ajax_operacion_planta_reemplazar_ticket_salida'), {
                '_empresa_id': 1, 'citacion_id': detalle.CI_NID_id,
                'dato_id': anterior.id, 'accion': 'eliminar',
            })
            self.assertEqual(obsoleto.status_code, 409)
            respuesta = self.client.post(reverse('ajax_operacion_planta_reemplazar_ticket_salida'), {
                '_empresa_id': 1, 'citacion_id': detalle.CI_NID_id,
                'dato_id': actual.id, 'accion': 'eliminar',
            })
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            self.assertFalse(DATO_OPERACION.objects.filter(pk=actual.id).exists())
            self.assertTrue(DATO_OPERACION.objects.filter(pk=anterior.id).exists())
            self.assertTrue(ruta_actual.exists())
            self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
                CI_NID=detalle.CI_NID, OPL_CPASO=ds.PASO_PESAJE_SALIDA,
            ).exists())

    def test_nombre_romana_sin_perfil_no_autoriza_pesaje(self):
        detalle = self.crear_detalle(self.empresa_1, patente='ROMA15')
        self.assertEqual(self.activar(detalle).status_code, 200)
        usuario = get_user_model().objects.create_user('Operador_romana_sin_perfil', password='test')
        USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=self.empresa_1)
        self.assertFalse(ds.usuario_puede_paso(usuario, 1, ds.PASO_PESAJE_ENTRADA))
        self.assertFalse(views.requiere_accion_operacion_planta(detalle.CI_NID, usuario, 1))
        self.client.force_login(usuario)
        detalle_ui = self.client.get(reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]), {'_empresa_id': 1})
        self.assertEqual(detalle_ui.status_code, 200)
        paso = next(p for p in detalle_ui.context['pasos'] if p['nombre'] == ds.PASO_PESAJE_ENTRADA)
        self.assertFalse(paso['puede_editar'])
        respuesta = self.client.post(reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id]), {
            '_empresa_id': 1, 'paso': ds.PASO_PESAJE_ENTRADA,
        })
        self.assertEqual(respuesta.status_code, 403, respuesta.content)

    def test_romana_sin_empresa_2_no_puede_pesar_despacho_servicio_empresa_2(self):
        detalle = self.crear_detalle(self.empresa_2, patente='ROMA16')
        self.assertEqual(self.activar(detalle).status_code, 200)
        self.assertFalse(ds.usuario_puede_paso(self.romana_segundo, 2, ds.PASO_PESAJE_ENTRADA))
        self.client.force_login(self.romana_segundo)
        respuesta = self.client.post(reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id]), {
            '_empresa_id': 2, 'paso': ds.PASO_PESAJE_ENTRADA,
        })
        self.assertEqual(respuesta.status_code, 403, respuesta.content)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=detalle.CI_NID, OPL_CPASO=ds.PASO_PESAJE_ENTRADA,
        ).exists())

    def test_j_notificaciones_por_codigo_empresa(self):
        detalle = self.crear_detalle()
        self.assertTrue(NOTIFICACION.objects.filter(
            EP_NID_id=1, USER_RECEIVER_ID=self.guardia_porteria,
            NOT_CCONTENIDO=f'Despacho Servicio #{detalle.CI_NID_id}: planificación pendiente de ingreso.',
        ).exists())
        self.assertFalse(NOTIFICACION.objects.filter(
            EP_NID_id=1, USER_RECEIVER_ID=self.guardia,
            NOT_CCONTENIDO=f'Despacho Servicio #{detalle.CI_NID_id}: planificación pendiente de ingreso.',
        ).exists())
        self.assertEqual(self.activar(detalle).status_code, 200)
        self.assertTrue(NOTIFICACION.objects.filter(EP_NID_id=1, USER_RECEIVER_ID=self.romana).exists())
        self.assertTrue(NOTIFICACION.objects.filter(EP_NID_id=1, USER_RECEIVER_ID=self.romana_segundo).exists())
        self.assertFalse(NOTIFICACION.objects.filter(EP_NID_id=2, USER_RECEIVER_ID=self.romana).exists())
        contenido_pesaje = f'Despacho Servicio #{detalle.CI_NID_id}: pendiente {ds.PASO_PESAJE_ENTRADA}.'
        self.assertFalse(NOTIFICACION.objects.filter(
            EP_NID_id=1, USER_RECEIVER_ID__in=[self.bodega.id, self.documentos.id],
            NOT_CCONTENIDO=contenido_pesaje,
        ).exists())
        ds.transicion(detalle.CI_NID, self.admin, ds.PASO_PESAJE_ENTRADA)
        self.assertTrue(NOTIFICACION.objects.filter(EP_NID_id=1, USER_RECEIVER_ID=self.bodega).exists())
        self.assertFalse(NOTIFICACION.objects.filter(EP_NID_id=1, USER_RECEIVER_ID=self.romana, NOT_BREAD=False).exists())
        self.assertFalse(NOTIFICACION.objects.filter(EP_NID_id=1, USER_RECEIVER_ID=self.romana_segundo, NOT_BREAD=False).exists())

    def test_activacion_sin_operador_romana_no_falla_y_deja_warning(self):
        detalle = self.crear_detalle(self.empresa_2, patente='DSNROM')
        PERFIL_USUARIO.objects.filter(
            US_NID=self.romana, PR_NID__PR_CCODIGO='OPERADOR_ROMANA',
        ).delete()
        with self.assertLogs('apps.home.despacho_servicio', level='WARNING') as logs:
            respuesta = self.activar(detalle)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json()['notificados_operador_romana'], 0)
        self.assertTrue(any('sin usuarios OPERADOR_ROMANA' in linea for linea in logs.output))
        self.assertTrue(ETAPA_LOG.objects.filter(
            CI_NID=detalle.CI_NID, ET_NID__ET_CNOMBRE=ds.PASO_PESAJE_ENTRADA,
            EL_FFECHAFIN__isnull=True,
        ).exists())

    def test_maestro_cliente_exige_cardtype_y_vigencia(self):
        with patch.object(sap_di_api, 'get_sap_company_db', return_value='TEST1'), patch.object(sap_di_api, '_rows', return_value=[]) as rows:
            sap_di_api.consultar_clientes_maestro_sap(1, cardcode='C1')
        sql, parametros = rows.call_args.args
        self.assertIn('"CardType" = \'C\'', sql)
        self.assertIn('"validFor" = \'Y\'', sql)
        self.assertIn('"frozenFor" = \'N\'', sql)
        self.assertEqual(parametros, ['C1'])

    def _preparar_servicio_para_pesaje_salida(self, empresa, patente):
        detalle = self.crear_detalle(empresa, patente=patente)
        self.assertEqual(self.activar(detalle).status_code, 200)
        url_paso = reverse('operacion_planta_guardar_paso', args=[detalle.CI_NID_id])
        self.client.force_login(self.romana)
        with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True):
            entrada = self.client.post(url_paso, {
                '_empresa_id': empresa.id, 'paso': ds.PASO_PESAJE_ENTRADA,
            })
        self.assertEqual(entrada.status_code, 200, entrada.content)
        self.client.force_login(self.bodega if empresa.id == 1 else self.servicio_sbh)
        carga = self.client.post(url_paso, {
            '_empresa_id': empresa.id, 'paso': ds.PASO_CARGA,
            'observacion': 'Carga conforme',
        })
        self.assertEqual(carga.status_code, 200, carga.content)
        self.client.force_login(self.romana)
        return detalle, url_paso

    @override_settings(QA_PESAJE=True)
    def test_qa_obtiene_y_finaliza_com_sal_historico_servicio_sin_mop(self):
        fecha_historica = timezone.localdate() - timedelta(days=4)
        for empresa in (self.empresa_1, self.empresa_2):
            with self.subTest(empresa=empresa.id), tempfile.TemporaryDirectory() as carpeta:
                patente = f'QAHS{empresa.id}'
                detalle, url_paso = self._preparar_servicio_para_pesaje_salida(empresa, patente)
                ruta = Path(carpeta) / f'COM_SAL_{patente}_{fecha_historica:%y_%m_%d}_09_54.pdf'
                ruta.write_bytes(b'%PDF-1.4')
                with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', carpeta), \
                     patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', carpeta), \
                     patch.object(views, '_extraer_datos_ticket_pesaje', return_value={
                         'folio': 'QA-HIST', 'peso_neto': 1300, 'observacion': '',
                     }), patch.object(views, '_ruta_ticket_permitida', return_value=True):
                    obtener = self.client.get(reverse('ajax_operacion_planta_obtener_ticket_pesaje'), {
                        '_empresa_id': empresa.id, 'citacion_id': detalle.CI_NID_id,
                        'paso_nombre': ds.PASO_PESAJE_SALIDA,
                    })
                    self.assertEqual(obtener.status_code, 200, obtener.content)
                    valido, motivo = views.ticket_salida_valido_para_finalizar(detalle.CI_NID)
                    self.assertTrue(valido, motivo)
                    vista = self.client.get(reverse('operacion_planta_citacion', args=[detalle.CI_NID_id]), {
                        '_empresa_id': empresa.id,
                    })
                    self.assertEqual(vista.status_code, 200, vista.content[:500])
                    paso_salida = next(p for p in vista.context['pasos'] if p['nombre'] == ds.PASO_PESAJE_SALIDA)
                    self.assertFalse(paso_salida['bloqueo_finalizar_ticket_pesaje'])
                    with patch.object(views, '_ticket_mop_guardado_valido') as validar_mop:
                        finalizar = self.client.post(url_paso, {
                            '_empresa_id': empresa.id, 'paso': ds.PASO_PESAJE_SALIDA,
                        })
                    validar_mop.assert_not_called()
                self.assertEqual(finalizar.status_code, 200, finalizar.content)
                self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
                    CI_NID=detalle.CI_NID, OPL_CPASO=ds.PASO_PESAJE_SALIDA,
                    OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
                ).exists())

    @override_settings(QA_PESAJE=True)
    def test_qa_ticket_salida_patente_distinta_rechaza_con_motivo(self):
        with tempfile.TemporaryDirectory() as carpeta:
            detalle, url_paso = self._preparar_servicio_para_pesaje_salida(self.empresa_1, 'QAPT11')
            ruta = Path(carpeta) / 'COM_SAL_QAPT11_26_10_24_10_00.pdf'
            ruta.write_bytes(b'%PDF-1.4')
            dato = self._congelar_salida_para_reemplazo(detalle, ruta)
            metadata = json.loads(dato.DO_CVALOR)
            metadata['patente'] = 'OTRA55'
            dato.DO_CVALOR = json.dumps(metadata)
            dato.save(update_fields=['DO_CVALOR'])
            with patch.object(views, '_ruta_ticket_permitida', return_value=True):
                respuesta = self.client.post(url_paso, {
                    '_empresa_id': 1, 'paso': ds.PASO_PESAJE_SALIDA,
                })
            self.assertEqual(respuesta.status_code, 400)
            self.assertIn('patente', respuesta.json()['message'].lower())

    @override_settings(QA_PESAJE=True)
    def test_qa_ticket_salida_pdf_ausente_rechaza_con_motivo(self):
        with tempfile.TemporaryDirectory() as carpeta:
            detalle, url_paso = self._preparar_servicio_para_pesaje_salida(self.empresa_1, 'QAPF11')
            ruta = Path(carpeta) / 'COM_SAL_QAPF11_26_10_24_10_00.pdf'
            self._congelar_salida_para_reemplazo(detalle, ruta)
            respuesta = self.client.post(url_paso, {
                '_empresa_id': 1, 'paso': ds.PASO_PESAJE_SALIDA,
            })
            self.assertEqual(respuesta.status_code, 400)
            self.assertIn('PDF', respuesta.json()['message'])

    @override_settings(QA_PESAJE=False)
    def test_produccion_rechaza_historico_y_acepta_com_sal_de_hoy(self):
        with tempfile.TemporaryDirectory() as carpeta:
            detalle, url_paso = self._preparar_servicio_para_pesaje_salida(self.empresa_1, 'QAPD11')
            ruta = Path(carpeta) / 'COM_SAL_QAPD11_26_10_24_10_00.pdf'
            ruta.write_bytes(b'%PDF-1.4')
            with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', carpeta), \
                 patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', carpeta):
                obtener_historico = self.client.get(reverse('ajax_operacion_planta_obtener_ticket_pesaje'), {
                    '_empresa_id': 1, 'citacion_id': detalle.CI_NID_id,
                    'paso_nombre': ds.PASO_PESAJE_SALIDA,
                })
            self.assertEqual(obtener_historico.status_code, 404)
            self.assertFalse(DATO_OPERACION.objects.filter(
                CI_NID=detalle.CI_NID, CAMP_NID__CA_CCODIGO='OP_TICKET_PESAJE_SAL',
            ).exists())
            dato = self._congelar_salida_para_reemplazo(detalle, ruta)
            with patch.object(views, '_ruta_ticket_permitida', return_value=True):
                historico = self.client.post(url_paso, {
                    '_empresa_id': 1, 'paso': ds.PASO_PESAJE_SALIDA,
                })
            self.assertEqual(historico.status_code, 400)
            self.assertIn('de hoy', historico.json()['message'])
            metadata = json.loads(dato.DO_CVALOR)
            ruta_hoy = Path(carpeta) / f'COM_SAL_QAPD11_{timezone.localdate():%y_%m_%d}_10_00.pdf'
            ruta_hoy.write_bytes(b'%PDF-1.4')
            metadata['ruta_real_pdf'] = str(ruta_hoy)
            metadata['nombre_archivo_pdf'] = ruta_hoy.name
            metadata['fecha_hora_ticket'] = timezone.localtime().isoformat()
            dato.DO_CVALOR = json.dumps(metadata)
            dato.save(update_fields=['DO_CVALOR'])
            with patch.object(views, '_ruta_ticket_permitida', return_value=True):
                vigente = self.client.post(url_paso, {
                    '_empresa_id': 1, 'paso': ds.PASO_PESAJE_SALIDA,
                })
            self.assertEqual(vigente.status_code, 200, vigente.content)

    @override_settings(QA_PESAJE=False)
    def test_salida_rechaza_ticket_de_otra_patente_o_fecha(self):
        detalle = self.crear_detalle(patente='DSVC55')
        self.assertEqual(self.activar(detalle).status_code, 200)
        metadata = {
            'patente': 'OTRA55', 'citacion_id': detalle.CI_NID_id,
            'fecha_hora_ticket': timezone.now().isoformat(),
        }
        with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True), patch.object(
            views, '_dato_ticket_pesaje', side_effect=lambda *_: SimpleNamespace(DO_CVALOR=json.dumps(metadata))
        ):
            self.assertFalse(views._ticket_salida_despacho_servicio_valido(detalle.CI_NID))
            metadata['patente'] = detalle.DSD_CPATENTE
            metadata['fecha_hora_ticket'] = (timezone.now() - timedelta(days=1)).isoformat()
            self.assertFalse(views._ticket_salida_despacho_servicio_valido(detalle.CI_NID))
            metadata['fecha_hora_ticket'] = timezone.now().isoformat()
            self.assertTrue(views._ticket_salida_despacho_servicio_valido(detalle.CI_NID))

    def test_superusuario_sin_users_empresa_no_puede_operar(self):
        usuario = get_user_model().objects.create_superuser('ds_sin_empresa', 'sin-empresa@example.com', 'test')
        self.assertFalse(ds.usuario_puede_paso(usuario, 1, ds.PASO_PESAJE_ENTRADA))
        self.assertFalse(ds.usuario_puede_paso(usuario, 2, ds.PASO_CONFIRMAR_SALIDA))

    def test_catalogo_despacho_es_independiente_de_recepcion(self):
        esperados = [
            ('DESPUNTE', 'Despunte'),
            ('MAXIS_INUTILIZADOS', 'Maxis Inutilizados'),
            ('CARTONES', 'Cartones'),
            ('TOLVA_BASURA', 'Tolva de basura'),
            ('INSUMOS_DISPOSICION_FINAL', 'Insumos disposición final'),
            ('RESPEL', 'Respel'),
        ]
        self.assertEqual(list(DESPACHO_SERVICIO_DETALLE.TipoServicio.choices), esperados)
        self.assertEqual(
            list(RECEPCION_SERVICIO_DETALLE.TipoServicio.choices),
            [('GAS', 'Gas'), ('PALLET', 'Pallet'), ('MAXIS', 'Maxis'),
             ('PETROLEO', 'Petróleo'), ('NITROGENO', 'Nitrógeno'),
             ('SIDELIFTER', 'Sidelifter')],
        )
        self.client.force_login(self.plan)
        respuesta = self.client.get(reverse('despacho_servicio_registro'), {'_empresa_id': 1})
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(list(respuesta.context['tipos_servicio']), esperados)
        select = re.search(r'<select name="tipo_servicio"[^>]*>(.*?)</select>', respuesta.content.decode('utf-8'), re.S)
        self.assertIsNotNone(select)
        for codigo, nombre in esperados:
            self.assertIn(f'value="{codigo}"', select.group(1))
            self.assertIn(nombre, select.group(1))
        for codigo in ('GAS', 'PALLET', 'MAXIS', 'PETROLEO', 'NITROGENO'):
            self.assertNotIn(f'value="{codigo}"', select.group(1))
        recepcion = self.client.get(reverse('recepcion_servicio_registro'), {
            '_empresa_id': 1, 'section': 'planificacion',
        })
        self.assertEqual(recepcion.status_code, 200)
        self.assertEqual(
            list(recepcion.context['tipos_servicio']),
            [(codigo, nombre) for codigo, nombre in RECEPCION_SERVICIO_DETALLE.TipoServicio.choices
             if codigo != 'SIDELIFTER'],
        )

    def test_seis_tipos_se_guardan_y_valor_fuera_de_catalogo_se_rechaza(self):
        for indice, (codigo, _) in enumerate(DESPACHO_SERVICIO_DETALLE.TipoServicio.choices):
            respuesta = self.planificar(patente=f'DST{indice}10', tipo=codigo)
            self.assertEqual(respuesta.status_code, 302, respuesta.content)
            self.assertTrue(DESPACHO_SERVICIO_DETALLE.objects.filter(DSD_CTIPO_SERVICIO=codigo).exists())
        cantidad = DESPACHO_SERVICIO_DETALLE.objects.count()
        rechazada = self.planificar(patente='DSTBAD', tipo='GAS')
        self.assertEqual(rechazada.status_code, 400)
        self.assertEqual(DESPACHO_SERVICIO_DETALLE.objects.count(), cantidad)

    def test_presentacion_despacho_conserva_controles_y_empty_state(self):
        self.client.force_login(self.plan)
        respuesta = self.client.get(reverse('despacho_servicio_registro'), {
            '_empresa_id': 1, 'estado': 'ACTIVOS',
        })
        self.assertEqual(respuesta.status_code, 200)
        for texto in ('Servicios · Despacho', 'Despachos de servicio', 'Nueva planificación',
                      'Cliente SAP', 'Filtrar', 'No hay despachos de servicio para el filtro seleccionado.'):
            self.assertContains(respuesta, texto)
        self.assertContains(respuesta, 'servicios-despacho-page')
        self.assertContains(respuesta, 'servicios-despacho-table-scroll')
        self.assertContains(respuesta, 'data-target="#modalDespachoServicio"')
        self.assertContains(respuesta, 'name="estado"')

    def test_archivador_ve_accion_y_archivo_sale_de_pendientes_sin_eliminar(self):
        detalle = self.crear_detalle(patente='DSARCH1')
        citacion = detalle.CI_NID
        url_archivo = reverse('archivar_citacion_forzada', args=[citacion.id])

        sin_permiso = self.client.get(reverse('despacho_servicio_registro'), {
            '_empresa_id': 1, 'estado': 'PENDIENTES',
        })
        self.assertEqual(sin_permiso.status_code, 200)
        self.assertNotContains(sin_permiso, f'href="{url_archivo}"')

        vista, _ = VISTA.objects.get_or_create(
            VI_CCODIGO='ARCHIVAR_CITACION_FORZADA',
            defaults={
                'US_NID': self.admin,
                'VI_CNOMBRE': 'ARCHIVAR_CITACION_FORZADA',
                'VI_BHABILITADO': True,
            },
        )
        perfil = PERFIL_USUARIO.objects.get(US_NID=self.plan).PR_NID
        PERMISO.objects.update_or_create(
            PR_NID=perfil, VI_NID=vista,
            defaults={'US_NID': self.admin, 'PE_BHABILITADO': True},
        )

        autorizado = self.client.get(reverse('despacho_servicio_registro'), {
            '_empresa_id': 1, 'estado': 'PENDIENTES',
        })
        self.assertContains(autorizado, f'href="{url_archivo}"')
        self.assertContains(autorizado, 'Archivar citación')

        archivada = self.client.post(url_archivo, {
            'motivo': 'Servicio cancelado antes del ingreso.',
            'confirmacion': str(citacion.id),
        })
        self.assertEqual(archivada.status_code, 302)
        citacion.refresh_from_db()
        self.assertTrue(citacion.CI_BARCHIVADO)
        self.assertTrue(CITACION_ARCHIVO.objects.filter(
            CI_NID=citacion,
            US_NID=self.plan,
            CAF_CMOTIVO='Servicio cancelado antes del ingreso.',
        ).exists())
        self.assertTrue(DESPACHO_SERVICIO_DETALLE.objects.filter(pk=detalle.pk).exists())
        self.assertTrue(SYSLOGGER.objects.filter(
            LOG_COPERACION='CIT_ARCH_FORZADO', LOG_CADD1=str(citacion.id),
        ).exists())
        self.assertFalse(any(
            fila['detalle'].CI_NID_id == citacion.id
            for fila in ds.listar(1, 'PENDIENTES')
        ))
