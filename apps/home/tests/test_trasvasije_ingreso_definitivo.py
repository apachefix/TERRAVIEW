import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.db import connection, IntegrityError
from django.test import TransactionTestCase, override_settings
from django.urls import reverse, resolve
from django.utils import timezone
from django.template import Context, Template
from requests import HTTPError, Response

from apps.home import views
from apps.home.models import CITACION, INGRESO_SAP_SBH, OPERACION_PLANTA_LOG, SYSLOGGER
from apps.integrations.sap_b1 import sap_recepcion as sap
from apps.home.services import ingreso_sap_sbh as ingreso
from apps.home.tests.test_recepcion_borrador_sbh import RecepcionBorradorSbhTests, SapSimulado
from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerProbeError


class SapConversionSimulado(SapSimulado):
    def __init__(self, unidad):
        super().__init__(unidad)
        self.conversiones = []
        self.documento = None
        self.visible = True
        self.rechazar_conversion = False
        self.perder_conversion = False
        self.perder_conversion_sin_ingreso = False
        self.perder_patch = False
        self.reservados = set()
        self.materializados = set()
        self.bodega_sl = {'WarehouseCode': 'CISTER18', 'WarehouseName': 'CISTERNA JK3681'}
        self.bodega_hana = {'WhsCode': 'CISTER18', 'Inactive': 'N'}

    def get_json(self, path, context):
        if path.startswith('PurchaseDeliveryNotes?'):
            self.lecturas.append(path)
            return {'value': [{'DocEntry': self.documento['DocEntry']}] if self.documento and self.visible else []}
        if path == 'PurchaseDeliveryNotes(924072)':
            self.lecturas.append(path)
            return deepcopy(self.documento)
        if path == "Warehouses('CISTER18')":
            self.lecturas.append(path)
            return deepcopy(self.bodega_sl)
        return super().get_json(path, context)

    def patch_json(self, path, payload, *args, **kwargs):
        assert path == f'Drafts({self.docentry})'
        assert kwargs['headers']['B1S-ReplaceCollectionsOnPatch'] == 'true'
        self.patches.append((self.docentry, deepcopy(payload)))
        self.draft.update(deepcopy(payload))
        self.calcular_neto()
        self.reservados.update(b['BatchNumber'] for b in self.draft['DocumentLines'][0]['BatchNumbers'])
        if self.perder_patch:
            self.perder_patch = False
            raise SapServiceLayerProbeError('Respuesta PATCH perdida')
        return {'status_code': 204, 'data': {}}

    def post_json(self, path, payload, **kwargs):
        assert path == 'DraftsService_SaveDraftToDocument'
        assert payload == {'Document': {'DocEntry': self.docentry}}
        self.conversiones.append(deepcopy(payload))
        if self.rechazar_conversion:
            respuesta = Response()
            respuesta.status_code = 400
            respuesta._content = b'{"error":{"code":-5002,"message":{"value":"Saldo rechazado por SAP simulado"}}}'
            raise HTTPError('Error SAP', response=respuesta)
        if self.perder_conversion_sin_ingreso:
            self.perder_conversion_sin_ingreso = False
            raise SapServiceLayerProbeError('Conversión sin respuesta')
        assert self.documento is None, 'Ingreso duplicado'
        self.documento = {**deepcopy(self.draft), 'DocEntry': 924072, 'DocNum': 924073}
        self.draft['DocumentStatus'] = 'bost_Close'
        self.materializados.update(self.reservados)
        self.reservados.clear()
        if self.perder_conversion:
            self.visible = False
            raise SapServiceLayerProbeError('Respuesta de conversión perdida')
        return {'status_code': 204, 'data': {}}


