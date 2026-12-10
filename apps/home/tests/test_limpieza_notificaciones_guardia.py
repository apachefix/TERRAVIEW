from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CITACION, DETALLE_SECUENCIA, EMPRESA, ETAPA_LOG, NOTIFICACION,
    PERFIL, PERFIL_USUARIO, PLANIFICACION, SECUENCIA, SYSLOGGER, USERS_EMPRESA,
)
from apps.home.tests import test_avance_terramar_lock as etapa1


class LimpiezaNotificacionesGuardiaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        etapa1.AvanceTerramarPostFunctionalTests.setUpTestData.__func__(cls)
        USERS_EMPRESA.objects.create(US_NID=cls.usuario, EP_NID=cls.empresa)
        for usuario, codigo in (
            (cls.usuario, 'ASISTENTE_BODEGA'),
            (cls.guardia, 'GUARDIA'),
            (cls.guardia_porteria, 'GUARDIA_PORTERIA'),
        ):
            perfil = PERFIL.objects.create(
                US_NID=cls.usuario, PR_CCODIGO=codigo, PR_CNOMBRE=codigo,
                PR_BHABILITADO=True,
            )
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil)

        plan_despacho = PLANIFICACION.objects.create(
            US_NID=cls.usuario, EP_NID=cls.empresa,
            CAL_NID=cls.planificacion.CAL_NID,
            PL_CTIPOCUPO='DESPACHO', PL_NCANTIDADCUPOS=1,
        )
        secuencia_despacho = SECUENCIA.objects.create(
            US_NID=cls.usuario, EP_NID=cls.empresa, SE_CTIPO='DESPACHO',
            SE_CCODIGO='DESPACHO_TERRAMAR', SE_CNOMBRE='Despacho Terramar',
            SE_BHABILITADO=True,
        )
        for paso, etapa in (
            (3, cls.etapa_bodega), (4, cls.etapa_guardia),
            (5, cls.etapa_guardia_porteria),
        ):
            DETALLE_SECUENCIA.objects.create(
                US_NID=cls.usuario, EP_NID=cls.empresa,
                SC_NID=secuencia_despacho, ET_NID=etapa,
                SE_NPASO=paso, SE_BHABILITADO=True,
            )
        cls.despacho = CITACION.objects.create(
            US_NID=cls.usuario, EP_NID=cls.empresa,
            PL_NID=plan_despacho, SC_NID=secuencia_despacho,
            CI_FFECHACITACION=timezone.now(), CI_NCUPO=1,
            CI_CTIPO='DESPACHO', CI_CESTADO='EN PROCESO',
        )
        ETAPA_LOG.objects.create(
            CI_NID=cls.despacho, EP_NID=cls.empresa,
            SC_NID=secuencia_despacho, ET_NID=cls.etapa_bodega,
            EL_FFECHAINICIO=timezone.now(), US_INICIO_ID=cls.usuario,
        )
        cls.otra_empresa = EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL='ACEITES SBH', EP_CRUT='2-7',
            EP_CBASEDATOS='sbh_test', EP_CUSUARIOSBD='test', EP_CPORT='5432',
        )
        USERS_EMPRESA.objects.create(US_NID=cls.guardia, EP_NID=cls.otra_empresa)
        cls.otro_guardia = get_user_model().objects.create_user('otro_guardia_campana')
        USERS_EMPRESA.objects.create(US_NID=cls.otro_guardia, EP_NID=cls.empresa)

    def enviar_bodega(self, citacion):
        self.client.force_login(self.usuario)
        clave = 'solicitud_ingreso_carga' if citacion.CI_CTIPO == 'DESPACHO' else 'solicitud_ingreso_descarga'
        with patch('apps.home.views.obtener_valores_ingreso_camion', return_value={'patente': 'ABCD12'}):
            respuesta = self.client.post(
                reverse('pla_citacion_estanque_avanzar', args=[citacion.id]),
                {clave: '1', '_empresa_id': self.empresa.id},
            )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        return NOTIFICACION.objects.get(
            USER_RECEIVER_ID=self.guardia,
            NOT_CURL=f'/pla_listone/{citacion.PL_NID_id}?citacion={citacion.id}',
        )

    def enviar_ambas(self):
        return [(citacion, self.enviar_bodega(citacion)) for citacion in (self.citacion, self.despacho)]

    def limpiar(self, usuario=None, empresa=None):
        self.client.force_login(usuario or self.guardia)
        respuesta = self.client.post(
            reverse('limpiar_notificaciones'),
            {'_empresa_id': (empresa or self.empresa).id},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        return respuesta.json()['cantidad']

    def crear_comun(self, *, usuario=None, empresa=None, url='/aviso-comun/'):
        return NOTIFICACION.objects.create(
            USER_SENDER_ID=self.usuario, USER_RECEIVER_ID=usuario or self.guardia,
            EP_NID=empresa or self.empresa,
            NOT_CCONTENIDO='El camion debe ingresar a planta.', NOT_CURL=url,
        )

    @skipUnless(connection.vendor == 'postgresql', 'La consulta de campana usa SQL PostgreSQL')
    def test_limpieza_conserva_despacho_y_recepcion_y_no_depende_del_texto(self):
        casos = self.enviar_ambas()
        NOTIFICACION.objects.filter(pk=casos[0][1].pk).update(NOT_CCONTENIDO='Texto traducido')
        comun = self.crear_comun()

        self.assertEqual(self.limpiar(), 1)
        self.assertEqual(self.limpiar(), 0)
        comun.refresh_from_db()
        self.assertTrue(comun.NOT_BREAD)
        visibles = {fila[0] for fila in views.get_notificaciones(self.guardia.id, self.empresa.id)}
        for citacion, aviso in casos:
            with self.subTest(tipo=citacion.CI_CTIPO):
                aviso.refresh_from_db()
                self.assertFalse(aviso.NOT_BREAD)
                self.assertIsNone(aviso.NOT_FFECHALEIDO)
                self.assertIn(aviso.pk, visibles)
                self.assertTrue(ETAPA_LOG.objects.filter(
                    CI_NID=citacion, EL_FFECHAFIN=None,
                    EL_CACCION='ENVIA_BODEGA_GUARDIA',
                ).exists())

    @skipUnless(connection.vendor == 'postgresql', 'La consulta de campana usa SQL PostgreSQL')
    def test_derivacion_existente_resuelve_guardia_y_notifica_porteria_sin_duplicar(self):
        for citacion, aviso in self.enviar_ambas():
            with self.subTest(tipo=citacion.CI_CTIPO):
                self.assertEqual(self.limpiar(), 0)
                self.client.force_login(self.guardia)
                endpoint = reverse('pla_citacion_enviar_guardia_porteria', args=[citacion.id])
                with patch('apps.home.views.obtener_valores_ingreso_camion', return_value={'patente': 'ABCD12'}):
                    respuesta = self.client.post(endpoint, {'_empresa_id': self.empresa.id})
                    repetida = self.client.post(endpoint, {'_empresa_id': self.empresa.id})
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                self.assertEqual(repetida.status_code, 409, repetida.content)
                aviso.refresh_from_db()
                self.assertTrue(aviso.NOT_BREAD)
                self.assertIsNotNone(aviso.NOT_FFECHALEIDO)
                self.assertNotIn(aviso.pk, {
                    fila[0] for fila in views.get_notificaciones(self.guardia.id, self.empresa.id)
                })
                porteria = NOTIFICACION.objects.get(
                    USER_RECEIVER_ID=self.guardia_porteria, NOT_CURL=aviso.NOT_CURL,
                )
                self.assertFalse(porteria.NOT_BREAD)
                self.assertIn(porteria.pk, {
                    fila[0] for fila in views.get_notificaciones(self.guardia_porteria.id, self.empresa.id)
                })
                self.assertEqual(self.limpiar(), 0)

    def test_aviso_residual_de_tarea_derivada_se_limpia(self):
        for citacion, _ in self.enviar_ambas():
            SYSLOGGER.objects.create(
                US_NID=self.guardia, EP_NID=self.empresa,
                LOG_COPERACION='ENVIA_GUARDIA_PORTERIA', LOG_CADD1=str(citacion.pk),
            )
        self.assertEqual(self.limpiar(), 2)

    def test_ingreso_ya_autorizado_se_limpia(self):
        for citacion, _ in self.enviar_ambas():
            SYSLOGGER.objects.create(
                US_NID=self.guardia_porteria, EP_NID=self.empresa,
                LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(citacion.pk),
            )
        self.assertEqual(self.limpiar(), 2)

    def test_etapa_cerrada_no_se_protege_por_evento_historico(self):
        casos = self.enviar_ambas()
        ETAPA_LOG.objects.filter(CI_NID__in=[c for c, _ in casos]).update(EL_FFECHAFIN=timezone.now())
        self.assertEqual(self.limpiar(), 2)

    def test_otra_accion_abierta_no_se_protege_por_evento_historico(self):
        casos = self.enviar_ambas()
        ETAPA_LOG.objects.filter(CI_NID__in=[c for c, _ in casos], EL_FFECHAFIN=None).update(
            EL_CACCION='DEVUELVE_GUARDIA',
        )
        self.assertEqual(self.limpiar(), 2)

    def test_sin_evento_de_envio_no_basta_la_etapa_abierta(self):
        self.enviar_ambas()
        SYSLOGGER.objects.filter(LOG_COPERACION='ENVIA_BOD_GUARDIA').delete()
        self.assertEqual(self.limpiar(), 2)

    def test_citaciones_terminadas_se_limpian(self):
        casos = self.enviar_ambas()
        CITACION.objects.filter(pk__in=[c.pk for c, _ in casos]).update(CI_CESTADO='TERMINADO')
        self.assertEqual(self.limpiar(), 2)

    def test_citaciones_archivadas_se_limpian(self):
        casos = self.enviar_ambas()
        CITACION.objects.filter(pk__in=[c.pk for c, _ in casos]).update(CI_BARCHIVADO=True)
        self.assertEqual(self.limpiar(), 2)

    def test_citaciones_deshabilitadas_se_limpian(self):
        casos = self.enviar_ambas()
        CITACION.objects.filter(pk__in=[c.pk for c, _ in casos]).update(CI_BHABILITADO=False)
        self.assertEqual(self.limpiar(), 2)

    def test_relacion_exige_planificacion_citacion_y_evento_correctos(self):
        casos = self.enviar_ambas()
        for citacion, aviso in casos:
            self.crear_comun(url=f'/pla_listone/999999?citacion={citacion.pk}')
            self.crear_comun(url=aviso.NOT_CURL + '&evento=asistente_bodega')
            self.crear_comun(url=aviso.NOT_CURL + '&citacion=999999')
            self.crear_comun(url=aviso.NOT_CURL + '&_empresa_id=2')
        self.assertEqual(self.limpiar(), 8)
        self.assertEqual(NOTIFICACION.objects.filter(NOT_BREAD=False).count(), 2)

    def test_limpieza_aisla_usuario_y_empresa_y_no_toca_deshabilitados(self):
        self.enviar_ambas()
        otro_usuario = self.crear_comun(usuario=self.otro_guardia)
        otra_empresa = self.crear_comun(empresa=self.otra_empresa)
        deshabilitado = self.crear_comun()
        deshabilitado.NOT_BHABILITADO = False
        deshabilitado.save(update_fields=['NOT_BHABILITADO'])
        self.assertEqual(self.limpiar(), 0)
        for aviso in (otro_usuario, otra_empresa, deshabilitado):
            aviso.refresh_from_db()
            self.assertFalse(aviso.NOT_BREAD)
        self.assertEqual(self.limpiar(usuario=self.otro_guardia), 1)
        self.assertEqual(self.limpiar(empresa=self.otra_empresa), 1)

    def test_eventos_de_otra_empresa_no_resuelven_los_pendientes(self):
        for citacion, _ in self.enviar_ambas():
            SYSLOGGER.objects.create(
                US_NID=self.guardia, EP_NID=self.otra_empresa,
                LOG_COPERACION='ENVIA_GUARDIA_PORTERIA', LOG_CADD1=str(citacion.pk),
            )
        self.assertEqual(self.limpiar(), 0)

    def test_aviso_para_porteria_conserva_limpieza_habitual(self):
        _, aviso = self.enviar_ambas()[0]
        porteria = self.crear_comun(usuario=self.guardia_porteria, url=aviso.NOT_CURL)
        self.assertEqual(self.limpiar(usuario=self.guardia_porteria), 1)
        porteria.refresh_from_db()
        self.assertTrue(porteria.NOT_BREAD)

    def test_avisos_que_llegan_durante_limpieza_quedan_sin_leer(self):
        self.crear_comun()
        nuevos = []
        original = views._avisos_ingreso_guardia_pendientes

        def llegada_concurrente(*args):
            nuevos.append(self.crear_comun())
            return original(*args)

        with patch('apps.home.views._avisos_ingreso_guardia_pendientes', side_effect=llegada_concurrente):
            self.assertEqual(self.limpiar(), 1)
        nuevos[0].refresh_from_db()
        self.assertFalse(nuevos[0].NOT_BREAD)

    @skipUnless(connection.vendor == 'postgresql', 'EXPLAIN del script requiere PostgreSQL')
    def test_sql_preparado_compila_sin_ejecutar_recuperacion(self):
        carpeta = Path(__file__).resolve().parents[3] / 'docs' / 'sql'
        diagnostico = (carpeta / 'diagnostico_campana_guardia_20261207.sql').read_text(encoding='utf-8')
        recuperacion = (carpeta / 'recuperacion_campana_guardia_20261207.sql').read_text(encoding='utf-8')
        update = recuperacion[recuperacion.index('WITH objetivos'):].rsplit('COMMIT;', 1)[0]
        with connection.cursor() as cursor:
            # EXPLAIN sin ANALYZE valida nombres y SQL sin ejecutar el UPDATE.
            cursor.execute('EXPLAIN ' + diagnostico)
            self.assertTrue(cursor.fetchall())
            cursor.execute('EXPLAIN ' + update)
            self.assertIn('Update on', cursor.fetchone()[0])
