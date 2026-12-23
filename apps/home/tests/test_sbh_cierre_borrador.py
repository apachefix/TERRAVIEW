from apps.integrations.sap_b1.sap_config import sap_destination
import copy
import json
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from contextlib import ExitStack
from requests import Response
from apps.home import views
from apps.home.models import CAMPO, DATO_OPERACION, INGRESO_SAP_SBH, OPERACION_PLANTA_LOG
from apps.home.services import ingreso_sap_sbh as s
from apps.home.tests import test_ingreso_sap_sbh as fixtures
from apps.home.tests.test_sbh_transporte_borrador import columnas_nombre_transporte


class CierreBorradorTests(TransactionTestCase):
    crear_citacion = fixtures.IngresoSbhTests.crear_citacion
    camion = fixtures.IngresoSbhTests.camion
    etapa = fixtures.IngresoSbhTests.etapa
    derivar = fixtures.IngresoSbhTests.derivar
    def setUp(self):
        fixtures.IngresoSbhTests.setUp(self)
        # Estos dobles mínimos aíslan lotes y transiciones. La validación
        # comercial completa se ejercita con el servidor SAP simulado de
        # test_recepcion_sbh_valorizacion y test_sbh_cierre_sin_sui.
        patch.object(s, '_condiciones_comerciales', return_value={}).start()
        patch.object(s, '_verificar_comerciales').start()
        patch.object(s, '_articulo_requiere_lote_ingreso', return_value=False).start()
        # Estas pruebas generales conservan la variante de muestreo en planta.
        self.citacion.CI_BMUESTREO_PATIO = False
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        self.truck.CPA_CSUI = '123456'
        self.truck.save(update_fields=['CPA_CSUI'])
        with patch.object(s.apertura, 'puede_editar', return_value=True), patch.object(s.apertura, 'requisito', return_value=True):
            s.apertura.confirmar_sui(self.citacion, self.actor, '123456')
        for batch in self.payload['DocumentLines'][0]['BatchNumbers']:
            batch['U_SUI'] = '123456'
        self.client_sap.patch_json.return_value = {'status_code': 204}
        self.client_sap.post_json.return_value = {'status_code': 204, 'data': {}}
        self.vinculo = patch.object(s, '_verificar_vinculo_conversion', autospec=True).start()

    def test_disparador_anticipado_bloqueado(self):
        self.assertFalse(s.registrar(self.citacion,self.cd)['success'])
        self.client_sap.post_purchase_delivery_note.assert_not_called()

    def test_origen_historico_usa_post_de_creacion_del_mismo_borrador(self):
        registro = INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(),
            preparacion={'destino_sap': sap_destination(2), 'borrador_docentry': 700, 'borrador_respuesta': {'DocumentLines': [{'Quantity': 18}]}},
            payload={'DocumentLines': [{'Quantity': 18}]})
        original = copy.deepcopy(self.payload)
        original['DocumentLines'][0].update(Quantity=20, UoMCode='MT')
        for docentry, cantidad in ((701, 99), (700, 20)):
            payload = copy.deepcopy(original)
            payload['DocumentLines'][0]['Quantity'] = cantidad
            s.sap._save_guide_send_log(self.citacion, self.cd, success=True,
                payload=payload, response={'DocEntry': docentry}, company_db='SBO_TST_SBH_USD', sap_username='test')
        self.assertEqual(s._payload_creacion_borrador(self.citacion, registro), original)
        with patch('apps.home.sap_di_api._rows', return_value=[
                {'ItemCode': 'QA', 'OpenQty': 50, 'unitMsr': 'MT'}]):
            self.assertEqual(s._cantidad_validada(self.citacion, Decimal('18000'), registro),
                             (Decimal('18'), 'MT'))
        registro.preparacion['borrador_docentry'] = 702
        with self.assertRaisesRegex(ValueError, 'registro de creación'):
            s._payload_creacion_borrador(self.citacion, registro)
        self.client_sap.get_json.assert_not_called()

    def test_presentacion_muestra_calculo_pendiente_aun_si_neto_supera_saldo(self):
        INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(), preparacion={'destino_sap': sap_destination(2),
            'borrador_docentry': 700,
            'borrador_payload': {'DocumentLines': [dict(ItemCode='QA', BaseEntry=100, BaseLine=0,
                                                       Quantity=20, UoMCode='MT')]},
            'lotes_cierre': {'fuentes': 'regla-anterior'},
        })
        detalle = {'unidad': 'KG', 'grupos': [{'filas': [{'cantidad': '12000'}, {'cantidad': '8000'}]}]}
        with patch.object(s.apertura, 'requisito', return_value=True), \
             patch.object(s.apertura, 'cargar', return_value=detalle), \
             patch.object(views, '_dato_ticket_pesaje', return_value=SimpleNamespace(id=44)), \
             patch.object(views, '_leer_metadata_ticket_dato', return_value={'nombre_archivo_pdf': 'SAL.pdf'}), \
             patch.object(s.sap, 'get_exit_weight_from_citation', return_value=Decimal('22000')), \
             patch.object(s, 'peso_efectivo_kg', return_value=Decimal('22000')), \
             patch('apps.home.sap_di_api._rows', return_value=[
                 {'ItemCode': 'QA', 'OpenQty': 20, 'unitMsr': 'MT'}]):
            datos = s.presentacion_cierre(self.citacion)
        self.assertFalse(datos['preparacion_vigente'])
        self.assertEqual(datos['ajuste']['peso_original'], '20')
        self.assertEqual(Decimal(datos['ajuste']['neto_final']), Decimal('22'))
        self.assertEqual(Decimal(datos['ajuste']['diferencia']), Decimal('-2'))
        self.assertEqual(Decimal(datos['ajuste']['ultimo_ajustado']), Decimal('10'))
        self.assertFalse(datos['ajuste']['pendiente'])
        self.assertIn('2000 kg de saldo insuficiente', datos['aviso_saldo'])
        self.assertTrue(datos['bloquea_autorizacion'])

    def test_excedente_sin_confirmacion_bloquea_autorizacion_sin_escribir_sap(self):
        self.citacion.CI_CNUMERODOCUMENTO = '123'
        registro = INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(), preparacion={'destino_sap': sap_destination(2),
            'borrador_docentry': 700,
            'borrador_payload': {'DocumentLines': [{'Quantity': 20, 'UoMCode': 'MT'}]},
        })
        detalle = dict(numero_guia='123', unidad='MT', grupos=[dict(id=str(uuid.uuid4()), filas=[
            dict(id=str(uuid.uuid4()), cantidad='10', elaboracion='2026-01-01', vencimiento='2027-01-01',
                 sui_reporte='123456', sernapesca='44970') for _ in range(2)
        ])])
        preview = copy.deepcopy(self.payload)
        preview['DocumentLines'][0]['Quantity'] = 22
        with patch.object(s, 'construir', wraps=fixtures.CONSTRUIR), \
             patch.object(s, 'validar_cierre'), patch.object(s.apertura, 'requisito', return_value=True), \
             patch.object(s.apertura, 'cargar', return_value=detalle), \
             patch.object(s, 'peso_efectivo_kg', return_value=Decimal('22000')), \
             patch.object(s, '_cantidad_validada', return_value=(Decimal('22'), 'MT')), \
             patch.object(s.sap, 'build_goods_receipt_draft_preview', return_value={'payload': preview}):
            resultado = s.registrar(self.citacion, self.cd, cierre=True)
        self.assertFalse(resultado['success'])
        registro.refresh_from_db()
        self.assertNotIn('lotes_cierre', registro.preparacion)
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_cambio_en_registro_de_creacion_invalida_preparacion(self):
        registro = INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(), preparacion={'destino_sap': sap_destination(2),
            'borrador_docentry': 700, 'borrador_payload': {'DocumentLines': [{'Quantity': 20}]},
        })
        with patch.object(views, '_dato_ticket_pesaje', return_value=SimpleNamespace(id=44)), \
             patch.object(views, '_leer_metadata_ticket_dato', return_value={'folio': 'SAL'}), \
             patch.object(s, 'peso_efectivo_kg', return_value=Decimal('18000')), \
             patch.object(s.apertura, 'requisito', return_value=True), \
             patch.object(s.apertura, 'cargar', return_value={'grupos': []}):
            primera = s._fuentes_cierre(self.citacion, registro)
            registro.payload = {'DocumentLines': [{'Quantity': 18}]}
            registro.preparacion['borrador_respuesta'] = registro.payload
            self.assertEqual(s._fuentes_cierre(self.citacion, registro), primera)
            registro.preparacion['borrador_payload']['DocumentLines'][0]['Quantity'] = 21
            self.assertNotEqual(s._fuentes_cierre(self.citacion, registro), primera)

    def test_presentacion_sin_sal_no_exige_peso_ni_muestra_preparacion(self):
        INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(),
            preparacion={'destino_sap': sap_destination(2), 'lotes_cierre': {'fuentes': 'preparacion-anterior'}})
        with patch.object(s.apertura, 'requisito', return_value=True):
            datos = s.presentacion_cierre(self.citacion)

        self.assertEqual(datos['ticket_nombre'], '')
        self.assertEqual(datos['peso_ticket_kg'], '')
        self.assertEqual(datos['peso_efectivo_kg'], '')
        self.assertFalse(datos['preparacion_vigente'])
        with self.assertRaisesRegex(ValueError, 'Falta el ticket confirmado'):
            s.peso_efectivo_kg(self.citacion)

    def test_presentacion_de_sal_registrado_sin_pdf_informa_error_sin_relajar_validacion(self):
        nombre = 'COM_SAL_QA1234_26_12_21_20_20.pdf'
        views.guardar_dato_operacion_codigo(self.citacion, views._codigo_campo_ticket_pesaje('SAL'), json.dumps({
            'folio': 'QA-356008', 'tipo_ticket': 'SAL', 'paso_operacion': 'Pesaje Salida',
            'citacion_id': self.citacion.pk, 'patente': self.truck.CPA_CPATENTE,
            'peso_neto': 27630, 'nombre_archivo_pdf': nombre, 'ruta_real_pdf': '',
        }), self.cd)
        with patch.object(s.apertura, 'requisito', return_value=False):
            datos = s.presentacion_cierre(self.citacion)
        self.assertEqual(datos['ticket_nombre'], nombre)
        self.assertEqual(datos['peso_ticket_kg'], '27630')
        self.assertEqual(datos['peso_efectivo_kg'], '')
        self.assertIn('Falta el ticket confirmado', datos['error_peso'])
        self.assertFalse(datos['preparacion_vigente'])
        with self.assertRaisesRegex(ValueError, 'Falta el ticket confirmado'):
            s.peso_efectivo_kg(self.citacion)

    def test_presentacion_con_sal_valido_conserva_nombre_y_peso(self):
        nombre = 'COM_SAL_QA1234_26_12_03_09_26.pdf'
        for tipo, paso, archivo in (
            ('ENT', 'Pesaje Entrada', 'COM_ENT_QA1234_26_12_03_08_26.pdf'),
            ('SAL', 'Pesaje Salida', nombre),
        ):
            campo = CAMPO.objects.create(EP_NID=self.citacion.EP_NID,
                CA_CCODIGO=views._codigo_campo_ticket_pesaje(tipo), CA_CTIPO='TEXTO')
            DATO_OPERACION.objects.create(US_NID=self.cd, EP_NID=self.citacion.EP_NID,
                SC_NID=self.citacion.SC_NID, CI_NID=self.citacion, ET_NID=self.citacion.ETAPA_ACTUAL,
                CAMP_NID=campo, DO_CVALOR=json.dumps({
                    'folio': '123', 'tipo_ticket': tipo, 'paso_operacion': paso,
                    'citacion_id': self.citacion.pk, 'patente': self.truck.CPA_CPATENTE,
                    'peso_neto': 20000, 'nombre_archivo_pdf': archivo, 'ruta_real_pdf': archivo,
                }))
        with patch.object(s.apertura, 'requisito', return_value=True), \
             patch.object(views.os.path, 'isfile', return_value=True), \
             patch.object(views, '_ruta_ticket_permitida', return_value=True), \
             override_settings(QA_PESAJE_SBH=True):
            datos = s.presentacion_cierre(self.citacion)

        self.assertEqual(datos['ticket_nombre'], nombre)
        self.assertEqual(datos['peso_ticket_kg'], '20000')
        self.assertEqual(datos['peso_efectivo_kg'], '20000')

    def test_borrador_sin_codigos_ni_lotes(self):
        with patch.object(s.sap,'build_goods_receipt_draft_preview',return_value={'payload':copy.deepcopy(self.payload)}), \
             patch.object(s.nombres,'correlativo',side_effect=AssertionError('No reservar')):
            p=s.construir_borrador(self.citacion)
        self.assertNotIn('BatchNumbers',p['DocumentLines'][0])

    def test_convierte_kg_y_ajusta_solo_ultimo_sin_cambiar_original(self):
        filas=[dict(id=str(uuid.uuid4()),sui_reporte='SUI'+str(i),sernapesca='P'+str(i),cantidad=str(i),
                    elaboracion='2026-0'+str(i)+'-03',vencimiento='2027-01-01') for i in (1,2)]
        for fila in filas:
            fila['cantidad'] = '10000'
        detalle=dict(numero_guia='123',unidad='KG',grupos=[dict(id=str(uuid.uuid4()),filas=filas)])
        original=copy.deepcopy(detalle)
        self.citacion.CI_CNUMERODOCUMENTO='123'
        INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(), preparacion={'destino_sap': sap_destination(2),
            'borrador_docentry': 700,
            'borrador_payload': {'DocumentLines': [{'Quantity': 20, 'UoMCode': 'MT'}]},
        })
        for total,ultimo in ((20,10),(18,8),(10,0)):
            preview={'payload':copy.deepcopy(self.payload),'selected_line':{'UoMCode':'MT'}}
            preview['payload']['DocumentLines'][0]['Quantity']=total
            with patch.object(s.sap,'build_goods_receipt_draft_preview',return_value=preview), \
                 patch.object(s.sap,'get_exit_weight_from_citation',return_value=total*1000), \
                 patch.object(s,'peso_efectivo_kg',return_value=Decimal(str(total*1000))), \
                 patch.object(s,'_cantidad_validada',return_value=(Decimal(str(total)), 'MT')), \
                 patch.object(s.apertura,'requisito',return_value=True),patch.object(s.apertura,'cargar',return_value=detalle), \
                 patch.object(s,'codigos_hana',return_value={'ODBN':set(),'OBTN':set()}), \
                 patch.object(s,'codigos_terraview',return_value=set()),patch.object(s.nombres,'correlativo',return_value=120):
                if not ultimo:
                    with self.assertRaisesRegex(ValueError, 'cero o negativo'):
                        fixtures.CONSTRUIR(self.citacion,final=True)
                    continue
                p=fixtures.CONSTRUIR(self.citacion,final=True)
            batches=p['DocumentLines'][0]['BatchNumbers']
            self.assertEqual([b['Quantity'] for b in batches],[10,ultimo])
            self.assertEqual([b['ManufacturingDate'] for b in batches],['2026-01-03','2026-02-03'])
            self.assertEqual(detalle,original)

        detalle['unidad'] = ''
        with patch.object(s, 'peso_efectivo_kg', return_value=Decimal('20000')), \
             patch.object(s, '_cantidad_validada', return_value=(Decimal('20'), 'MT')), \
             patch.object(s.apertura, 'requisito', return_value=True), \
             patch.object(s.apertura, 'cargar', return_value=detalle), \
             patch.object(s.sap, 'build_goods_receipt_draft_preview', return_value={
                 'payload': {'DocumentLines': [{'Quantity': 20}]},
             }):
            with self.assertRaisesRegex(ValueError, 'Falta confirmar la unidad'):
                fixtures.CONSTRUIR(self.citacion, final=True)

    def test_elaboracion_distinta_es_advertencia_y_no_error_de_cantidad(self):
        documento = copy.deepcopy(self.payload)
        self.assertEqual(s.verificar(documento, self.payload), [])
        with patch('apps.home.sap_di_api._rows', return_value=[
            {'ItemCode': 'QA', 'DistNumber': 'QA-A', 'MnfDate': '2026-01-01'},
            {'ItemCode': 'QA', 'DistNumber': 'QA-B', 'MnfDate': '2026-01-01'},
        ]) as lectura:
            self.assertEqual(s.diferencias_elaboracion(documento, self.payload), [
                {'lote': 'QA-B', 'enviada': '2026-02-01', 'grabada': '2026-01-01'},
            ])
        self.assertIn('SELECT', lectura.call_args.args[0])
        with patch('apps.home.sap_di_api._rows', side_effect=OSError('HANA no disponible')):
            pendientes = s.diferencias_elaboracion(documento, self.payload)
        self.assertEqual(len(pendientes), 2)
        self.assertTrue(all(d['grabada'] is None for d in pendientes))
        documento['DocumentLines'][0]['Quantity'] = 2
        self.assertIn('Línea: Quantity', s.verificar(documento, self.payload))

    def test_reutiliza_lotes_de_su_borrador_y_rechaza_codigo_compartido(self):
        cabecera = dict(DocEntry=700, DocStatus='O', BaseEntry=100, BaseLine=0, WhsCode='TK18')
        codigos = ['QA-A', 'QA-B']
        filas_sap = [dict(cabecera, DistNumber=c, SnBIndex=i) for i, c in enumerate(codigos)]
        INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(),
            preparacion={'destino_sap': sap_destination(2), 'borrador_docentry': 700, 'borrador_payload': copy.deepcopy(self.payload)})
        self.citacion.CI_CNUMERODOCUMENTO = '123'
        detalle = dict(numero_guia='123', unidad='MT', grupos=[dict(id=str(uuid.uuid4()), filas=[
            dict(id=str(uuid.uuid4()), sui_reporte='123456', sernapesca=serna, cantidad=str(i),
                 elaboracion='2026-01-01', vencimiento='2027-01-01')
            for i, serna in enumerate(('44970', '44891'), 1)
        ])])
        with patch.object(s.sap, 'build_goods_receipt_draft_preview', side_effect=lambda *a, **kw: {
            'payload': copy.deepcopy(self.payload), 'selected_line': {'UoMCode': 'MT'},
        }), patch.object(s, 'peso_efectivo_kg', return_value=Decimal('3000')), \
             patch.object(s, '_cantidad_validada', return_value=(Decimal('3'), 'MT')), \
             patch.object(s.apertura, 'requisito', return_value=True), \
             patch.object(s.apertura, 'cargar', return_value=detalle), \
             patch.object(s, 'codigos_hana', return_value={'ODBN': set(codigos), 'OBTN': set()}), \
             patch.object(s, 'codigos_terraview', return_value=set()), \
             patch('apps.home.sap_di_api._rows', return_value=filas_sap) as consultar:
            preparados = fixtures.CONSTRUIR(self.citacion, final=True)['DocumentLines'][0]['BatchNumbers']
            self.assertEqual([(b['BatchNumber'], b['U_ItemSerna']) for b in preparados],
                             [('QA-A', '44970'), ('QA-B', '44891')])
            fixtures.CONSTRUIR(self.citacion, codigos_candidatos=codigos, final=True)
            consultar.return_value = filas_sap + [dict(filas_sap[1], DocEntry=701)]
            with self.assertRaisesRegex(ValueError, 'candidato'):
                fixtures.CONSTRUIR(self.citacion, codigos_candidatos=codigos, final=True)

    def test_peso_historico_qa_se_guarda_aparte_y_produccion_lo_ignora(self):
        ticket = SimpleNamespace(id=44)
        registro = INGRESO_SAP_SBH.objects.create(
            CI_NID=self.citacion, clave=uuid.uuid4(),
            preparacion={'destino_sap': sap_destination(2), 'borrador_docentry': 700, 'borrador_payload': {'DocumentLines': [self.payload['DocumentLines'][0]]},
                         'lotes_cierre': {'fuentes': 'peso-anterior'}},
        )
        with patch.object(s, 'qa_peso_manual_habilitado', return_value=True), \
             patch.object(s, 'validar_cierre'), patch.object(s, '_cantidad_validada', return_value=(Decimal('19'), 'MT')), \
             patch.object(s, 'presentacion_cierre', return_value={}), \
             patch.object(views, '_dato_ticket_pesaje', return_value=ticket), \
             patch.object(views, '_leer_metadata_ticket_dato', return_value={'folio': 'historico'}), \
             patch.object(views, '_ticket_pesaje_obligatorio_guardado', return_value=True), \
             patch.object(s.sap, 'get_exit_weight_from_citation', return_value=Decimal('26530')):
            s.guardar_peso_prueba(self.citacion, self.cd, '19000')
            registro.refresh_from_db()
            self.assertEqual(registro.preparacion['peso_prueba_sap']['kg'], '19000')
            self.assertNotIn('lotes_cierre', registro.preparacion)
            self.assertEqual(registro.preparacion['peso_prueba_sap']['usuario_id'], self.cd.id)
            self.assertEqual(s.peso_efectivo_kg(self.citacion), Decimal('19000'))
            with patch.object(s, 'qa_peso_manual_habilitado', return_value=False):
                self.assertEqual(s.peso_efectivo_kg(self.citacion), Decimal('26530'))
                with self.assertRaisesRegex(ValueError, 'solo est'):
                    s.guardar_peso_prueba(self.citacion, self.cd, '18000')
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_peso_manual_exige_sap_qa_y_flag_aunque_django_este_en_prod(self):
        with patch.object(s, 'normalize_sap_environment', return_value='QA'):
            with override_settings(QA_PESAJE=False):
                self.assertFalse(s.qa_peso_manual_habilitado())
            with override_settings(QA_PESAJE=True, DATABASES={
                'default': {**s.connection.settings_dict, 'NAME': 'TERRAVIEW_PROD'}}):
                self.assertTrue(s.qa_peso_manual_habilitado())
        with patch.object(s, 'normalize_sap_environment', return_value='PROD'), override_settings(QA_PESAJE=True):
            self.assertFalse(s.qa_peso_manual_habilitado())

    def test_endpoint_qa_guarda_peso_y_fuera_qa_rechaza(self):
        INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(),
            preparacion={'destino_sap': sap_destination(2), 'borrador_docentry': 700})
        self.client.force_login(self.cd)
        url = reverse('ingreso_sbh_preparar_cierre', args=[self.citacion.pk, 'peso'])
        with patch.object(views, 'Verificar_empresa', return_value=2), \
             patch.object(views, '_usuario_tiene_acceso_empresa', return_value=True), \
             patch.object(views, 'usuario_puede_paso_operacion', return_value=True), \
             patch.object(views, 'obtener_paso_activo_operacion', return_value=(views.PASO_AUTORIZAR_SALIDA, [], set())), \
             patch.object(s, 'aplica', return_value=True), \
             patch.object(s, 'qa_peso_manual_habilitado', return_value=True), \
             patch.object(s, 'validar_cierre'), \
             patch.object(s, '_cantidad_validada', return_value=(Decimal('19'), 'MT')), \
             patch.object(s, 'presentacion_cierre', return_value={}), \
             patch.object(views, '_dato_ticket_pesaje', return_value=SimpleNamespace(id=44)), \
             patch.object(views, '_leer_metadata_ticket_dato', return_value={'folio': 'historico'}):
            respuesta = self.client.post(url, {'peso_neto_sap_kg': '19000'})
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            with patch.object(s, 'qa_peso_manual_habilitado', return_value=False):
                rechazo = self.client.post(url, {'peso_neto_sap_kg': '18000'})
                self.assertEqual(rechazo.status_code, 403)
        registro = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
        self.assertEqual(registro.preparacion['peso_prueba_sap']['kg'], '19000')

    def test_saldo_sap_y_preparacion_solo_ultimo_lote(self):
        with patch.object(s, '_linea_confirmada', return_value={'OpenQty': 20.16, 'unitMsr': 'Toneladas Metricas'}):
            with self.assertRaisesRegex(ValueError, 'supera el saldo'):
                s._cantidad_validada(self.citacion, Decimal('26530'))
            self.assertEqual(s._cantidad_validada(self.citacion, Decimal('19000'))[0], Decimal('19'))
        with patch.object(s, '_linea_confirmada', return_value={'OpenQty': 20000, 'unitMsr': 'Kilogramos'}):
            self.assertEqual(s._cantidad_validada(self.citacion, Decimal('19000'))[0], Decimal('19000'))
        filas = [dict(id=str(uuid.uuid4()), cantidad='10', elaboracion='2026-12-01',
                      vencimiento='2026-12-31', sui_reporte='123456', sernapesca='5452'),
                 dict(id=str(uuid.uuid4()), cantidad='10', elaboracion='2026-10-08',
                      vencimiento='2027-01-19', sui_reporte='123456', sernapesca='5453')]
        detalle = {'unidad': 'MT', 'grupos': [{'filas': filas}]}
        original = copy.deepcopy(detalle)
        registro = INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(),
            preparacion={'destino_sap': sap_destination(2), 'borrador_docentry': 700,
                         'borrador_payload': {'DocumentLines': [{'Quantity': 20, 'UoMCode': 'MT'}]}})
        payload = {'DocumentLines': [{'Quantity': 19, 'BatchNumbers': [
            {'BatchNumber': 'LOTE-A', 'Quantity': 10, 'U_SUI': '123456'},
            {'BatchNumber': 'LOTE-B', 'Quantity': 9, 'U_SUI': '123456'}]}]}
        with patch.object(s, 'validar_cierre'), patch.object(s.apertura, 'requisito', return_value=True), \
             patch.object(s.apertura, 'cargar', return_value=detalle), \
             patch.object(s, 'peso_efectivo_kg', return_value=Decimal('19000')), \
             patch.object(s, '_cantidad_validada', return_value=(Decimal('19'), 'MT')), \
             patch.object(s, 'construir', return_value=payload), \
             patch.object(s, '_fuentes_cierre', return_value='fuente-vigente'), \
             patch.object(s, 'presentacion_cierre', return_value={}):
            s.preparar_lotes_cierre(self.citacion, self.cd)
        registro.refresh_from_db()
        preparado = registro.preparacion['lotes_cierre']
        self.assertEqual([f['original'] for f in preparado['filas']], ['10', '10'])
        self.assertEqual([f['ajustada'] for f in preparado['filas']], ['10', '9'])
        self.assertEqual(sum(Decimal(str(b['Quantity'])) for b in preparado['batch_numbers']), Decimal('19'))
        self.assertEqual(detalle, original)
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_muestreo_planta_sin_apertura_conserva_cierre_sin_lotes(self):
        payload = copy.deepcopy(self.payload)
        payload['DocumentLines'][0]['Quantity'] = 18
        self.client_sap.get_json.side_effect = self._respuesta_sap_cierre
        INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(),
            preparacion={'destino_sap': sap_destination(2), 'borrador_docentry': 700})
        with patch.object(s, 'construir', wraps=fixtures.CONSTRUIR), \
             patch.object(s, 'validar_cierre'), patch.object(s, 'validar_destino'), \
             patch.object(s, 'peso_efectivo_kg', return_value=Decimal('18000')), \
             patch.object(s, '_cantidad_validada', return_value=(Decimal('18'), 'MT')), \
             patch.object(views, 'detalle_operacional_dict', return_value={'requiere_apertura_lote': False}), \
             patch.object(s.apertura, 'cargar', side_effect=AssertionError('No requiere lotes')), \
             patch.object(s.sap, 'get_goods_receipt_draft_guide_status', return_value={'docentry': 700}), \
             patch.object(s.sap, 'build_goods_receipt_draft_preview', return_value={'payload': payload}):
            with self.assertRaisesRegex(ValueError, 'no requiere apertura'):
                s.preparar_lotes_cierre(self.citacion, self.cd)
            resultado = s.registrar(self.citacion, self.cd, cierre=True)
        self.assertTrue(resultado['success'], resultado)
        ruta, enviado = self.client_sap.patch_json.call_args.args[:2]
        self.assertEqual(ruta, 'Drafts(700)')
        self.assertEqual(enviado['DocumentLines'][0]['Quantity'], 18)
        self.assertNotIn('BatchNumbers', enviado['DocumentLines'][0])
        self.client_sap.post_json.assert_called_once()
        self.assertEqual(self.client_sap.post_json.call_args.args[:2],
                         ('DraftsService_SaveDraftToDocument', {'Document': {'DocEntry': 700}}))

    def _respuesta_sap_cierre(self, ruta, *args):
        if ruta.startswith('PurchaseDeliveryNotes?'):
            return {'value': [{'DocEntry': 123}] if self.client_sap.post_json.called else []}
        if ruta.startswith('Drafts?'):
            return {'value': []}
        if ruta == 'Drafts(700)':
            return {'DocumentStatus': 'bost_Open', 'DocumentLines': self.payload['DocumentLines']}
        return dict(DocEntry=123, **self.client_sap.patch_json.call_args.args[1])

    def test_planificacion_si_exige_preparacion_y_envia_lotes_ajustados(self):
        self.citacion.CI_BMUESTREO_PATIO = True
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        self.citacion.CI_CNUMERODOCUMENTO = '123'
        self.citacion.save(update_fields=['CI_CNUMERODOCUMENTO'])
        detalle = dict(numero_guia='123', unidad='MT', grupos=[dict(id=str(uuid.uuid4()), filas=[
            dict(id=str(uuid.uuid4()), cantidad='10', sui_reporte='123456', sernapesca=serna,
                 elaboracion='2026-01-01', vencimiento='2027-01-01')
            for serna in ('44970', '44891')
        ])])
        self.payload['DocumentLines'][0]['Quantity'] = 18
        self.client_sap.get_json.side_effect = self._respuesta_sap_cierre
        INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(),
            preparacion={'destino_sap': sap_destination(2), 'borrador_docentry': 700,
                         'borrador_payload': {'DocumentLines': [{'Quantity': 20, 'UoMCode': 'MT'}]}})
        with patch.object(s, 'construir', wraps=fixtures.CONSTRUIR), \
             patch.object(s, 'validar_cierre'), patch.object(s, 'validar_destino'), \
             patch.object(s, 'peso_efectivo_kg', return_value=Decimal('18000')), \
             patch.object(s, '_cantidad_validada', return_value=(Decimal('18'), 'MT')), \
             patch.object(views, 'detalle_operacional_dict', return_value={'requiere_apertura_lote': True}), \
             patch.object(s.apertura, 'cargar', return_value=detalle), \
             patch.object(s, 'codigos_hana', return_value={'ODBN': set(), 'OBTN': set()}), \
             patch.object(s, 'codigos_terraview', return_value=set()), \
             patch.object(s.nombres, 'correlativo', return_value=120), \
             patch.object(s, 'diferencias_elaboracion', return_value=[]), \
             patch.object(s.sap, 'get_goods_receipt_draft_guide_status', return_value={'docentry': 700}), \
             patch.object(s.sap, 'build_goods_receipt_draft_preview', side_effect=lambda *a, **kw: {
                 'payload': copy.deepcopy(self.payload), 'selected_line': {'UoMCode': 'MT'},
             }):
            bloqueado = s.registrar(self.citacion, self.cd, cierre=True)
            self.assertIn('Prepare nuevamente', bloqueado['message'])
            self.client_sap.post_json.assert_not_called()
            s.preparar_lotes_cierre(self.citacion, self.cd)
            resultado = s.registrar(self.citacion, self.cd, cierre=True)
        self.assertTrue(resultado['success'], resultado)
        lotes = self.client_sap.patch_json.call_args.args[1]['DocumentLines'][0]['BatchNumbers']
        self.assertEqual([(l['Quantity'], l['U_ItemSerna']) for l in lotes], [(10, '44970'), (8, '44891')])
        self.assertEqual(len(lotes), 2)
        self.assertNotIn('lote_automatico_cierre', INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).preparacion)
        self.client_sap.post_json.assert_called_once()

    def test_detalle_cambiado_invalida_preparacion_antes_de_sap(self):
        INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(),
            preparacion={'destino_sap': sap_destination(2), 'borrador_docentry': 700, 'lotes_cierre': {
                'fuentes': 'detalle-anterior',
                'batch_numbers': [{'BatchNumber': 'LOTE-A', 'Quantity': 1}],
            }})
        with patch.object(s, 'validar_cierre'), \
             patch.object(s.apertura, 'requisito', return_value=True), \
             patch.object(s, '_fuentes_cierre', return_value='detalle-nuevo'), \
             patch.object(s.sap, 'get_goods_receipt_draft_guide_status', return_value={'docentry': 700}):
            resultado = s.registrar(self.citacion, self.cd, cierre=True)
        self.assertFalse(resultado['success'])
        self.assertIn('Prepare nuevamente', resultado['message'])
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_rechazo_sap_conserva_historial_y_validacion_local_no_lo_vuelve_incierto(self):
        respuesta = Response()
        respuesta.status_code = 400
        respuesta._content = b'{"error":{"code":104,"message":{"value":"U_ItemSerna 5453 no valido"}}}'
        with self.assertRaises(s.HTTPError) as rechazo:
            from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerClient
            SapServiceLayerClient._json_or_error(respuesta, 'conversion')
        self.client_sap.post_json.side_effect = rechazo.exception
        self.client_sap.patch_json.return_value = {'status_code': 204}
        self.client_sap.get_json.side_effect = lambda path, *args: (
            {'value': []} if '?' in path else
            {'DocumentStatus': 'bost_Open', 'DocumentLines': copy.deepcopy(self.payload['DocumentLines'])}
        )
        with patch.object(s, 'validar_cierre'), patch.object(s, 'validar_destino'), \
             patch.object(s.apertura, 'requisito', return_value=False) as requiere, \
             patch.object(s.sap, 'get_goods_receipt_draft_guide_status', return_value={'docentry': 700}):
            primero = s.registrar(self.citacion, self.cd, cierre=True)
            requiere.return_value = True
            segundo = s.registrar(self.citacion, self.cd, cierre=True)
        self.assertFalse(primero['success'])
        self.assertIn('Prepare nuevamente', segundo['message'])
        registro = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
        self.assertEqual(registro.estado, 'ERROR')
        historial = registro.preparacion['historial_cierre']
        self.assertEqual(len(historial), 1)
        self.assertEqual((historial[0]['fase'], historial[0]['patch_http'], historial[0]['http'],
                          historial[0]['codigo_sap'], historial[0]['resultado']),
                         ('conversion_borrador', 204, 400, 104, 'RECHAZADO'))
        self.client_sap.patch_json.assert_called_once()
        self.assertEqual(self.client_sap.patch_json.call_args.kwargs['headers'],
                         {'B1S-ReplaceCollectionsOnPatch': 'true'})
        self.client_sap.post_json.assert_called_once()

    def test_borrador_distinto_del_asociado_bloquea_conversion(self):
        INGRESO_SAP_SBH.objects.create(CI_NID=self.citacion, clave=uuid.uuid4(),
            preparacion={'destino_sap': sap_destination(2), 'borrador_docentry': 700})
        with patch.object(s, 'validar_cierre'), \
             patch.object(s.sap, 'get_goods_receipt_draft_guide_status', return_value={'docentry': 701}):
            resultado = s.registrar(self.citacion, self.cd, cierre=True)
        self.assertFalse(resultado['success'])
        self.assertIn('difiere del DocEntry asociado', resultado['message'])
        self.client_sap.patch_json.assert_not_called()
        self.client_sap.post_json.assert_not_called()

    def test_conversion_reintento_sin_post_paralelo(self):
        self.client_sap.post_json.return_value={'status_code':204,'data':{}}
        self.client_sap.get_json.side_effect=lambda path,*args: (
            {'value':[{'DocEntry':123}]} if path.startswith('PurchaseDeliveryNotes?') and self.client_sap.post_json.called
            else {'value':[]} if '?' in path
            else {'DocumentStatus':'bost_Open', 'DocumentLines':copy.deepcopy(self.payload['DocumentLines'])} if path.startswith('Drafts(')
            else dict(DocEntry=123,DocNum=10,**copy.deepcopy(self.payload)))
        with patch.object(s,'validar_cierre'),patch.object(s,'validar_destino'), \
             patch.object(s.apertura, 'requisito', return_value=False), \
             patch('apps.home.sap_di_api._rows', return_value=[
                 {'ItemCode': 'QA', 'DistNumber': 'QA-A', 'MnfDate': '2026-01-01'},
                 {'ItemCode': 'QA', 'DistNumber': 'QA-B', 'MnfDate': '2026-02-01'},
             ]), \
             patch.object(s.sap,'get_goods_receipt_draft_guide_status',return_value={'sent':True,'docentry':700}):
            a=s.registrar(self.citacion,self.cd,cierre=True)
            b=s.registrar(self.citacion,self.cd,cierre=True)
        self.assertTrue(a['success'],a)
        self.assertTrue(b['success'],b)
        self.client_sap.post_json.assert_called_once()
        self.client_sap.post_purchase_delivery_note.assert_not_called()
        self.assertEqual(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).preparacion['borrador_docentry'],700)

    def test_sin_ticket_no_contabiliza(self):
        r=s.registrar(self.citacion,self.cd,cierre=True)
        self.assertFalse(r['success'])
        self.client_sap.post_json.assert_not_called()

    def test_url_modal_borrador_unico_sin_apertura_y_sin_ingreso(self):
        self._probar_modal(False)

    def test_url_modal_patio_aprobado_solo_borrador(self):
        self._probar_modal(True)

    def test_modal_concilia_nombre_transportista_sin_otro_post(self):
        self._probar_modal(True, nombre_perdido=True)

    def test_modal_bloquea_nombre_51_y_permite_revisar_despues_de_ampliar(self):
        self._probar_modal(True, nombre_excede=True)

    def _probar_modal(self, patio, nombre_perdido=False, nombre_excede=False):
        from apps.home.services import muestreo_patio as mp
        self.citacion.CI_BMUESTREO_PATIO = True
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'iniciar')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'finalizar','Tomada')
        mp.accionar(self.citacion.pk,self.truck.pk,self.calidad,'aprobar','Apta')
        self.citacion.CI_BMUESTREO_PATIO=patio
        self.citacion.save(update_fields=['CI_BMUESTREO_PATIO'])
        views.guardar_dato_operacion_codigo(self.citacion,views.CAMPO_PESO_INFORMADO_GUIA,'3000',self.actor)
        self.client.force_login(self.cd)
        payload=copy.deepcopy(self.payload)
        payload['DocumentLines'][0].pop('BatchNumbers')
        if nombre_perdido or nombre_excede:
            payload.update(U_NXRutTransporte='76000000-0', U_NXNombreTransporte='TRANSPORTES Y SERVICIOS LOGÍSTICOS DEL SUR LIMITADA QA',
                           U_NXRutChofer='12345678-5', U_NXNombreChofer='Conductor QA', U_NXTelefonoChofer='+56912345678',
                           U_NXPatente='QA1234', U_NXSemi='QA5678')
        if nombre_excede:
            payload['U_NXNombreTransporte'] = 'T' * 51
        guardado = copy.deepcopy(payload)
        if nombre_perdido:
            guardado['U_NXNombreTransporte'] = ''
        self.client_sap.post_draft.return_value={'data':{'DocEntry':700,'DocNum':701}}
        self.client_sap.get_json.side_effect=lambda path,*args: (
            {'value':[]} if '?' in path else dict(DocEntry=700,DocNum=701,**guardado))
        with patch.object(views,'Verificar_empresa',return_value=2), \
             patch.object(s,'construir_borrador',return_value=payload),patch.object(s,'validar_destino'), \
             patch.object(s,'preview_habilitado',return_value=True),patch.object(s.apertura,'requisito',return_value=False), \
             patch('apps.home.sap_di_api._rows', return_value=columnas_nombre_transporte(40, 40) if nombre_excede else columnas_nombre_transporte(80, 80)) as metadatos, \
             patch.dict(s.connection.settings_dict,{'ATOMIC_REQUESTS':True}):
            if not patio:
                from apps.home.models import RESULTADO_CALIDAD_OPERACION
                RESULTADO_CALIDAD_OPERACION.objects.create(
                    CI_NID=self.citacion, EP_NID_id=2, PL_NID=self.plan, US_NID=self.calidad,
                    RCO_CESTADO='APROBADO', RCO_FINICIO=views.timezone.now(),
                )
            s.confirmar(self.citacion,self.cd)
            url=reverse('ingreso_sbh_accion',args=[self.citacion.pk,'preview'])
            respuesta=self.client.post(url,{})
            self.assertEqual(respuesta.status_code,200,respuesta.content)
            preview=respuesta.json()['preparacion']
            url=reverse('ingreso_sbh_accion',args=[self.citacion.pk,'borrador'])
            if nombre_excede:
                etapa_original = self.citacion.ETAPA_ACTUAL.pk
                respuesta = self.client.post(url, {'preview_token': preview['preview_token']})
                self.assertEqual(respuesta.status_code, 409, respuesta.content)
                self.assertIn('U_NXNombreTransporte', respuesta.json()['message'])
                self.assertIn('51 caracteres', respuesta.json()['message'])
                self.assertIn('40 caracteres', respuesta.json()['message'])
                self.assertEqual(respuesta.json()['preparacion']['estado'], 'NUEVO')
                self.assertIsNone(respuesta.json()['preparacion']['docentry'])
                self.client_sap.post_draft.assert_not_called()
                with patch.object(views, 'validar_estanque_recepcion_persistido', return_value=('TK18', '')), \
                     patch.object(views, 'requiere_ruta_transportista_revision', return_value=False):
                    avance = self.client.post(reverse('pla_citacion_estanque_avanzar', args=[self.citacion.pk]), {'estanque': 'TK18'})
                self.assertEqual(avance.status_code, 409, avance.content)
                self.assertIn('51 caracteres', avance.json()['message'])
                self.citacion.refresh_from_db()
                self.assertEqual(self.citacion.ETAPA_ACTUAL.pk, etapa_original)
                metadatos.return_value = columnas_nombre_transporte(80, 80)
                respuesta = self.client.post(reverse('ingreso_sbh_accion', args=[self.citacion.pk, 'preview']), {})
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                preview = respuesta.json()['preparacion']
            if nombre_perdido:
                etapa_original = self.citacion.ETAPA_ACTUAL.pk
                for _ in range(2):
                    respuesta = self.client.post(url, {'preview_token': preview['preview_token']})
                    self.assertEqual(respuesta.status_code, 409, respuesta.content)
                    self.assertEqual(respuesta.json()['message'], 'SAP no guardó el nombre del transportista en el borrador. Concilie antes de avanzar')
                    estado = respuesta.json()['preparacion']
                    self.assertEqual((estado['estado'], estado['docentry']), ('INCIERTO', 700))
                    self.assertEqual(estado['response_json']['U_NXNombreTransporte'], '')
                    self.assertEqual(estado['request_json']['U_NXNombreTransporte'], payload['U_NXNombreTransporte'])
                    self.citacion.refresh_from_db()
                    self.assertEqual(self.citacion.ETAPA_ACTUAL.pk, etapa_original)
                self.client_sap.post_draft.assert_called_once()
                with patch.object(views, 'validar_estanque_recepcion_persistido', return_value=('TK18', '')), \
                     patch.object(views, 'requiere_ruta_transportista_revision', return_value=False):
                    avance = self.client.post(reverse('pla_citacion_estanque_avanzar', args=[self.citacion.pk]), {'estanque': 'TK18'})
                self.assertEqual(avance.status_code, 409, avance.content)
                self.assertIn('SAP no guardó el nombre del transportista', avance.json()['message'])
                self.citacion.refresh_from_db()
                self.assertEqual(self.citacion.ETAPA_ACTUAL.pk, etapa_original)
                guardado['U_NXNombreTransporte'] = payload['U_NXNombreTransporte']
                # La conciliación de un DocEntry ya conocido no intenta crear ni releer el límite.
                metadatos.side_effect = AssertionError('No se requiere un nuevo límite al conciliar')
            for _ in range(2):
                response=self.client.post(url,{'preview_token':preview['preview_token']})
                self.assertEqual(response.status_code,200,response.content)
            self.client_sap.post_draft.assert_called_once()
            self.client_sap.post_purchase_delivery_note.assert_not_called()
            self.client_sap.post_json.assert_not_called()
            self.assertIsNone(INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion).docentry)

    def test_conversion_incierta_no_repite(self):
        self.client_sap.post_json.side_effect=TimeoutError('Respuesta perdida')
        self.client_sap.get_json.side_effect=lambda path,*args: (
            {'value':[]} if '?' in path else {'DocumentStatus':'bost_Open', 'DocumentLines':copy.deepcopy(self.payload['DocumentLines'])})
        with patch.object(s,'validar_cierre'),patch.object(s,'validar_destino'), \
             patch.object(s.apertura, 'requisito', return_value=False), \
             patch.object(s.sap,'get_goods_receipt_draft_guide_status',return_value={'sent':True,'docentry':700}):
            self.assertFalse(s.registrar(self.citacion,self.cd,cierre=True)['success'])
            self.assertFalse(s.registrar(self.citacion,self.cd,cierre=True)['success'])
            self.client_sap.post_json.assert_called_once()
            self.client_sap.post_purchase_delivery_note.assert_not_called()

    def test_conversion_confirmada_con_elaboracion_distinta_no_reenvia(self):
        documento = copy.deepcopy(self.payload)
        self.client_sap.post_json.return_value = {'status_code': 204, 'data': {}}
        self.client_sap.get_json.side_effect = lambda path, *args: (
            {'value': [{'DocEntry': 123}]} if path.startswith('PurchaseDeliveryNotes?') and self.client_sap.post_json.called
            else {'value': []} if '?' in path
            else {'DocumentStatus': 'bost_Open', 'DocumentLines': copy.deepcopy(self.payload['DocumentLines'])}
                if path.startswith('Drafts(')
            else dict(DocEntry=123, DocNum=10, **copy.deepcopy(documento))
        )
        with patch.object(s, 'validar_cierre'), patch.object(s, 'validar_destino'), \
             patch('apps.home.sap_di_api._rows', return_value=[
                 {'ItemCode': 'QA', 'DistNumber': 'QA-A', 'MnfDate': '2026-01-01'},
                 {'ItemCode': 'QA', 'DistNumber': 'QA-B', 'MnfDate': '2026-01-01'},
             ]), \
             patch.object(s.apertura, 'requisito', return_value=False), \
             patch.object(s.sap, 'get_goods_receipt_draft_guide_status', return_value={'docentry': 700}):
            primero = s.registrar(self.citacion, self.cd, cierre=True)
            segundo = s.registrar(self.citacion, self.cd, cierre=True)
        self.assertTrue(primero['success'], primero)
        self.assertTrue(segundo['success'], segundo)
        self.assertTrue(segundo['reused'])
        self.assertEqual(primero['advertencias_fechas'], [
            {'lote': 'QA-B', 'enviada': '2026-02-01', 'grabada': '2026-01-01'},
        ])
        registro = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
        self.assertEqual(registro.estado, 'CONFIRMADO')
        self.assertFalse(registro.preparacion['verificacion_fechas']['verificadas'])
        self.assertEqual(s.estado(self.citacion)['advertencias_fechas'], primero['advertencias_fechas'])
        enviado = self.client_sap.patch_json.call_args.args[1]
        self.assertEqual([b['ManufacturingDate'] for b in enviado['DocumentLines'][0]['BatchNumbers']],
                         ['2026-01-01', '2026-02-01'])
        self.client_sap.post_json.assert_called_once()
        self.assertEqual(self.client_sap.post_json.call_args.args[:2],
                         ('DraftsService_SaveDraftToDocument', {'Document': {'DocEntry': 700}}))
        self.client_sap.post_purchase_delivery_note.assert_not_called()

    def test_sap_no_confirma_ingreso_no_autoriza_ni_reconvierte(self):
        self.client_sap.post_json.return_value = {'status_code': 204, 'data': {}}
        self.client_sap.get_json.side_effect = lambda path, *args: (
            {'value': []} if '?' in path
            else {'DocumentStatus': 'bost_Open', 'DocumentLines': copy.deepcopy(self.payload['DocumentLines'])}
                if path.startswith('Drafts(')
            else copy.deepcopy(self.payload)
        )
        with patch.object(s, 'validar_cierre'), patch.object(s, 'validar_destino'), \
             patch('apps.home.sap_di_api._rows') as lectura_fechas, \
             patch.object(s.apertura, 'requisito', return_value=False), \
             patch.object(s.sap, 'get_goods_receipt_draft_guide_status', return_value={'docentry': 700}):
            primero = s.registrar(self.citacion, self.cd, cierre=True)
            segundo = s.registrar(self.citacion, self.cd, cierre=True)
        self.assertFalse(primero['success'])
        self.assertFalse(segundo['success'])
        registro = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
        self.assertEqual(registro.estado, 'INCIERTO')
        self.assertIsNone(registro.docentry)
        self.assertNotIn('verificacion_fechas', registro.preparacion)
        historial = registro.preparacion['historial_cierre']
        self.assertEqual([(i['fase'], i['resultado']) for i in historial],
                         [('verificacion_ingreso', 'INCIERTO')])
        lectura_fechas.assert_not_called()
        self.client_sap.post_json.assert_called_once()
        self.client_sap.post_purchase_delivery_note.assert_not_called()


    def test_endpoint_204_real_con_grupos_de_verificacion(self):
        # Execute the real post_json with a genuine requests.Response at the wire boundary.
        for caso in ('valido', 'solo_fechas', 'no_visible', 'sui_distinto', 'cantidad_distinta',
                     'lote_distinto', 'vinculo_distinto', 'json_invalido'):
            with self.subTest(caso=caso):
                INGRESO_SAP_SBH.objects.filter(CI_NID=self.citacion).delete()
                OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).delete()
                self.client_sap.reset_mock()
                documento = dict(DocEntry=123, DocNum=10, **copy.deepcopy(self.payload))
                if caso == 'sui_distinto':
                    documento['DocumentLines'][0]['BatchNumbers'][0]['U_SUI'] = 'DISTINTO'
                if caso == 'cantidad_distinta':
                    documento['DocumentLines'][0]['BatchNumbers'][0]['Quantity'] += 1
                if caso == 'lote_distinto':
                    documento['DocumentLines'][0]['BatchNumbers'][0]['BatchNumber'] = 'OTRO-LOTE'
                url = reverse('ajax_operacion_planta_autorizar_salida', args=[self.citacion.pk])
                estado = {'visible': False}
                http = Response()
                http.status_code = 200 if caso == 'json_invalido' else 204
                http._content = b''
                from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerClient
                cliente_http = SapServiceLayerClient(SimpleNamespace(verify_ssl=True))
                def enviar(*args, **kwargs):
                    estado['visible'] = caso not in ('no_visible', 'json_invalido')
                    return http
                self.client_sap.get_json.side_effect = lambda path, *args: (
                    {'value': [{'DocEntry': 123}] if estado['visible'] else []} if path.startswith('PurchaseDeliveryNotes?')
                    else {'DocumentStatus': 'bost_Open', 'DocumentLines': self.payload['DocumentLines']}
                    if path == 'Drafts(700)' else copy.deepcopy(documento)
                )
                self.client_sap.post_json.side_effect = cliente_http.post_json
                self.vinculo.side_effect = ValueError('Vinculo de borrador distinto') if caso=='vinculo_distinto' else None
                with ExitStack() as stack:
                    stack.enter_context(patch.object(cliente_http, '_request', side_effect=enviar))
                    for name, value in {
                        'usuario_es_operacion_planta': True,
                        '_obtener_citacion_operacion_planta_ajax': (self.citacion, None),
                        'obtener_paso_activo_operacion': (views.PASO_AUTORIZAR_SALIDA, ['ASISTENTE RECEPCION'], set()),
                        'usuario_puede_paso_operacion': True,
                        '_leer_revision_conformidad_sbh': {'recepcion_conforme': 'SI'},
                        '_estado_timbrado_documentos_terramar': {'completo': True},
                    }.items():
                        stack.enter_context(patch.object(views, name, return_value=value))
                    for obj, name, value in (
                        (s, 'validar_cierre', None), (s, 'validar_destino', None),
                        (s.apertura, 'requisito', False),
                        ('apps.home.sap_di_api', '_rows', [
                            {'ItemCode': 'QA', 'DistNumber': 'QA-A', 'MnfDate': '2026-01-01'},
                            {'ItemCode': 'QA', 'DistNumber': 'QA-B',
                             'MnfDate': '2026-01-01' if caso == 'solo_fechas' else '2026-02-01'},
                        ]),
                        (s.sap, 'get_goods_receipt_draft_guide_status', {'sent': True, 'docentry': 700}),
                    ):
                        stack.enter_context(
                            patch(f'{obj}.{name}', return_value=value) if isinstance(obj, str)
                            else patch.object(obj, name, return_value=value)
                        )
                    stack.enter_context(patch.object(s, 'load_config', return_value=SimpleNamespace(company_db='SBO_TST_SBH_USD')))
                    self.client.force_login(self.cd)
                    primero = self.client.post(url)
                    confirmado = caso in ('valido', 'solo_fechas')
                    esperado = 200 if confirmado else 409
                    self.assertEqual(primero.status_code, esperado, primero.content)
                    registro = INGRESO_SAP_SBH.objects.get(CI_NID=self.citacion)
                    self.assertEqual(registro.estado, 'CONFIRMADO' if confirmado else 'INCIERTO')
                    self.assertIs(primero.json().get('fechas_sap_informativas', False), caso == 'solo_fechas')
                    if caso == 'solo_fechas':
                        diferencias = [{'lote': 'QA-B', 'enviada': '2026-02-01', 'grabada': '2026-01-01'}]
                        self.assertEqual(primero.json()['advertencias_fechas'], diferencias)
                        self.assertEqual(registro.preparacion['verificacion_fechas']['diferencias'], diferencias)
                        detalle = views._payload_ingreso_sbh_cierre(self.citacion)
                        self.assertEqual(detalle['advertencias_fechas'], diferencias)
                        self.assertTrue(detalle['fechas_sap_informativas'])
                    if caso == 'no_visible':
                        self.assertEqual(registro.preparacion['historial_cierre'][-1]['http'], 204)
                        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion,
                            OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).exists())
                        estado['visible'] = True
                        esperado = 200
                    if caso == 'sui_distinto':
                        self.assertIn('U_SUI', primero.json()['message'])
                        self.assertEqual(registro.docentry, 123)
                    reintento = self.client.post(url)
                    self.assertEqual(reintento.status_code, esperado, reintento.content)
                    self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion,
                        OPL_CPASO=views.PASO_AUTORIZAR_SALIDA).count(), int(esperado == 200))
                    self.client_sap.post_json.assert_called_once()
                    self.client_sap.patch_json.assert_called_once()
                    self.client_sap.post_draft.assert_not_called()
                    self.client_sap.post_purchase_delivery_note.assert_not_called()


