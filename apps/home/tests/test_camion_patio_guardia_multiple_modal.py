import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO,
    CAMION_PATIO,
    CAMION_PATIO_TRAZABILIDAD_PLANIFICACION,
    CITACION,
    CITACION_DESPACHO_DETALLE,
    CONDUCTOR,
    EMPRESA,
    PLANIFICACION,
    SECUENCIA,
    SOCIONEGOCIO,
)


class CamionPatioGuardiaMultipleModalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_user('asistente_multiple')
        cls.empresas = {}
        cls.citaciones = {}
        cls.camiones = {}
        for empresa_id, nombre, patente, secuencia_codigo in (
            (views.ID_TERRAMAR, 'TERRAMAR', 'MULTI-TM1', 'DESPACHO_TERRAMAR'),
            (views.ID_ACEITES_SBH, 'ACEITES SBH', 'MULTI-SBH1', 'DESPACHO_SBH'),
        ):
            empresa = EMPRESA.objects.create(
                id=empresa_id,
                EP_CRAZONSOCIAL=nombre,
                EP_CRUT=f'{empresa_id}-9',
                EP_CBASEDATOS=f'TEST_{empresa_id}',
                EP_CUSUARIOSBD='test',
                EP_CPORT='0',
            )
            calendario = CALENDARIO.objects.create(
                US_NID=cls.usuario,
                EP_NID=empresa,
                CA_CNOMBRE=f'Despacho {nombre}',
                CA_NDIA=13,
                CA_NMES=10,
                CA_NANO=2026,
                CA_NCANTIDADCUPOS=10,
            )
            plan = PLANIFICACION.objects.create(
                US_NID=cls.usuario,
                EP_NID=empresa,
                CAL_NID=calendario,
                PL_CTIPOCUPO=views.CIT_DESPACHO,
                PL_FFECHAINICIO=timezone.now(),
                PL_NCANTIDADCUPOS=10,
            )
            secuencia = SECUENCIA.objects.create(
                US_NID=cls.usuario,
                EP_NID=empresa,
                SE_CTIPO=views.CIT_DESPACHO,
                SE_CCODIGO=secuencia_codigo,
                SE_CNOMBRE=secuencia_codigo,
                SE_BHABILITADO=True,
            )
            compatibles = [
                cls._crear_citacion(empresa, plan, secuencia, patente, cupo)
                for cupo in (1, 2)
            ]
            incompatible = cls._crear_citacion(
                empresa, plan, secuencia, f'OTRA-{empresa_id}', 3,
            )
            camion = CAMION_PATIO.objects.create(
                EP_NID=empresa,
                CPA_CPATENTE=patente,
                CPA_CNOMBRE_CONDUCTOR='CONDUCTOR MULTIPLE',
                CPA_CRUT_CONDUCTOR='12345678-5',
                CPA_CTRANSPORTISTA_DECLARADO='TRANSPORTISTA MULTIPLE',
                CPA_CESTADO=CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION,
                US_GUARDIA_ID=cls.usuario,
            )
            CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.create(
                CPA_NID=camion,
                CI_NID=None,
                PL_NID=None,
                EP_NID=empresa,
                CPTR_CPATENTE_CONSULTADA=patente,
                CPTR_CRESULTADO_BUSQUEDA='GUARDIA_MULTIPLE',
                CPTR_BCARGADO_DESDE_PLANIFICACION=False,
                CPTR_CPATENTE_PLANIFICADA='',
                CPTR_CPATENTE_LLEGADA=patente,
                US_NID=cls.usuario,
                CPTR_FFECHACONSULTA=timezone.now(),
            )
            cls.empresas[empresa_id] = empresa
            cls.citaciones[empresa_id] = {
                'compatibles': compatibles,
                'incompatible': incompatible,
            }
            cls.camiones[empresa_id] = camion

        terramar = cls.empresas[views.ID_TERRAMAR]
        citacion = cls.citaciones[views.ID_TERRAMAR]['compatibles'][0]
        cls.camion_match = CAMION_PATIO.objects.create(
            EP_NID=terramar,
            CPA_CPATENTE='MATCH-TM1',
            CPA_CNOMBRE_CONDUCTOR='CONDUCTOR MATCH',
            CPA_CRUT_CONDUCTOR='12345678-5',
            CPA_CESTADO=CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION,
            US_GUARDIA_ID=cls.usuario,
        )
        CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.create(
            CPA_NID=cls.camion_match,
            CI_NID=citacion,
            PL_NID=citacion.PL_NID,
            EP_NID=terramar,
            CPTR_CPATENTE_CONSULTADA='MATCH-TM1',
            CPTR_CRESULTADO_BUSQUEDA='GUARDIA_MATCH',
            CPTR_BCARGADO_DESDE_PLANIFICACION=True,
            CPTR_CPATENTE_PLANIFICADA='MATCH-TM1',
            CPTR_CPATENTE_LLEGADA='MATCH-TM1',
            US_NID=cls.usuario,
            CPTR_FFECHACONSULTA=timezone.now(),
        )

    @classmethod
    def _crear_citacion(cls, empresa, plan, secuencia, patente, cupo):
        contractual, _ = SOCIONEGOCIO.objects.get_or_create(
            EP_NID=empresa, SN_CRAZONSOCIAL='TRANSPORTISTA MULTIPLE',
            defaults={'SN_CTIPO': 'S', 'SN_BHABILITADO': True},
        )
        citacion = CITACION.objects.create(
            US_NID=cls.usuario,
            EP_NID=empresa,
            PL_NID=plan,
            SC_NID=secuencia,
            PRO_NID=contractual,
            CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=cupo,
            CI_CTIPO=views.CIT_DESPACHO,
            CI_CESTADO='Despacho Programado',
        )
        CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID=citacion,
            EP_NID=empresa,
            US_NID=cls.usuario,
            CDD_CPATENTE=patente,
            CDD_CSECUENCIA_OPERACIONAL_CODIGO=secuencia.SE_CCODIGO,
            CDD_CEMPRESA_TRANSPORTE='TRANSPORTISTA MULTIPLE',
        )
        return citacion

    def _abrir_modal(self, citacion):
        request = RequestFactory().get(
            f'/camiones-patio/pendientes-citacion/{citacion.id}/',
            {'_empresa_id': str(citacion.EP_NID_id)},
        )
        request.user = self.usuario
        request.session = {}
        resumen = {
            'producto': '', 'proveedor': '', 'cliente': '',
            'cliente_nombre': '', 'cliente_codigo': '', 'pedido_sap': '',
            'contrato_sap': '', 'es_despacho_sbh': False,
        }
        with (
            patch.object(views, 'Verificar_empresa', return_value=citacion.EP_NID_id),
            patch.object(views, 'usuario_puede_revisar_camion_patio', return_value=False),
            patch.object(views, 'usuario_es_asistente_despacho_empresa', return_value=True),
            patch.object(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True),
            patch.object(views, '_serializar_citacion_patio', return_value=resumen),
            patch.object(
                views,
                '_serializar_camion_patio',
                side_effect=lambda camion: {'id': camion.id, 'patente': camion.CPA_CPATENTE},
            ),
        ):
            response = views.CAMIONES_PATIO_PENDIENTES_CITACION(request, citacion.id)
        self.assertEqual(response.status_code, 200, response.content)
        return json.loads(response.content)['camiones']

    def test_terramar_guardia_multiple_aparece_en_citaciones_compatibles(self):
        camion = self.camiones[views.ID_TERRAMAR]
        for citacion in self.citaciones[views.ID_TERRAMAR]['compatibles']:
            self.assertIn(camion.id, {item['id'] for item in self._abrir_modal(citacion)})

    def test_terramar_guardia_multiple_no_aparece_en_citacion_incompatible(self):
        camion = self.camiones[views.ID_TERRAMAR]
        citacion = self.citaciones[views.ID_TERRAMAR]['incompatible']
        self.assertNotIn(camion.id, {item['id'] for item in self._abrir_modal(citacion)})

    def test_sbh_guardia_multiple_aparece_solo_si_la_patente_es_compatible(self):
        camion = self.camiones[views.ID_ACEITES_SBH]
        compatible = self.citaciones[views.ID_ACEITES_SBH]['compatibles'][0]
        incompatible = self.citaciones[views.ID_ACEITES_SBH]['incompatible']
        self.assertIn(camion.id, {item['id'] for item in self._abrir_modal(compatible)})
        self.assertNotIn(camion.id, {item['id'] for item in self._abrir_modal(incompatible)})

    def test_guardia_match_conserva_el_filtro_concreto(self):
        citacion = self.citaciones[views.ID_TERRAMAR]['compatibles'][0]
        self.assertIn(
            self.camion_match.id,
            {item['id'] for item in self._abrir_modal(citacion)},
        )

    def test_post_rechaza_asociacion_multiple_incompatible(self):
        camion = self.camiones[views.ID_TERRAMAR]
        citacion = self.citaciones[views.ID_TERRAMAR]['incompatible']
        request = RequestFactory().post(
            f'/camiones-patio/{camion.id}/asociar/',
            {'_empresa_id': '1', 'citacion_id': str(citacion.id)},
        )
        request.user = self.usuario
        request.session = {}
        with (
            patch.object(views, 'Verificar_empresa', return_value=views.ID_TERRAMAR),
            patch.object(views, 'usuario_puede_asociar_camion_patio', return_value=True),
            patch.object(views, 'usuario_es_asistente_despacho_empresa', return_value=True),
            patch.object(views, '_validar_rut_operacional_camion_patio', return_value={
                'valido': True, 'codigo': '', 'mensaje': '', 'rut_normalizado': '12345678-5',
            }),
            patch.object(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True),
            patch.object(views, '_asociar_camion_patio_a_citacion') as asociar,
        ):
            response = views.CAMION_PATIO_ASOCIAR(request, camion.id)
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn('no es compatible', json.loads(response.content)['message'])
        asociar.assert_not_called()

    def _asociar_y_verificar(self, empresa_id):
        camion = CAMION_PATIO.objects.select_related(
            'EP_NID', 'trazabilidad_planificacion',
        ).get(pk=self.camiones[empresa_id].id)
        citacion, otra_compatible = self.citaciones[empresa_id]['compatibles']
        if empresa_id == views.ID_ACEITES_SBH:
            transportista = citacion.PRO_NID
            transportista.SN_CRUT = '76123456-7'
            transportista.save(update_fields=['SN_CRUT'])
            camion.CPA_CCODIGO_PAIS_TELEFONO = '+56'
            camion.CPA_CTELEFONO_CONDUCTOR = '912345678'
            camion.CON_NID = CONDUCTOR.objects.create(
                EP_NID=camion.EP_NID, US_NID=self.usuario,
                CON_CNOMBRE='CONDUCTOR', CON_CAPELLIDO='MULTIPLE',
                CON_CRUT='12345678-5', CON_BHABILITADO=True,
            )
            camion.save(update_fields=[
                'CPA_CCODIGO_PAIS_TELEFONO', 'CPA_CTELEFONO_CONDUCTOR', 'CON_NID',
            ])
        logs = MagicMock()
        logs.exists.return_value = True
        siguiente = SimpleNamespace(ET_CCODIGO='ASISTENTE_RECEPCION')
        with (
            patch.object(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True),
            patch.object(views, '_copiar_datos_camion_patio_a_citacion', return_value=[SimpleNamespace(id=1)]),
            patch.object(views, '_copiar_adjuntos_camion_patio_a_citacion', return_value=[]),
            patch.object(views, '_preparar_citacion_patio_para_revision_ar', return_value=siguiente) as continuar,
            patch.object(views, 'registrar_log_camion_no_planificado'),
            patch.object(views.SYSLOGGER.objects, 'filter', return_value=logs),
            patch.object(views.SYSLOGGER.objects, 'create', return_value=SimpleNamespace(id=91)),
        ):
            views._asociar_camion_patio_a_citacion(
                camion=camion,
                citacion=citacion,
                usuario=self.usuario,
                empresa=camion.EP_NID,
                origen='ASOCIACION_MANUAL',
            )

        camion.refresh_from_db()
        traza = CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.get(CPA_NID=camion)
        self.assertEqual(camion.CI_NID_id, citacion.id)
        self.assertEqual(camion.CPA_CESTADO, CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        self.assertEqual(traza.CI_NID_id, citacion.id)
        self.assertEqual(traza.PL_NID_id, citacion.PL_NID_id)
        self.assertEqual(traza.CPTR_CRESULTADO_BUSQUEDA, 'GUARDIA_MULTIPLE')
        self.assertTrue(traza.CPTR_BCARGADO_DESDE_PLANIFICACION)
        continuar.assert_called_once()
        self.assertNotIn(
            camion.id,
            {item['id'] for item in self._abrir_modal(otra_compatible)},
        )

    def test_asociar_terramar_actualiza_camion_traza_y_oculta_otras_candidatas(self):
        self._asociar_y_verificar(views.ID_TERRAMAR)

    def test_asociar_sbh_actualiza_camion_traza_y_oculta_otras_candidatas(self):
        self._asociar_y_verificar(views.ID_ACEITES_SBH)

    def _preparar_planificacion_terramar_con_datos(self):
        camion = self.camiones[views.ID_TERRAMAR]
        citacion = self.citaciones[views.ID_TERRAMAR]['compatibles'][0]
        camion.CPA_CNOMBRE_CONDUCTOR = ''
        camion.CPA_CRUT_CONDUCTOR = ''
        camion.CPA_CTRANSPORTISTA_DECLARADO = ''
        camion.save(update_fields=[
            'CPA_CNOMBRE_CONDUCTOR', 'CPA_CRUT_CONDUCTOR',
            'CPA_CTRANSPORTISTA_DECLARADO',
        ])
        conductor = CONDUCTOR.objects.create(
            EP_NID=self.empresas[views.ID_TERRAMAR],
            CON_CNOMBRE='YAKSON', CON_CAPELLIDO='RAMIREZ',
            CON_CRUT='26200966-1', CON_CTELEFONO='933560575',
            CON_CCODIGO_PAIS_TELEFONO='+56', CON_BHABILITADO=True,
        )
        citacion.CON_NID = conductor
        citacion.CI_CNUMERODOCUMENTO = 'GUIA-123'
        citacion.save(update_fields=['CON_NID', 'CI_CNUMERODOCUMENTO'])
        CITACION_DESPACHO_DETALLE.objects.filter(CI_NID=citacion).update(
            CDD_CCONDUCTOR='YAKSON RAMIREZ',
            CDD_CTELEFONO_CONDUCTOR='933560575',
            CDD_CCODIGO_PAIS_TELEFONO='+56',
            CDD_CEMPRESA_TRANSPORTE='TRANSPORTISTA PLANIFICADO',
            CDD_CSAP_CLIENTE_NOMBRE='CLIENTE PLANIFICADO',
            CDD_CSAP_NOMBRE_PRODUCTO='HARINA DE VISCERA 65%',
            CDD_CCONTENEDOR_CRT='MSNU9325080',
        )
        return camion, citacion, conductor

    def _post_asociar_terramar(self, camion, citacion):
        request = RequestFactory().post(
            f'/camiones-patio/{camion.id}/asociar/',
            {'_empresa_id': '1', 'citacion_id': str(citacion.id)},
        )
        request.user = self.usuario
        request.session = {}
        resultado = {
            'datos_guardados': [], 'adjuntos_guardados': [],
            'log_asociacion': SimpleNamespace(id=1),
            'siguiente_etapa': SimpleNamespace(ET_CCODIGO='REVISION'),
        }
        with (
            patch.object(views, 'Verificar_empresa', return_value=views.ID_TERRAMAR),
            patch.object(views, 'usuario_puede_asociar_camion_patio', return_value=True),
            patch.object(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True),
            patch.object(views, '_asociar_camion_patio_a_citacion', return_value=resultado) as asociar,
        ):
            response = views.CAMION_PATIO_ASOCIAR(request, camion.id)
        return response, asociar

    def test_despacho_terramar_completa_otros_faltantes_sin_inferir_transportista(self):
        camion, citacion, conductor = self._preparar_planificacion_terramar_con_datos()
        response, asociar = self._post_asociar_terramar(camion, citacion)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(json.loads(response.content)['success'])
        asociar.assert_called_once()
        camion.refresh_from_db()
        self.assertEqual(camion.CON_NID_id, conductor.id)
        self.assertEqual(camion.CPA_CNOMBRE_CONDUCTOR, 'YAKSON RAMIREZ')
        self.assertEqual(camion.CPA_CRUT_CONDUCTOR, '26200966-1')
        self.assertEqual(camion.CPA_CTELEFONO_CONDUCTOR, '933560575')
        self.assertEqual(camion.CPA_CTRANSPORTISTA_DECLARADO, '')
        self.assertEqual(camion.CPA_CCLIENTE_DECLARADO, 'CLIENTE PLANIFICADO')
        self.assertEqual(camion.CPA_CINSUMO_DECLARADO_GUIA, 'HARINA DE VISCERA 65%')
        self.assertEqual(camion.CPA_CNUMERO_GUIA, 'GUIA-123')
        self.assertEqual(camion.CPA_CLOTE_CONTENEDOR, 'MSNU9325080')

    def test_despacho_terramar_solo_patente_sin_trazabilidad_recupera_documento(self):
        camion, citacion, _ = self._preparar_planificacion_terramar_con_datos()
        CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects.filter(CPA_NID=camion).delete()

        response, asociar = self._post_asociar_terramar(camion, citacion)

        self.assertEqual(response.status_code, 200, response.content)
        asociar.assert_called_once()
        camion.refresh_from_db()
        self.assertEqual(camion.CPA_CRUT_CONDUCTOR, '26200966-1')

    def test_despacho_terramar_no_sobrescribe_identidad_real_de_patio(self):
        camion, citacion, _ = self._preparar_planificacion_terramar_con_datos()
        camion.CPA_CNOMBRE_CONDUCTOR = 'OTRO CONDUCTOR'
        camion.CPA_CRUT_CONDUCTOR = '12345678-5'
        camion.CPA_CTRANSPORTISTA_DECLARADO = 'TRANSPORTISTA REAL'
        camion.save(update_fields=[
            'CPA_CNOMBRE_CONDUCTOR', 'CPA_CRUT_CONDUCTOR',
            'CPA_CTRANSPORTISTA_DECLARADO',
        ])

        response, asociar = self._post_asociar_terramar(camion, citacion)

        self.assertEqual(response.status_code, 200, response.content)
        asociar.assert_called_once()
        camion.refresh_from_db()
        self.assertEqual(camion.CPA_CNOMBRE_CONDUCTOR, 'OTRO CONDUCTOR')
        self.assertEqual(camion.CPA_CRUT_CONDUCTOR, '12345678-5')
        self.assertEqual(camion.CPA_CTRANSPORTISTA_DECLARADO, 'TRANSPORTISTA REAL')
        self.assertIsNone(camion.CON_NID_id)

    def test_despacho_terramar_sin_documento_sigue_rechazado(self):
        camion, citacion, _ = self._preparar_planificacion_terramar_con_datos()
        citacion.CON_NID = None
        citacion.save(update_fields=['CON_NID'])
        CITACION_DESPACHO_DETALLE.objects.filter(CI_NID=citacion).update(
            CDD_CCONDUCTOR='SIN DOCUMENTO',
        )

        response, asociar = self._post_asociar_terramar(camion, citacion)

        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('documento del conductor', json.loads(response.content)['message'])
        asociar.assert_not_called()
        camion.refresh_from_db()
        self.assertFalse(camion.CPA_CRUT_CONDUCTOR)

    def test_despacho_terramar_no_copia_de_otra_empresa_o_patente(self):
        camion, citacion, _ = self._preparar_planificacion_terramar_con_datos()
        citacion_sbh = self.citaciones[views.ID_ACEITES_SBH]['compatibles'][0]
        citacion_otra_patente = self.citaciones[views.ID_TERRAMAR]['incompatible']
        self.assertEqual(
            views._datos_faltantes_camion_patio_despacho_terramar(camion, citacion_sbh),
            {},
        )
        self.assertEqual(
            views._datos_faltantes_camion_patio_despacho_terramar(camion, citacion_otra_patente),
            {},
        )
        response, asociar = self._post_asociar_terramar(camion, citacion_otra_patente)
        self.assertEqual(response.status_code, 409, response.content)
        asociar.assert_not_called()
        camion.refresh_from_db()
        self.assertFalse(camion.CPA_CRUT_CONDUCTOR)

    def test_despacho_terramar_muestra_datos_planificados_sin_guardarlos(self):
        camion, citacion, _ = self._preparar_planificacion_terramar_con_datos()
        otra_compatible = self.citaciones[views.ID_TERRAMAR]['compatibles'][1]
        otra_compatible.CI_BHABILITADO = False
        otra_compatible.save(update_fields=['CI_BHABILITADO'])
        otra_patente = self.citaciones[views.ID_TERRAMAR]['incompatible']
        otra_patente.CI_BHABILITADO = False
        otra_patente.save(update_fields=['CI_BHABILITADO'])
        request = RequestFactory().get(f'/camiones-patio/{camion.id}/detalle/')
        request.user = self.usuario
        request.session = {}

        with patch.object(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True):
            data = json.loads(views._detalle_camion_patio_response(camion, request).content)

        self.assertEqual([item['id'] for item in data['citaciones']], [citacion.id])
        self.assertEqual(data['citaciones'][0]['rut_conductor'], '26200966-1')
        self.assertEqual(data['camion']['datos_planificacion_sugeridos']['rut_conductor'], '26200966-1')
        self.assertEqual(data['camion']['citacion_planificacion_sugerida_id'], citacion.id)
        camion.refresh_from_db()
        self.assertFalse(camion.CPA_CRUT_CONDUCTOR)

