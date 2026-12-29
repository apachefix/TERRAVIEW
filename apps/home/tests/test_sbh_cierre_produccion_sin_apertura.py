"""Cierre Estanque sin apertura con Calidad en Planta y SUI opcional."""
import json
from unittest.mock import patch

from django.test import TransactionTestCase

from apps.home.services import ingreso_sap_sbh as s
from apps.home.tests import test_sbh_cierre_sin_sui as fixtures


class CierreProduccionSinAperturaTests(TransactionTestCase):
    citacion_id = 39822
    borrador_id = 3566
    borrador_num = 13212
    guia = '10435'
    destino = 'TK09'
    muestreo_patio = False
    sui = '121133'
    peso_ticket_kg = 20870

    crear_citacion = fixtures.CierrePatioSinSuiTests.crear_citacion
    camion = fixtures.CierrePatioSinSuiTests.camion
    etapa = fixtures.CierrePatioSinSuiTests.etapa
    derivar = fixtures.CierrePatioSinSuiTests.derivar
    setUp = fixtures.CierrePatioSinSuiTests.setUp
    _hana = fixtures.CierrePatioSinSuiTests._hana
    _leer_sap = fixtures.CierrePatioSinSuiTests._leer_sap
    _parchear = fixtures.CierrePatioSinSuiTests._parchear
    _sin_confirmacion = fixtures.CierrePatioSinSuiTests._sin_confirmacion
    _convertir = fixtures.CierrePatioSinSuiTests._convertir
    _salidas = fixtures.CierrePatioSinSuiTests._salidas
    cerrar = fixtures.CierrePatioSinSuiTests.cerrar
    _confirmado = fixtures.CierrePatioSinSuiTests._confirmado

    test_rechazo_reutiliza_codigo_y_concilia_antes_de_reintentar = fixtures.CierrePatioSinSuiTests.test_rechazo_sap_no_autoriza_y_reintento_concilia_antes_de_convertir
    test_respuesta_perdida_no_reconvierte = fixtures.CierrePatioSinSuiTests.test_respuesta_perdida_concilia_en_sap_sin_repetir_conversion
    test_204_sin_ingreso_no_autoriza = fixtures.CierrePatioSinSuiTests.test_204_sin_docentry_definitivo_no_autoriza_ni_repite
    test_ingreso_materializado_se_concilia_sin_reservar_otro_lote = fixtures.CierrePatioSinSuiTests.test_error_anterior_con_ingreso_materializado_concilia_antes_de_reservar

    def test_40430_importacion_sin_apertura_pedido_19_mt_sal_19700_kg(self):
        self.saldo_pedido = self.linea_pedido['OpenQuantity'] = 19
        self.ticket.DO_CVALOR = json.dumps(dict(
            tipo_ticket='SAL', paso_operacion='Pesaje Salida', peso_neto=19700, folio='356277',
        ))
        self.ticket.save(update_fields=['DO_CVALOR'])
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn('700 kg de saldo insuficiente', respuesta.json()['aviso_saldo'])
        self._confirmado()
        self.assertEqual(self.registro.preparacion['aviso_saldo_cierre'], respuesta.json()['aviso_saldo'])
        ruta, payload = self.client_sap.patch_json.call_args.args[:2]
        self.assertEqual(ruta, f'Drafts({self.borrador_id})')
        linea = payload['DocumentLines'][0]
        self.assertEqual(linea['Quantity'], 19.7)
        self.assertEqual([lote['Quantity'] for lote in linea['BatchNumbers']], [19.7])
        self.assertEqual(self.cerrar().status_code, 200)
        self.client_sap.patch_json.assert_called_once()
        self.client_sap.post_json.assert_called_once_with(
            'DraftsService_SaveDraftToDocument', {'Document': {'DocEntry': self.borrador_id}},
            diagnostic_context='Contabilizar borrador SBH al cierre', allow_no_content=True,
        )

    def test_39822_linea_y_lote_20870_mt_en_el_mismo_borrador(self):
        self.assertTrue(s.requiere_calidad_planta(self.citacion))
        self.assertTrue(s.calidad_planta_aprobada(self.citacion))
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        endpoint, payload = self.client_sap.patch_json.call_args.args[:2]
        self.assertEqual(endpoint, 'Drafts(3566)')
        linea = payload['DocumentLines'][0]
        self.assertEqual(linea['ItemCode'], '980047')
        self.assertEqual(linea['WarehouseCode'], 'TK09')
        self.assertEqual(linea['Quantity'], 20.870)
        self.assertEqual(len(linea['BatchNumbers']), 1)
        self.assertEqual(linea['BatchNumbers'][0]['Quantity'], 20.870)
        self.assertEqual(linea['BatchNumbers'][0]['U_SUI'], '121133')
        self.assertEqual(linea['BatchNumbers'][0]['BatchNumber'], 'LOTE-MP-980047-120-01-01')
        self.assertEqual(self.cerrar().status_code, 200)
        self.client_sap.post_json.assert_called_once()
        self.assertEqual(self.original['DocumentLines'][0]['Quantity'], 25)

    def test_40148_sui_vacio_en_produccion_permite_autorizar(self):
        self.truck.CPA_CSUI = ''
        self.truck.save(update_fields=['CPA_CSUI'])
        self.detalle.CDO_CSUI = ''
        self.detalle.save(update_fields=['CDO_CSUI'])
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self._confirmado()
        linea = self.client_sap.patch_json.call_args.args[1]['DocumentLines'][0]
        self.assertNotIn('U_SUI', linea)
        self.assertNotIn('U_SUI', linea['BatchNumbers'][0])
        self.client_sap.post_json.assert_called_once()

    def test_no_genera_lotes_si_sap_no_los_exige_al_ingresar(self):
        for gestion, metodo in (('tNO', 'bomm_OnEveryTransaction'), ('tYES', 'bomm_OnReleaseOnly')):
            with self.subTest(gestion=gestion, metodo=metodo):
                original = self._leer_sap
                def leer(path, *args):
                    if path == "Items('980047')":
                        return {'ItemCode': '980047', 'ManageBatchNumbers': gestion,
                                'SRIAndBatchManageMethod': metodo}
                    return original(path, *args)
                self.client_sap.get_json.side_effect = leer
                with patch.object(s, '_lote_automatico', side_effect=AssertionError('No debe reservar lote')):
                    payload = s.construir(self.citacion, final=True, requiere_apertura=False)
                self.assertNotIn('BatchNumbers', payload['DocumentLines'][0])

    def test_gestion_de_lote_no_confirmada_bloquea_antes_de_escribir(self):
        original = self._leer_sap
        self.client_sap.get_json.side_effect = lambda path, *args: (
            {'ItemCode': '980047', 'ManageBatchNumbers': 'tYES'}
            if path == "Items('980047')" else original(path, *args))
        respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('no confirmó la gestión', respuesta.json()['message'])
        self._sin_confirmacion()
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_error_anterior_sin_marcador_automatico_concilia_antes_de_generar(self):
        self.documento = s.construir(self.citacion, final=True, requiere_apertura=False)
        self.documento.update(DocEntry=90001, Comments=f'TerraView SBH ingreso {self.registro.clave}')
        self.registro.payload = self.documento.copy()
        self.registro.estado = 'ERROR'
        self.registro.save()
        self.visible = True
        # Sin marcador local, una selección desconocida de SAP exige conciliación,
        # pero nunca puede generar otro lote ni contabilizar otra entrada.
        with patch.object(s, '_lote_automatico', side_effect=AssertionError('No generar otro lote')):
            respuesta = self.cerrar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()
