import json
from contextlib import ExitStack
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMION_PATIO, CITACION, CITACION_DETALLE_OPERACIONAL,
    CITACION_DOCUMENTO, DATO_OPERACION, DETALLE_SECUENCIA, EMPRESA, ETAPA,
    ETAPA_LOG, NOTIFICACION, PERFIL, PERFIL_USUARIO, PLANIFICACION, SECUENCIA,
    USERS_EMPRESA,
)
from apps.integrations.sap_b1 import sap_recepcion


class TransferenciaSbhPesoRevisionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ar = get_user_model().objects.create_user('transferencia_ar')
        cls.cd = get_user_model().objects.create_user('transferencia_cd')
        cls.empresa = EMPRESA.objects.create(
            id=2, EP_CRAZONSOCIAL='ACEITES SBH', EP_CRUT='2-7',
            EP_CBASEDATOS='TEST', EP_CUSUARIOSBD='test', EP_CPORT='0',
        )
        for usuario, codigo in ((cls.ar, 'ASISTENTE_RECEPCION'), (cls.cd, 'ASISTENTE_CD')):
            perfil = PERFIL.objects.create(
                US_NID=cls.ar, PR_CCODIGO=codigo, PR_CNOMBRE=codigo,
                PR_BHABILITADO=True,
            )
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil)
            USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=cls.empresa)
        calendario = CALENDARIO.objects.create(
            US_NID=cls.ar, EP_NID=cls.empresa, CA_CNOMBRE='Transferencia test',
            CA_FHORA_APERTURA='00:00', CA_FHORA_CIERRE='23:59',
            CA_NDIA=29, CA_NMES=10, CA_NANO=2026, CA_NCANTIDADCUPOS=1,
        )
        planificacion = PLANIFICACION.objects.create(
            US_NID=cls.ar, EP_NID=cls.empresa, CAL_NID=calendario,
            PL_CTIPOCUPO='RECEPCION', PL_FFECHAINICIO=timezone.now(),
            PL_NCANTIDADCUPOS=1,
        )
        cls.secuencia = SECUENCIA.objects.create(
            US_NID=cls.ar, EP_NID=cls.empresa, SE_CTIPO='RECEPCION',
            SE_CCODIGO='RECEPCION_TRANSFERENCIA_SBH',
            SE_CNOMBRE='Recepción de Transferencia SBH', SE_BHABILITADO=True,
        )
        cls.etapas = []
        for numero, nombre in enumerate(('Programado', 'Revisión recepción', 'Asignación estanque', 'Guardia'), 1):
            etapa = ETAPA.objects.create(
                US_NID=cls.ar, EP_NID=cls.empresa, ET_CTIPO='OPERACION',
                ET_CCODIGO=f'TRANSF_TEST_{numero}', ET_CNOMBRE=nombre,
                ET_NCANTIDADMAXIMA=1, ET_BHABILITADO=True,
            )
            cls.etapas.append(etapa)
            DETALLE_SECUENCIA.objects.create(
                US_NID=cls.ar, EP_NID=cls.empresa, SC_NID=cls.secuencia,
                ET_NID=etapa, SE_NPASO=numero,
                SE_BOBLIGATORIO=True, SE_BHABILITADO=True,
            )
        cls.citacion = CITACION.objects.create(
            US_NID=cls.ar, EP_NID=cls.empresa, PL_NID=planificacion,
            SC_NID=cls.secuencia, CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(), CI_NCUPO=1,
            CI_CTIPO='RECEPCION', CI_CESTADO='EN PROCESO',
            CI_CTIPODOCUMENTO='GD', CI_CNUMERODOCUMENTO='GUIA-TEST',
        )
        ETAPA_LOG.objects.create(
            CI_NID=cls.citacion, EP_NID=cls.empresa, SC_NID=cls.secuencia,
            ET_NID=cls.etapas[1], US_INICIO_ID=cls.ar, EL_FFECHAINICIO=timezone.now(),
        )
        cls.detalle = CITACION_DETALLE_OPERACIONAL.objects.create(
            CI_NID=cls.citacion, EP_NID=cls.empresa, US_NID=cls.ar,
            CDO_CORIGEN='planificacion', CDO_CALMACEN_DESTINO='SBH',
            CDO_CESTANQUE_DESTINO='TK08', CDO_CDOCENTRY='6618',
            CDO_CPEDIDO_SAP='10001033', CDO_CCODIGO_SAP='800099',
            CDO_CINSUMO='ACEITE TEST', CDO_CPROVEEDOR_CODIGO='PTEST',
        )
        CAMION_PATIO.objects.create(
            EP_NID=cls.empresa, CI_NID=cls.citacion,
            CPA_CPATENTE='TEST12', CPA_CNOMBRE_CONDUCTOR='Conductor',
            CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
            transporte_a_cargo='CLIENTE', US_GUARDIA_ID=cls.ar,
        )
        CITACION_DOCUMENTO.objects.create(
            CI_NID=cls.citacion, EP_NID=cls.empresa,
            CD_CTIPO=CITACION_DOCUMENTO.TIPO_GUIA,
            CD_CRUTA_ARCHIVO='guia-transferencia-test.pdf',
            CD_CNOMBRE_ARCHIVO='guia-transferencia-test.pdf', US_SUBE_NID=cls.ar,
        )

    def request(self, usuario, method='post', data=None):
        factory = RequestFactory()
        req = getattr(factory, method)('/transferencia-test/', data or {})
        req.user = usuario
        return req

    def aprobar(self, peso='24000', confirmado='true'):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            return views.APROBAR_CAMION_ASISTENTE(self.request(self.ar, data={
                'peso_informado_guia': peso, 'datos_validados': confirmado,
            }), self.citacion.pk)

    def peso(self):
        return DATO_OPERACION.objects.get(
            CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=views.CAMPO_PESO_INFORMADO_GUIA,
        )

    def test_revision_muestra_peso_kg_confirmacion_y_documentos(self):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.PLANIFICACION_CITACION_REVISION_ASISTENTE(
                self.request(self.ar, 'get'), self.citacion.pk,
            )
        self.assertEqual(response.status_code, 200, response.content)
        data = json.loads(response.content)
        self.assertTrue(data['requiere_peso_informado_guia'])
        self.assertTrue(data['requiere_confirmacion_datos'])
        self.assertEqual(data['peso_informado_guia_unidad'], 'kg')
        self.assertTrue(any(
            d.get('nombre_archivo') == 'guia-transferencia-test.pdf' and d.get('download_url')
            for d in data['documentos']
        ))

    def test_no_puede_aprobar_sin_peso_valido_ni_notificar(self):
        for peso in ('', '0', '-1', 'abc', 'NaN', 'Infinity'):
            with self.subTest(peso=peso):
                response = self.aprobar(peso)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[1])
                self.assertFalse(NOTIFICACION.objects.exists())
                self.assertFalse(DATO_OPERACION.objects.filter(
                    CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO=views.CAMPO_PESO_INFORMADO_GUIA,
                ).exists())

    def test_no_puede_aprobar_sin_confirmar_documentos(self):
        response = self.aprobar(confirmado='')
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[1])
        self.assertFalse(NOTIFICACION.objects.exists())

    def test_aprobar_persiste_peso_actor_confirmacion_y_notifica_cd(self):
        response = self.aprobar('24000,5')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.peso().DO_CVALOR, '24000.5')
        self.assertEqual(self.peso().US_NID, self.ar)
        self.assertIsNotNone(self.peso().DO_FFECHAREGISTRO)
        self.assertEqual(self.citacion.ETAPA_ACTUAL, self.etapas[2])
        self.assertTrue(DATO_OPERACION.objects.filter(
            CI_NID=self.citacion, CAMP_NID__CA_CCODIGO='REV_DATOS_VALIDADOS',
            DO_CVALOR='true', US_NID=self.ar,
        ).exists())
        self.assertTrue(NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.cd).exists())

    def test_cd_recibe_peso_solo_lectura(self):
        self.assertEqual(self.aprobar().status_code, 200)
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(self.cd, 'get'), self.citacion.pk,
            )
        self.assertEqual(response.status_code, 200, response.content)
        data = json.loads(response.content)
        self.assertTrue(data['peso_capturado_en_revision'])
        self.assertEqual(data['peso_unidad'], 'kg')
        self.assertEqual(data['peso_informado_guia'], '24000')

    def test_cd_post_manipulado_usa_peso_bd_y_conserva_actor(self):
        self.assertEqual(self.aprobar().status_code, 200)
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(self.cd, data={
                    'estanque': 'TK08', 'peso_informado': '99999',
                    'peso_informado_guia': '99999', 'documentos_revisados': '1',
                }), self.citacion.pk,
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['peso_informado_guia'], '24000')
        self.assertEqual(self.peso().DO_CVALOR, '24000')
        self.assertEqual(self.peso().US_NID, self.ar)

    def test_endpoint_alternativo_no_permite_sobrescribir_peso(self):
        self.assertEqual(self.aprobar().status_code, 200)
        with patch.object(views, 'Verificar_empresa', return_value=2), patch.object(
            views, 'build_goods_receipt_draft_preview_from_peso_guia',
        ) as builder:
            response = views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA(
                self.request(self.cd, data={'peso_informado_guia': '99999'}), self.citacion.pk,
            )
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(self.peso().DO_CVALOR, '24000')
        builder.assert_not_called()

    def test_cd_no_puede_capturar_peso_aprobando_revision(self):
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.APROBAR_CAMION_ASISTENTE(
                self.request(self.cd, data={
                    'peso_informado_guia': '24000', 'datos_validados': 'true',
                }), self.citacion.pk,
            )
        self.assertEqual(response.status_code, 403, response.content)
        self.assertFalse(NOTIFICACION.objects.exists())

    def test_cd_sin_peso_bd_no_puede_completarlo_mediante_post(self):
        self.assertEqual(self.aprobar().status_code, 200)
        self.peso().delete()
        with patch.object(views, 'Verificar_empresa', return_value=2):
            response = views.PLANIFICACION_CITACION_ESTANQUE(
                self.request(self.cd, data={
                    'estanque': 'TK08', 'peso_informado': '99999',
                    'documentos_revisados': '1',
                }), self.citacion.pk,
            )
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn('Asistente Recepción', json.loads(response.content)['message'])
        self.assertFalse(DATO_OPERACION.objects.filter(
            CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=views.CAMPO_PESO_INFORMADO_GUIA,
        ).exists())

    def test_builder_existente_lee_el_peso_persistido_sin_envio_sap(self):
        self.assertEqual(self.aprobar().status_code, 200)
        line = {'LineNum': 0, 'ItemCode': '800099', 'Quantity': 50000,
                'OpenQuantity': 50000, 'LineStatus': 'bost_Open', 'LineTotal': 50000}
        client = MagicMock()
        client.get_json.return_value = {'CardCode': 'PTEST', 'DocumentLines': [line]}
        with ExitStack() as stack:
            stack.enter_context(patch.object(sap_recepcion, '_resolve_doc_entry', return_value=6618))
            stack.enter_context(patch.object(sap_recepcion, 'get_batch_number_from_citation', return_value=''))
            stack.enter_context(patch.object(sap_recepcion, 'find_matching_purchase_order_line', return_value=(line, 'Exacta')))
            stack.enter_context(patch.object(sap_recepcion, '_draft_series', return_value=17))
            stack.enter_context(patch.object(sap_recepcion, 'get_goods_receipt_draft_status', return_value={'sent': False}))
            stack.enter_context(patch.object(sap_recepcion, 'load_config', return_value=SimpleNamespace(company_db='TEST', username='test')))
            stack.enter_context(patch.object(sap_recepcion, 'SapServiceLayerClient', return_value=client))
            preview = sap_recepcion.build_goods_receipt_draft_preview_from_peso_guia(self.citacion)
        self.assertEqual(preview['source_data']['origen_cantidad'], 'peso_guia')
        self.assertEqual(Decimal(str(preview['source_data']['peso_informado_guia'])), Decimal('24000'))
        client.post_draft.assert_not_called()
        client.patch_draft.assert_not_called()
