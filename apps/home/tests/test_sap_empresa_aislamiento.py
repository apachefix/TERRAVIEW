import copy
import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TransactionTestCase, override_settings

from apps.home import ingreso_sap_sbh_views, sap_di_api, sap_di_proforma, views
from apps.home.models import INGRESO_SAP_SBH, OPERACION_PLANTA_LOG, CITACION_DETALLE_OPERACIONAL
from apps.home.services import ingreso_sap_sbh as ingreso, muestreo_patio as mp
from apps.home.tests import test_muestreo_patio as fixtures
from apps.home.tests.test_sbh_transporte_borrador import columnas_nombre_transporte
from apps.integrations.sap_b1 import sap_config as config, service_layer_probe as sl
from apps.integrations.sap_b1.document_destination import validate_citation_destination
from apps.integrations.sap_b1.features import qa_feature_enabled


def configuration(sbh_environment='QA'):
    values = {
        'SAP_ENVIRONMENT': 'PROD',  # Deliberadamente contradictorio con SBH QA.
        'SAP_TERRAMAR_ENVIRONMENT': 'PROD',
        'SAP_TERRAMAR_COMPANY_DB': 'SBOTERRACHILE',
        'SAP_SBH_ENVIRONMENT': sbh_environment,
        'SAP_SBH_COMPANY_DB': 'SBO_TST_SBH_USD' if sbh_environment == 'QA' else 'SBO_SBH_USD',
    }
    for prefix, host in (('SAP_TERRAMAR', 'prod'), ('SAP_SBH', sbh_environment.lower())):
        values.update({
            f'{prefix}_SL_BASE_URL': f'https://{host}.example.invalid/b1s/v1',
            f'{prefix}_SL_USERNAME': f'{host}_user',
            f'{prefix}_SL_PASSWORD': f'fake_{host}_password',
            f'{prefix}_SL_VERIFY_SSL': 'true',
            f'{prefix}_HANA_SERVER_ADDRESS': f'{host}.example.invalid',
            f'{prefix}_HANA_SERVER_PORT': '30015',
            f'{prefix}_HANA_DB_USERNAME': f'{host}_reader',
            f'{prefix}_HANA_DB_PASSWORD': f'fake_{host}_reader_password',
            f'{prefix}_SERVER': f'{host}.example.invalid:30013',
            f'{prefix}_DB_SERVER_TYPE': '9',
            f'{prefix}_USER': f'{host}_di',
            f'{prefix}_PASSWORD': f'fake_{host}_di_password',
        })
    return values


@contextmanager
def configured(values=None):
    values = values if values is not None else configuration()
    def read(name, default='', **kwargs):
        value = values.get(name, default)
        if kwargs.get('cast') is bool:
            return str(value).lower() == 'true'
        return value
    with patch.object(config, 'config', side_effect=read), patch.object(sl, 'load_env_files'), \
            patch.object(sap_di_proforma, 'config', side_effect=read):
        yield values