class TrasvasijeIngresoDefinitivoTests(TransactionTestCase):
    sap_simulado = SapConversionSimulado
    preparar = RecepcionBorradorSbhTests.preparar
    dato = RecepcionBorradorSbhTests.dato
    peticion = RecepcionBorradorSbhTests.peticion
    guia = RecepcionBorradorSbhTests.guia
    crear = RecepcionBorradorSbhTests.crear
    log = RecepcionBorradorSbhTests.log
    salida = RecepcionBorradorSbhTests.salida
    preparar_descarga_confirmada = RecepcionBorradorSbhTests.preparar_descarga_confirmada
    guardar_descarga = RecepcionBorradorSbhTests.guardar_descarga

    def setUp(self):
        RecepcionBorradorSbhTests.setUpTestData.__func__(type(self))

    def _hana(self, sql, params, **kwargs):
        if '."OWHS"' in sql:
            self.assertIn('"SBO_TST_SBH_USD"."OWHS"', sql)
            self.assertEqual(kwargs.get('empresa_id'), 2)
            self.assertEqual(params, ['CISTER18'])
            return [deepcopy(self.remote.bodega_hana)] if self.remote.bodega_hana else []
        if 'FROM "OPDN"' in sql:
            if not self.remote.documento or not self.remote.visible:
                return []
            return [{'DocEntry': self.remote.documento['DocEntry'], 'draftKey': 3577,
                     'CANCELED': 'N', 'DocStatus': 'C', 'Comments': self.remote.documento.get('Comments')}]
        if '"DRF16"' in sql:
            return [{'DistNumber': b['BatchNumber'], 'DocEntry': 3577, 'DocStatus': 'O', 'BaseEntry': 6866,
                     'BaseLine': 0, 'WhsCode': 'CISTER18'} for b in self.remote.draft['DocumentLines'][0].get('BatchNumbers', [])]
        if '"ODBN"' in sql:
            return [{'DistNumber': codigo} for codigo in self.remote.reservados]
        if '"OBTN"' in sql:
            return [{'DistNumber': codigo} for codigo in self.remote.materializados]
        if 'Add conteo de entradas para lote' in sql:
            return [{'CUENTA': 119}]
        raise AssertionError('Consulta HANA inesperada: ' + sql)

    def iniciar(self, unidad='MT'):
        self.preparar_descarga_confirmada('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18', unidad=unidad)
        preparacion = self.guardar_descarga()
        self.assertEqual(preparacion.status_code, 200, preparacion.content)
        self.log(views.PASO_CICLO_DESCARGA)
        self.salida(26830, '356086')
        self.log('Pesaje Salida')
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_AUTORIZAR_SALIDA)
        self.stack.enter_context(patch.object(ingreso, 'SapServiceLayerClient', return_value=self.remote))
        self.stack.enter_context(patch.object(ingreso, 'load_config', return_value=SimpleNamespace(company_db='SBO_TST_SBH_USD', username='sim')))
        self.stack.enter_context(patch('apps.home.sap_di_api._rows', side_effect=self._hana))
        self.stack.enter_context(patch.object(views, '_estado_timbrado_documentos_terramar', return_value={'completo': True}))
        revision = self.peticion(views.ajax_operacion_planta_autorizar_salida, {'accion': 'guardar_conformidad', 'recepcion_conforme': 'SI'})
        self.assertEqual(revision.status_code, 200, revision.content)
        self.assertTrue(ingreso.aplica_trasvasije(self.citacion))
        self.assertFalse(ingreso.aplica(self.citacion))

    def autorizar(self):
        return self.peticion(views.ajax_operacion_planta_autorizar_salida)

    def estado(self):
        return INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)

    def assert_confirmado(self, cantidad, unidad):
        registro = self.estado()
        self.assertEqual((registro.estado, registro.docentry), ('CONFIRMADO', 924072))
        linea = self.remote.documento['DocumentLines'][0]
        self.assertEqual(linea['Quantity'], cantidad)
        self.assertEqual(linea['UoMCode'], unidad)
        self.assertEqual(linea['WarehouseCode'], 'CISTER18')
        self.assertEqual((linea['ItemCode'], linea['BaseEntry'], linea['BaseLine']), ('980047', 6866, 0))
        self.assertEqual(len(linea['BatchNumbers']), 1)
        self.assertEqual(linea['BatchNumbers'][0]['Quantity'], cantidad)
        self.assertEqual(linea['BatchNumbers'][0]['BatchNumber'], registro.preparacion['lote_automatico_cierre']['batch_number'])
        self.assertEqual(registro.preparacion['borrador_docentry'], 3577)
        self.assertEqual(registro.preparacion['sal_confirmado']['folio'], '356086')
        self.assertTrue(registro.preparacion['verificacion_valorizacion']['verificada'])
        self.assertTrue(ingreso.trasvasije_verificado(self.citacion))
        self.assertEqual(self.remote.draft['DocumentStatus'], 'bost_Close')
        self.assertEqual(len(self.remote.posts), 1)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_CONFIRMAR_SALIDA)

    def test_40295_mt_lote_automatico_valorizacion_y_confirmacion_guardia(self):
        self.iniciar()
        self.remote.linea['OpenQuantity'] = 26.5
        respuesta = self.autorizar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        data = json.loads(respuesta.content)
        self.assertEqual(data['docentry'], 924072)
        self.assertIn('330', data['aviso_saldo'])
        self.assert_confirmado(26.83, 'MT')
        self.assertEqual(self.remote.documento['DocumentLines'][0]['LineTotal'], 394.4)
        lote = self.remote.documento['DocumentLines'][0]['BatchNumbers'][0]['BatchNumber']
        self.assertEqual(lote, 'LOTE-MP-980047-120-01-01')
        self.assertEqual(len(self.remote.patches), 1)
        self.assertEqual(len(self.remote.conversiones), 1)
        repetido = ingreso.registrar(self.citacion, self.user, cierre=True)
        self.assertTrue(repetido['success'] and repetido['reused'])
        self.assertEqual(repetido['docentry'], 924072)
        self.assertEqual(len(self.remote.conversiones), 1)
        presentacion = ingreso.presentacion_trasvasije(self.citacion)
        self.assertEqual(presentacion['lote'], lote)
        html = Path('apps/templates/home/CITACION/operacion_planta.html').read_text(encoding='utf-8')
        inicio = html.index('{% if paso.trasvasije_cierre %}\n')
        fin = html.index('{% if paso.requiere_update_sap_recepcion %}', inicio)
        tarjeta = Template(html[inicio:fin]).render(Context({'paso': {'trasvasije_cierre': presentacion}}, use_l10n=False))
        for texto in ('26830', 'CISTER18', lote, 'CONFIRMADO', '924072'):
            self.assertIn(texto, tarjeta)
        self.assertNotIn('manual', tarjeta)
        confirmacion = self.peticion(views.OPERACION_PLANTA_GUARDAR_PASO, {'paso': views.PASO_CONFIRMAR_SALIDA})
        self.assertEqual(confirmacion.status_code, 200, confirmacion.content)
        self.citacion.refresh_from_db()
        self.assertEqual(self.citacion.CI_CESTADO, views.CIT_TERMINADO)

    def test_linea_kg_lote_con_peso_total(self):
        self.iniciar('KG')
        self.assertEqual(self.autorizar().status_code, 200)
        self.assert_confirmado(26830, 'KG')
        self.assertEqual(len(self.remote.conversiones), 1)

    def test_sal_cambiado_despues_del_ingreso_no_duplica_ni_confirma_salida(self):
        self.iniciar()
        self.assertEqual(self.autorizar().status_code, 200)
        self.salida(26900, '356087')
        resultado = ingreso.registrar(self.citacion, self.user, cierre=True)
        self.assertFalse(resultado['success'])
        self.assertEqual(self.estado().docentry, 924072)
        self.assertEqual(self.estado().estado, 'CONFIRMADO')
        self.assertEqual(len(self.remote.conversiones), 1)
        self.assertFalse(ingreso.trasvasije_verificado(self.citacion))
        confirmacion = self.peticion(views.OPERACION_PLANTA_GUARDAR_PASO, {'paso': views.PASO_CONFIRMAR_SALIDA})
        self.assertEqual(confirmacion.status_code, 409, confirmacion.content)

    def test_rechazo_sap_reutiliza_reserva_y_mismo_borrador(self):
        self.iniciar()
        self.remote.rechazar_conversion = True
        rechazo = self.autorizar()
        self.assertEqual(rechazo.status_code, 409, rechazo.content)
        self.assertIn('Saldo rechazado', json.loads(rechazo.content)['message'])
        registro = self.estado()
        self.assertEqual(registro.estado, 'ERROR')
        lote = registro.preparacion['lote_automatico_cierre']['batch_number']
        self.assertIsNone(registro.docentry)
        self.assertEqual(self.remote.draft['DocumentStatus'], 'bost_Open')
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_AUTORIZAR_SALIDA)
        self.remote.rechazar_conversion = False
        self.assertEqual(self.autorizar().status_code, 200)
        self.assert_confirmado(26.83, 'MT')
        self.assertEqual(self.estado().preparacion['lote_automatico_cierre']['batch_number'], lote)
        self.assertEqual(len(self.remote.patches), 1)
        self.assertEqual(len(self.remote.conversiones), 2)

    def test_conversion_incierta_concilia_sin_repetir(self):
        self.iniciar()
        self.remote.perder_conversion = True
        self.assertEqual(self.autorizar().status_code, 409)
        self.assertEqual(self.estado().estado, 'INCIERTO')
        lote = self.estado().preparacion['lote_automatico_cierre']['batch_number']
        # SAP todavía no muestra el definitivo; el reintento no vuelve a convertir.
        self.assertEqual(self.autorizar().status_code, 409)
        self.assertEqual(len(self.remote.conversiones), 1)
        self.remote.visible = True
        self.assertEqual(self.autorizar().status_code, 200)
        self.assert_confirmado(26.83, 'MT')
        self.assertEqual(self.estado().preparacion['lote_automatico_cierre']['batch_number'], lote)
        self.assertEqual(len(self.remote.patches), 1)
        self.assertEqual(len(self.remote.conversiones), 1)

    def test_patch_incierto_ya_aplicado_no_repite_patch_ni_lote(self):
        self.iniciar()
        self.remote.perder_patch = True
        self.assertEqual(self.autorizar().status_code, 409)
        self.assertEqual(self.estado().estado, 'INCIERTO')
        lote = self.estado().preparacion['lote_automatico_cierre']['batch_number']
        self.assertEqual(self.autorizar().status_code, 200)
        self.assert_confirmado(26.83, 'MT')
        self.assertEqual(self.estado().preparacion['lote_automatico_cierre']['batch_number'], lote)
        self.assertEqual(len(self.remote.patches), 1)
        self.assertEqual(len(self.remote.conversiones), 1)

    def test_conversion_sin_ingreso_requiere_conciliacion_administrativa_antes_del_reintento(self):
        self.iniciar()
        self.remote.perder_conversion_sin_ingreso = True
        self.assertEqual(self.autorizar().status_code, 409)
        lote = self.estado().preparacion['lote_automatico_cierre']['batch_number']
        self.assertEqual(self.autorizar().status_code, 409)
        self.assertEqual(len(self.remote.conversiones), 1)
        ingreso.habilitar_reintento_cierre_conciliado(self.citacion, self.user, 'SAP simulado: sin ingreso y borrador abierto')
        self.assertEqual(self.autorizar().status_code, 200)
        self.assert_confirmado(26.83, 'MT')
        self.assertEqual(self.estado().preparacion['lote_automatico_cierre']['batch_number'], lote)
        self.assertEqual(len(self.remote.patches), 1)
        self.assertEqual(len(self.remote.conversiones), 2)

    def test_destino_articulo_o_linea_base_distintos_no_convierten(self):
        self.iniciar()
        linea = self.remote.draft['DocumentLines'][0]
        for campo, valor in (('WarehouseCode', 'CISTER19'), ('ItemCode', '980048'), ('BaseLine', 1)):
            anterior = linea[campo]
            linea[campo] = valor
            rechazo = self.autorizar()
            self.assertEqual(rechazo.status_code, 409, rechazo.content)
            self.assertIn('Concilie', json.loads(rechazo.content)['message'])
            self.assertFalse(self.remote.patches)
            self.assertFalse(self.remote.conversiones)
            linea[campo] = anterior

    def test_ingreso_vinculado_preexistente_no_reserva_ni_convierte(self):
        self.iniciar()
        self.remote.documento = {'DocEntry': 924072, 'Comments': 'Otro intento'}
        rechazo = self.autorizar()
        self.assertEqual(rechazo.status_code, 409, rechazo.content)
        self.assertIn('924072', json.loads(rechazo.content)['message'])
        self.assertFalse(self.remote.patches)
        self.assertFalse(self.remote.conversiones)
        self.assertFalse(self.remote.reservados)

    def test_trasvasije_con_apertura_no_aplica_al_cierre_nuevo(self):
        self.preparar('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18', 'MT')
        self.detalle.CDO_BREQUIERE_APERTURA_LOTE = True
        self.detalle.save(update_fields=['CDO_BREQUIERE_APERTURA_LOTE'])
        self.assertFalse(ingreso.aplica_cierre(CITACION.objects.get(pk=self.citacion.pk)))


