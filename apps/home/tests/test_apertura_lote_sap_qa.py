from copy import deepcopy
from types import SimpleNamespace
from unittest import skip
from unittest.mock import patch
from requests import HTTPError, Response

from django.test import SimpleTestCase, TestCase
from django.core.exceptions import ValidationError
from apps.home.services import apertura_lote as local, apertura_lote_sap as sap
from apps.home.services.apertura_lote_sap import codigos_terraview as codigos_terraview_real
from apps.home.tests import test_apertura_lote_registro as fixtures


@skip('IntegraciÃ³n de lotes en borrador retirada; pruebas conservadas como historial.')
class PreparacionSapQaTests(TestCase):
    setUpTestData = classmethod(fixtures.AperturaLoteRegistroTests.setUpTestData.__func__)
    crear_citacion = fixtures.AperturaLoteRegistroTests.crear_citacion
    detalle = fixtures.AperturaLoteRegistroTests.detalle
    request = fixtures.AperturaLoteRegistroTests.request

    def setUp(self):
        fixtures.AperturaLoteRegistroTests.setUp(self)
        operacional = self.citacion.detalle_operacional
        operacional.CDO_CCODIGO_SAP = 'ITEM-QA'
        operacional.CDO_CDOCENTRY = '123'
        operacional.save(update_fields=['CDO_CCODIGO_SAP', 'CDO_CDOCENTRY'])
        self.request({**self.detalle(), 'accion': 'guardar'})
        sap.persistir(self.citacion, self.actor, {'docentry': 88})
        patch.object(sap, 'configuracion_qa', return_value=SimpleNamespace(company_db='QA')).start()
        patch.object(sap.traza, 'condicion', return_value=True).start()
        patch.object(local, 'peso_real_confirmado_kg', return_value=None).start()
        self.client = patch.object(sap, 'SapServiceLayerClient').start().return_value
        patch.object(sap.nomenclatura, 'campos_sernapesca', return_value={'U_ItemSerna': 10, 'U_FolioSerna': 10, 'U_SUI': 50}).start()
        patch.object(sap.nomenclatura, 'correlativo', return_value=109).start()
        self.hana = patch.object(sap, 'codigos_hana', return_value={'ODBN': set(), 'OBTN': set()}).start()
        self.terraview = patch.object(sap, 'codigos_terraview', return_value=set()).start()
        self.documento = {'DocEntry': 88, 'DocObjectCode': 'oPurchaseDeliveryNotes', 'DocumentLines': [{'LineNum': 0, 'ItemCode': 'ITEM-QA', 'BaseEntry': 123, 'BaseLine': 0, 'Quantity': 1, 'BatchNumbers': []}]}
        def get_json(path, context):
            if path == 'Drafts(88)':
                return deepcopy(self.documento)
            if path == 'PurchaseOrders(123)':
                return {'DocEntry': 123, 'DocumentLines': [{'ItemCode': 'ITEM-QA', 'LineNum': 0, 'UnitsOfMeasurment': 1, 'UoMCode': 'UNIDAD_QA'}]}
            if path.startswith('Items('):
                return {'ManageBatchNumbers': 'tYES'}
            if path.startswith('Drafts?'):
                return {'value': []}
            raise AssertionError(path)
        self.client.get_json.side_effect = get_json
        def patch_draft(pk, payload, **kwargs):
            originales = {linea['LineNum']: linea for linea in self.documento['DocumentLines']}
            self.documento['DocumentLines'] = [{**originales.get(linea['LineNum'], {}), **deepcopy(linea)} for linea in payload['DocumentLines']]
            return {'status_code': 204, 'data': {}}
        self.client.patch_draft.side_effect = patch_draft

    def test_patch_lectura_fechas_y_reintento_sin_duplicados(self):
        version = local.cargar(self.citacion)['version']
        resultado = sap.preparar(self.citacion, self.actor, version)
        self.assertTrue(resultado['success'], resultado)
        batches = resultado['payload']['DocumentLines'][0]['BatchNumbers']
        self.assertEqual(len(batches), 6)
        self.assertTrue(all('ManufacturingDate' in batch and 'ExpiryDate' in batch for batch in batches))
        self.assertTrue(all('Sernapesca' not in batch and batch['U_SUI'].startswith('SUI-') for batch in batches))
        self.assertTrue(all(batch['U_ItemSerna'] in {'SERNA-A', 'SERNA-B'} for batch in batches))
        self.assertTrue(all('U_FolioSerna' not in batch for batch in batches))
        self.assertEqual(batches[0]['BatchNumber'], 'LOTE-MP-ITEM-QA-109-01-01')
        self.assertEqual(batches[-1]['BatchNumber'], 'LOTE-MP-ITEM-QA-109-01-06')
        repetido = sap.preparar(self.citacion, self.actor, version)
        self.assertTrue(repetido['reused'])
        self.client.patch_draft.assert_called_once()
        self.client.post_draft.assert_not_called()
        self.assertEqual(local.resultados(self.citacion)[0]['estado'], 'preparado')
        self.assertEqual(local.resumen(self.citacion)['docentries'], [])

    def test_sin_configuracion_envia_valores_guardados_y_no_bloquea(self):
        sap.traza.condicion.return_value = None
        resultado = sap.preparar(self.citacion, self.actor, local.cargar(self.citacion)['version'])
        self.assertTrue(resultado['success'], resultado)
        lotes = resultado['payload']['DocumentLines'][0]['BatchNumbers']
        self.assertEqual(len(lotes), 6)
        self.assertTrue(all(lote['U_SUI'].startswith('SUI-') and lote['U_ItemSerna']
                            for lote in lotes))
        self.assertTrue(all('U_FolioSerna' not in lote for lote in lotes))

    def test_sin_configuracion_permite_campos_sernapesca_vacios(self):
        sap.traza.condicion.return_value = None
        detalle = local.cargar(self.citacion)
        for grupo in detalle['grupos']:
            for fila in grupo['filas']:
                fila['sui_reporte'] = ''
                fila['sernapesca'] = ''
        local.guardar(self.citacion, self.actor, detalle, 'UNIDAD_QA')
        resultado = sap.preparar(self.citacion, self.actor, detalle['version'] + 1)
        self.assertTrue(resultado['success'], resultado)
        for lote in resultado['payload']['DocumentLines'][0]['BatchNumbers']:
            self.assertNotIn('U_SUI', lote)
            self.assertNotIn('U_ItemSerna', lote)

    def test_timeout_se_concilia_con_lectura_sin_otro_patch(self):
        original = self.client.patch_draft.side_effect
        def timeout(*args, **kwargs):
            original(*args, **kwargs)
            raise TimeoutError('Simulado tras aplicar PATCH')
        self.client.patch_draft.side_effect = timeout
        version = local.cargar(self.citacion)['version']
        self.assertFalse(sap.preparar(self.citacion, self.actor, version)['success'])
        self.assertTrue(sap.preparar(self.citacion, self.actor, version)['reused'])
        self.client.patch_draft.assert_called_once()
        self.assertEqual(local.resultados(self.citacion)[0]['estado'], 'preparado')
        self.assertIn('respuesta_inicial', local.resultados(self.citacion)[0])

    def test_preview_no_crea_ni_actualiza_ni_persiste(self):
        anterior = sap.estado(self.citacion)
        preview = sap.previsualizar(self.citacion)
        self.assertEqual(preview['endpoint'], '/Drafts(88)')
        self.client.patch_draft.assert_not_called()
        self.client.post_draft.assert_not_called()
        self.assertEqual(sap.estado(self.citacion), anterior)

    def test_preview_y_patch_usan_el_mismo_json(self):
        preview = sap.previsualizar(self.citacion)
        resultado = sap.preparar(self.citacion, self.actor,
                                local.cargar(self.citacion)['version'],
                                huella_previsualizada=preview['huella_payload'])
        self.assertTrue(resultado['success'], resultado)
        self.assertEqual(resultado['payload'], preview['payload'])
        self.assertEqual(self.client.patch_draft.call_args.args[1], preview['payload'])

    def test_vista_previa_obsoleta_impide_patch(self):
        resultado = sap.preparar(self.citacion, self.actor,
                                local.cargar(self.citacion)['version'],
                                huella_previsualizada='huella-obsoleta')
        self.assertFalse(resultado['success'])
        self.assertIn('JSON de lotes', resultado['message'])
        self.client.patch_draft.assert_not_called()

    def test_preview_sin_borrador_muestra_post_y_patch_previstos(self):
        sap.persistir(self.citacion, self.actor, {})
        creacion = {'DocDate': '2026-12-02', 'DocumentLines': [
            {'ItemCode': 'ITEM-QA', 'Quantity': 10.125003, 'LineTotal': 10}]}
        with patch.object(sap.technical, 'build_goods_receipt_draft_preview',
                          return_value={'payload': creacion, 'errors': []}), \
             patch.object(sap.sap_di_api, '_rows', return_value=[{'MainCurncy': 'USD', 'SysCurrncy': 'USD'}]):
            preview = sap.previsualizar(self.citacion)
        self.assertEqual(preview['method'], 'POST + PATCH')
        self.assertEqual(preview['payload_creacion']['NumAtCard'], f'TVQA-AP-{self.citacion.pk}')
        self.assertNotIn('BatchNumbers', preview['payload_creacion']['DocumentLines'][0])
        self.assertEqual(len(preview['payload']['DocumentLines'][0]['BatchNumbers']), 6)
        self.client.post_draft.assert_not_called()
        self.client.patch_draft.assert_not_called()

    def test_reintento_y_preview_conservan_codigos_aunque_avance_contador(self):
        version = local.cargar(self.citacion)['version']
        resultado = sap.preparar(self.citacion, self.actor, version)
        codigos = {lote['BatchNumber'] for lote in resultado['payload']['DocumentLines'][0]['BatchNumbers']}
        self.hana.return_value = {'ODBN': codigos, 'OBTN': set()}
        with patch.object(sap.nomenclatura, 'correlativo', return_value=999):
            preview = sap.previsualizar(self.citacion)
            self.assertEqual(preview['payload'], resultado['payload'])
            self.assertTrue(sap.preparar(self.citacion, self.actor, version)['reused'])
        self.client.patch_draft.assert_called_once()

    def test_reintento_con_lectura_distinta_reutiliza_codigos_del_mismo_borrador(self):
        version = local.cargar(self.citacion)['version']
        primero = sap.preparar(self.citacion, self.actor, version)
        codigos = {lote['BatchNumber'] for lote in primero['payload']['DocumentLines'][0]['BatchNumbers']}
        self.hana.return_value = {'ODBN': codigos, 'OBTN': set()}
        self.documento['DocumentLines'][0]['BatchNumbers'][0]['Quantity'] = 999
        with patch.object(sap.nomenclatura, 'correlativo', return_value=999):
            preview = sap.previsualizar(self.citacion)
        self.assertEqual(preview['payload'], primero['payload'])
        self.client.patch_draft.assert_called_once()

    def test_rechazo_http_distinto_de_timeout_y_reintento_permitido(self):
        correcto = self.client.patch_draft.side_effect
        response = Response()
        response.status_code = 400
        response._content = b'{"error":{"message":"Rechazo de prueba"}}'
        self.client.patch_draft.side_effect = HTTPError('Rechazo de prueba', response=response)
        version = local.cargar(self.citacion)['version']
        self.assertFalse(sap.preparar(self.citacion, self.actor, version)['success'])
        self.assertEqual(sap.estado(self.citacion)['fase'], 'patch_rechazado')
        self.assertEqual(local.resultados(self.citacion)[0]['estado'], 'rechazado')
        self.client.patch_draft.side_effect = correcto
        self.assertTrue(sap.preparar(self.citacion, self.actor, version)['success'])
        self.assertEqual(local.resumen(self.citacion)['estado'], 'Guardado · pendiente de SAP')

    def test_timeout_sin_coincidencia_bloquea_nuevo_envio(self):
        self.client.patch_draft.side_effect = TimeoutError('Resultado incierto')
        version = local.cargar(self.citacion)['version']
        self.assertFalse(sap.preparar(self.citacion, self.actor, version)['success'])
        self.assertFalse(sap.preparar(self.citacion, self.actor, version)['success'])
        self.client.patch_draft.assert_called_once()

    def test_colision_se_consulta_en_detalle_aunque_coleccion_omita_lotes(self):
        original = self.client.get_json.side_effect
        def get_json(path, context):
            if path.startswith('Drafts?'):
                return {'value': [{'DocEntry': 99, 'DocumentLines': [{'ItemCode': 'ITEM-QA'}]}]}
            if path == 'Drafts(99)':
                return {'DocEntry': 99, 'DocumentLines': [{'ItemCode': 'ITEM-QA', 'BatchNumbers': [{'BatchNumber': 'LOTE-MP-ITEM-QA-109-01-01'}]}]}
            return original(path, context)
        self.client.get_json.side_effect = get_json
        version = local.cargar(self.citacion)['version']
        resultado = sap.preparar(self.citacion, self.actor, version)
        self.assertTrue(resultado['success'], resultado)
        self.assertEqual(resultado['payload']['DocumentLines'][0]['BatchNumbers'][0]['BatchNumber'],
                         'LOTE-MP-ITEM-QA-110-01-01')
        self.client.patch_draft.assert_called_once()

    def test_busca_correlativo_libre_en_odbn_obtn_y_terraview(self):
        self.hana.return_value = {
            'ODBN': {'LOTE-MP-ITEM-QA-109-01-01'},
            'OBTN': {'LOTE-MP-ITEM-QA-110-01-02'},
        }
        self.terraview.return_value = {'LOTE-MP-ITEM-QA-111-01-03'}
        preview = sap.previsualizar(self.citacion)
        self.assertEqual(preview['payload']['DocumentLines'][0]['BatchNumbers'][0]['BatchNumber'],
                         'LOTE-MP-ITEM-QA-112-01-01')
        resultado = sap.preparar(self.citacion, self.actor, local.cargar(self.citacion)['version'])
        self.assertTrue(resultado['success'], resultado)
        self.assertEqual(resultado['payload'], preview['payload'])

    def test_reserva_asignaciones_activas_de_otra_citacion_en_terraview(self):
        otra = self.crear_citacion()
        sap.persistir(otra, self.actor, {
            'fase': 'patch_pendiente',
            'payload': {'DocumentLines': [{'ItemCode': 'ITEM-QA'}]},
            'asignaciones': [{'fila_id': 'FILA-OTRA', 'batch_number': 'LOTE-MP-ITEM-QA-113-01-01'}],
        })
        self.assertEqual(codigos_terraview_real('ITEM-QA', self.citacion),
                         {'LOTE-MP-ITEM-QA-113-01-01'})
        otra.CI_BARCHIVADO = True
        otra.save(update_fields=['CI_BARCHIVADO'])
        self.assertEqual(codigos_terraview_real('ITEM-QA', self.citacion), set())

    def test_lectura_detecta_producto_erroneo_y_conserva_folio_manual(self):
        version = local.cargar(self.citacion)['version']
        resultado = sap.preparar(self.citacion, self.actor, version)
        documento = deepcopy(self.documento)
        documento['DocumentLines'][0]['BatchNumbers'][0]['U_ItemSerna'] = 'INCORRECTO'
        self.assertFalse(sap.lectura_correcta(documento, resultado['payload']))
        self.documento['DocumentLines'][0]['BatchNumbers'][0]['U_FolioSerna'] = 'MANUAL123'
        self.assertTrue(sap.lectura_correcta(self.documento, resultado['payload']))
        self.assertTrue(sap.preparar(self.citacion, self.actor, version)['reused'])
        self.client.patch_draft.assert_called_once()

    def test_http_204_sin_fecha_no_confirma_y_nombra_el_campo(self):
        original = self.client.patch_draft.side_effect

        def patch_sin_fecha(*args, **kwargs):
            respuesta = original(*args, **kwargs)
            self.documento['DocumentLines'][0]['BatchNumbers'][2]['ExpiryDate'] = None
            return respuesta

        self.client.patch_draft.side_effect = patch_sin_fecha
        version = local.cargar(self.citacion)['version']
        resultado = sap.preparar(self.citacion, self.actor, version)
        self.assertFalse(resultado['success'])
        self.assertEqual(resultado['respuesta_sap']['status_code'], 204)
        self.assertIn('ExpiryDate', resultado['message'])
        self.assertIn('LOTE-MP-ITEM-QA-109-01-03', resultado['message'])
        self.assertEqual(local.resultados(self.citacion)[0]['estado'], 'no_confirmado')

    def test_http_204_sin_sui_por_lote_no_confirma(self):
        original = self.client.patch_draft.side_effect

        def patch_sin_sui(*args, **kwargs):
            respuesta = original(*args, **kwargs)
            self.documento['DocumentLines'][0]['BatchNumbers'][1].pop('U_SUI')
            return respuesta

        self.client.patch_draft.side_effect = patch_sin_sui
        resultado = sap.preparar(self.citacion, self.actor, local.cargar(self.citacion)['version'])
        self.assertFalse(resultado['success'])
        self.assertIn('U_SUI', resultado['message'])
        self.assertEqual(local.resultados(self.citacion)[0]['estado'], 'no_confirmado')

    def test_http_204_con_sui_intercambiados_identifica_ambos_lotes(self):
        original = self.client.patch_draft.side_effect

        def patch_intercambia_sui(*args, **kwargs):
            respuesta = original(*args, **kwargs)
            lotes = self.documento['DocumentLines'][0]['BatchNumbers']
            lotes[0]['U_SUI'], lotes[1]['U_SUI'] = lotes[1]['U_SUI'], lotes[0]['U_SUI']
            return respuesta

        self.client.patch_draft.side_effect = patch_intercambia_sui
        resultado = sap.preparar(self.citacion, self.actor, local.cargar(self.citacion)['version'])
        self.assertFalse(resultado['success'])
        self.assertEqual(resultado['respuesta_sap']['status_code'], 204)
        self.assertIn('LOTE-MP-ITEM-QA-109-01-01: U_SUI', resultado['diferencias'])
        self.assertIn('LOTE-MP-ITEM-QA-109-01-02: U_SUI', resultado['diferencias'])
        self.assertEqual(local.resultados(self.citacion)[0]['estado'], 'no_confirmado')

    def test_no_modifica_borrador_si_hay_folio_manual(self):
        codigo = 'LOTE-MP-ITEM-QA-109-01-01'
        self.documento['DocumentLines'][0]['BatchNumbers'] = [
            {'BatchNumber': codigo, 'U_FolioSerna': 'MANUAL123'}]
        resultado = sap.preparar(self.citacion, self.actor, local.cargar(self.citacion)['version'])
        self.assertFalse(resultado['success'])
        self.assertIn('U_FolioSerna', resultado['message'])
        self.assertEqual(self.documento['DocumentLines'][0]['BatchNumbers'][0]['U_FolioSerna'], 'MANUAL123')
        self.client.patch_draft.assert_not_called()

    def test_no_actualiza_borrador_referenciado_por_otra_citacion(self):
        self.documento['NumAtCard'] = 'TVQA-AP-99999'
        resultado = sap.preparar(self.citacion, self.actor, local.cargar(self.citacion)['version'])
        self.assertFalse(resultado['success'])
        self.client.patch_draft.assert_not_called()

    def test_no_reemplaza_coleccion_si_desapareceria_folio_manual(self):
        self.documento['DocumentLines'][0]['BatchNumbers'] = [
            {'BatchNumber': 'LOTE-MANUAL-PREVIO', 'U_FolioSerna': 'MANUAL123'}]
        resultado = sap.preparar(self.citacion, self.actor, local.cargar(self.citacion)['version'])
        self.assertFalse(resultado['success'])
        self.assertIn('U_FolioSerna', resultado['message'])
        self.client.patch_draft.assert_not_called()

    def test_cambio_de_detalle_no_reemplaza_folio_manual(self):
        detalle = local.cargar(self.citacion)
        self.assertTrue(sap.preparar(self.citacion, self.actor, detalle['version'])['success'])
        self.documento['DocumentLines'][0]['BatchNumbers'][0]['U_FolioSerna'] = 'MANUAL123'
        local.guardar(self.citacion, self.actor, detalle, 'UNIDAD_QA')
        resultado = sap.preparar(self.citacion, self.actor, detalle['version'] + 1)
        self.assertFalse(resultado['success'], resultado)
        self.assertIn('U_FolioSerna', resultado['message'])
        self.assertEqual(self.documento['DocumentLines'][0]['BatchNumbers'][0]['U_FolioSerna'], 'MANUAL123')
        self.client.patch_draft.assert_called_once()