class SapCompanyConfigurationTests(SimpleTestCase):
    def test_same_process_alternates_companies_with_isolated_hana_sl_and_di(self):
        with configured():
            for empresa, company, environment in ((1, 'SBOTERRACHILE', 'PROD'),
                                                  (2, 'SBO_TST_SBH_USD', 'QA'),
                                                  (1, 'SBOTERRACHILE', 'PROD'),
                                                  (2, 'SBO_TST_SBH_USD', 'QA')):
                with self.subTest(empresa=empresa):
                    self.assertEqual(config.normalize_sap_environment(empresa_id=empresa), environment)
                    read = sl.load_config(empresa)
                    self.assertEqual(read, sl.load_config(empresa, for_write=True))
                    self.assertEqual(read.company_db, company)
                    self.assertEqual(sap_di_api._load_config(empresa)['CompanyDB'], company)
                    self.assertEqual(sap_di_proforma.get_sap_di_config(empresa).company_db, company)
            a, b = sl.SapServiceLayerClient(sl.load_config(1)), sl.SapServiceLayerClient(sl.load_config(2))
            self.assertIsNot(a.session, b.session)
            self.assertNotEqual(a.config.username, b.config.username)
            self.assertNotEqual(a.config.password, b.config.password)
            self.assertNotEqual(a.config.base_url, b.config.base_url)

    def test_existing_company_names_infer_environment_without_global_server(self):
        values = configuration()
        del values['SAP_TERRAMAR_ENVIRONMENT'], values['SAP_SBH_ENVIRONMENT']
        with configured(values):
            self.assertEqual(config.normalize_sap_environment(empresa_id=1), 'PROD')
            self.assertEqual(config.normalize_sap_environment(empresa_id=2), 'QA')

    def test_no_context_is_rejected_before_connecting(self):
        with configured(), patch.object(sap_di_api.dbapi, 'connect') as connection:
            with self.assertRaises(config.SapConfigError):
                config.normalize_sap_environment()
            with self.assertRaises(sl.SapServiceLayerProbeError):
                sl.load_config()
            with self.assertRaises(sap_di_api.SapDiApiError):
                sap_di_api._rows('SELECT CURRENT_DATE FROM DUMMY')
            connection.assert_not_called()

    def test_missing_sbh_configuration_never_falls_back_to_global_prod(self):
        values = {k: v for k, v in configuration().items() if not k.startswith('SAP_SBH_')}
        values.update(SAP_SL_COMPANY_DB='SBOTERRACHILE', SAP_SL_USERNAME='prod', SAP_SL_PASSWORD='fake')
        with configured(values), patch.object(sap_di_api.dbapi, 'connect') as connection:
            for write in (False, True):
                with self.assertRaisesRegex(sl.SapServiceLayerProbeError, 'SAP_SBH_COMPANY_DB'):
                    sl.load_config(2, for_write=write)
            with self.assertRaises(sap_di_api.SapDiApiError):
                sap_di_api._rows('SELECT * FROM OPOR', empresa_id=2)
            connection.assert_not_called()

    def test_missing_sbh_credentials_never_uses_terramar_credentials(self):
        values = configuration()
        del values['SAP_SBH_SL_PASSWORD'], values['SAP_SBH_HANA_DB_PASSWORD']
        values.update(SAP_SL_PASSWORD='fake_global_prod', SAP_HANA_DB_PASSWORD='fake_global_prod')
        with configured(values):
            with self.assertRaises(sl.SapServiceLayerProbeError):
                sl.load_config(2)
            with self.assertRaises(sap_di_api.SapDiApiError):
                sap_di_api._load_config(2)

    def test_qa_company_with_prod_schema_is_rejected_for_reads_and_writes(self):
        values = configuration()
        values['SAP_SBH_COMPANY_DB'] = 'SBO_SBH_USD'
        with configured(values), patch.object(sap_di_api.dbapi, 'connect') as connection:
            for write in (False, True):
                with self.assertRaisesRegex(config.SapConfigError, 'SBO_TST_SBH_USD'):
                    config.get_sap_company_db(2, for_write=write)
            with self.assertRaises(sap_di_api.SapDiApiError):
                sap_di_api._connect_hana(2)
            connection.assert_not_called()

    def test_hana_connection_uses_company_host_credentials_and_schema(self):
        with configured(), patch.object(sap_di_api.dbapi, 'connect') as connection:
            sap_di_api._connect_hana(2)
            self.assertEqual(connection.call_args.kwargs['address'], 'qa.example.invalid')
            self.assertEqual(connection.call_args.kwargs['user'], 'qa_reader')
            connection.return_value.cursor.return_value.execute.assert_called_once_with('SET SCHEMA "SBO_TST_SBH_USD"')

    def test_terramar_retains_legacy_connection_settings_but_uses_own_company(self):
        values = configuration()
        for key in list(values):
            if key.startswith(('SAP_TERRAMAR_SL_', 'SAP_TERRAMAR_HANA_')):
                values[key.replace('SAP_TERRAMAR_', 'SAP_')] = values.pop(key)
        with configured(values):
            self.assertEqual(sl.load_config(1).company_db, 'SBOTERRACHILE')
            self.assertEqual(sap_di_api._load_config(1)['CompanyDB'], 'SBOTERRACHILE')

    @override_settings(SAP_RECEPCION_PREVIEW_ENABLED=True, SAP_DESPACHO_PREVIEW_ENABLED=True)
    def test_test_flags_require_effective_qa_and_never_choose_destination(self):
        for environment in ('QA', 'PROD'):
            with self.subTest(environment=environment), configured(configuration(environment)):
                before = sl.load_config(2)
                self.assertEqual(qa_feature_enabled(2, 'SAP_RECEPCION_PREVIEW_ENABLED'), environment == 'QA')
                self.assertFalse(qa_feature_enabled(1, 'SAP_DESPACHO_PREVIEW_ENABLED'))
                with override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False, SAP_DESPACHO_PREVIEW_ENABLED=False):
                    self.assertFalse(qa_feature_enabled(2, 'SAP_RECEPCION_PREVIEW_ENABLED'))
                    self.assertEqual(sl.load_config(2), before)

    def test_future_sbh_prod_uses_prod_in_all_clients(self):
        with configured(configuration('PROD')):
            self.assertEqual(sl.load_config(2, for_write=True).company_db, 'SBO_SBH_USD')
            self.assertEqual(sap_di_api._load_config(2)['CompanyDB'], 'SBO_SBH_USD')
            self.assertEqual(sap_di_proforma.get_sap_di_config(2).environment, 'PROD')
            self.assertEqual(sl.load_config(1).company_db, 'SBOTERRACHILE')

    def test_future_prod_company_name_is_configurable_without_code_changes(self):
        values = configuration('PROD')
        values['SAP_SBH_PROD_COMPANY_DB'] = values['SAP_SBH_COMPANY_DB'] = 'SBO_SBH_PROD_VALIDADA'
        with configured(values):
            self.assertEqual(sl.load_config(2).company_db, 'SBO_SBH_PROD_VALIDADA')
            self.assertEqual(sap_di_api._load_config(2)['CompanyDB'], 'SBO_SBH_PROD_VALIDADA')


