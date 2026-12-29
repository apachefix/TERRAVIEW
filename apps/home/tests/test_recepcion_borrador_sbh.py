import json
import re
from contextlib import ExitStack
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.template import Context, Template
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from requests import HTTPError, Response

from apps.home import views
from apps.home.models import (
    CALENDARIO, CAMION_PATIO, CAMPO, CITACION, CITACION_DETALLE_OPERACIONAL,
    CITACION_DOCUMENTO, DATO_OPERACION, DETALLE_SECUENCIA, EMPRESA, ETAPA,
    ETAPA_LOG, OPERACION_PLANTA_LOG, PLANIFICACION, SECUENCIA, USERS_EMPRESA,
)
from apps.integrations.sap_b1 import sap_recepcion as sap
from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerProbeError


class SapSimulado:
    def __init__(self, unidad):
        self.docentry = 990295
        self.draft = None
        self.posts = []
        self.patches = []
        self.lecturas = []
        self.rechazar = False
        self.perder_respuesta = False
        self.perder_lectura = False
        self.lectura_perdida = False
        self.perder_creacion = False
        self.cerrar_al_actualizar = False
        self.linea = {'LineNum': 0, 'ItemCode': '980047', 'OpenQuantity': 2980.62 if unidad == 'MT' else 2980620,
                      'UoMCode': unidad, 'UoMEntry': 2 if unidad == 'MT' else 1,
                      'LineStatus': 'bost_Open', 'UnitPrice': 15, 'Currency': 'USD',
                      'DiscountPercent': 2, 'UnitsOfMeasurment': 1}

    def login(self):
        pass

    def logout(self):
        pass

    def get_json(self, path, context):
        self.lecturas.append(path)
        if path.startswith('Drafts?') and self.draft and 'Reference2 eq' in path:
            assert self.draft['Reference2'] in path
            return {'value': [{'DocEntry': self.docentry}]}
        if path == 'PurchaseOrders(6866)':
            return {'DocEntry': 6866, 'CardCode': 'P0001', 'DocCurrency': 'USD',
                    'DiscountPercent': 3, 'DocumentLines': [deepcopy(self.linea)]}
        if path == f'Drafts({self.docentry})':
            if self.lectura_perdida:
                self.lectura_perdida = False
                raise SapServiceLayerProbeError('Lectura perdida')
            return deepcopy(self.draft)
        raise AssertionError(path)

    def calcular_neto(self):
        linea = self.draft['DocumentLines'][0]
        linea['LineTotal'] = float((Decimal(str(linea['Quantity'])) * Decimal('15') * Decimal('.98')).quantize(Decimal('.01')))

    def post_draft(self, payload):
        self.posts.append(deepcopy(payload))
        assert self.draft is None, 'Borrador duplicado'
        self.draft = {**deepcopy(payload), 'Cancelled': 'tNO', 'DocEntry': self.docentry, 'DocNum': self.docentry, 'DocumentStatus': 'bost_Open'}
        self.calcular_neto()
        if self.perder_creacion:
            raise SapServiceLayerProbeError('Respuesta POST perdida')
        return {'status_code': 201, 'data': deepcopy(self.draft)}

    def patch_draft(self, docentry, payload, *, replace_collections):
        assert docentry == self.docentry and not replace_collections
        self.patches.append((docentry, deepcopy(payload)))
        if self.rechazar:
            respuesta = Response()
            respuesta.status_code = 400
            respuesta._content = b'{"error":{"message":{"value":"Saldo rechazado por SAP simulado"}}}'
            raise HTTPError('SAP rechazó', response=respuesta)
        self.draft.update({k: v for k, v in payload.items() if k != 'DocumentLines'})
        self.draft['DocumentLines'][0].update(deepcopy(payload['DocumentLines'][0]))
        self.calcular_neto()
        if self.cerrar_al_actualizar:
            self.draft['DocumentStatus'] = 'bost_Close'
        if self.perder_respuesta:
            self.lectura_perdida = self.perder_lectura
            raise SapServiceLayerProbeError('Respuesta PATCH perdida')
        return {'status_code': 204, 'data': {}}


