"""Casos sintéticos SBH; no usa las citaciones reales ni conecta a SAP."""
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from unittest import skip
from unittest.mock import patch
import uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse

from apps.home.models import EMPRESA, ITEM, PERFIL, PERFIL_USUARIO, PERMISO, USERS_EMPRESA, VISTA
from apps.home.services import apertura_lote as local, apertura_lote_sap as sap
from apps.home.services import trazabilidad_sernapesca as traza


def detalle_sintetico():
    return {'unidad': 'MT', 'numero_guia': 'GUIA-SINTETICA', 'version': 1,
            'grupos': [{'id': str(uuid.uuid4()), 'filas': [
                {'id': str(uuid.uuid4()), 'sui_reporte': sui, 'sernapesca': articulo,
                 'cantidad': cantidad, 'elaboracion': '2026-11-01', 'vencimiento': '2027-11-01'}
                for sui, articulo, cantidad in (
                    ('SUI-1', '24035', '10'), ('SUI-2', '24036', '12.76'),
                    ('SUI-1', '24035', '2.75'))]}]}


class AjusteSinteticoTests(SimpleTestCase):
    def test_integracion_de_apertura_con_borrador_queda_deshabilitada(self):
        with patch.object(sap, 'SapServiceLayerClient') as cliente, \
             patch.object(sap.nomenclatura, 'correlativo') as correlativo:
            for accion, argumentos in (
                    (sap.previsualizar, (SimpleNamespace(),)),
                    (sap.preparar, (SimpleNamespace(), SimpleNamespace(), 1)),
                    (sap.generar_patch, (SimpleNamespace(), SimpleNamespace(), detalle_sintetico())),
                    (sap.construir_actualizacion_pesaje, (SimpleNamespace(), {}))):
                with self.subTest(accion=accion.__name__), self.assertRaises(ValidationError):
                    accion(*argumentos)
            cliente.assert_not_called()
            correlativo.assert_not_called()

    def test_sui_distintos_y_repetidos_se_conservan(self):
        detalle = detalle_sintetico()
        limpio = local.validar(detalle, para_sap=True)
        self.assertEqual([f['sui_reporte'] for f in limpio['grupos'][0]['filas']],
                         ['SUI-1', 'SUI-2', 'SUI-1'])
        self.assertNotEqual(limpio['grupos'][0]['filas'][0]['sui_reporte'],
                            limpio['grupos'][0]['filas'][0]['sernapesca'])
        sin_serna = deepcopy(detalle)
        sin_serna['grupos'][0]['filas'][0].update(sui_reporte='', sernapesca='')
        with self.assertRaises(ValidationError):
            local.validar(sin_serna, para_sap=True, requiere_serna=False)
        with self.assertRaises(ValidationError):
            local.validar(sin_serna)

    def test_solo_ticket_confirmado_aporta_peso_real(self):
        from apps.home import views
        from apps.integrations.sap_b1 import sap_recepcion
        with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=False), \
             patch.object(sap_recepcion, 'get_exit_weight_from_citation') as obtener:
            self.assertIsNone(local.peso_real_confirmado_kg(SimpleNamespace()))
            obtener.assert_not_called()
        with patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True), \
             patch.object(sap_recepcion, 'get_exit_weight_from_citation', return_value=Decimal('25200')):
            self.assertEqual(local.peso_real_confirmado_kg(SimpleNamespace()), Decimal('25200'))

    def test_ajuste_negativo_y_positivo_solo_ultimo_sin_duplicar(self):
        detalle = detalle_sintetico()
        originales = deepcopy(detalle)
        ids = [f['id'] for f in detalle['grupos'][0]['filas']]
        negativo = local.ajuste_pesaje(detalle, Decimal('25200'))
        self.assertEqual(negativo['total_declarado'], '25.51')
        self.assertEqual(negativo['total_real'], '25.2')
        self.assertEqual(negativo['diferencia'], '-0.31')
        self.assertEqual([negativo['cantidades'][i] for i in ids], ['10', '12.76', '2.44'])
        self.assertEqual(local.ajuste_pesaje(detalle, Decimal('25200')), negativo)
        positivo = local.ajuste_pesaje(detalle, Decimal('26000'))
        self.assertEqual([positivo['cantidades'][i] for i in ids], ['10', '12.76', '3.24'])
        self.assertEqual(detalle, originales)

    def test_pendiente_y_ultimo_no_positivo(self):
        detalle = detalle_sintetico()
        pendiente = local.ajuste_pesaje(detalle)
        self.assertTrue(pendiente['pendiente'])
        self.assertEqual(pendiente['cantidades'][detalle['grupos'][0]['filas'][-1]['id']], '2.75')
        with self.assertRaisesMessage(ValidationError, 'cero o negativo'):
            local.ajuste_pesaje(detalle, Decimal('22760'))

    @skip('ActualizaciÃ³n de lotes en borrador retirada; prueba conservada como historial.')
    def test_actualizacion_posterior_usa_mismos_codigos_y_no_toca_folio_sap(self):
        detalle = detalle_sintetico()
        filas = detalle['grupos'][0]['filas']
        codigos = ['LOTE-QA-01', 'LOTE-QA-02', 'LOTE-QA-03']
        lotes = [{'BatchNumber': codigo, 'Quantity': float(fila['cantidad']),
                  'ManufacturingDate': fila['elaboracion'], 'ExpiryDate': fila['vencimiento'],
                  'U_ItemSerna': fila['sernapesca'], 'U_SUI': fila['sui_reporte']}
                 for codigo, fila in zip(codigos, filas)]
        estado = {'fase': 'preparado', 'version': 1,
                  'payload': {'DocumentLines': [{'ItemCode': 'SKU-QA', 'BatchNumbers': lotes}]},
                  'asignaciones': [{'fila_id': f['id'], 'batch_number': codigo}
                                  for codigo, f in zip(codigos, filas)]}
        with patch.object(local, 'cargar', return_value=detalle), \
             patch.object(sap, 'estado', return_value=estado), \
             patch.object(local, 'peso_real_confirmado_kg', return_value=Decimal('25200')):
            payload, ajuste = sap.construir_actualizacion_pesaje(
                SimpleNamespace(), {'DocumentLines': [{'ItemCode': 'SKU-QA', 'Quantity': 25.51}]})
        self.assertEqual(payload['DocumentLines'][0]['Quantity'], 25.2)
        self.assertEqual([b['Quantity'] for b in payload['DocumentLines'][0]['BatchNumbers']], [10, 12.76, 2.44])
        documento = {'DocumentLines': [{'ItemCode': 'SKU-QA', 'Quantity': 25.2,
                                        'BatchNumbers': deepcopy(lotes)}]}
        enviado = sap.preservar_folios_actualizacion(payload, documento)
        self.assertNotIn('U_FolioSerna', enviado['DocumentLines'][0]['BatchNumbers'][1])
        documento['DocumentLines'][0]['BatchNumbers'][1]['Quantity'] = 12.76
        self.assertEqual(sap.diferencias_lectura(documento, enviado, documento), ['LOTE-QA-03: Quantity'])
        documento['DocumentLines'][0]['BatchNumbers'][1]['U_FolioSerna'] = 'MANUAL-SAP'
        self.assertNotIn('U_FolioSerna', payload['DocumentLines'][0]['BatchNumbers'][1])
        with self.assertRaisesMessage(ValidationError, 'U_FolioSerna'):
            sap.preservar_folios_actualizacion(payload, documento)
        self.assertEqual(documento['DocumentLines'][0]['BatchNumbers'][1]['U_FolioSerna'], 'MANUAL-SAP')


