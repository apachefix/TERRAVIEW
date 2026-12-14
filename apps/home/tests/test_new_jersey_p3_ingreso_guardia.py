"""Circuito físico P3: datos sintéticos y notificaciones internas en SQLite."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.home import new_jersey_p3 as p3, views
from apps.home.models import (
    CAMION_PATIO, CITACION, DATO_OPERACION, DETALLE_SECUENCIA, ETAPA, ETAPA_LOG, NOTIFICACION,
    OPERACION_PLANTA_LOG, PERFIL, PERFIL_USUARIO, SYSLOGGER, USERS_EMPRESA,
)
from apps.home.tests import test_new_jersey_p3 as fixtures


class CircuitoIngresoP3Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.NewJerseyProceso3Tests.setUpTestData.__func__(cls)

    _crear_operacion_lista_p3 = fixtures.NewJerseyProceso3Tests._crear_operacion_lista_p3
    _iniciar = fixtures.NewJerseyProceso3Tests._iniciar

    def usuario_con_perfil(self, codigo, *, empresa=2, activo=True, asignacion=True):
        usuario = get_user_model().objects.create_user(
            f'actor_p3_{get_user_model().objects.count()}', password='test', is_active=activo,
        )
        perfil, _ = PERFIL.objects.get_or_create(
            PR_CCODIGO=codigo, defaults={'US_NID': self.usuario, 'PR_CNOMBRE': codigo},
        )
        PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil, PE_BHABILITADO=asignacion)
        USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID_id=empresa)
        return usuario

    def setUp(self):
        self.p1, self.p2, self.operacion = self._crear_operacion_lista_p3('65688', 'MDFGD4533')
        for secuencia in (self.secuencia_p1, self.secuencia_p2):
            etapa = ETAPA.objects.create(
                US_NID=self.usuario, EP_NID=self.empresa, ET_CTIPO='OPERACION',
                ET_CCODIGO=f'TEST_CERRADO_{secuencia.id}', ET_CNOMBRE='Proceso terminado', ET_NCANTIDADMAXIMA=1,
            )
            DETALLE_SECUENCIA.objects.create(
                US_NID=self.usuario, EP_NID=self.empresa, SC_NID=secuencia, ET_NID=etapa, SE_NPASO=1,
                SE_BHABILITADO=True, SE_BOBLIGATORIO=True,
            )
        self.citacion = self._iniciar()['citacion']
        self.ar = self.usuario_con_perfil('ASISTENTE_RECEPCION')
        self.guardia = self.usuario_con_perfil('GUARDIA')
        self.porteria = self.usuario_con_perfil('GUARDIA_PORTERIA')
        self.romana = self.usuario_con_perfil('OPERADOR_ROMANA')
        self.guardias_excluidos = [
            self.usuario_con_perfil('GUARDIA', empresa=1),
            self.usuario_con_perfil('GUARDIA', activo=False),
            self.usuario_con_perfil('GUARDIA', asignacion=False),
        ]
        self.porterias_excluidas = [
            self.usuario_con_perfil('GUARDIA_PORTERIA', empresa=1),
            self.usuario_con_perfil('GUARDIA_PORTERIA', activo=False),
            self.usuario_con_perfil('GUARDIA_PORTERIA', asignacion=False),
        ]
        self.datos = {
            '_empresa_id': 2, 'tipo_busqueda': 'patente', 'busqueda': 'SDS45',
            'citacion_id': self.citacion.id, 'patente': 'SDS45',
            'transportista_id': self.transportista.id, 'empresa_transporte': 'TRANSPORTE P3',
            'nombre_conductor': 'Conductor sintético', 'rut_conductor': '12.345.678-5',
            'codigo_pais': '+56', 'telefono_conductor': '912345678',
        }

    def activar(self, usuario, empresa=2):
        self.client.force_login(usuario)
        session = self.client.session
        session['empresa_id'] = empresa
        session.save()

    def confirmar(self):
        self.activar(self.ar)
        return self.client.post(reverse('recepcion_servicio_registro'), self.datos)

    def derivar(self, usuario):
        self.activar(usuario)
        return self.client.post(
            reverse('pla_citacion_enviar_guardia_porteria', args=[self.citacion.id]),
            {'_empresa_id': 2},
        )

    def avisos(self):
        return NOTIFICACION.objects.filter(NOT_CURL__endswith=f'citacion={self.citacion.id}')

    def assert_pesaje_bloqueado(self):
        self.assertFalse(views.citacion_habilitada_operacion(self.citacion))
        self.citacion._operacion_habilitada_precargada = True
        self.assertFalse(views.citacion_habilitada_operacion(self.citacion))
        del self.citacion._operacion_habilitada_precargada
        self.assertFalse(views.usuario_tiene_acciones_operacion_planta(self.romana, 2))
        self.activar(self.romana)
        response = self.client.get(reverse('operacion_planta_citacion', args=[self.citacion.id]))
        self.assertEqual(response.status_code, 302)
        for metodo in ('get', 'post'):
            with self.subTest(metodo=metodo):
                response = getattr(self.client, metodo)(reverse('ajax_operacion_planta_obtener_ticket_pesaje'), {
                    'citacion_id': self.citacion.id, 'paso_codigo': 'Pesaje Entrada',
                    'accion': 'confirmar', '_empresa_id': 2,
                })
                self.assertEqual(response.status_code, 409)
        response = self.client.post(reverse('operacion_planta_guardar_paso', args=[self.citacion.id]), {
            'paso': 'Pesaje Entrada', 'observacion': 'No debe guardarse', '_empresa_id': 2,
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO='Pesaje Entrada',
        ).exists())
        self.assertFalse(DATO_OPERACION.objects.filter(
            CI_NID=self.citacion, CAMP_NID__CA_CCODIGO__icontains='TICKET_PESAJE',
        ).exists())

    def test_recorrido_real_notifica_perfil_correcto_y_no_duplica(self):
        self.assert_pesaje_bloqueado()
        self.assertEqual(self.confirmar().status_code, 302)
        camion = CAMION_PATIO.objects.get(CI_NID=self.citacion)
        self.assertEqual(camion.CPA_CNOMBRE_CONDUCTOR, 'Conductor sintético')
        self.assertEqual(camion.CPA_CPATENTE, 'SDS45')
        self.assertEqual(set(self.avisos().values_list('USER_RECEIVER_ID_id', flat=True)), {self.guardia.id})
        self.assertContains(self.client.get(reverse('recepcion_servicio_registro'), {
            'registrado': camion.id, '_empresa_id': 2,
        }), 'pendiente de autorización de Guardia')
        self.assertEqual(views.obtener_etapa_actual_operacional_citacion(self.citacion), views.NOMBRE_ETAPA_PENDIENTE_GUARDIA)
        self.assertFalse(ETAPA_LOG.objects.filter(CI_NID=self.citacion, ET_NID__ET_CCODIGO=p3.ETAPA_P3_PESAJE_TARA).exists())
        self.assertEqual(self.confirmar().status_code, 302)
        self.assertEqual(self.avisos().count(), 1)
        self.activar(self.guardia)
        self.client.post(reverse('limpiar_notificaciones'))
        self.assertFalse(self.avisos().get(USER_RECEIVER_ID=self.guardia).NOT_BREAD)
        self.assertEqual(views._estado_camion_payload(self.citacion)['responsable_actual'], 'GUARDIA')
        self.assert_pesaje_bloqueado()

        self.activar(self.guardia)
        fila = self.client.get(reverse('pla_listone', args=[self.citacion.PL_NID_id]), {'citacion': self.citacion.id})
        self.assertContains(fila, 'Enviar a Guardia Porter')
        revision = self.client.get(reverse('pla_citacion_revision_asistente', args=[self.citacion.id]))
        self.assertTrue(revision.json()['guardia_puede_enviar_porteria'])
        self.assertFalse(revision.json()['guardia_porteria_puede_autorizar'])
        self.assertEqual(self.derivar(self.guardia).status_code, 200)
        self.assertEqual(self.derivar(self.guardia).status_code, 409)
        self.assertEqual(self.avisos().count(), 2)
        self.assertTrue(self.avisos().get(USER_RECEIVER_ID=self.guardia).NOT_BREAD)
        self.assertFalse(self.avisos().get(USER_RECEIVER_ID=self.porteria).NOT_BREAD)
        views.asegurar_notificaciones_guardia_porteria_pendientes(self.porteria, 2)
        views.asegurar_notificaciones_guardia_porteria_pendientes(self.porteria, 2)
        self.assertEqual(self.avisos().count(), 2)
        self.assertEqual(views._estado_camion_payload(self.citacion)['responsable_actual'], 'GUARDIA PORTERIA')
        self.assertEqual(views.obtener_etapa_actual_operacional_citacion(self.citacion), views.NOMBRE_ETAPA_AUTORIZACION_INGRESO_PLANTA)
        self.assertFalse(ETAPA_LOG.objects.filter(CI_NID=self.citacion, ET_NID__ET_CCODIGO=p3.ETAPA_P3_PESAJE_TARA).exists())
        self.assert_pesaje_bloqueado()

        self.activar(self.porteria)
        revision = self.client.get(reverse('pla_citacion_revision_asistente', args=[self.citacion.id]))
        self.assertFalse(revision.json()['guardia_puede_enviar_porteria'])
        self.assertTrue(revision.json()['guardia_porteria_puede_autorizar'])
        self.assertEqual(self.derivar(self.porteria).status_code, 200)
        self.assertEqual(self.derivar(self.porteria).status_code, 409)
        self.assertEqual(self.avisos().count(), 2)
        self.assertFalse(self.avisos().filter(NOT_BREAD=False).exists())
        self.assertTrue(views.citacion_habilitada_operacion(self.citacion))
        self.assertEqual(ETAPA_LOG.objects.filter(
            CI_NID=self.citacion, ET_NID__ET_CCODIGO=p3.ETAPA_P3_PESAJE_TARA, EL_FFECHAFIN=None,
        ).count(), 1)
        self.assertEqual(views.obtener_etapa_actual_operacional_citacion(self.citacion), 'Pesaje tara camión')
        self.activar(self.romana)
        response = self.client.get(reverse('operacion_planta_citacion', args=[self.citacion.id]))
        self.assertContains(response, 'Pesaje tara camión')
        self.assertTrue(views.usuario_tiene_acciones_operacion_planta(self.romana, 2))
        request = RequestFactory().get('/', {'_empresa_id': 2})
        request.user, request.session = self.romana, {'empresa_id': 2}
        self.assertIsNone(views._validar_operacion_planta_ticket_request(request, self.citacion.id, 'Pesaje Entrada')[2])
        for evento in ('APRUEBA_AR', 'ENVIA_GUARDIA_PORTERIA', 'AUTORIZA_INGRESO_PLANTA'):
            self.assertEqual(SYSLOGGER.objects.filter(LOG_CADD1=str(self.citacion.id), LOG_COPERACION=evento).count(), 1)

    def test_permisos_y_orden_no_se_suplantan_por_post(self):
        for actor in (self.guardia, self.porteria, self.romana):
            self.activar(actor)
            response = self.client.post(reverse('recepcion_servicio_registro'), {
                **self.datos, 'perfil': 'ASISTENTE_RECEPCION',
            })
            self.assertEqual(response.status_code, 403)
        for actor in (self.ar, self.romana):
            self.assertEqual(self.derivar(actor).status_code, 403)
        self.assertEqual(self.derivar(self.guardia).status_code, 409)
        self.assertEqual(self.derivar(self.porteria).status_code, 409)
        self.assertEqual(self.confirmar().status_code, 302)
        self.assertEqual(self.derivar(self.porteria).status_code, 409)
        self.assertEqual(self.derivar(self.guardias_excluidos[2]).status_code, 403)
        self.assertEqual(self.derivar(self.guardias_excluidos[0]).status_code, 400)
        self.assertEqual(self.avisos().count(), 1)
        self.assert_pesaje_bloqueado()

    def test_resuelve_avisos_solo_del_perfil_de_la_etapa(self):
        segundo_guardia = self.usuario_con_perfil('GUARDIA')
        segunda_porteria = self.usuario_con_perfil('GUARDIA_PORTERIA')
        self.confirmar()
        self.assertEqual(set(self.avisos().values_list('USER_RECEIVER_ID_id', flat=True)), {
            self.guardia.id, segundo_guardia.id,
        })
        aviso_ajeno = NOTIFICACION.objects.create(
            USER_SENDER_ID=self.ar, USER_RECEIVER_ID=self.ar, EP_NID=self.empresa,
            NOT_CURL=f'/pla_listone/{self.citacion.PL_NID_id}?citacion={self.citacion.id}',
            NOT_CCONTENIDO=views.contenido_notificacion_ingreso_planta(self.citacion, 'SDS45'),
        )
        self.assertEqual(self.derivar(self.guardia).status_code, 200)
        self.assertEqual(set(self.avisos().exclude(pk=aviso_ajeno.pk).filter(NOT_BREAD=False).values_list('USER_RECEIVER_ID_id', flat=True)), {
            self.porteria.id, segunda_porteria.id,
        })
        self.assertEqual(self.derivar(self.porteria).status_code, 200)
        self.assertEqual(self.avisos().count(), 5)
        self.assertFalse(self.avisos().exclude(pk=aviso_ajeno.pk).filter(NOT_BREAD=False).exists())
        aviso_ajeno.refresh_from_db()
        self.assertFalse(aviso_ajeno.NOT_BREAD)

    def test_solo_nombre_de_usuario_no_concede_perfil(self):
        self.assertEqual(self.confirmar().status_code, 302)
        impostor = get_user_model().objects.create_user('Guardia', password='test')
        USERS_EMPRESA.objects.create(US_NID=impostor, EP_NID=self.empresa)
        self.assertEqual(self.derivar(impostor).status_code, 403)
        self.activar(impostor)
        revision = self.client.get(reverse('pla_citacion_revision_asistente', args=[self.citacion.id]))
        self.assertFalse(revision.json()['guardia_puede_enviar_porteria'])
        porteria_falsa = get_user_model().objects.create_user('Guardia_Porteria', password='test')
        USERS_EMPRESA.objects.create(US_NID=porteria_falsa, EP_NID=self.empresa)
        self.assertEqual(self.derivar(self.guardia).status_code, 200)
        views.asegurar_notificaciones_guardia_porteria_pendientes(porteria_falsa, 2)
        self.assertFalse(self.avisos().filter(USER_RECEIVER_ID=porteria_falsa).exists())
        self.assertEqual(self.derivar(porteria_falsa).status_code, 403)
        self.assertEqual(self.avisos().count(), 2)

    def test_error_de_notificacion_revierte_registro_y_no_deja_pesaje(self):
        with patch.object(views, 'crear_notificacion_interna', side_effect=RuntimeError('Aviso no guardado')):
            with self.assertRaisesMessage(RuntimeError, 'Aviso no guardado'):
                self.confirmar()
        self.assertFalse(CAMION_PATIO.objects.filter(CI_NID=self.citacion).exists())
        self.assertFalse(self.avisos().exists())
        self.citacion.refresh_from_db()
        self.assertEqual(self.citacion.CI_CESTADO, p3.ESTADO_CITACION_P3_PENDIENTE)

    def test_error_al_activar_tara_revierte_autorizacion(self):
        self.confirmar()
        self.derivar(self.guardia)
        with patch.object(p3, 'activar_pesaje_tara_p3', side_effect=ValueError('Secuencia inválida')):
            self.assertEqual(self.derivar(self.porteria).status_code, 500)
        self.assertFalse(SYSLOGGER.objects.filter(LOG_CADD1=str(self.citacion.id), LOG_COPERACION='AUTORIZA_INGRESO_PLANTA').exists())
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO='Habilitar Operacion Planta').exists())
        self.assertFalse(self.avisos().get(USER_RECEIVER_ID=self.porteria).NOT_BREAD)
        self.assert_pesaje_bloqueado()

    def test_no_basta_abrir_etapa_tara_sin_autorizacion(self):
        self.confirmar()
        with self.assertRaisesMessage(ValueError, 'Guardia Portería'):
            p3.activar_pesaje_tara_p3(self.citacion, self.ar)
        ETAPA_LOG.objects.create(
            CI_NID=self.citacion, SC_NID=self.citacion.SC_NID, EP_NID=self.empresa,
            ET_NID=self.etapas_revision_p3[1],
        )
        self.assert_pesaje_bloqueado()

    def test_no_admite_otras_secuencias_y_no_altera_p1_p2(self):
        self.citacion.SC_NID = self.secuencia_p1
        self.citacion.save(update_fields=['SC_NID'])
        with self.assertRaisesMessage(ValueError, 'secuencia'):
            p3.confirmar_camion_p3(self.citacion.id, 'SDS45', self.ar)
        self.p1.refresh_from_db()
        self.p2.refresh_from_db()
        self.assertEqual((self.p1.CI_CESTADO, self.p2.CI_CESTADO), ('TERMINADO', 'TERMINADO'))