class RecepcionBorradorSbhTests(TestCase):
    sap_simulado = SapSimulado
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser('sbh_sim', 'sim@example.invalid', 'test')
        cls.empresa = EMPRESA.objects.create(id=2, EP_CRAZONSOCIAL='ACEITES SBH', EP_CRUT='2-7', EP_CBASEDATOS='TEST')
        USERS_EMPRESA.objects.create(US_NID=cls.user, EP_NID=cls.empresa)
        calendario = CALENDARIO.objects.create(US_NID=cls.user, EP_NID=cls.empresa, CA_CNOMBRE='Simulación',
            CA_FHORA_APERTURA='00:00', CA_FHORA_CIERRE='23:59', CA_NDIA=23, CA_NMES=12, CA_NANO=2026, CA_NCANTIDADCUPOS=1)
        cls.plan = PLANIFICACION.objects.create(id=1489, US_NID=cls.user, EP_NID=cls.empresa, CAL_NID=calendario,
            PL_CTIPOCUPO='RECEPCION', PL_FFECHAINICIO=timezone.now(), PL_NCANTIDADCUPOS=1)

    def preparar(self, codigo, almacen, destino, unidad, *, simular_empresa=True):
        nombres = {'RECEPCION_TRASVASIJE': 'Recepcion Trasvasije',
                   'RECEPCION_PATIO_LF_CON_CALIDAD': 'Recepcion Patio LF con Calidad',
                   'RECEPCION_PATIO_LF_SIN_CALIDAD': 'Recepcion Patio LF sin Calidad'}
        self.secuencia = SECUENCIA.objects.create(US_NID=self.user, EP_NID=self.empresa, SE_CTIPO='RECEPCION',
            SE_CCODIGO=codigo, SE_CNOMBRE=nombres[codigo], SE_BHABILITADO=True)
        self.etapas = []
        for numero, nombre in enumerate(('Programado', 'Revisión recepción', 'Asignación estanque', 'Guardia'), 1):
            etapa = ETAPA.objects.create(US_NID=self.user, EP_NID=self.empresa, ET_CTIPO='OPERACION',
                ET_CCODIGO=f'SIM_{numero}', ET_CNOMBRE=nombre, ET_NCANTIDADMAXIMA=1, ET_BHABILITADO=True)
            self.etapas.append(etapa)
            DETALLE_SECUENCIA.objects.create(US_NID=self.user, EP_NID=self.empresa, SC_NID=self.secuencia,
                ET_NID=etapa, SE_NPASO=numero, SE_BOBLIGATORIO=True, SE_BHABILITADO=True)
        self.citacion = CITACION.objects.create(
            id=getattr(self, 'citacion_id', 40295), US_NID=self.user, EP_NID=self.empresa, PL_NID=self.plan,
            SC_NID=self.secuencia, CI_FFECHAREGISTRO=timezone.now(), CI_FFECHACITACION=timezone.now(), CI_NCUPO=1,
            CI_CTIPO='RECEPCION', CI_CESTADO='EN PROCESO', CI_CTIPODOCUMENTO='GD', CI_CNUMERODOCUMENTO=getattr(self, 'guia_numero', '6545454'))
        ETAPA_LOG.objects.create(CI_NID=self.citacion, EP_NID=self.empresa, SC_NID=self.secuencia,
            ET_NID=self.etapas[1], US_INICIO_ID=self.user, EL_FFECHAINICIO=timezone.now())
        self.detalle = CITACION_DETALLE_OPERACIONAL.objects.create(CI_NID=self.citacion, EP_NID=self.empresa,
            US_NID=self.user, CDO_CORIGEN='planificacion', CDO_CALMACEN_DESTINO=almacen, CDO_CESTANQUE_DESTINO=destino,
            CDO_CSAP_OPOR_ID='6866', CDO_CPEDIDO_SAP='10001085', CDO_CCODIGO_SAP='980047', CDO_CINSUMO='ACEITE',
            CDO_CPROVEEDOR_CODIGO='P0001', CDO_BREQUIERE_APERTURA_LOTE=False)
        CAMION_PATIO.objects.create(EP_NID=self.empresa, CI_NID=self.citacion, CPA_CPATENTE='TEST12',
            CPA_CNOMBRE_CONDUCTOR='Conductor', CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
            transporte_a_cargo='CLIENTE', US_GUARDIA_ID=self.user)
        CITACION_DOCUMENTO.objects.create(CI_NID=self.citacion, EP_NID=self.empresa, CD_CTIPO=CITACION_DOCUMENTO.TIPO_GUIA,
            CD_CRUTA_ARCHIVO='guia-sim.pdf', CD_CNOMBRE_ARCHIVO='guia-sim.pdf', US_SUBE_NID=self.user)
        self.enterContext(patch('apps.home.services.sbh_transporte.limite_nombre_transporte',
                                return_value=(40, 'QA', 'metadatos SAP')))
        self.dato('PLAN_LINEA_PEDIDO_SAP', json.dumps({'docentry': '6866', 'item_code': '980047', 'line_num': 0}))
        self.remote = self.sap_simulado(unidad)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        mocks = [(sap, 'SapServiceLayerClient', self.remote), (sap, 'load_config', SimpleNamespace(company_db='SBO_TST_SBH_USD', username='sim')),
                 (sap, '_draft_series', 17)]
        if simular_empresa:
            mocks.append((views, 'Verificar_empresa', 2))
        for objeto, metodo, valor in mocks:
            self.stack.enter_context(patch.object(objeto, metodo, return_value=valor))
        self.stack.enter_context(patch('apps.integrations.sap_b1.recepcion_valorizacion.configuracion_moneda', return_value={'moneda_local': 'USD', 'decimales': 2}))
        self.stack.enter_context(patch('apps.home.sap_di_api.consultar_saldo_linea_pedido_sap', side_effect=lambda *a, **kw: {
            'DocEntry': 6866, 'ItemCode': '980047', 'LineNum': 0, 'unitMsr': unidad, 'OpenQty': self.remote.linea['OpenQuantity'],
            'LineStatus': 'O', 'DocStatus': 'O'}))

    def dato(self, codigo, valor, peso=None):
        campo, _ = CAMPO.objects.get_or_create(EP_NID=self.empresa, CA_CCODIGO=codigo,
            defaults={'US_NID': self.user, 'CA_CTIPO': 'TEXT', 'CA_CETIQUETA': codigo, 'CA_BHABILITADO': True})
        return DATO_OPERACION.objects.create(US_NID=self.user, EP_NID=self.empresa, SC_NID=self.secuencia, ET_NID=self.etapas[2],
            CAMP_NID=campo, CI_NID=self.citacion, DO_CVALOR=valor, DO_NPESO=peso, DO_FFECHAREGISTRO=timezone.now())

    def peticion(self, endpoint, datos=None, metodo='post'):
        req = getattr(RequestFactory(), metodo)('/recepcion-sim/', datos or {})
        req.user = self.user
        return endpoint(req, self.citacion.pk)

    def guia(self, peso):
        return self.peticion(views.APROBAR_CAMION_ASISTENTE, {'peso_informado_guia': str(peso), 'datos_validados': 'true'})

    def crear(self, almacen, destino):
        return self.peticion(views.PLANIFICACION_BORRADOR_SAP_PESO_GUIA_ENVIAR,
                            {'almacen': almacen, 'estanque': destino, 'documentos_revisados': '1'})

    def log(self, paso):
        OPERACION_PLANTA_LOG.objects.create(US_NID=self.user, EP_NID=self.empresa, PL_NID=self.plan,
            CI_NID=self.citacion, OPL_CPASO=paso, OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO)

    def salida(self, kg, folio='356090'):
        return self.dato('OP_TICKET_PESAJE_SAL', json.dumps({'folio': folio, 'peso_neto': kg, 'tipo_ticket': 'SAL',
            'paso_operacion': 'Pesaje Salida', 'citacion_id': self.citacion.pk,
            'confirmado_por_operador': True, 'fecha_confirmacion': timezone.now().isoformat()}), kg)

    def actualizar(self):
        return self.peticion(views.ajax_operacion_planta_actualizar_sap_recepcion)

    def operacion(self, codigo, almacen, destino, unidad):
        self.preparar(codigo, almacen, destino, unidad)
        self.assertEqual(self.guia(20000).status_code, 200)
        modal = self.peticion(views.PLANIFICACION_CITACION_ESTANQUE, metodo='get')
        self.assertEqual(modal.status_code, 200, modal.content)
        data = json.loads(modal.content)
        self.assertEqual(data['almacen_codigo'], almacen)
        self.assertEqual(data['estanque_destino'], destino)
        self.assertTrue(data['estanque_persistido_valido'])
        self.assertTrue(data['es_recepcion_borrador_sbh'])
        self.assertFalse(data['es_flujo_recepcion_estanque_sbh'])
        self.assertTrue(data['peso_capturado_en_revision'])
        self.assertEqual(data['peso_unidad'], 'MT')
        self.assertEqual(data['peso_informado_guia'], '20.000')
        self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '20000')
        guardar = self.peticion(views.PLANIFICACION_CITACION_ESTANQUE, {
            'almacen': almacen, 'estanque': destino, 'documentos_revisados': '1',
            'peso_informado': '99999',
        })
        self.assertEqual(guardar.status_code, 200, guardar.content)
        respuesta_guardar = json.loads(guardar.content)
        self.assertEqual(respuesta_guardar['peso_unidad'], 'MT')
        self.assertEqual(respuesta_guardar['peso_informado_guia'], '20.000')
        self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '20000')
        creacion = self.crear(almacen, destino)
        self.assertEqual(creacion.status_code, 200, creacion.content)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 20 if unidad == 'MT' else 20000)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['UoMCode'], unidad)
        self.assertNotIn('Comments', self.remote.draft)
        self.assertEqual(self.remote.draft['Reference2'], f'TV{self.citacion.pk}')
        self.assertEqual(self.remote.draft['DocumentLines'][0]['WarehouseCode'], destino)
        self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '20000')
        self.assertNotEqual(self.crear(almacen, destino).status_code, 200)
        self.assertEqual(len(self.remote.posts), 1)
        avance = self.peticion(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA,
                              {'almacen': almacen, 'estanque': destino, 'documentos_revisados': '1'})
        self.assertEqual(avance.status_code, 200, avance.content)
        # Simula las otras etapas completadas; Pesaje Salida y los dos cierres
        # pasan por sus endpoints reales con el ticket SAL congelado de prueba.
        self.stack.enter_context(patch.object(views, 'citacion_habilitada_operacion', return_value=True))
        self.stack.enter_context(patch.object(views, 'usuario_es_operacion_planta', return_value=True))
        self.stack.enter_context(patch.object(views, 'usuario_puede_paso_operacion', return_value=True))
        self.stack.enter_context(patch.object(views, 'usuario_puede_actualizar_borrador_sap_recepcion', return_value=True))
        self.stack.enter_context(patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True))
        for paso, _ in views.obtener_pasos_operacion_citacion(self.citacion)[1]:
            if paso == 'Pesaje Salida':
                break
            self.log(paso)
        self.salida(20050)
        sal = self.peticion(views.OPERACION_PLANTA_GUARDAR_PASO, {'paso': 'Pesaje Salida'})
        self.assertEqual(sal.status_code, 200, sal.content)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_AUTORIZAR_SALIDA)

    def finalizar(self):
        self.stack.enter_context(patch.object(views, '_estado_timbrado_documentos_terramar', return_value={'completo': True}))
        if not views._leer_revision_conformidad_sbh(self.citacion).get('recepcion_conforme'):
            conformidad = self.peticion(views.ajax_operacion_planta_autorizar_salida, {'accion': 'guardar_conformidad', 'recepcion_conforme': 'SI'})
            self.assertEqual(conformidad.status_code, 200, conformidad.content)
        autorizado = self.peticion(views.ajax_operacion_planta_autorizar_salida)
        self.assertEqual(autorizado.status_code, 200, autorizado.content)
        cierre = self.peticion(views.OPERACION_PLANTA_GUARDAR_PASO, {'paso': views.PASO_CONFIRMAR_SALIDA})
        self.assertEqual(cierre.status_code, 200, cierre.content)
        self.citacion.refresh_from_db()
        self.assertEqual(self.citacion.CI_CESTADO, views.CIT_TERMINADO)
        self.assertEqual(self.remote.draft['DocumentStatus'], 'bost_Open')
        metadata, _ = sap._ticket_salida_metadata(self.citacion)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['U_NXTicket'], metadata['folio'])
        self.assertEqual(len(self.remote.posts), 1)

    def preparar_descarga_confirmada(self, codigo, almacen, destino, con_calidad=True, unidad='MT'):
        self.preparar(codigo, almacen, destino, unidad)
        self.remote.docentry = getattr(self, 'borrador_id', 3577)
        self.assertEqual(self.guia(20000).status_code, 200)
        creacion = self.crear(almacen, destino)
        self.assertEqual(creacion.status_code, 200, creacion.content)
        avance = self.peticion(views.AVANZAR_ESTANQUE_SIGUIENTE_ETAPA,
                              {'almacen': almacen, 'estanque': destino, 'documentos_revisados': '1'})
        self.assertEqual(avance.status_code, 200, avance.content)
        self.stack.enter_context(patch.object(views, 'citacion_habilitada_operacion', return_value=True))
        self.stack.enter_context(patch.object(views, 'usuario_es_operacion_planta', return_value=True))
        self.stack.enter_context(patch.object(views, 'usuario_puede_paso_operacion', return_value=True))
        self.stack.enter_context(patch.object(views, 'usuario_puede_acceder_operacion_planta_empresa', return_value=True))
        paso_descarga = views.PASO_RESULTADO_CALIDAD if con_calidad else views.PASO_CICLO_DESCARGA
        for paso, _ in views.obtener_pasos_operacion_citacion(self.citacion)[1]:
            if paso == paso_descarga:
                break
            self.log(paso)
        if con_calidad:
            views._registrar_resultado_calidad(self.citacion, self.user, 'APROBADO')
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], paso_descarga)
        self.assertIsNone(views.obtener_dato_estanque_operacional(self.citacion))
        return views._payload_preparacion_descarga(self.citacion)

    def guardar_descarga(self, **datos):
        return self.peticion(views.ajax_operacion_planta_guardar_preparacion_descarga, {
            'sitio_descarga': 'Sitio 2', 'bomba_descarga': 'Bomba 3',
            'observaciones_descarga': 'Conexiones revisadas', **datos,
        })

    def test_sal_invalido_no_usa_guia_id_ni_numero_sap(self):
        from apps.integrations.sap_b1.recepcion_borrador_sbh import sal_confirmado
        self.operacion('RECEPCION_PATIO_LF_CON_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'MT')
        metadata, dato = sap._ticket_salida_metadata(self.citacion)
        for cambios in ({'folio': ''}, {'folio': '9' * 21}, {'tipo_ticket': 'ENT'},
                        {'confirmado_por_operador': False}, {'citacion_id': self.citacion.pk + 1}):
            with self.subTest(cambio=cambios):
                dato.DO_CVALOR = json.dumps({**metadata, **cambios})
                dato.save(update_fields=['DO_CVALOR'])
                with self.assertRaises(ValueError):
                    sal_confirmado(self.citacion)
        self.assertFalse(self.remote.patches)

    def test_reintento_con_nuevo_sal_antes_de_autorizar_actualiza_mismo_folio(self):
        self.operacion('RECEPCION_PATIO_LF_CON_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'MT')
        self.assertEqual(self.actualizar().status_code, 200)
        self.salida(20050, '000123')
        self.assertFalse(sap.get_goods_receipt_draft_update_status(self.citacion)['updated'])
        self.assertEqual(self.actualizar().status_code, 200)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['U_NXTicket'], '000123')
        self.assertNotIn('U_NXTicket', self.remote.draft)
        self.assertEqual(len(self.remote.posts), 1)

    def test_patio_no_da_por_verificado_un_draft_que_perdio_el_ticket(self):
        self.operacion('RECEPCION_PATIO_LF_SIN_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'MT')
        aplicar = self.remote.patch_draft

        def descartar_folio(*args, **kwargs):
            r = aplicar(*args, **kwargs)
            self.remote.draft['DocumentLines'][0].pop('U_NXTicket')
            return r

        with patch.object(self.remote, 'patch_draft', side_effect=descartar_folio):
            self.assertNotEqual(self.actualizar().status_code, 200)
        self.assertEqual(self.actualizar().status_code, 200)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['U_NXTicket'], '356090')
        self.assertEqual(len(self.remote.posts), 1)

    def test_trasvasije_post_incluye_cabecera_sin_inventar_ticket(self):
        from apps.home.services import sbh_transporte
        self.preparar('RECEPCION_TRASVASIJE', 'PATIO SBH', 'PATIO_LF', 'MT')
        self.assertEqual(self.guia(20000).status_code, 200)
        nombre = 'Transportes de Carga y Servicios del Sur Limitada X'
        CAMION_PATIO.objects.filter(CI_NID=self.citacion).update(
            CPA_CRUT_TRANSPORTISTA='76000000-0', CPA_CTRANSPORTISTA_DECLARADO=nombre,
            CPA_CRUT_CONDUCTOR='12345678-5', CPA_CNOMBRE_CONDUCTOR='Conductor QA',
            CPA_CTELEFONO_CONDUCTOR='912345678', CPA_CCODIGO_PAIS_TELEFONO='+56', CPA_CPATENTE_RAMPLA='QA5678')
        respuesta = self.crear('PATIO SBH', 'PATIO_LF')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn('51 a 40', json.loads(respuesta.content)['message'])
        esperado = sbh_transporte.cabecera(self.citacion)
        self.assertEqual(esperado['U_NXNombreTransporte'], nombre)
        esperado['U_NXNombreTransporte'] = nombre[:40]
        self.assertEqual(set(esperado), set(sbh_transporte.CAMPOS_SAP))
        sbh_transporte.verificar_borrador(self.remote.posts[0], esperado)
        sbh_transporte.verificar_borrador(self.remote.draft, esperado)
        self.assertNotIn('U_NXTicket', self.remote.posts[0]['DocumentLines'][0])

    def test_40295_preparacion_descarga_con_destino_confirmado_y_borrador_3577(self):
        preparacion = self.preparar_descarga_confirmada('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18')
        self.assertEqual(preparacion['estanque_destino'], 'CISTER18')
        self.assertTrue(preparacion['estanque_solo_lectura'])
        html = Path('apps/templates/home/CITACION/operacion_planta.html').read_text(encoding='utf-8')
        inicio = html.index('<div class="op-discharge-grid">')
        fin = html.index('{% if paso.preparacion_descarga.usuario %}', html.index('<div class="op-discharge-observations">', inicio))
        bloque = Template(html[inicio:fin]).render(Context({'paso': {
            'activo': True, 'puede_editar': True, 'puede_guardar_observacion': True,
            'preparacion_descarga': preparacion, 'sitios_descarga': ['Sitio 2'], 'bombas_descarga': ['Bomba 3'],
        }}))
        input_destino = re.search(r'<input[^>]*class="form-control prep-estanque-destino"[^>]*>', bloque).group()
        self.assertIn('value="CISTER18"', input_destino)
        self.assertIn('readonly', input_destino)
        self.assertNotIn('disabled', re.search(r'<select[^>]*prep-sitio-descarga[^>]*>', bloque).group())
        self.assertNotIn('disabled', re.search(r'<select[^>]*prep-bomba-descarga[^>]*>', bloque).group())
        self.assertNotIn('readonly', re.search(r'<textarea[^>]*prep-observaciones-descarga[^>]*>', bloque).group())

        antes = deepcopy(self.remote.draft)
        rechazo = self.guardar_descarga(estanque_destino='CISTER19')
        self.assertEqual(rechazo.status_code, 409, rechazo.content)
        self.assertIn('CISTER18', json.loads(rechazo.content)['message'])
        self.assertIsNone(views._leer_metadata_preparacion_descarga(self.citacion))
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_RESULTADO_CALIDAD)
        self.assertEqual(self.remote.draft, antes)

        guardado = self.guardar_descarga()
        self.assertEqual(guardado.status_code, 200, guardado.content)
        metadata = views._leer_metadata_preparacion_descarga(self.citacion)
        self.assertEqual(metadata['estanque_destino'], 'CISTER18')
        self.assertEqual(metadata['borrador_docentry_verificado'], 3577)
        self.assertFalse(metadata['estanque_modificado'])
        self.assertEqual(metadata['sitio_descarga'], 'Sitio 2')
        self.assertEqual(metadata['bomba_descarga'], 'Bomba 3')
        self.assertEqual(metadata['observaciones_descarga'], 'Conexiones revisadas')
        self.assertIn('Drafts(3577)', self.remote.lecturas)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_CICLO_DESCARGA)
        self.assertEqual(self.remote.draft, antes)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['WarehouseCode'], 'CISTER18')
        self.assertEqual(len(self.remote.posts), 1)
        self.assertFalse(self.remote.patches)

    def test_40295_bodega_sap_distinta_bloquea_avance_y_permite_conciliar(self):
        self.preparar_descarga_confirmada('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18')
        self.remote.draft['DocumentLines'][0]['WarehouseCode'] = 'CISTER19'
        rechazo = self.guardar_descarga()
        self.assertEqual(rechazo.status_code, 409, rechazo.content)
        mensaje = json.loads(rechazo.content)['message']
        for texto in ('Concilie', '3577', 'CISTER18', 'CISTER19'):
            self.assertIn(texto, mensaje)
        self.assertIsNone(views._leer_metadata_preparacion_descarga(self.citacion))
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_RESULTADO_CALIDAD)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['WarehouseCode'], 'CISTER19')
        self.remote.draft['DocumentLines'][0]['WarehouseCode'] = 'CISTER18'
        self.assertEqual(self.guardar_descarga().status_code, 200)
        self.assertFalse(self.remote.patches)

    def test_destino_planificacion_cambia_respecto_del_borrador_registrado(self):
        self.preparar_descarga_confirmada('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18')
        self.detalle.CDO_CESTANQUE_DESTINO = 'CISTER19'
        self.detalle.save(update_fields=['CDO_CESTANQUE_DESTINO'])
        resultado = self.guardar_descarga()
        self.assertEqual(resultado.status_code, 409, resultado.content)
        mensaje = json.loads(resultado.content)['message']
        for texto in ('Concilie', '3577', 'CISTER18', 'CISTER19'):
            self.assertIn(texto, mensaje)
        self.assertIsNone(views._leer_metadata_preparacion_descarga(self.citacion))
        self.assertEqual(self.remote.draft['DocumentLines'][0]['WarehouseCode'], 'CISTER18')
        self.assertFalse(self.remote.patches)

    def test_patio_con_calidad_destino_confirmado(self):
        preparacion = self.preparar_descarga_confirmada('RECEPCION_PATIO_LF_CON_CALIDAD', 'PATIO SBH', 'PATIO_LF')
        self.assertTrue(preparacion['estanque_solo_lectura'])
        self.assertEqual(preparacion['estanque_destino'], 'PATIO_LF')
        self.assertEqual(self.guardar_descarga(estanque_destino='PATIO_CA').status_code, 409)
        self.assertEqual(self.guardar_descarga(estanque_destino='PATIO_LF').status_code, 200)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['WarehouseCode'], 'PATIO_LF')
        self.assertFalse(self.remote.patches)

    def test_patio_sin_calidad_verifica_destino_en_inicio_ciclo(self):
        preparacion = self.preparar_descarga_confirmada('RECEPCION_PATIO_LF_SIN_CALIDAD', 'PATIO SBH', 'PATIO_LF', con_calidad=False)
        self.assertTrue(preparacion['estanque_solo_lectura'])
        self.assertEqual(preparacion['estanque_destino'], 'PATIO_LF')
        datos = {'tipo_descarga': 'Descarga Patio LF'}
        rechazo = self.peticion(views.ajax_operacion_planta_iniciar_ciclo_descarga, {**datos, 'estanque_destino': 'PATIO_CA'})
        self.assertEqual(rechazo.status_code, 409, rechazo.content)
        self.remote.draft['DocumentLines'][0]['WarehouseCode'] = 'PATIO_CA'
        rechazo = self.peticion(views.ajax_operacion_planta_iniciar_ciclo_descarga, datos)
        self.assertEqual(rechazo.status_code, 409, rechazo.content)
        self.assertIsNone(views._leer_metadata_ciclo_descarga(self.citacion))
        self.remote.draft['DocumentLines'][0]['WarehouseCode'] = 'PATIO_LF'
        inicio = self.peticion(views.ajax_operacion_planta_iniciar_ciclo_descarga, datos)
        self.assertEqual(inicio.status_code, 200, inicio.content)
        self.assertTrue(views._payload_ciclo_descarga(self.citacion)['iniciada'])
        self.assertFalse(self.remote.patches)

    def test_lectura_sap_fallida_no_avanza_preparacion(self):
        self.preparar_descarga_confirmada('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18')
        self.remote.lectura_perdida = True
        rechazo = self.guardar_descarga()
        self.assertEqual(rechazo.status_code, 409, rechazo.content)
        self.assertIn('Concilie el borrador SAP #3577', json.loads(rechazo.content)['message'])
        self.assertIsNone(views._leer_metadata_preparacion_descarga(self.citacion))
        self.assertEqual(self.guardar_descarga().status_code, 200)

    def test_40295_trasvasije_no_permite_actualizacion_manual(self):
        self.operacion('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18', 'MT')
        actualizar = self.actualizar()
        self.assertEqual(actualizar.status_code, 409, actualizar.content)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 20)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['BaseEntry'], 6866)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['BaseLine'], 0)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['UoMCode'], 'MT')
        self.assertEqual(self.remote.patches, [])

    def test_patio_kg_concilia_respuesta_perdida_en_la_misma_peticion(self):
        self.operacion('RECEPCION_PATIO_LF_CON_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'KG')
        self.remote.perder_respuesta = True
        resultado = self.actualizar()
        self.assertEqual(resultado.status_code, 200, resultado.content)
        self.assertIn('respuesta_conciliada', json.loads(resultado.content)['response'])
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 20050)
        self.assertEqual(len(self.remote.patches), 1)
        self.finalizar()

    def test_presentacion_en_mt_solo_modal_conserva_precision(self):
        self.preparar('RECEPCION_PATIO_LF_SIN_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'KG')
        self.assertEqual(views.peso_guia_para_presentacion(self.citacion, '20123.456'), '20123.456')
        self.assertEqual(views.peso_guia_para_presentacion(self.citacion, '20123.456', modal_estanque=True), '20.123456')
        self.assertEqual(views.peso_guia_para_presentacion(self.citacion, '20000', modal_estanque=True), '20.000')
        self.assertEqual(views.peso_guia_para_presentacion(self.citacion, '20000.00000', modal_estanque=True), '20.000')

    def test_patio_con_calidad_kg_rechazo_y_nuevo_sal(self):
        self.operacion('RECEPCION_PATIO_LF_CON_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'KG')
        self.remote.linea['OpenQuantity'] = 20000
        self.remote.rechazar = True
        rechazado = self.actualizar()
        self.assertEqual(rechazado.status_code, 400, rechazado.content)
        self.assertIn('Saldo rechazado', json.loads(rechazado.content)['message'])
        self.assertFalse(sap.get_goods_receipt_draft_update_status(self.citacion)['updated'])
        self.remote.rechazar = False
        self.assertEqual(self.actualizar().status_code, 200)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 20050)
        self.salida(20100, '356091')
        self.assertFalse(sap.get_goods_receipt_draft_update_status(self.citacion)['updated'])
        self.stack.enter_context(patch.object(views, '_estado_timbrado_documentos_terramar', return_value={'completo': True}))
        self.assertEqual(self.peticion(views.ajax_operacion_planta_autorizar_salida,
                                       {'accion': 'guardar_conformidad', 'recepcion_conforme': 'SI'}).status_code, 200)
        self.assertNotEqual(self.peticion(views.ajax_operacion_planta_autorizar_salida).status_code, 200)
        self.assertEqual(self.actualizar().status_code, 200)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 20100)
        self.finalizar()

    def test_patio_sin_calidad_mt_respuesta_y_lectura_perdidas(self):
        self.operacion('RECEPCION_PATIO_LF_SIN_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'MT')
        self.remote.linea['OpenQuantity'] = 20
        self.remote.perder_respuesta = True
        self.remote.perder_lectura = True
        self.assertEqual(self.actualizar().status_code, 400)
        self.assertFalse(sap.get_goods_receipt_draft_update_status(self.citacion)['updated'])
        self.assertEqual(self.actualizar().status_code, 200)
        self.assertEqual(len(self.remote.patches), 1)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 20.05)
        self.finalizar()

    def test_patio_sin_calidad_historico_kg(self):
        self.operacion('RECEPCION_PATIO_LF_SIN_CALIDAD', 'SBH', 'TK06', 'KG')
        self.assertEqual(self.actualizar().status_code, 200)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['WarehouseCode'], 'TK06')
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 20050)
        self.finalizar()

    def test_guia_sobre_saldo_permite_borrador_por_todo_el_peso_en_mt_y_kg(self):
        self.preparar('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18', 'MT')
        self.remote.linea['OpenQuantity'] = 19
        respuesta = self.guia(19700)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn('700 kg', json.loads(respuesta.content)['aviso_saldo'])
        self.assertEqual(views.obtener_peso_informado_guia(self.citacion), '19700')
        creando = self.crear('CISTERNA', 'CISTER18')
        self.assertEqual(creando.status_code, 200, creando.content)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 19.7)
        self.assertEqual(len(self.remote.posts), 1)

    def test_guia_patio_con_calidad_kg_excede_saldo(self):
        self.preparar('RECEPCION_PATIO_LF_CON_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'KG')
        self.remote.linea['OpenQuantity'] = 19000
        self.assertEqual(self.guia(19700).status_code, 200)
        respuesta = self.crear('PATIO SBH', 'PATIO_LF')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 19700)

    def test_guia_patio_sin_calidad_mt_excede_saldo(self):
        self.preparar('RECEPCION_PATIO_LF_SIN_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'MT')
        self.remote.linea['OpenQuantity'] = 19
        self.assertEqual(self.guia(19700).status_code, 200)
        respuesta = self.crear('PATIO SBH', 'PATIO_LF')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 19.7)

    def test_creacion_incierta_no_repite_post(self):
        self.preparar('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18', 'MT')
        self.assertEqual(self.guia(20000).status_code, 200)
        self.remote.perder_creacion = True
        self.assertNotEqual(self.crear('CISTERNA', 'CISTER18').status_code, 200)
        self.assertTrue(sap.get_goods_receipt_draft_guide_status(self.citacion)['outcome_unknown'])
        self.assertNotIn('Comments', self.remote.posts[0])
        self.assertEqual(self.remote.posts[0]['Reference2'], f'TV{self.citacion.pk}')
        respuesta = self.crear('CISTERNA', 'CISTER18')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(sap.get_goods_receipt_draft_guide_status(self.citacion)['docentry'], self.remote.docentry)
        self.assertEqual(len(self.remote.posts), 1)

    def test_destino_invalido_y_saldo_reducido_antes_de_crear(self):
        self.preparar('RECEPCION_TRASVASIJE', 'CISTERNA', 'CISTER18', 'MT')
        self.assertEqual(self.guia(20000).status_code, 200)
        self.assertNotEqual(self.crear('CISTERNA', 'TK06').status_code, 200)
        self.remote.linea['OpenQuantity'] = 19.99
        self.assertFalse(self.remote.posts)
        respuesta = self.crear('CISTERNA', 'CISTER18')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(self.remote.draft['DocumentLines'][0]['Quantity'], 20)
        self.assertEqual(len(self.remote.posts), 1)

    @override_settings(SAP_RECEPCION_ENVIAR_LOTE_EN_UPDATE_DRAFT=True)
    def test_lote_automatico_configurado_conserva_identidad_ante_nuevo_sal(self):
        self.operacion('RECEPCION_PATIO_LF_CON_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'MT')
        with patch.object(sap, 'generar_lote_recepcion_sap', return_value='LOTE-SIM') as generar:
            self.assertEqual(self.actualizar().status_code, 200)
            self.salida(20100, '356091')
            self.assertEqual(self.actualizar().status_code, 200)
            generar.assert_called_once()
        self.assertEqual(self.remote.draft['DocumentLines'][0]['BatchNumbers'][0]['BatchNumber'], 'LOTE-SIM')
        self.assertEqual(self.remote.draft['DocumentLines'][0]['BatchNumbers'][0]['Quantity'], 20.1)
        self.finalizar()

    def test_linea_y_unidad_modificadas_bloquean_patch(self):
        self.operacion('RECEPCION_PATIO_LF_CON_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'MT')
        self.remote.linea['LineNum'] = 1
        self.assertEqual(self.actualizar().status_code, 400)
        self.remote.linea['LineNum'] = 0
        self.remote.linea['UoMCode'] = 'KG'
        self.assertEqual(self.actualizar().status_code, 400)
        self.assertEqual(self.remote.patches, [])

    def test_borrador_cerrado_tras_patch_no_autoriza(self):
        self.operacion('RECEPCION_PATIO_LF_CON_CALIDAD', 'PATIO SBH', 'PATIO_LF', 'MT')
        self.remote.cerrar_al_actualizar = True
        self.assertEqual(self.actualizar().status_code, 400)
        self.assertFalse(sap.get_goods_receipt_draft_update_status(self.citacion)['updated'])