class CompanyEndpointsTests(SimpleTestCase):
    @override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False, SAP_DESPACHO_PREVIEW_ENABLED=False)
    def test_diagnostic_endpoints_reject_direct_calls_with_flags_off(self):
        request = RequestFactory().post('/')
        request.user = SimpleNamespace(is_authenticated=True)
        with configured(), patch.object(views, '_obtener_citacion_operacion_planta_ajax') as lookup:
            for endpoint in (views.ajax_operacion_planta_preview_sap_despacho,
                             views.ajax_operacion_planta_preview_update_sap_recepcion,
                             views.ajax_operacion_planta_preview_transferencia_sap_prosesa,
                             views.ajax_operacion_planta_preview_transferencia_sap_new_jersey_p3):
                with self.subTest(endpoint=endpoint.__name__):
                    self.assertEqual(endpoint(request, 999).status_code, 404)
            lookup.assert_not_called()

    @override_settings(SAP_RECEPCION_PREVIEW_ENABLED=True, SAP_DESPACHO_PREVIEW_ENABLED=True)
    def test_prod_blocks_diagnostic_endpoints_even_when_flags_are_on(self):
        request = RequestFactory().post('/')
        with configured(configuration('PROD')):
            self.assertEqual(views.ajax_operacion_planta_preview_sap_despacho(request, 999).status_code, 404)
            self.assertEqual(views.ajax_operacion_planta_preview_update_sap_recepcion(request, 999).status_code, 404)

    def test_no_document_requires_validated_company_access(self):
        request = RequestFactory().get('/')
        request.user = SimpleNamespace()
        with patch.object(views, 'Verificar_empresa', return_value=2), \
                patch.object(views, '_usuario_tiene_acceso_empresa', return_value=False):
            with self.assertRaises(sap_di_api.SapDiApiError):
                views._empresa_sap_request(request)

    @override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False, SAP_DESPACHO_PREVIEW_ENABLED=False)
    def test_real_transfer_controls_survive_prod_and_flags_off(self):
        context = dict(citacion=SimpleNamespace(pk=999), transferencia_sbh_v2=True,
                       transferencia_sbh_preview_enabled=False, transferencia_sbh_puede_final=True,
                       transferencia_sbh_puede_solicitud=True,
                       transferencia_sbh_solicitud={'estado': 'RECHAZADO', 'created': False, 'blocked': False},
                       transferencia_sbh_final={'created': False, 'blocked': False}, transferencia_sbh_peso={})
        final = render_to_string('home/CITACION/_transferencia_sbh_final.html', context)
        solicitud = render_to_string('home/CITACION/_transferencia_sbh_sap.html', context)
        self.assertIn('COMPLETAR TRANSFERENCIA SAP', final)
        self.assertIn('Reenviar solicitud a SAP', solicitud)
        self.assertNotIn('Guardar peso QA', final)
        self.assertNotIn('Previsualizar transferencia SAP', final)
        self.assertNotIn('Previsualizar solicitud SAP', solicitud)