@skip('IntegraciÃ³n de lotes en borrador retirada; pruebas conservadas como historial.')
class GuardiaSapQaTests(SimpleTestCase):
    def test_consulta_reservas_por_articulo_en_odbn_y_obtn(self):
        with patch.object(sap.sap_di_api, '_rows', side_effect=[
            [{'DistNumber': 'LOTE-MP-800034-109-01-01'}],
            [{'DistNumber': 'LOTE-MP-800034-108-01-01'}],
        ]) as filas:
            reservas = sap.codigos_hana('800034')
        self.assertEqual(reservas['ODBN'], {'LOTE-MP-800034-109-01-01'})
        self.assertEqual(reservas['OBTN'], {'LOTE-MP-800034-108-01-01'})
        self.assertIn('"ODBN"', filas.call_args_list[0].args[0])
        self.assertIn('"OBTN"', filas.call_args_list[1].args[0])
        self.assertEqual(filas.call_args_list[0].args[1], ['800034'])
        self.assertEqual(filas.call_args_list[1].args[1], ['800034'])

    def test_metadatos_exigen_los_udf_en_batchnumber(self):
        xml = '<Schema><ComplexType Name="BatchNumber"><Property Name="U_ItemSerna" Type="Edm.String"/><Property Name="U_FolioSerna" Type="Edm.String"/><Property Name="U_SUI" Type="Edm.String"/></ComplexType></Schema>'
        response = SimpleNamespace(text=xml, raise_for_status=lambda: None)
        client = SimpleNamespace(_request=lambda *args, **kwargs: response)
        campos = [{'AliasID': nombre, 'TypeID': 'A', 'SizeID': 10} for nombre in ('ItemSerna', 'FolioSerna', 'SUI')]
        with patch.object(sap.nomenclatura.sap_di_api, '_rows', return_value=campos):
            self.assertEqual(sap.nomenclatura.campos_sernapesca(client), {'U_ItemSerna': 10, 'U_FolioSerna': 10, 'U_SUI': 10})
            response.text = xml.replace('Name="BatchNumber"', 'Name="DocumentLine"')
            with self.assertRaises(ValidationError):
                sap.nomenclatura.campos_sernapesca(client)

    def test_regla_fms_dos_sufijos_origen_obligatorio_y_recorte(self):
        regla = sap.nomenclatura.componer
        self.assertEqual(regla('PD 99', '800034', 109, 1, 5), 'LOTE-MP-800034-109-01-05')
        self.assertEqual(regla('EP 99', '800034', 110, 2, 3), 'LOTE-MP-800034-110-02-03')
        self.assertEqual(regla('TT 99', '800034', 111, 3, 102), 'LOTE-MP-800034-111-03-02')
        self.assertEqual(regla('OT 99', '800034', 112, 10, 11), 'LOTE-PT-800034-112-10-11')
        with self.assertRaises(ValidationError):
            regla('', '800034', 109, 1, 5)

    def test_produccion_se_bloquea_antes_de_conectar(self):
        with patch.object(sap, 'normalize_sap_environment', return_value='PROD'), patch.object(sap, 'load_config') as config:
            with self.assertRaises(ValidationError):
                sap.configuracion_qa()
            config.assert_not_called()