class AjusteLotesCierreTests(SimpleTestCase):
    def setUp(self):
        self.registro = SimpleNamespace(preparacion={'destino_sap': sap_destination(2),
            'borrador_payload': {'DocumentLines': [{'Quantity': 20, 'UoMCode': 'MT'}]},
            'borrador_respuesta': {'DocumentLines': [{'Quantity': 18}]},
        }, payload={'DocumentLines': [{'Quantity': 17}]})
        # El último ID es menor; debe prevalecer el orden de grupos y filas guardado.
        self.detalle = {'unidad': 'KG', 'grupos': [
            {'filas': [{'id': 'z', 'cantidad': '5000'}, {'id': 'y', 'cantidad': '7000'}]},
            {'filas': [{'id': 'a', 'cantidad': '8000'}]},
        ]}

    def test_negativa_cero_positiva_y_descuento_igual_o_mayor_al_ultimo(self):
        original = copy.deepcopy(self.detalle)
        for neto, ultimo, pendiente in (('18', '6', False), ('20', '8', False),
                                       ('22', '10', False), ('12', '0', True), ('10', '-2', True)):
            with self.subTest(neto=neto):
                ajuste = s._ajuste_lotes_cierre(None, self.registro, self.detalle, Decimal(neto), 'MT')
                self.assertEqual([Decimal(c) for c in ajuste['cantidades']],
                                 [Decimal('5'), Decimal('7'), Decimal(ultimo)])
                self.assertEqual(Decimal(ajuste['diferencia']), Decimal('20') - Decimal(neto))
                self.assertEqual(ajuste['pendiente'], pendiente)
                self.assertEqual(ajuste['tiene_excedente'], Decimal(neto) < 20)
                if Decimal(neto) <= 12:
                    self.assertIn('cero o negativo', ' '.join(ajuste['motivos']))
                self.assertEqual(self.detalle, original)
        # Volver a calcular después de descuentos no los acumula.
        repetido = s._ajuste_lotes_cierre(None, self.registro, self.detalle, Decimal('18'), 'MT')
        self.assertEqual(Decimal(repetido['ultimo_ajustado']), Decimal('6'))

    def test_ajusta_desde_lotes_aunque_difieran_del_borrador(self):
        self.detalle['grupos'][-1]['filas'][0]['cantidad'] = '7000'
        for neto, ultimo in (('18', '6'), ('19', '7'), ('20', '8')):
            with self.subTest(neto=neto):
                ajuste = s._ajuste_lotes_cierre(None, self.registro, self.detalle, Decimal(neto), 'MT')
                self.assertFalse(ajuste['pendiente'])
                self.assertEqual(Decimal(ajuste['ultimo_ajustado']), Decimal(ultimo))
                self.assertEqual(Decimal(ajuste['diferencia']), Decimal('19') - Decimal(neto))
                self.assertEqual(Decimal(ajuste['total_ajustado']), Decimal(neto))

    def test_excedente_con_total_original_igual_al_ingreso_no_agrega_cantidad(self):
        self.detalle['grupos'][-1]['filas'][0]['cantidad'] = '10000'
        ajuste = s._ajuste_lotes_cierre(None, self.registro, self.detalle, Decimal('22'), 'MT')
        self.assertFalse(ajuste['pendiente'])
        self.assertEqual(Decimal(ajuste['ultimo_ajustado']), Decimal('10'))
        self.assertEqual(Decimal(ajuste['diferencia']), Decimal('0'))
        self.assertEqual(Decimal(ajuste['diferencia_borrador']), Decimal('2'))

    def test_convierte_original_y_lotes_a_kg_o_mt_antes_de_comparar(self):
        for unidad, neto, original, ultimo in (('MT', '18', '20', '6'), ('KG', '18000', '20000', '6000')):
            with self.subTest(unidad=unidad):
                ajuste = s._ajuste_lotes_cierre(None, self.registro, self.detalle, Decimal(neto), unidad)
                self.assertFalse(ajuste['pendiente'])
                self.assertEqual(Decimal(ajuste['peso_original']), Decimal(original))
                self.assertEqual(Decimal(ajuste['ultimo_ajustado']), Decimal(ultimo))
        self.registro.preparacion['borrador_payload']['DocumentLines'][0].update(Quantity=20000, UoMCode='KG')
        ajuste = s._ajuste_lotes_cierre(None, self.registro, self.detalle, Decimal('18'), 'MT')
        self.assertEqual(Decimal(ajuste['diferencia']), Decimal('2'))

    def test_panel_muestra_calculo_y_bloqueo_sin_lotes_preparados(self):
        from pathlib import Path
        from django.conf import settings
        from django.template import Context, Template
        source = (Path(settings.CORE_DIR) / 'apps/templates/home/CITACION/operacion_planta.html').read_text(encoding='utf-8')
        start = source.index('{% with ajuste=paso.ingreso_sbh_preparacion_cierre.ajuste %}')
        end = source.index('{% endwith %}', start) + len('{% endwith %}')
        template = Template(source[start:end])
        for neto in ('22', '20', '10'):
            with self.subTest(neto=neto):
                ajuste = s._ajuste_lotes_cierre(None, self.registro, self.detalle, Decimal(neto), 'MT')
                rendered = template.render(Context({'paso': {'ingreso_sbh_preparacion_cierre': {'ajuste': ajuste}}}))
                for label in ('Peso informado original del borrador SAP:', 'Neto final para SAP según romana:', 'Diferencia (total declarado − romana)', 'Último lote según orden guardado:'):
                    self.assertIn(label, rendered)
                self.assertIn('Propuesta SAP', rendered)
                self.assertEqual('Preparación pendiente.' in rendered, ajuste['pendiente'])