class SyntheticEstanque39766Tests(TransactionTestCase):
    crear_citacion = fixtures.MuestreoPatioTests.crear_citacion
    camion = fixtures.MuestreoPatioTests.camion
    etapa = fixtures.MuestreoPatioTests.etapa
    derivar = fixtures.MuestreoPatioTests.derivar

    def setUp(self):
        fixtures.MuestreoPatioTests.setUpTestData.__func__(type(self))
        self.citacion = self.crear_citacion(respuesta=True)
        self.truck = self.camion(self.citacion)
        self.etapa(2)
        self.derivar()
        mp.accionar(self.citacion.pk, self.truck.pk, self.calidad, 'iniciar')
        mp.accionar(self.citacion.pk, self.truck.pk, self.calidad, 'finalizar', 'Muestra sintetica')
        mp.accionar(self.citacion.pk, self.truck.pk, self.calidad, 'aprobar', 'Aprobada')
        self.citacion.refresh_from_db()
        self.citacion.CI_CNUMERODOCUMENTO = '123'
        self.citacion.CI_CTIPODOCUMENTO = 'GD'
        self.citacion.save(update_fields=['CI_CNUMERODOCUMENTO', 'CI_CTIPODOCUMENTO'])
        CITACION_DETALLE_OPERACIONAL.objects.filter(CI_NID=self.citacion).update(
            CDO_CDOCENTRY='100', CDO_CPEDIDO_SAP='100001', CDO_CCODIGO_SAP='SYNTHETIC',
            CDO_CPROVEEDOR_CODIGO='P_SYNTHETIC', CDO_CPRODUCTOR='Proveedor sintetico',
            CDO_CTIPO_RECEPCION='NACIONAL', CDO_BREQUIERE_APERTURA_LOTE=False,
            CDO_CFECHA_VENCIMIENTO='01012028',
        )
        self.truck.CPA_CRUT_TRANSPORTISTA = '76000000-0'
        self.truck.CPA_CTRANSPORTISTA_DECLARADO = 'Transporte sintetico'
        self.truck.CPA_CRUT_CONDUCTOR = '12345678-5'
        self.truck.CPA_CTELEFONO_CONDUCTOR = '912345678'
        self.truck.CPA_CCODIGO_PAIS_TELEFONO = '+56'
        self.truck.CPA_CTIPO_RECEPCION = 'NACIONAL'
        self.truck.CPA_CFECHAVENCIMIENTOPRODUCTO = '01012028'
        self.truck.save()
        views.guardar_dato_operacion_codigo(self.citacion, views.CAMPO_PESO_INFORMADO_GUIA, '3000', self.actor)
        self.order = {'CardCode': 'P_SYNTHETIC', 'DocCurrency': 'USD', 'DiscountPercent': 0, 'DocumentLines': [dict(
            LineNum=0, ItemCode='SYNTHETIC', Quantity=10, RemainingOpenQuantity=10,
            UoMCode='MT', LineStatus='bost_Open', LineTotal=100, Currency='USD',
            UnitPrice=10, DiscountPercent=0, UnitsOfMeasurment=1)]}
        self.sap = MagicMock()
        self.sap.post_draft.return_value = {'data': {'DocEntry': 700, 'DocNum': 701}}
        def read(path, *args):
            if path.startswith('PurchaseOrders('):
                return copy.deepcopy(self.order)
            if path.startswith('Warehouses('):
                return {'WarehouseCode': 'TK18', 'Inactive': 'tNO'}
            if '?' in path:
                return {'value': []}
            return dict(DocEntry=700, DocNum=701, **copy.deepcopy(self.sap.post_draft.call_args.args[0]))
        self.sap.get_json.side_effect = read
        self.config_context = configured()
        self.values = self.config_context.__enter__()
        self.addCleanup(self.config_context.__exit__, None, None, None)

        def hana(sql, params, *, empresa_id):
            self.assertEqual(empresa_id, 2)
            if '"SYS"."TABLE_COLUMNS"' in sql:
                self.assertEqual(params, [self.values['SAP_SBH_COMPANY_DB'], 'U_NXNombreTransporte'])
                return columnas_nombre_transporte(60, 60) if self.values['SAP_SBH_ENVIRONMENT'] == 'QA' else columnas_nombre_transporte(40, 40)
            if 'JOIN POR1' in sql:
                self.assertEqual(params[:2], [100, 'SYNTHETIC'])
                return [dict(DocEntry=100, DocNum=100001, DocStatus='O', LineNum=0, ItemCode='SYNTHETIC',
                             OpenQty=10, unitMsr='MT', LineStatus='O', QryGroup10='N')]
            if 'FROM OADM' in sql:
                self.assertEqual(params, ['USD'])
                return [{'moneda_local': 'USD', 'decimales': 2}]
            raise AssertionError('Consulta HANA no prevista en el fixture de Estanque SBH')

        for target, kwargs in (
            ('apps.home.sap_di_api._rows', {'side_effect': hana}),
            ('apps.home.services.ingreso_sap_sbh.SapServiceLayerClient', {'return_value': self.sap}),
            ('apps.integrations.sap_b1.sap_recepcion.SapServiceLayerClient', {'return_value': self.sap}),
            ('apps.home.views.requiere_ruta_transportista_revision', {'return_value': False}),
            ('apps.home.views.obtener_guardias_relacionados_citacion', {'return_value': []}),
        ):
            mocker = patch(target, **kwargs)
            mocker.start()
            self.addCleanup(mocker.stop)

    def call(self, endpoint, data=None, user=None, **kwargs):
        request = RequestFactory().post('/', data or {})
        request.user = user or self.cd
        with patch.object(views, 'Verificar_empresa', return_value=2):
            return endpoint(request, self.citacion.pk, **kwargs)

    def confirm(self):
        response = self.call(views.PLANIFICACION_CITACION_ESTANQUE,
                             {'estanque': 'TK18', 'documentos_revisados': '1'})
        self.assertEqual(response.status_code, 200, response.content)

    @override_settings(SAP_RECEPCION_PREVIEW_ENABLED=True)
    def test_synthetic_39766_qa_preview_and_confirmed_draft_required_for_advance(self):
        self.assertNotEqual(self.citacion.pk, 39766)
        self.assertTrue(self.citacion.CI_BMUESTREO_PATIO)
        self.assertTrue(ingreso.aplica(self.citacion))
        self.assertFalse(ingreso.requiere_calidad_planta(self.citacion))
        self.confirm()
        self.assertTrue(ingreso.presentacion(self.citacion)['preview_enabled'])
        denied = self.call(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA, {'estanque': 'TK18'})
        self.assertEqual(denied.status_code, 409, denied.content)
        preview = self.call(ingreso_sap_sbh_views.accion, accion='preview')
        self.assertEqual(preview.status_code, 200, preview.content)
        token = json.loads(preview.content)['preparacion']['preview_token']
        result = self.call(ingreso_sap_sbh_views.accion, {'preview_token': token}, accion='borrador')
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(json.loads(result.content)['preparacion']['estado'], 'CONFIRMADO')
        self.assertEqual(self.call(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA,
                                  {'estanque': 'TK18'}).status_code, 200)
        self.sap.post_draft.assert_called_once()
        self.assertEqual(self.sap.post_draft.call_args.args[0]['DocumentLines'][0]['Quantity'], 3)
        self.assertEqual(ingreso.SapServiceLayerClient.call_args.args[0].company_db, 'SBO_TST_SBH_USD')
        self.citacion.refresh_from_db()
        self.assertTrue(self.citacion.CI_BMUESTREO_PATIO)

    @override_settings(SAP_RECEPCION_PREVIEW_ENABLED=False, SAP_DESPACHO_PREVIEW_ENABLED=False)
    def test_future_prod_operational_review_creates_token_and_draft_with_flags_off(self):
        self.values.update(configuration('PROD'))
        self.confirm()
        presentation = ingreso.presentacion(self.citacion)
        self.assertFalse(presentation['preview_enabled'])
        self.assertTrue(presentation['revision_enabled'])
        self.assertEqual(self.call(ingreso_sap_sbh_views.accion, accion='preview').status_code, 409)
        response = self.call(ingreso_sap_sbh_views.accion, accion='revision')
        self.assertEqual(response.status_code, 200, response.content)
        token = json.loads(response.content)['preparacion']['preview_token']
        self.assertEqual(self.call(ingreso_sap_sbh_views.accion, {'preview_token': token}, accion='borrador').status_code, 200)
        self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).preparacion['destino_sap']['company_db'], 'SBO_SBH_USD')
        self.sap.post_draft.assert_called_once()
        self.assertEqual(ingreso.SapServiceLayerClient.call_args.args[0].company_db, 'SBO_SBH_USD')

    def test_incomplete_transport_preserves_data_validation_and_never_posts(self):
        self.truck.CPA_CRUT_TRANSPORTISTA = ''
        self.truck.save(update_fields=['CPA_CRUT_TRANSPORTISTA'])
        self.confirm()
        response = self.call(ingreso_sap_sbh_views.accion, accion='revision')
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn('RUT', json.loads(response.content)['message'])
        self.sap.post_draft.assert_not_called()

    def test_review_preserves_role_and_confirmation_validation(self):
        self.assertEqual(self.call(ingreso_sap_sbh_views.accion, accion='revision', user=self.sin_rol).status_code, 403)
        response = self.call(ingreso_sap_sbh_views.accion, accion='revision')
        self.assertEqual(response.status_code, 409)
        self.sap.post_draft.assert_not_called()

    def test_retry_and_hana_validation_reject_changed_destination(self):
        self.confirm()
        ingreso.preparar(self.citacion, 'revision')
        self.values.update(configuration('PROD'))
        self.sap.reset_mock()
        with self.assertRaisesRegex(config.SapConfigError, 'destino SAP'):
            ingreso.generar_borrador(self.citacion, self.cd, 'old_token')
        self.sap.login.assert_not_called()
        self.sap.post_draft.assert_not_called()

    def test_advance_rejects_qa_draft_after_company_switch_to_prod(self):
        self.confirm()
        token = ingreso.preparar(self.citacion, 'revision')['preview_token']
        ingreso.generar_borrador(self.citacion, self.cd, token)
        self.values.update(configuration('PROD'))
        self.sap.reset_mock()
        response = self.call(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA, {'estanque': 'TK18'})
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn('destino SAP', json.loads(response.content)['message'])
        self.sap.login.assert_not_called()

    def test_log_company_blocks_cross_company_read_or_retry(self):
        OPERACION_PLANTA_LOG.objects.create(CI_NID=self.citacion, EP_NID_id=2, PL_NID=self.plan,
            US_NID=self.cd, OPL_CPASO='SAP_SYNTHETIC', OPL_CESTADO='COMPLETADO',
            OPL_COBSERVACION=json.dumps({'company_db': 'SBOTERRACHILE', 'response': {'DocEntry': 7}}))
        with self.assertRaisesRegex(config.SapConfigError, 'otra sociedad SAP'):
            validate_citation_destination(self.citacion)

    def test_historical_draft_without_destination_requires_reconciliation(self):
        registro = INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid4(), preparacion={'borrador_docentry': 700})
        with self.assertRaisesRegex(ValueError, 'no tiene destino SAP'):
            ingreso._validar_destino_registro(self.citacion, registro)
        self.sap.login.assert_not_called()
        self.sap.post_draft.assert_not_called()

    def test_document_company_precedes_session_company_for_read_request(self):
        request = RequestFactory().get('/', {'citacion_id': self.citacion.pk})
        request.user = self.cd
        with patch.object(views, 'Verificar_empresa', return_value=1):
            self.assertEqual(views._empresa_sap_request(request), 2)
        request.user = self.sin_rol
        with patch.object(views, '_usuario_tiene_acceso_empresa', return_value=False):
            with self.assertRaises(sap_di_api.SapDiApiError):
                views._empresa_sap_request(request)