class ActualizacionBorradorSegunPlanificacionTests(SimpleTestCase):
    def test_apertura_requerida_no_genera_ni_sincroniza_lotes_en_borrador(self):
        from apps.integrations.sap_b1 import sap_recepcion
        citacion = SimpleNamespace(EP_NID_id=2)
        base = {'payload': {'DocumentLines': [{'ItemCode': 'SKU-QA', 'Quantity': 25.51}]},
                'source_data': {}, 'errors': []}
        with patch.object(sap_recepcion.transferencia_sbh, 'es_transferencia_sbh', return_value=False), \
             patch.object(sap_recepcion, 'get_goods_receipt_draft_guide_status', return_value={'item_code': 'SKU-QA'}), \
             patch.object(sap_recepcion, 'get_exit_weight_from_citation', return_value=Decimal('25200')), \
             patch.object(sap_recepcion, '_enviar_lote_en_update_draft_recepcion', return_value=True), \
             patch.object(sap_recepcion, 'es_recepcion_estanque_sbh', return_value=False), \
             patch.object(sap_recepcion, 'generar_lote_recepcion_sap') as generar, \
             patch.object(sap_recepcion, 'build_goods_receipt_draft_update_with_salida_lote',
                          side_effect=lambda *args, **kwargs: deepcopy(base)) as construir, \
             patch.object(local, 'aplica', return_value=True), \
             patch.object(local, 'requisito', return_value=True), \
             patch.object(local, 'cargar') as cargar, \
             patch.object(sap, 'construir_actualizacion_pesaje') as sincronizar:
            preview = sap_recepcion.build_goods_receipt_draft_update_preview(citacion)
        self.assertEqual(preview, base)
        self.assertFalse(construir.call_args.kwargs['enviar_lote'])
        generar.assert_not_called()
        cargar.assert_not_called()
        sincronizar.assert_not_called()

    def test_no_sigue_flujo_normal_y_si_usa_lotes_sin_consultar_item(self):
        from apps.integrations.sap_b1 import sap_recepcion
        citacion = SimpleNamespace(EP_NID_id=2)
        base = {'payload': {'DocumentLines': [{'ItemCode': 'SKU-QA', 'Quantity': 25.51}]},
                'source_data': {}, 'errors': []}
        with patch.object(sap_recepcion.transferencia_sbh, 'es_transferencia_sbh', return_value=False), \
             patch.object(sap_recepcion, 'get_goods_receipt_draft_guide_status', return_value={'item_code': 'SKU-QA'}), \
             patch.object(sap_recepcion, 'get_exit_weight_from_citation', return_value=Decimal('25200')), \
             patch.object(sap_recepcion, '_enviar_lote_en_update_draft_recepcion', return_value=False), \
             patch.object(sap_recepcion, 'es_recepcion_estanque_sbh', return_value=True), \
             patch.object(sap_recepcion, 'build_goods_receipt_draft_update_with_salida_lote',
                          side_effect=lambda *args, **kwargs: deepcopy(base)), \
             patch.object(local, 'aplica', return_value=True), \
             patch.object(local, 'requisito', return_value=False) as requisito, \
             patch.object(local, 'cargar') as cargar, \
             patch.object(sap, 'construir_actualizacion_pesaje') as construir, \
             patch.object(traza, 'condicion', side_effect=AssertionError('ITEM no decide la apertura')):
            normal = sap_recepcion.build_goods_receipt_draft_update_preview(citacion)
            self.assertEqual(normal, base)
            cargar.assert_not_called()
            construir.assert_not_called()
            requisito.return_value = True
            cargar.return_value = {'version': 1, 'unidad': 'MT'}
            construir.return_value = ({'DocumentLines': [{'ItemCode': 'SKU-QA', 'Quantity': 25.2,
                                                          'BatchNumbers': [{'BatchNumber': 'LOTE-QA'}]}]},
                                       {'pendiente': False})
            preparado = sap_recepcion.build_goods_receipt_draft_update_preview(citacion)
            self.assertEqual(preparado, base)
            construir.assert_not_called()


class MaestroSinteticoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, _ = EMPRESA.objects.get_or_create(pk=2, defaults={
            'EP_CRAZONSOCIAL': 'SBH QA', 'EP_CRUT': '2-9',
            'EP_CBASEDATOS': 'QA', 'EP_CUSUARIOSBD': 'test', 'EP_CPORT': '5432'})
        cls.usuario = get_user_model().objects.create_user('qa_encargado_serna_sintetico')
        cls.perfil = PERFIL.objects.create(US_NID=cls.usuario, PR_CCODIGO='ENCARGADO_SERNAPESCA',
                                          PR_CNOMBRE='Encargado Sernapesca', PR_BHABILITADO=True)
        cls.vista = VISTA.objects.create(US_NID=cls.usuario, VI_CCODIGO='CONTROL_SERNAPESCA',
                                        VI_CNOMBRE='Control Sernapesca', VI_BHABILITADO=True)
        PERFIL_USUARIO.objects.create(US_NID=cls.usuario, PR_NID=cls.perfil, PE_BHABILITADO=True)
        USERS_EMPRESA.objects.create(US_NID=cls.usuario, EP_NID=cls.empresa)
        PERMISO.objects.create(US_NID=cls.usuario, PR_NID=cls.perfil,
                               VI_NID=cls.vista, PE_BHABILITADO=True)

    def test_tres_estados_y_permiso(self):
        self.assertTrue(traza.puede_mantener(self.usuario))
        self.assertEqual(traza.etiqueta(traza.condicion('SKU-SIN')), 'Trazabilidad sin configurar')
        traza.configurar(self.usuario, 'SKU-SI', 'Materia prima', True)
        traza.configurar(self.usuario, 'SKU-NO', 'Materia prima', False)
        self.assertIs(traza.condicion('SKU-SI'), True)
        self.assertIs(traza.condicion('SKU-NO'), False)
        self.assertIsNone(traza.condicion('SKU-SIN'))
        self.assertEqual(ITEM.objects.filter(IT_CCODIGO__startswith='SKU-').count(), 2)
        self.assertFalse(traza.puede_mantener(get_user_model().objects.create_user('qa_sin_permiso_serna')))
        from apps.home import sap_di_api
        with patch.object(sap_di_api, 'consultar_apertura_lote_resumen_sbh', return_value=False) as regla:
            citacion = SimpleNamespace(EP_NID_id=2)
            self.assertIs(local.requisito(citacion, {'codigo': 'SKU-SI'}), False)
            regla.assert_called_once()
            self.assertIs(local.requisito(citacion, {'codigo': 'SKU-NO'}), False)
            regla.return_value = True
            self.assertIs(local.requisito(citacion, {'codigo': 'SKU-NO'}), True)

    def test_control_solo_encargado_con_permiso(self):
        from apps.home import control_sernapesca_views
        navegador = Client()
        navegador.force_login(self.usuario)
        ruta = reverse('control_sernapesca') + '?_empresa_id=2'
        with patch.object(control_sernapesca_views.views, 'Verificar_empresa', return_value=2):
            self.assertEqual(navegador.get(ruta).status_code, 200)
            respuesta = navegador.post(ruta, {'sku': 'SKU-CONTROL', 'nombre': 'Materia prima',
                                              'estado': 'SI'})
            self.assertEqual(respuesta.status_code, 200)
            self.assertIs(traza.condicion('SKU-CONTROL'), True)
            sin_permiso = get_user_model().objects.create_user('qa_ajeno_control_serna')
            navegador.force_login(sin_permiso)
            self.assertEqual(navegador.get(ruta).status_code, 403)
