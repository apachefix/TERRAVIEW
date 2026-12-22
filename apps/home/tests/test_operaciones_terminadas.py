import json
import uuid
from datetime import time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMION_PATIO, CITACION, CITACION_DOCUMENTO, CITACION_DETALLE_OPERACIONAL, DETALLE_SECUENCIA, EMPRESA, ETAPA,
    INGRESO_SAP_SBH,
    OPERACION_PLANTA_LOG, PERFIL, PERFIL_USUARIO, PLANIFICACION, SECUENCIA,
    SYSLOGGER, USERS_EMPRESA,
)


class OperacionesTerminadasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.operador = User.objects.create_user('Operador_historial', password='test')
        cls.guardia = User.objects.create_user('Guardia_Porteria_historial', password='test')
        cls.solo_terramar = User.objects.create_user('Operador_solo_terramar', password='test')
        cls.asistente_despacho = User.objects.create_user('Asistente_Despacho_listado', password='test')
        cls.asistente_despacho_plan = User.objects.create_user(
            'Plan_Asistente_Despacho_listado', password='test',
        )
        cls.terramar = cls.empresa(1, 'TERRAMAR CHILE')
        cls.sbh = cls.empresa(2, 'ACEITES SBH')
        for empresa in (cls.terramar, cls.sbh):
            USERS_EMPRESA.objects.create(US_NID=cls.operador, EP_NID=empresa)
            USERS_EMPRESA.objects.create(US_NID=cls.guardia, EP_NID=empresa)
            USERS_EMPRESA.objects.create(US_NID=cls.asistente_despacho, EP_NID=empresa)
            USERS_EMPRESA.objects.create(US_NID=cls.asistente_despacho_plan, EP_NID=empresa)
        USERS_EMPRESA.objects.create(US_NID=cls.solo_terramar, EP_NID=cls.terramar)
        for usuario in (cls.operador, cls.solo_terramar):
            perfil = PERFIL.objects.create(
                US_NID=usuario, PR_CCODIGO=f'OPERADOR_ROMANA_{usuario.id}',
                PR_CNOMBRE='OPERADOR ROMANA',
            )
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil)
        perfil_guardia = PERFIL.objects.create(
            US_NID=cls.guardia, PR_CCODIGO='GUARDIA_PORTERIA_HIST',
            PR_CNOMBRE='GUARDIA PORTERIA',
        )
        PERFIL_USUARIO.objects.create(US_NID=cls.guardia, PR_NID=perfil_guardia)
        perfil_despacho = PERFIL.objects.create(
            US_NID=cls.asistente_despacho,
            PR_CCODIGO='ASISTENTE_DESPACHO',
            PR_CNOMBRE='ASISTENTE DESPACHO',
        )
        PERFIL_USUARIO.objects.create(US_NID=cls.asistente_despacho, PR_NID=perfil_despacho)
        PERFIL_USUARIO.objects.create(US_NID=cls.asistente_despacho_plan, PR_NID=perfil_despacho)
        perfil_plan = PERFIL.objects.create(
            US_NID=cls.asistente_despacho_plan,
            PR_CCODIGO='PLAN',
            PR_CNOMBRE='PLANIFICADOR',
        )
        PERFIL_USUARIO.objects.create(US_NID=cls.asistente_despacho_plan, PR_NID=perfil_plan)
        cls.citaciones = {}
        for empresa in (cls.terramar, cls.sbh):
            calendario = CALENDARIO.objects.create(
                US_NID=cls.operador, EP_NID=empresa, CA_CNOMBRE=f'Historial {empresa.id}',
                CA_FHORA_APERTURA=time(8), CA_FHORA_CIERRE=time(18),
                CA_NDIA=5, CA_NMES=8, CA_NANO=2026, CA_NCANTIDADCUPOS=20,
            )
            for tipo in ('RECEPCION', 'DESPACHO'):
                plan = PLANIFICACION.objects.create(
                    US_NID=cls.operador, EP_NID=empresa, CAL_NID=calendario,
                    PL_CTIPOCUPO=tipo, PL_FFECHAINICIO=timezone.now(), PL_NCANTIDADCUPOS=20,
                )
                codigo = 'RECEPCION_TERRAMAR' if tipo == 'RECEPCION' and empresa.id == 1 else (
                    'RECEPCION_ESTANQUE_SBH' if tipo == 'RECEPCION' else 'EST_SBH_CLIENTE'
                )
                secuencia = SECUENCIA.objects.create(
                    US_NID=cls.operador, EP_NID=empresa, SE_CTIPO=tipo,
                    SE_CCODIGO=codigo, SE_CNOMBRE=codigo, SE_BHABILITADO=True,
                )
                etapa = ETAPA.objects.create(
                    US_NID=cls.operador, EP_NID=empresa, ET_CTIPO='OPERACION',
                    ET_CCODIGO=f'OP_{empresa.id}_{tipo}', ET_CNOMBRE='Operacion Planta',
                    ET_NCANTIDADMAXIMA=20, ET_BHABILITADO=True,
                )
                DETALLE_SECUENCIA.objects.create(
                    US_NID=cls.operador, EP_NID=empresa, SC_NID=secuencia,
                    ET_NID=etapa, SE_NPASO=1, SE_BHABILITADO=True, SE_BOBLIGATORIO=True,
                )
                activa = cls.crear_citacion(empresa, plan, secuencia, tipo, 1)
                terminada = cls.crear_citacion(empresa, plan, secuencia, tipo, 2)
                cls.habilitar(activa)
                cls.habilitar(terminada)
                cls.confirmar(terminada, timezone.now() - timedelta(minutes=empresa.id * 10))
                cls.citaciones[(empresa.id, tipo, 'activa')] = activa
                cls.citaciones[(empresa.id, tipo, 'terminada')] = terminada
        base = cls.citaciones[(1, 'RECEPCION', 'activa')]
        cls.intermedia = cls.crear_citacion(cls.terramar, base.PL_NID, base.SC_NID, 'RECEPCION', 3)
        cls.habilitar(cls.intermedia)
        for paso in ('Pesaje Salida', 'Autorizar Salida'):
            cls.log(cls.intermedia, paso, cls.operador)
        cls.antigua = cls.crear_citacion(cls.terramar, base.PL_NID, base.SC_NID, 'RECEPCION', 4)
        cls.habilitar(cls.antigua)
        cls.confirmar(cls.antigua, timezone.now() - timedelta(days=2))

        plan_despacho = cls.citaciones[(1, 'DESPACHO', 'activa')].PL_NID
        secuencia_despacho_terramar = SECUENCIA.objects.create(
            US_NID=cls.operador, EP_NID=cls.terramar, SE_CTIPO='DESPACHO',
            SE_CCODIGO='DESPACHO_TERRAMAR', SE_CNOMBRE='Despacho Terramar',
            SE_BHABILITADO=True,
        )
        etapa_despacho_terramar = ETAPA.objects.create(
            US_NID=cls.operador, EP_NID=cls.terramar, ET_CTIPO='OPERACION',
            ET_CCODIGO='OP_DESPACHO_TERRAMAR_LISTADO',
            ET_CNOMBRE='Operacion Despacho Terramar',
            ET_NCANTIDADMAXIMA=20, ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=cls.operador, EP_NID=cls.terramar,
            SC_NID=secuencia_despacho_terramar, ET_NID=etapa_despacho_terramar,
            SE_NPASO=1, SE_BHABILITADO=True, SE_BOBLIGATORIO=True,
        )
        cls.despachos_terramar = []
        for cupo, citacion_id in enumerate((38831, 38808, 38798), start=10):
            citacion = cls.crear_citacion(
                cls.terramar, plan_despacho, secuencia_despacho_terramar,
                'DESPACHO', cupo, citacion_id=citacion_id,
            )
            cls.habilitar(citacion)
            cls.despachos_terramar.append(citacion)
        for paso in (
            'Pesaje Entrada', 'Ciclo Carga', 'Pesaje Salida',
            'Documentación',
        ):
            cls.log(cls.despachos_terramar[0], paso, cls.operador)

        plan_recepcion = cls.citaciones[(1, 'RECEPCION', 'activa')].PL_NID
        secuencia_recepcion_externa = SECUENCIA.objects.create(
            US_NID=cls.operador, EP_NID=cls.terramar, SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_TERRAMAR_BODEGA_EXTERNA',
            SE_CNOMBRE='Recepcion Terramar Bodega Externa', SE_BHABILITADO=True,
        )
        etapa_recepcion_externa = ETAPA.objects.create(
            US_NID=cls.operador, EP_NID=cls.terramar, ET_CTIPO='OPERACION',
            ET_CCODIGO='OP_RECEPCION_TERRAMAR_EXTERNA_LISTADO',
            ET_CNOMBRE='Operacion Recepcion Terramar Externa',
            ET_NCANTIDADMAXIMA=20, ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=cls.operador, EP_NID=cls.terramar,
            SC_NID=secuencia_recepcion_externa, ET_NID=etapa_recepcion_externa,
            SE_NPASO=1, SE_BHABILITADO=True, SE_BOBLIGATORIO=True,
        )
        cls.recepcion_autorizar = cls.crear_citacion(
            cls.terramar, plan_recepcion, secuencia_recepcion_externa,
            'RECEPCION', 20,
        )
        cls.habilitar(cls.recepcion_autorizar)
        for paso in (
            'Pesaje Entrada', 'Ciclo Descarga', 'Pesaje Salida',
            'Documentación',
        ):
            cls.log(cls.recepcion_autorizar, paso, cls.operador)

    @classmethod
    def empresa(cls, pk, nombre):
        return EMPRESA.objects.create(
            id=pk, EP_CRAZONSOCIAL=nombre, EP_CRUT=f'{pk}-9',
            EP_CBASEDATOS='test', EP_CUSUARIOSBD='test', EP_CPORT='5432',
        )

    @classmethod
    def crear_citacion(
        cls, empresa, plan, secuencia, tipo, cupo, citacion_id=None,
    ):
        return CITACION.objects.create(
            id=citacion_id,
            US_NID=cls.operador, EP_NID=empresa, PL_NID=plan, SC_NID=secuencia,
            CI_FFECHAREGISTRO=timezone.now(), CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=cupo, CI_CTIPO=tipo, CI_CESTADO='EN PROCESO',
            CI_CNUMERODOCUMENTO=f'DOC-{empresa.id}-{tipo}-{cupo}',
        )

    @classmethod
    def log(cls, citacion, paso, usuario, fecha=None):
        return OPERACION_PLANTA_LOG.objects.create(
            US_NID=usuario, EP_NID=citacion.EP_NID, PL_NID=citacion.PL_NID,
            CI_NID=citacion, OPL_CPASO=paso, OPL_CPERFIL_RESPONSABLE='TEST',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            OPL_FFECHAREGISTRO=fecha or timezone.now(),
        )

    @classmethod
    def habilitar(cls, citacion):
        cls.log(citacion, 'Habilitar Operacion Planta', cls.operador)
        SYSLOGGER.objects.create(
            US_NID=cls.guardia, EP_NID=citacion.EP_NID,
            LOG_FFECHAREGISTRO=timezone.now(), LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(citacion.id),
        )

    @classmethod
    def confirmar(cls, citacion, fecha):
        return cls.log(citacion, 'Confirmar Salida', cls.guardia, fecha)

    def url(self, empresa, tipo, terminadas=False):
        contexto = 'operacion_planta_terminadas' if terminadas else 'operacion_planta'
        return f"{reverse('cit_listall_recepciones')}?contexto={contexto}&tipo={tipo}&empresa_id={empresa.id}&_empresa_id={empresa.id}"

    @staticmethod
    def ids(response):
        return [obj.id for obj in response.context['object_list']]

    def test_activa_excluye_confirmadas_y_no_mueve_intermedias(self):
        self.client.force_login(self.operador)
        response = self.client.get(self.url(self.terramar, 'RECEPCION'))
        ids = self.ids(response)
        self.assertIn(self.citaciones[(1, 'RECEPCION', 'activa')].id, ids)
        self.assertIn(self.intermedia.id, ids)
        self.assertNotIn(self.citaciones[(1, 'RECEPCION', 'terminada')].id, ids)

    def test_asistente_despacho_ve_ep2_aunque_etapa_sea_de_otro_perfil(self):
        citacion = self.citaciones[(2, 'DESPACHO', 'activa')]
        self.client.force_login(self.asistente_despacho)
        response = self.client.get(self.url(self.sbh, 'DESPACHO'))
        self.assertEqual(response.status_code, 200)
        self.assertIn(citacion.id, self.ids(response))
        fila = next(item for item in response.context['object_list'] if item.id == citacion.id)
        self.assertEqual(fila.nombre_paso_activo, 'Pesaje Entrada')
        self.assertFalse(fila.paso_activo_usuario)

        detalle = self.client.get(
            f"{reverse('operacion_planta_citacion', args=[citacion.id])}?empresa_id=2&_empresa_id=2"
        )
        self.assertEqual(detalle.status_code, 200)
        pesaje = next(
            paso for paso in detalle.context['pasos']
            if paso['nombre'] == 'Pesaje Entrada'
        )
        self.assertFalse(pesaje['puede_editar'])

    def test_asistente_despacho_terramar_ve_despachos_activos_y_solo_su_paso_es_rojo(self):
        self.client.force_login(self.asistente_despacho)
        response = self.client.get(self.url(self.terramar, 'DESPACHO'))

        self.assertEqual(response.status_code, 200)
        filas = {item.id: item for item in response.context['object_list']}
        self.assertTrue({38831, 38808, 38798}.issubset(filas))
        self.assertFalse(views.es_citacion_recepcion_terramar(filas[38831]))
        self.assertEqual(filas[38831].nombre_paso_activo, 'Documentación')
        self.assertTrue(filas[38831].requiere_accion_usuario)
        self.assertFalse(filas[38808].requiere_accion_usuario)
        self.assertFalse(filas[38798].requiere_accion_usuario)

        detalle = self.client.get(
            f"{reverse('operacion_planta_citacion', args=[38808])}?_empresa_id=1"
        )
        self.assertEqual(detalle.status_code, 200)
        pesaje = next(
            paso for paso in detalle.context['pasos']
            if paso['nombre'] == 'Pesaje Entrada'
        )
        self.assertFalse(pesaje['puede_editar'])

    def test_plan_mas_asistente_despacho_conserva_union_de_visibilidad(self):
        self.client.force_login(self.asistente_despacho_plan)
        response = self.client.get(self.url(self.terramar, 'DESPACHO'))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            {38831, 38808, 38798}.issubset(set(self.ids(response)))
        )

    def test_recepcion_terramar_autorizar_salida_no_se_asigna_a_despacho(self):
        self.client.force_login(self.asistente_despacho)
        response = self.client.get(self.url(self.terramar, 'RECEPCION'))

        self.assertEqual(response.status_code, 200)
        fila = next(
            item for item in response.context['object_list']
            if item.id == self.recepcion_autorizar.id
        )
        self.assertTrue(views.es_citacion_recepcion_terramar(fila))
        self.assertEqual(fila.nombre_paso_activo, 'Autorizar Salida')
        self.assertFalse(fila.requiere_accion_usuario)

    def test_operacion_planta_no_expone_empresa_no_asignada(self):
        self.client.force_login(self.solo_terramar)
        response = self.client.get(self.url(self.sbh, 'DESPACHO'))
        if response.status_code == 200 and response.context:
            self.assertNotIn(
                self.citaciones[(2, 'DESPACHO', 'activa')].id,
                self.ids(response),
            )
        else:
            self.assertIn(response.status_code, {302, 403})

    def test_confirmar_salida_mueve_inmediatamente_entre_bandejas(self):
        citacion = self.citaciones[(1, 'RECEPCION', 'activa')]
        for paso in ('Pesaje Entrada', 'Ciclo Descarga', 'Pesaje Salida', 'Documentación', 'Autorizar Salida'):
            self.log(citacion, paso, self.operador)
        self.client.force_login(self.guardia)
        confirmado = self.client.post(
            f"{reverse('operacion_planta_guardar_paso', args=[citacion.id])}?empresa_id=1",
            {'paso': 'Confirmar Salida', 'observacion': 'Salida confirmada por Guardia.'},
        )
        self.assertEqual(confirmado.status_code, 200, confirmado.content)

        self.client.force_login(self.operador)
        self.assertNotIn(citacion.id, self.ids(self.client.get(self.url(self.terramar, 'RECEPCION'))))
        self.assertIn(citacion.id, self.ids(self.client.get(self.url(self.terramar, 'RECEPCION', True))))
    def test_historico_ambas_empresas_tipos_filtros_y_paginacion(self):
        self.client.force_login(self.operador)
        for empresa in (self.terramar, self.sbh):
            for tipo in ('RECEPCION', 'DESPACHO'):
                with self.subTest(empresa=empresa.id, tipo=tipo):
                    response = self.client.get(self.url(empresa, tipo, True))
                    self.assertEqual(response.status_code, 200)
                    ids = self.ids(response)
                    self.assertIn(self.citaciones[(empresa.id, tipo, 'terminada')].id, ids)
                    self.assertNotIn(self.citaciones[(empresa.id, tipo, 'activa')].id, ids)
                    self.assertContains(response, 'Ver historial')
                    self.assertEqual(response.context['object_list'].paginator.per_page, 100)

    def test_historico_ordena_por_fecha_confirmacion_descendente(self):
        self.client.force_login(self.operador)
        ids = self.ids(self.client.get(self.url(self.terramar, 'RECEPCION', True)))
        self.assertLess(ids.index(self.citaciones[(1, 'RECEPCION', 'terminada')].id), ids.index(self.antigua.id))

    def test_get_estanque_autorizado_con_sal_sin_pdf_conserva_confirmacion_porteria(self):
        from apps.home.services import ingreso_sap_sbh

        citacion = self.citaciones[(2, 'RECEPCION', 'activa')]
        referencia = self.crear_citacion(self.sbh, citacion.PL_NID, citacion.SC_NID, 'RECEPCION', 3)
        self.habilitar(referencia)
        for cita in (citacion, referencia):
            cita.CI_BMUESTREO_PATIO = False
            cita.CI_CTIPODOCUMENTO = 'GD'
            cita.save(update_fields=['CI_BMUESTREO_PATIO', 'CI_CTIPODOCUMENTO'])
            CITACION_DETALLE_OPERACIONAL.objects.create(
                CI_NID=cita, EP_NID=self.sbh, CDO_CORIGEN='planificacion',
                CDO_CALMACEN_DESTINO='SBH', CDO_CESTANQUE_DESTINO='TK05',
                CDO_BREQUIERE_APERTURA_LOTE=False,
            )
            CAMION_PATIO.objects.create(
                EP_NID=self.sbh, CI_NID=cita, CPA_CPATENTE='QA4020',
                CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION, US_GUARDIA_ID=self.guardia,
            )
            for paso, _ in views.obtener_pasos_operacion_citacion(cita)[1]:
                if paso == views.PASO_CONFIRMAR_SALIDA:
                    break
                self.log(cita, paso, self.operador)
            views.guardar_dato_operacion_codigo(cita, views.CAMPO_AUTORIZAR_SALIDA, json.dumps({
                'recepcion_conforme': 'SI', 'usuario': self.operador.username,
                'fecha_hora': '21/12/2026 20:24',
            }), self.operador)
            INGRESO_SAP_SBH.objects.create(CI_NID=cita, clave=uuid.uuid4(), estado='CONFIRMADO',
                docentry=90001 + cita.pk, respuesta={'DocNum': 90002 + cita.pk},
                preparacion={'borrador_docentry': 700 + cita.pk, 'borrador_estado': 'CONFIRMADO'})
            self.assertEqual(views.obtener_paso_activo_operacion(cita)[:2],
                             (views.PASO_CONFIRMAR_SALIDA, ['GUARDIA PORTERIA']))

        with TemporaryDirectory() as carpeta:
            nombre = 'COM_SAL_QA4020_26_12_21_20_20.pdf'
            views.guardar_dato_operacion_codigo(citacion, views._codigo_campo_ticket_pesaje('SAL'), json.dumps({
                'citacion_id': citacion.pk, 'patente': 'QA4020', 'tipo_ticket': 'SAL',
                'paso_operacion': 'Pesaje Salida', 'folio': 'QA-356008', 'peso_neto': 27630,
                'nombre_archivo_pdf': nombre, 'ruta_real_pdf': str(Path(carpeta) / nombre),
            }), self.operador)
            self.assertFalse(views._ticket_pesaje_obligatorio_guardado(citacion, 'Pesaje Salida'))
            with self.assertRaisesRegex(ValueError, 'Falta el ticket confirmado'):
                ingreso_sap_sbh.peso_efectivo_kg(citacion)
            cantidad_logs = OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion).count()
            for usuario, caso, puede_confirmar in ((self.guardia, citacion, True),
                                                   (self.operador, citacion, False),
                                                   (self.guardia, referencia, True)):
                with self.subTest(usuario=usuario.username, citacion=caso.pk):
                    self.client.force_login(usuario)
                    respuesta = self.client.get(reverse('operacion_planta_citacion', args=[caso.pk]),
                                                {'empresa_id': 2, '_empresa_id': 2})
                    self.assertEqual(respuesta.status_code, 200)
                    pasos = {paso['nombre']: paso for paso in respuesta.context['pasos']}
                    self.assertTrue(pasos[views.PASO_CONFIRMAR_SALIDA]['activo'])
                    self.assertEqual(pasos[views.PASO_CONFIRMAR_SALIDA]['puede_editar'], puede_confirmar)
                    self.assertIsNone(pasos[views.PASO_AUTORIZAR_SALIDA]['ingreso_sbh_preparacion_cierre'])
                    if puede_confirmar:
                        self.assertContains(respuesta, 'class="op-confirmar-salida-form"')
                    else:
                        self.assertNotContains(respuesta, 'class="op-confirmar-salida-form"')
            self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion).count(), cantidad_logs)
            self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO=views.PASO_CONFIRMAR_SALIDA).exists())
            citacion.refresh_from_db()
            self.assertEqual(citacion.CI_CESTADO, 'EN PROCESO')

    def test_get_estanque_pendiente_autorizacion_con_sal_no_disponible(self):
        from apps.home.services import ingreso_sap_sbh

        asistente = get_user_model().objects.create_user('Asistente_Recepcion_cierre_qa')
        perfil = PERFIL.objects.create(
            US_NID=asistente, PR_CCODIGO='ASISTENTE_RECEPCION_CIERRE_QA',
            PR_CNOMBRE='ASISTENTE RECEPCION', PR_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(US_NID=asistente, PR_NID=perfil)
        USERS_EMPRESA.objects.create(US_NID=asistente, EP_NID=self.sbh)
        citacion = self.citaciones[(2, 'RECEPCION', 'activa')]
        citacion.CI_BMUESTREO_PATIO = False
        citacion.CI_CTIPODOCUMENTO = 'GD'
        citacion.save(update_fields=['CI_BMUESTREO_PATIO', 'CI_CTIPODOCUMENTO'])
        CITACION_DETALLE_OPERACIONAL.objects.create(
            CI_NID=citacion, EP_NID=self.sbh, CDO_CORIGEN='planificacion',
            CDO_CALMACEN_DESTINO='SBH', CDO_CESTANQUE_DESTINO='TK05',
            CDO_BREQUIERE_APERTURA_LOTE=False,
        )
        CAMION_PATIO.objects.create(
            EP_NID=self.sbh, CI_NID=citacion, CPA_CPATENTE='QA4014',
            CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION, US_GUARDIA_ID=self.guardia,
        )
        for paso, _ in views.obtener_pasos_operacion_citacion(citacion)[1]:
            if paso == views.PASO_AUTORIZAR_SALIDA:
                break
            self.log(citacion, paso, self.operador)
        registro = INGRESO_SAP_SBH.objects.create(
            CI_NID=citacion, clave=uuid.uuid4(), estado='NUEVO',
            preparacion={'borrador_docentry': 3593, 'borrador_estado': 'CONFIRMADO'},
        )
        self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], views.PASO_AUTORIZAR_SALIDA)
        with TemporaryDirectory() as carpeta:
            nombre = 'COM_SAL_QA4014_26_12_21_20_20.pdf'
            views.guardar_dato_operacion_codigo(citacion, views._codigo_campo_ticket_pesaje('SAL'), json.dumps({
                'citacion_id': citacion.pk, 'patente': 'QA4014', 'tipo_ticket': 'SAL',
                'paso_operacion': 'Pesaje Salida', 'folio': 'QA-40146', 'peso_neto': 27410,
                'nombre_archivo_pdf': nombre, 'ruta_real_pdf': str(Path(carpeta) / nombre),
            }), self.operador)
            with self.assertRaisesRegex(ValueError, 'Falta el ticket confirmado'):
                ingreso_sap_sbh.peso_efectivo_kg(citacion, registro)
            cantidad_logs = OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion).count()
            self.client.force_login(asistente)
            respuesta = self.client.get(reverse('operacion_planta_citacion', args=[citacion.pk]),
                                        {'empresa_id': 2, '_empresa_id': 2})
            self.assertEqual(respuesta.status_code, 200)
            paso = next(p for p in respuesta.context['pasos'] if p['nombre'] == views.PASO_AUTORIZAR_SALIDA)
            self.assertTrue(paso['activo'])
            self.assertTrue(paso['puede_editar'])
            preparacion = paso['ingreso_sbh_preparacion_cierre']
            self.assertEqual(preparacion['peso_ticket_kg'], '27410')
            self.assertEqual(preparacion['peso_efectivo_kg'], '')
            self.assertContains(respuesta, 'Falta el ticket confirmado de Pesaje Salida.')
            self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion).count(), cantidad_logs)
            registro.refresh_from_db()
            self.assertIsNone(registro.docentry)
            self.assertEqual(registro.preparacion['borrador_docentry'], 3593)

    def test_cierres_administrativos_archivados_sbh_visibles_y_busqueda(self):
        base = self.citaciones[(2, 'RECEPCION', 'activa')]
        self.client.force_login(self.operador)
        ahora = timezone.now()
        cierre = ahora - timedelta(hours=1)
        casos = []
        for cupo, (pk, guia) in enumerate(((40185, '60204'), (40188, '60201'), (40150, '257790')), 30):
            cita = self.crear_citacion(self.sbh, base.PL_NID, base.SC_NID, 'RECEPCION', cupo, citacion_id=pk)
            cita.CI_CNUMERODOCUMENTO = guia
            cita.CI_CTIPODOCUMENTO = 'GD'
            cita.CI_BMUESTREO_PATIO = False
            cita.CI_CESTADO = 'TERMINADO'
            cita.CI_FFECHATERMINO = cierre - timedelta(minutes=cupo)
            cita.CI_BARCHIVADO = True
            cita.save()
            CITACION_DETALLE_OPERACIONAL.objects.create(CI_NID=cita, EP_NID=self.sbh,
                CDO_CORIGEN='planificacion', CDO_CALMACEN_DESTINO='SBH', CDO_CESTANQUE_DESTINO='TK05',
                CDO_BREQUIERE_APERTURA_LOTE=True)
            self.habilitar(cita)
            for paso in ('Pesaje Entrada', 'Toma de muestra', 'Analisis y calidad', 'Resultado Calidad',
                         'CALIDAD_AVANCE_MANUAL', 'Ciclo Descarga', 'Pesaje Salida'):
                self.log(cita, paso, self.operador, cierre - timedelta(hours=1))
            INGRESO_SAP_SBH.objects.create(CI_NID=cita, clave=uuid.uuid4(), estado='NUEVO', preparacion={})
            casos.append(cita)
        activa_archivada = self.crear_citacion(self.sbh, base.PL_NID, base.SC_NID, 'RECEPCION', 39)
        self.habilitar(activa_archivada)
        activa_archivada.CI_BARCHIVADO = True
        activa_archivada.save(update_fields=['CI_BARCHIVADO'])
        futuro = self.crear_citacion(self.sbh, base.PL_NID, base.SC_NID, 'RECEPCION', 40)
        futuro.CI_CESTADO = 'TERMINADO'
        futuro.CI_FFECHATERMINO = ahora
        futuro.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO'])
        normal = self.citaciones[(2, 'RECEPCION', 'terminada')]
        normal.CI_BARCHIVADO = True
        normal.save(update_fields=['CI_BARCHIVADO'])
        historial = self.url(self.sbh, 'RECEPCION', True)
        vista = self.client.get(historial)
        self.assertEqual(vista.status_code, 200)
        filas = {c.pk: c for c in vista.context['object_list']}
        self.assertNotIn(activa_archivada.pk, filas)
        self.assertIn(futuro.pk, filas)
        self.assertIn(normal.pk, filas)
        self.assertFalse(filas[normal.pk].operacion_cierre_administrativo)
        self.assertEqual(filas[normal.pk].operacion_usuario_termino, self.guardia.username)
        self.assertEqual(next(iter(filas)), futuro.pk)
        activas = self.ids(self.client.get(self.url(self.sbh, 'RECEPCION')))
        self.assertFalse({c.pk for c in casos + [activa_archivada, futuro, normal]} & set(activas))
        for cita in casos:
            with self.subTest(citacion=cita.pk):
                fila = filas[cita.pk]
                self.assertEqual(fila.operacion_estado_visible, 'Cierre administrativo')
                self.assertEqual(fila.operacion_fecha_termino, cita.CI_FFECHATERMINO)
                self.assertFalse(fila.requiere_accion_usuario)
                for criterio in (str(cita.pk), cita.CI_CNUMERODOCUMENTO):
                    resultado = self.client.get(historial + '&buscar=' + criterio)
                    self.assertEqual(self.ids(resultado), [cita.pk])
                    self.assertContains(resultado, 'Cierre administrativo')
                url = reverse('operacion_planta_citacion', args=[cita.pk]) + '?_empresa_id=2&modo=historial'
                logs = OPERACION_PLANTA_LOG.objects.filter(CI_NID=cita).count()
                detalle = self.client.get(url)
                self.assertEqual(detalle.status_code, 200)
                self.assertTrue(detalle.context['operacion_solo_lectura'])
                self.assertTrue(detalle.context['cierre_administrativo'])
                self.assertContains(detalle, 'Cierre administrativo')
                self.assertFalse(any(p['activo'] or p['puede_editar'] for p in detalle.context['pasos']))
                self.assertEqual(self.client.post(reverse('operacion_planta_guardar_paso', args=[cita.pk]) + '?_empresa_id=2',
                                                  {'paso': 'Confirmar Salida'}).status_code, 409)
                self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=cita).count(), logs)
                self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=cita, OPL_CPASO='Confirmar Salida').exists())
                self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=cita).estado, 'NUEVO')
        self.assertEqual(self.ids(self.client.get(historial + '&buscar=60204&secuencia=' + str(base.SC_NID_id))), [40185])
        self.assertEqual(self.ids(self.client.get(historial + '&buscar=60204&fecha_hasta=2000-01-01')), [])
        self.assertEqual(self.client.get(reverse('operacion_planta_citacion', args=[activa_archivada.pk]) + '?_empresa_id=2').status_code, 409)
        self.client.force_login(self.solo_terramar)
        respuesta = self.client.get(historial + '&buscar=60204')
        if respuesta.status_code == 200:
            self.assertNotIn(40185, self.ids(respuesta))
        else:
            self.assertIn(respuesta.status_code, (302, 403))
        self.assertNotEqual(self.client.get(reverse('operacion_planta_citacion', args=[40185]) + '?_empresa_id=1').status_code, 200)

    def test_cierre_administrativo_otra_empresa_y_secuencia(self):
        self.client.force_login(self.operador)
        for empresa, tipo in ((self.terramar, 'RECEPCION'), (self.sbh, 'DESPACHO')):
            cita = self.citaciones[(empresa.pk, tipo, 'activa')]
            cita.CI_CESTADO = 'TERMINADO'
            cita.CI_FFECHATERMINO = timezone.now()
            # También puede existir cierre sin archivo global.
            cita.CI_BARCHIVADO = empresa.pk == 1
            cita.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO', 'CI_BARCHIVADO'])
            historial = self.client.get(self.url(empresa, tipo, True) + f'&buscar={cita.pk}')
            self.assertEqual(self.ids(historial), [cita.pk])
            self.assertContains(historial, 'Cierre administrativo')
            self.assertNotIn(cita.pk, self.ids(self.client.get(self.url(empresa, tipo))))
            url = reverse('operacion_planta_citacion', args=[cita.pk]) + f'?_empresa_id={empresa.pk}'
            detalle = self.client.get(url)
            self.assertEqual(detalle.status_code, 200)
            self.assertTrue(detalle.context['operacion_solo_lectura'])
            self.assertContains(detalle, 'Cierre administrativo')
            self.assertEqual(self.client.post(reverse('operacion_planta_guardar_paso', args=[cita.pk]) +
                f'?_empresa_id={empresa.pk}', {'paso': 'Confirmar Salida'}).status_code, 409)

    def test_documentos_y_ticket_de_cierre_administrativo(self):
        from apps.home.tests.test_ticket_pesaje_empresas import escribir_ticket
        cita = self.citaciones[(2, 'RECEPCION', 'activa')]
        cierre = timezone.now() - timedelta(days=2)
        patente = 'QA4015'
        CAMION_PATIO.objects.create(EP_NID=self.sbh, CI_NID=cita, CPA_CPATENTE=patente,
            CPA_CESTADO=CAMION_PATIO.ESTADO_CANCELADO, US_GUARDIA_ID=self.guardia)
        self.log(cita, 'Pesaje Salida', self.operador, cierre)
        cita.CI_CESTADO = 'TERMINADO'
        cita.CI_FFECHATERMINO = cierre
        cita.CI_BARCHIVADO = True
        cita.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO', 'CI_BARCHIVADO'])
        self.client.force_login(self.operador)
        with TemporaryDirectory() as temp, patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', temp):
            carpeta = Path(temp) / f'citacion_{cita.pk}'
            carpeta.mkdir()
            fecha = cierre - timedelta(minutes=2)
            archivo = escribir_ticket(carpeta, 'SAL', patente, fecha, '356000')
            dato = views.guardar_dato_operacion_codigo(cita, views._codigo_campo_ticket_pesaje('SAL'), json.dumps({
                'citacion_id': cita.pk, 'tipo_ticket': 'SAL', 'paso_operacion': 'Pesaje Salida',
                'patente': patente, 'patente_pdf': patente, 'folio': '356000', 'peso_neto': 20000,
                'fecha_hora_ticket': fecha.replace(tzinfo=None).isoformat(), 'timestamp_origen': 'PDF',
                'ruta_real_pdf': str(archivo), 'nombre_archivo_pdf': archivo.name,
            }), self.operador)
            guia = carpeta / 'guia.pdf'
            guia.write_bytes(b'%PDF-1.4 Guia QA')
            doc = CITACION_DOCUMENTO.objects.create(CI_NID=cita, EP_NID=self.sbh, US_SUBE_NID=self.operador,
                CD_CTIPO=CITACION_DOCUMENTO.TIPO_GUIA, CD_CNOMBRE_ARCHIVO=guia.name, CD_CRUTA_ARCHIVO=str(guia))
            detalle = self.client.get(reverse('operacion_planta_citacion', args=[cita.pk]) + '?_empresa_id=2')
            self.assertEqual(detalle.status_code, 200)
            self.assertContains(detalle, 'guia.pdf')
            self.assertContains(detalle, f'dato_id={dato.pk}')
            urls = [reverse('expediente_citacion_documento_descargar', args=[doc.pk]) + '?_empresa_id=2',
                    reverse('ajax_operacion_planta_descargar_ticket_pesaje') + f'?dato_id={dato.pk}&_empresa_id=2']
            for url, ruta in zip(urls, (guia, archivo)):
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(b''.join(respuesta.streaming_content), ruta.read_bytes())
            self.client.force_login(self.solo_terramar)
            for url in urls:
                self.assertNotEqual(self.client.get(url.replace('_empresa_id=2', '_empresa_id=1')).status_code, 200)

    def test_detalle_terminado_es_solo_lectura_y_backend_rechaza_post(self):
        self.client.force_login(self.operador)
        citacion = self.citaciones[(1, 'RECEPCION', 'terminada')]
        detalle = self.client.get(f"{reverse('operacion_planta_citacion', args=[citacion.id])}?empresa_id=1&modo=historial")
        self.assertEqual(detalle.status_code, 200)
        self.assertTrue(detalle.context['operacion_solo_lectura'])
        self.assertContains(detalle, 'Historial disponible en modo solo lectura')
        bloqueo = self.client.post(
            f"{reverse('operacion_planta_guardar_paso', args=[citacion.id])}?empresa_id=1",
            {'paso': 'Confirmar Salida'},
        )
        self.assertEqual(bloqueo.status_code, 409)

    def test_seguridad_empresa_menu_y_parametros(self):
        self.client.force_login(self.solo_terramar)
        permitido = self.client.get(self.url(self.terramar, 'RECEPCION', True))
        self.assertContains(permitido, 'Bandeja Operaci&oacute;n Planta')
        self.assertContains(permitido, 'Bandeja Operaciones Terminadas')
        denegado = self.client.get(self.url(self.sbh, 'RECEPCION', True))
        if denegado.status_code == 200 and denegado.context:
            self.assertNotIn(self.citaciones[(2, 'RECEPCION', 'terminada')].id, self.ids(denegado))
        else:
            self.assertIn(denegado.status_code, {302, 403})

        self.client.force_login(self.operador)
        base = reverse('cit_listall_recepciones')
        self.assertEqual(self.client.get(f'{base}?contexto=operacion_planta_terminadas&tipo=OTRO&_empresa_id=1').status_code, 400)
        self.assertEqual(self.client.get(f'{base}?contexto=operacion_planta_admin&tipo=RECEPCION&_empresa_id=1').status_code, 400)

    def test_consulta_unificada_para_perfiles_operacionales_y_planificador(self):
        User = get_user_model()
        asistente_recepcion = User.objects.create_user('Asistente_Recepcion_historial', password='test')
        guardia = User.objects.create_user('Guardia_historial', password='test')
        jnovoa = User.objects.create_user('JNOVOA_historial', password='test')
        administrador = User.objects.create_superuser(
            'Administrador_historial', 'admin-historial@example.com', 'test',
        )
        sin_permiso = User.objects.create_user('Sin_perfil_historial', password='test')
        perfiles = {
            codigo: PERFIL.objects.create(
                US_NID=administrador, PR_CCODIGO=codigo, PR_CNOMBRE=nombre,
                PR_BHABILITADO=True,
            )
            for codigo, nombre in (
                ('ASISTENTE_RECEPCION_HIST', 'ASISTENTE RECEPCION'),
                ('GUARDIA_HIST', 'GUARDIA'),
                ('PLAN_HIST', 'PLANIFICADOR'),
            )
        }
        for usuario, perfil in (
            (asistente_recepcion, perfiles['ASISTENTE_RECEPCION_HIST']),
            (guardia, perfiles['GUARDIA_HIST']),
            (jnovoa, perfiles['PLAN_HIST']),
        ):
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil)
        for usuario in (asistente_recepcion, guardia, jnovoa, administrador, sin_permiso):
            USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=self.terramar)

        usuarios_autorizados = (
            self.asistente_despacho,
            asistente_recepcion,
            guardia,
            self.guardia,
            self.operador,
            jnovoa,
            administrador,
        )
        terminada = self.citaciones[(1, 'RECEPCION', 'terminada')]
        fecha = timezone.localdate().isoformat()
        for usuario in usuarios_autorizados:
            with self.subTest(usuario=usuario.username):
                self.assertTrue(
                    views.usuario_puede_consultar_operaciones_terminadas(usuario, 1),
                )
                self.client.force_login(usuario)
                for tipo in ('RECEPCION', 'DESPACHO', 'SERVICIO'):
                    respuesta = self.client.get(self.url(self.terramar, tipo, True), {
                        'contexto': 'operacion_planta_terminadas',
                        'tipo': tipo,
                        'empresa_id': 1,
                        '_empresa_id': 1,
                        'fecha_desde': fecha,
                        'fecha_hasta': fecha,
                    })
                    self.assertEqual(respuesta.status_code, 200, respuesta.content[:500])
                    self.assertContains(respuesta, 'Recepci&oacute;n')
                    self.assertContains(respuesta, 'Despacho')
                    self.assertContains(respuesta, 'Servicio')
                    self.assertContains(respuesta, 'id="basic-btn"')
                    if tipo == 'SERVICIO':
                        self.assertContains(respuesta, "'copyHtml5'")
                        self.assertContains(respuesta, "'csvHtml5'")
                        self.assertContains(respuesta, "'excelHtml5'")
                        self.assertContains(respuesta, "'print'")
                historial = self.client.get(
                    reverse('operacion_planta_citacion', args=[terminada.id]),
                    {'_empresa_id': 1, 'modo': 'historial'},
                )
                self.assertEqual(historial.status_code, 200, historial.content[:500])
                self.assertTrue(historial.context['operacion_solo_lectura'])

        self.client.force_login(jnovoa)
        activa = self.citaciones[(1, 'RECEPCION', 'activa')]
        self.assertEqual(self.client.get(
            reverse('operacion_planta_citacion', args=[activa.id]),
            {'_empresa_id': 1, 'modo': 'historial'},
        ).status_code, 403)
        self.assertIn(self.client.post(
            reverse('operacion_planta_guardar_paso', args=[terminada.id]),
            {'_empresa_id': 1, 'paso': 'Confirmar Salida'},
        ).status_code, {403, 409})
        self.assertNotEqual(self.client.get(
            self.url(self.sbh, 'RECEPCION', True),
        ).status_code, 200)

        self.assertFalse(
            views.usuario_puede_consultar_operaciones_terminadas(sin_permiso, 1),
        )
        self.client.force_login(sin_permiso)
        self.assertEqual(
            self.client.get(self.url(self.terramar, 'RECEPCION', True)).status_code,
            302,
        )