class TrasvasijePostAutorizarTests(TransactionTestCase):
    """POST real de #40295 con middleware, sesi?n y documentos reales."""
    sap_simulado = SapConversionSimulado
    preparar = RecepcionBorradorSbhTests.preparar
    dato = RecepcionBorradorSbhTests.dato
    log = RecepcionBorradorSbhTests.log
    _hana = TrasvasijeIngresoDefinitivoTests._hana
    estado = TrasvasijeIngresoDefinitivoTests.estado
    assert_confirmado = TrasvasijeIngresoDefinitivoTests.assert_confirmado

    def setUp(self):
        import fitz

        media = TemporaryDirectory(prefix='tv-trasvasije-post-')
        self.addCleanup(media.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=media.name))
        RecepcionBorradorSbhTests.setUpTestData.__func__(type(self))
        self.preparar('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18', 'MT', simular_empresa=False)
        self.client.force_login(self.user)
        self.url = reverse('ajax_operacion_planta_autorizar_salida', args=[40295])
        self.assertIn('default', resolve(self.url).func._non_atomic_requests)
        self.assertIn('apps.home.middleware_archivo_citacion.CitacionArchivadaMiddleware', settings.MIDDLEWARE)
        self.remote.docentry = 3577
        self.dato('SAP_PESO_INFORMADO_GUIA', '20000', 20000)
        payload = {
            'DocObjectCode': '20', 'CardCode': 'P0001', 'DocCurrency': 'USD',
            'DiscountPercent': 3, 'FolioPrefixString': 'GD', 'FolioNumber': 6545454,
            'DocumentLines': [{**deepcopy(self.remote.linea), 'BaseType': 22,
                               'BaseEntry': 6866, 'BaseLine': 0, 'Quantity': 20,
                               'WarehouseCode': 'CISTER18'}],
        }
        self.remote.post_draft(payload)
        sap._save_guide_send_log(self.citacion, self.user, success=True, company_db='SBO_TST_SBH_USD',
                                 sap_username='sim', payload=payload, response=deepcopy(self.remote.draft))
        SYSLOGGER.objects.create(US_NID=self.user, EP_NID=self.empresa, LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
                                 LOG_CADD1=str(self.citacion.pk), LOG_FFECHAREGISTRO=timezone.now())
        for paso, _ in views.obtener_pasos_operacion_citacion(self.citacion)[1]:
            if paso == views.PASO_AUTORIZAR_SALIDA:
                break
            self.log(paso)
        views._registrar_resultado_calidad(self.citacion, self.user, 'APROBADO')
        for nombre, texto in [('guia-sim.pdf', 'Guia 6545454'), ('sal-sim.pdf', 'SAL 356086: 26830 kg')]:
            ruta = Path(settings.MEDIA_ROOT) / nombre
            with fitz.open() as doc:
                doc.new_page().insert_text((80, 80), texto)
                doc.save(str(ruta))
            self.addCleanup(ruta.unlink, missing_ok=True)
        self.dato('OP_TICKET_PESAJE_SAL', json.dumps({
            'folio': '356086', 'peso_neto': 26830, 'tipo_ticket': 'SAL',
            'paso_operacion': 'Pesaje Salida', 'citacion_id': 40295,
            'confirmado_por_operador': True, 'fecha_confirmacion': timezone.now().isoformat(),
            'nombre_archivo_pdf': 'sal-sim.pdf', 'ruta_real_pdf': str(Path(settings.MEDIA_ROOT) / 'sal-sim.pdf'),
        }), 26830)
        self.stack.enter_context(patch.object(ingreso, 'SapServiceLayerClient', return_value=self.remote))
        self.stack.enter_context(patch.object(ingreso, 'load_config', return_value=SimpleNamespace(company_db='SBO_TST_SBH_USD', username='sim')))
        self.stack.enter_context(patch('apps.home.sap_di_api._rows', side_effect=self._hana))
        # Ejercita tambi?n instalaciones con ATOMIC_REQUESTS habilitado.
        self.stack.enter_context(patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': True}))
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_AUTORIZAR_SALIDA)
        respuesta = self.client.post(self.url, {'accion': 'guardar_conformidad', 'recepcion_conforme': 'SI'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        respuesta = self.client.post(reverse('ajax_operacion_planta_timbrar_documentos_terramar', args=[40295]))
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(views._estado_timbrado_documentos_terramar(self.citacion)['completo'], respuesta.content)
        # En la frontera SAP comprobamos que intenci?n y lote ya est?n comprometidos.
        for metodo in ('patch_json', 'post_json'):
            original = getattr(self.remote, metodo)
            def verificar(*args, original=original, **kwargs):
                self.assertFalse(connection.in_atomic_block)
                self.assertTrue(connection.get_autocommit())
                intento = self.estado()
                self.assertEqual(intento.estado, 'ENVIANDO')
                self.assertTrue(intento.preparacion['lote_automatico_cierre']['batch_number'])
                self.assert_pendiente()
                return original(*args, **kwargs)
            setattr(self.remote, metodo, verificar)

    def autorizar(self):
        return self.client.post(self.url)

    def assert_pendiente(self):
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO=views.PASO_AUTORIZAR_SALIDA,
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO).exists())
        self.assertFalse(views._payload_autorizar_salida(self.citacion)['registrada'])
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_AUTORIZAR_SALIDA)

    def test_post_40295_confirma_una_vez_y_habilita_guardia(self):
        respuesta = self.autorizar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json()['docentry'], 924072)
        self.assert_confirmado(26.83, 'MT')
        self.assertEqual(self.autorizar().status_code, 200)
        self.assertEqual(len(self.remote.conversiones), 1)
        self.assertEqual(len(self.remote.patches), 1)
        self.assertNotIn("Warehouses('CISTER18')", self.remote.lecturas)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).count(), 1)
        respuesta = self.client.post(reverse('operacion_planta_guardar_paso', args=[40295]), {'paso': views.PASO_CONFIRMAR_SALIDA})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.citacion.refresh_from_db()
        self.assertEqual(self.citacion.CI_CESTADO, views.CIT_TERMINADO)

    def test_post_bodega_inexistente_inactiva_o_distinta_en_sociedad_activa(self):
        for bodega in (None, {'WhsCode': 'CISTER18', 'Inactive': 'Y'},
                       {'WhsCode': 'CISTER19', 'Inactive': 'N'}):
            with self.subTest(bodega=bodega):
                self.remote.bodega_hana = bodega
                respuesta = self.autorizar()
                self.assertEqual(respuesta.status_code, 409, respuesta.content)
                self.assertIn('No existe una correspondencia SAP activa para el estanque confirmado: CISTER18',
                              respuesta.json()['message'])
                self.assert_pendiente()
                self.assertFalse(self.remote.patches)
                self.assertFalse(self.remote.conversiones)
        self.remote.bodega_hana = {'WhsCode': 'CISTER18', 'Inactive': 'N'}
        self.assertEqual(self.autorizar().status_code, 200)
        self.assert_confirmado(26.83, 'MT')
        self.assertNotIn("Warehouses('CISTER18')", self.remote.lecturas)
        self.assertEqual(len(self.remote.conversiones), 1)

    def test_post_rechazo_conserva_intento_y_reserva(self):
        self.remote.rechazar_conversion = True
        respuesta = self.autorizar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertIn('Saldo rechazado', respuesta.json()['message'])
        self.assert_pendiente()
        self.assertEqual(self.estado().estado, 'ERROR')
        self.assertEqual(self.remote.draft['DocumentStatus'], 'bost_Open')
        lote = self.estado().preparacion['lote_automatico_cierre']['batch_number']
        self.remote.rechazar_conversion = False
        self.assertEqual(self.autorizar().status_code, 200)
        self.assert_confirmado(26.83, 'MT')
        self.assertEqual(self.estado().preparacion['lote_automatico_cierre']['batch_number'], lote)
        self.assertEqual(len(self.remote.patches), 1)
        self.assertEqual(len(self.remote.conversiones), 2)

    def test_post_respuesta_incierta_concilia_antes_de_reintentar(self):
        self.remote.perder_conversion = True
        respuesta = self.autorizar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertTrue(respuesta.json()['pending_reconciliation'])
        self.assertEqual(self.estado().estado, 'INCIERTO')
        self.assert_pendiente()
        self.assertEqual(self.autorizar().status_code, 409)
        self.assertEqual(len(self.remote.conversiones), 1)
        self.remote.visible = True
        self.assertEqual(self.autorizar().status_code, 200)
        self.assert_confirmado(26.83, 'MT')
        self.assertEqual(len(self.remote.conversiones), 1)

    def test_post_fallo_transicion_local_recupera_docentry(self):
        registrar_real = views._registrar_autorizar_salida
        def fallar_despues_de_guardar(*args, **kwargs):
            registrar_real(*args, **kwargs)
            raise IntegrityError('Fallo local simulado despues de contabilizar')
        with patch.object(views, '_registrar_autorizar_salida', side_effect=fallar_despues_de_guardar):
            respuesta = self.autorizar()
        self.assertEqual(respuesta.status_code, 500, respuesta.content)
        self.assertTrue(respuesta.json()['sap_confirmado'])
        self.assertFalse(respuesta.json()['salida_autorizada'])
        self.assertEqual(respuesta.json()['docentry'], 924072)
        self.assertEqual(self.estado().estado, 'CONFIRMADO')
        self.assertEqual(self.estado().docentry, 924072)
        self.assert_pendiente()
        self.assertEqual(self.autorizar().status_code, 200)
        self.assert_confirmado(26.83, 'MT')
        self.assertEqual(len(self.remote.conversiones), 1)
        self.assertEqual(len(self.remote.patches), 1)

    def test_post_sin_atomic_requests(self):
        with patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': False}):
            respuesta = self.autorizar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assert_confirmado(26.83, 'MT')
        self.assertEqual(len(self.remote.conversiones), 1)

    def test_post_archivada_protegida_y_servicio_rechaza_atomic(self):
        from django.db import transaction
        with transaction.atomic(), self.assertRaisesRegex(ValueError, 'fuera de la transición local'):
            ingreso.registrar(self.citacion, self.user, cierre=True)
        CITACION.objects.filter(pk=40295).update(CI_BARCHIVADO=True)
        respuesta = self.autorizar()
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertFalse(self.remote.conversiones)
        self.assertFalse(INGRESO_SAP_SBH.objects.filter(CI_NID=self.citacion).exists())
