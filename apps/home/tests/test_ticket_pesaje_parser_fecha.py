import json
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import mock_open, patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings

from apps.home import views


class TicketPesajeParserTests(SimpleTestCase):
    def test_fila_historica_extrae_15950(self):
        filas = views._filas_fecha_pesaje_ticket([
            '10-09-2026 03:44 15.950 PJE/AUTO CARLOS MORA',
        ])
        self.assertEqual([fila['peso'] for fila in filas], [15950])

    def test_fila_productiva_sin_espacios_extrae_42550(self):
        filas = views._filas_fecha_pesaje_ticket([
            '05-10-202611:18 42.550PJE/AUTOADMINISTRADOR',
        ])
        self.assertEqual([fila['peso'] for fila in filas], [42550])

    def test_ignora_fecha_vacia_y_no_captura_numeros_posteriores(self):
        filas = views._filas_fecha_pesaje_ticket([
            '01-01-1900',
            '05-10-202611:18 42.550PJE/AUTOADMINISTRADOR 999999',
        ])
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]['peso'], 42550)

    def test_extraer_datos_ticket_productivo_entrada(self):
        pagina = SimpleNamespace(
            extract_text=lambda: (
                'Folio Nro: 351273\n'
                'Patente SG1502\n'
                '05-10-202611:18 42.550PJE/AUTOADMINISTRADOR\n'
            )
        )
        lector = SimpleNamespace(pages=[pagina])
        with patch('apps.home.views.PdfReader', return_value=lector), patch('builtins.open', mock_open(read_data=b'%PDF-1.4')):
            datos = views._extraer_datos_ticket_pesaje('ticket.pdf', 'ENT')
        self.assertEqual(datos['folio'], '351273')
        self.assertEqual(datos['peso_neto'], 42550)


@override_settings(QA_PESAJE=False)
class TicketPesajeSeleccionFechaTests(SimpleTestCase):
    fecha_actual = date(2026, 10, 5)
    ahora_local = datetime(2026, 10, 5, 13, 30)
    flujos_salida = (
        ('Terramar Recepcion', 1, 'RECEPCION', 'RECEPCION_TERRAMAR'),
        ('Terramar Despacho', 1, 'DESPACHO', 'DESPACHO_TERRAMAR'),
        ('SBH Recepcion', 2, 'RECEPCION', 'RECEPCION_ESTANQUE_SBH'),
        ('SBH Despacho', 2, 'DESPACHO', 'EST_SBH_CLIENTE'),
    )

    def _buscar(self, shared, local, patente='SG1502', tipo='ENT'):
        with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(shared)), patch.object(
            views, 'TICKET_PESAJE_LOCAL_PATH', str(local)
        ), patch.object(views.timezone, 'localdate', return_value=self.fecha_actual):
            return views._buscar_ticket_pesaje_mas_reciente(patente, tipo)

    def _buscar_salida(self, shared, local, patente='AG386OU', ahora=None):
        with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(shared)), patch.object(
            views, 'TICKET_PESAJE_LOCAL_PATH', str(local)
        ), patch.object(views.timezone, 'localtime', return_value=ahora or self.ahora_local):
            return views._buscar_ticket_pesaje_mas_reciente(patente, 'SAL')

    @staticmethod
    def _crear(carpeta, *nombres):
        carpeta = Path(carpeta)
        carpeta.mkdir(parents=True, exist_ok=True)
        for nombre in nombres:
            (carpeta / nombre).write_bytes(b'%PDF-1.4')

    def test_selecciona_mas_reciente_entre_solo_candidatos_de_hoy(self):
        with TemporaryDirectory() as base:
            shared = Path(base) / 'shared'
            local = Path(base) / 'local'
            self._crear(
                shared,
                'COM_ENT_SG1502_26_09_25_15_55.pdf',
                'COM_ENT_SG1502_26_10_05_10_30.pdf',
                'COM_ENT_SG1502_26_10_05_11_18.pdf',
                'COM_ENT_SG1502_26_10_05_11_20.pdf',
            )
            seleccionado = self._buscar(shared, local)
        self.assertEqual(Path(seleccionado).name, 'COM_ENT_SG1502_26_10_05_11_20.pdf')

    def test_ag386ou_con_segundos_se_encuentra_y_elige_el_mas_reciente(self):
        with TemporaryDirectory() as base:
            shared = Path(base) / 'shared'
            local = Path(base) / 'local'
            self._crear(
                shared,
                'COM_ENT_AG386OU_26_10_04_23_59_59.pdf',
                'COM_ENT_OTRA99_26_10_05_13_06_00.pdf',
                'COM_SAL_AG386OU_26_10_05_13_07_00.pdf',
                'COM_ENT_AG386OU_26_10_05_13_05_19.pdf',
                'COM_ENT_AG386OU_26_10_05_13_05_20.pdf',
            )
            seleccionado = self._buscar(shared, local, patente='AG386OU', tipo='ENT')
        self.assertEqual(
            Path(seleccionado).name,
            'COM_ENT_AG386OU_26_10_05_13_05_20.pdf',
        )

    def test_nombre_con_segundos_interpreta_2026_10_05_y_conserva_formatos_previos(self):
        self.assertEqual(
            views._fecha_ticket_desde_nombre(
                'COM_ENT_AG386OU_26_10_05_13_05_20.pdf'
            ),
            datetime(2026, 10, 5, 13, 5, 20),
        )
        self.assertEqual(
            views._fecha_ticket_desde_nombre(
                'COM_ENT_AG386OU_26_10_05_13_05.pdf'
            ),
            datetime(2026, 10, 5, 13, 5),
        )
        self.assertEqual(
            views._fecha_ticket_desde_nombre(
                'COM_ENT_AG386OU_26_10_05_13_05_20261005_130541.pdf'
            ),
            datetime(2026, 10, 5, 13, 5, 41),
        )

    def test_salida_con_segundos_conserva_timestamp_base_para_mop(self):
        self.assertEqual(
            views._timestamp_base_ticket_salida(
                'COM_SAL_AG386OU_26_10_05_13_05_20.pdf'
            ),
            datetime(2026, 10, 5, 13, 5, 20),
        )

    @override_settings(QA_PESAJE=True)
    def test_salida_historica_qa_se_acepta_en_todos_los_flujos_compartidos(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            nombre = 'COM_SAL_AG386OU_26_10_04_13_10.pdf'
            self._crear(shared, nombre)
            for flujo, empresa, tipo_citacion, secuencia in self.flujos_salida:
                with self.subTest(
                    flujo=flujo, empresa=empresa,
                    tipo_citacion=tipo_citacion, secuencia=secuencia,
                ):
                    seleccionado = self._buscar_salida(shared, local)
                    self.assertEqual(Path(seleccionado).name, nombre)

    def test_salida_fallback_24h_se_aplica_en_todos_los_flujos_compartidos(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            nombre = 'COM_SAL_AG386OU_26_10_04_23_55.pdf'
            self._crear(shared, nombre)
            for flujo, empresa, tipo_citacion, secuencia in self.flujos_salida:
                with self.subTest(
                    flujo=flujo, empresa=empresa,
                    tipo_citacion=tipo_citacion, secuencia=secuencia,
                ):
                    seleccionado = self._buscar_salida(shared, local)
                    self.assertEqual(Path(seleccionado).name, nombre)

    def test_salida_de_hoy_sin_qa_sigue_funcionando(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            nombre = 'COM_SAL_AG386OU_26_10_05_13_10.pdf'
            self._crear(shared, 'COM_SAL_AG386OU_26_10_05_13_05.pdf', nombre)
            self.assertEqual(Path(self._buscar_salida(shared, local)).name, nombre)

    def test_salida_sin_ticket_hoy_acepta_uno_de_hace_dos_horas(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            nombre = 'COM_SAL_AG386OU_26_10_21_22_30.pdf'
            self._crear(shared, 'COM_SAL_AG386OU_26_10_21_21_30.pdf', nombre)
            seleccionado = self._buscar_salida(
                shared, local, ahora=datetime(2026, 10, 22, 0, 30),
            )
        self.assertEqual(Path(seleccionado).name, nombre)

    def test_salida_sin_ticket_hoy_acepta_limite_de_23h59(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            nombre = 'COM_SAL_AG386OU_26_10_21_10_01.pdf'
            self._crear(shared, nombre)
            seleccionado = self._buscar_salida(
                shared, local, ahora=datetime(2026, 10, 22, 10, 0),
            )
        self.assertEqual(Path(seleccionado).name, nombre)

    def test_salida_sin_ticket_hoy_rechaza_uno_de_hace_24h01(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            self._crear(shared, 'COM_SAL_AG386OU_26_10_21_09_59.pdf')
            seleccionado = self._buscar_salida(
                shared, local, ahora=datetime(2026, 10, 22, 10, 0),
            )
        self.assertIsNone(seleccionado)

    def test_salida_de_hoy_tiene_prioridad_sobre_fallback_con_mtime_mayor(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            ayer = 'COM_SAL_AG386OU_26_10_21_23_55.pdf'
            hoy = 'COM_SAL_AG386OU_26_10_22_00_05.pdf'
            self._crear(shared, ayer, hoy)
            with patch.object(
                views.os.path,
                'getmtime',
                side_effect=lambda ruta: 999 if Path(ruta).name == ayer else 1,
            ):
                seleccionado = self._buscar_salida(
                    shared, local, ahora=datetime(2026, 10, 22, 0, 10),
                )
        self.assertEqual(Path(seleccionado).name, hoy)

    def test_cruce_medianoche_entrada_del_dia_anterior_y_salida_de_hoy(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            entrada = 'COM_ENT_AG386OU_26_10_21_22_05.pdf'
            salida = 'COM_SAL_AG386OU_26_10_22_00_15.pdf'
            self._crear(shared, entrada, salida)
            with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(shared)), patch.object(
                views, 'TICKET_PESAJE_LOCAL_PATH', str(local)
            ), patch.object(views.timezone, 'localdate', return_value=date(2026, 10, 21)):
                entrada_seleccionada = views._buscar_ticket_pesaje_mas_reciente('AG386OU', 'ENT')
            salida_seleccionada = self._buscar_salida(
                shared, local, ahora=datetime(2026, 10, 22, 0, 30),
            )
        self.assertEqual(Path(entrada_seleccionada).name, entrada)
        self.assertEqual(Path(salida_seleccionada).name, salida)

    @override_settings(QA_PESAJE=True)
    def test_salida_historica_qa_mantiene_regex_y_patente(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            self._crear(
                shared,
                '123_COM_SAL_AG386OU_26_10_04_13_10.pdf',
                'COM_SAL_OTRA99_26_10_04_13_11.pdf',
                'COM_ENT_AG386OU_26_10_04_13_12.pdf',
            )
            self.assertIsNone(self._buscar_salida(shared, local))

    @override_settings(QA_PESAJE=True)
    def test_salida_qa_elige_timestamp_embebido_mas_reciente_antes_que_mtime(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            antiguo = 'COM_SAL_AG386OU_26_10_02_18_00.pdf'
            reciente = 'COM_SAL_AG386OU_26_10_04_08_00.pdf'
            self._crear(shared, antiguo, reciente)
            with patch.object(
                views.os.path,
                'getmtime',
                side_effect=lambda ruta: 999 if Path(ruta).name == antiguo else 1,
            ):
                seleccionado = self._buscar_salida(shared, local)
        self.assertEqual(Path(seleccionado).name, reciente)

    def test_solo_ticket_historico_no_retorna_candidato(self):
        with TemporaryDirectory() as base:
            shared = Path(base) / 'shared'
            local = Path(base) / 'local'
            self._crear(shared, 'COM_ENT_SG1502_26_10_04_23_59.pdf')
            seleccionado = self._buscar(shared, local)
        self.assertIsNone(seleccionado)

    def test_no_mezcla_patente_ni_tipo(self):
        with TemporaryDirectory() as base:
            shared = Path(base) / 'shared'
            local = Path(base) / 'local'
            self._crear(
                shared,
                'COM_ENT_OTRA99_26_10_05_11_20.pdf',
                'COM_SAL_SG1502_26_10_05_11_21.pdf',
            )
            seleccionado = self._buscar(shared, local)
        self.assertIsNone(seleccionado)

    def test_shared_no_disponible_usa_ticket_local_de_hoy(self):
        with TemporaryDirectory() as base:
            shared = Path(base) / 'no-existe'
            local = Path(base) / 'local'
            self._crear(local, 'COM_ENT_SG1502_26_10_05_11_20.pdf')
            seleccionado = self._buscar(shared, local)
        self.assertEqual(Path(seleccionado).name, 'COM_ENT_SG1502_26_10_05_11_20.pdf')

    def test_shared_no_disponible_no_usa_ticket_local_historico(self):
        with TemporaryDirectory() as base:
            shared = Path(base) / 'no-existe'
            local = Path(base) / 'local'
            self._crear(local, 'COM_ENT_SG1502_26_10_04_11_20.pdf')
            seleccionado = self._buscar(shared, local)
        self.assertIsNone(seleccionado)

    @override_settings(QA_PESAJE=True)
    def test_qa_acepta_historico_y_elige_fecha_contractual_mas_reciente(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            self._crear(shared,
                        'COM_ENT_AG386OU_26_10_04_13_10.pdf',
                        'COM_ENT_AG386OU_26_10_05_10_30.pdf',
                        'COM_ENT_AG386OU_26_10_05_13_10.pdf')
            seleccionado = self._buscar(shared, local, patente='AG-386-OU')
        self.assertEqual(Path(seleccionado).name, 'COM_ENT_AG386OU_26_10_05_13_10.pdf')

    @override_settings(QA_PESAJE=True)
    def test_shared_gana_duplicado_local(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            nombre = 'COM_ENT_AG386OU_26_10_04_13_10.pdf'
            self._crear(shared, nombre)
            self._crear(local, nombre)
            seleccionado = self._buscar(shared, local, patente='ag386ou')
            self.assertEqual(seleccionado, str(shared / nombre))

    @override_settings(QA_PESAJE=True)
    def test_share_falla_y_usa_local_historico(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            nombre = 'COM_ENT_AG386OU_26_10_04_13_10.pdf'
            self._crear(local, nombre)
            with patch.object(views.os, 'listdir', side_effect=lambda carpeta: (
                (_ for _ in ()).throw(PermissionError('share denegado'))
                if str(carpeta) == str(shared) else [nombre]
            )):
                seleccionado = self._buscar(shared, local, patente='AG 386 OU')
        self.assertEqual(Path(seleccionado).name, nombre)

    def test_settings_strings_booleanos(self):
        for valor, esperado in [('False', False), ('0', False), ('True', True), ('1', True)]:
            with self.subTest(valor=valor), override_settings(QA_PESAJE=valor):
                self.assertIs(views._qa_pesaje_habilitado(), esperado)

    def test_congelado_por_citacion_y_bloqueo_al_apagar_qa(self):
        citacion = SimpleNamespace(
            id=38764, EP_NID_id=2, CI_CTIPO='RECEPCION',
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH', SE_CNOMBRE='RECEPCION_ESTANQUE_SBH'),
        )
        with TemporaryDirectory() as base:
            origen = Path(base) / 'shared' / 'COM_ENT_AG386OU_26_10_04_13_10.pdf'
            self._crear(origen.parent, origen.name)
            with patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', str(Path(base) / 'local')):
                congelado = views._congelar_ticket_entrada_citacion(str(origen), citacion)
                self.assertEqual(Path(congelado).parent.name, 'citacion_38764')
                self.assertTrue(origen.is_file())
                self.assertEqual(Path(congelado).read_bytes(), origen.read_bytes())
        metadata = {'nombre_archivo_pdf': origen.name}
        with patch.object(views.timezone, 'localdate', return_value=self.fecha_actual):
            self.assertTrue(views._ticket_entrada_historico_bloqueado(citacion, metadata))
            with override_settings(QA_PESAJE=True):
                self.assertFalse(views._ticket_entrada_historico_bloqueado(citacion, metadata))


@override_settings(QA_PESAJE=False)
class TicketPesajeMensajeHoyTests(SimpleTestCase):
    @override_settings(QA_PESAJE=True)
    def test_endpoint_qa_no_afirma_que_falta_ticket_de_hoy(self):
        citacion = SimpleNamespace(id=38764, EP_NID_id=2, EP_NID=SimpleNamespace(id=2),
                                   CI_CTIPO='RECEPCION', PL_NID=None, SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH', SE_CNOMBRE='RECEPCION_ESTANQUE_SBH'))
        for paso, tipo_ticket in (('Pesaje Entrada', 'ENT'), ('Pesaje Salida', 'SAL')):
            with self.subTest(tipo_ticket=tipo_ticket):
                request = RequestFactory().get('/ajax/operacion-planta/ticket-pesaje/', {
                    'citacion_id': '38764', 'paso_nombre': paso,
                })
                request.user = SimpleNamespace(username='romana')
                with patch.object(views, '_validar_operacion_planta_ticket_request', return_value=(citacion, tipo_ticket, None)), \
                     patch.object(views, 'obtener_valores_ingreso_camion', return_value={'patente': 'AG386OU'}), \
                     patch.object(views, 'obtener_patente_operacional_vigente', return_value='AG386OU'), \
                     patch.object(views, '_dato_ticket_pesaje', return_value=None), \
                     patch.object(views, '_payload_ticket_pesaje_guardado', return_value=None), \
                     patch.object(views, '_buscar_ticket_pesaje_mas_reciente', return_value=None):
                    response = views.ajax_operacion_planta_obtener_ticket_pesaje(request)
                self.assertEqual(response.status_code, 404)
                esperado = (
                    'No se encontró un ticket de pesaje para la patente AG386OU.'
                    if tipo_ticket == 'ENT'
                    else 'No se encontró un ticket de pesaje de salida para la patente AG386OU.'
                )
                self.assertEqual(json.loads(response.content)['msg'], esperado)

    def test_endpoint_informa_que_no_existe_ticket_de_hoy(self):
        citacion = SimpleNamespace(
            id=38761,
            EP_NID_id=2,
            EP_NID=SimpleNamespace(id=2),
            CI_CTIPO='RECEPCION',
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH', SE_CNOMBRE='RECEPCION_ESTANQUE_SBH'),
            ETAPA_ACTUAL=None,
            CA_NID=None,
        )
        for paso, tipo_ticket in (('Pesaje Entrada', 'ENT'), ('Pesaje Salida', 'SAL')):
            with self.subTest(tipo_ticket=tipo_ticket):
                request = RequestFactory().get('/ajax/operacion-planta/ticket-pesaje/', {
                    'citacion_id': '38761', 'paso_nombre': paso,
                })
                request.user = SimpleNamespace(username='romana')
                with patch.object(
                    views, '_validar_operacion_planta_ticket_request', return_value=(citacion, tipo_ticket, None)
                ), patch.object(
                    views, 'obtener_valores_ingreso_camion', return_value={'patente': 'SG1502'}
                ), patch.object(
                    views, 'obtener_patente_operacional_vigente', return_value='SG1502'
                ), patch.object(
                    views, '_dato_ticket_pesaje', return_value=None
                ), patch.object(
                    views, '_payload_ticket_pesaje_guardado', return_value=None
                ), patch.object(
                    views, '_buscar_ticket_pesaje_mas_reciente', return_value=None
                ):
                    response = views.ajax_operacion_planta_obtener_ticket_pesaje(request)

                self.assertEqual(response.status_code, 404)
                data = json.loads(response.content)
                esperado = (
                    'No se encontró un ticket de pesaje de hoy para la patente SG1502.'
                    if tipo_ticket == 'ENT'
                    else 'No se encontró un ticket de pesaje de salida válido para la patente '
                         'SG1502 en las últimas 24 horas.'
                )
                self.assertEqual(data['msg'], esperado)
                self.assertNotIn('ticket_pesaje', data['msg'])


class DatosSistemaPesajeTests(SimpleTestCase):
    def test_despacho_usa_contenedor_principal_y_documento_del_maestro(self):
        citacion = SimpleNamespace(
            EP_NID_id=1, CI_CTIPO='DESPACHO',
            SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR_BODEGA_EXTERNA'),
            detalle_despacho=SimpleNamespace(
                CDD_CCONTENEDOR_CRT='CRT-PRINCIPAL',
                CDD_CCONTENEDOR_2_CRT='CRT-RELLENO',
            ),
            CON_NID=SimpleNamespace(CON_CRUT='10501186-5'),
        )
        resumen = {
            'sap_codigo_producto': '500000',
            'sap_nombre_producto': 'HARINA DE PLUMA',
        }
        with patch.object(views, '_camion_patio_asociado_citacion', return_value=None), \
             patch.object(views, 'detalle_despacho_resumen_dict', return_value=resumen):
            filas = views._datos_sistema_pesaje_entrada(citacion, {}, 'DJLK61', '', '', '', '')
        datos = {fila['label']: fila['value'] for fila in filas}
        self.assertEqual(datos['Código'], '500000')
        self.assertEqual(datos['Producto'], 'HARINA DE PLUMA')
        self.assertEqual(datos['RUT conductor'], '10501186-5')
        self.assertEqual(datos['Contenedor / CRT'], 'CRT-PRINCIPAL')
        self.assertNotIn('Chofer', datos)
        self.assertEqual(
            [fila['label'] for fila in filas],
            ['Cliente', 'Código', 'Producto', 'Nombre conductor', 'RUT conductor', 'Transportista',
             'Patente', 'Contenedor / CRT', 'Guía(s)', 'Observaciones'],
        )
        html = render_to_string(
            'home/CITACION/_operacion_planta_pesaje_entrada.html',
            {'datos_sistema_pesaje': filas},
        )
        self.assertEqual(html.count('class="btn btn-outline-secondary btn-sm copiar-dato-pesaje"'), 10)
        self.assertIn('Copiar todo', html)
        self.assertNotIn('Producto</strong>: <span class="dato-pesaje-value">500000 -', html)

    def test_recepcion_prioriza_contenedor_y_documento_del_camion_asociado(self):
        citacion = SimpleNamespace(
            EP_NID_id=1, CI_CTIPO='RECEPCION',
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_TERRAMAR'),
            detalle_recepcion_terramar=SimpleNamespace(
                RTD_CCONTENEDOR_CRT='CRT-PLANIFICADO',
                CON_NID=SimpleNamespace(CON_CRUT='11111111-1'),
            ),
        )
        camion = SimpleNamespace(
            CPA_CLOTE_CONTENEDOR='CRT-PATIO',
            CPA_CRUT_CONDUCTOR='38.504.699',
        )
        with patch.object(views, '_camion_patio_asociado_citacion', return_value=camion):
            filas = views._datos_sistema_pesaje_entrada(
                citacion, {}, 'DJLK61', '500000', 'HARINA DE PLUMA', '', '',
            )
        datos = {fila['label']: fila['value'] for fila in filas}
        self.assertEqual(datos['Contenedor / CRT'], 'CRT-PATIO')
        self.assertEqual(datos['RUT conductor'], '38.504.699')

    def test_recepcion_sin_camion_usa_detalle_y_sin_contenedor_usa_fallback(self):
        citacion = SimpleNamespace(
            EP_NID_id=1, CI_CTIPO='RECEPCION',
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_TERRAMAR'),
            detalle_recepcion_terramar=SimpleNamespace(
                RTD_CCONTENEDOR_CRT='CRT-PLANIFICADO', CON_NID=None,
            ),
        )
        with patch.object(views, '_camion_patio_asociado_citacion', return_value=None):
            filas = views._datos_sistema_pesaje_entrada(citacion, {}, '', '', '', '', '')
            self.assertEqual(
                {fila['label']: fila['value'] for fila in filas}['Contenedor / CRT'],
                'CRT-PLANIFICADO',
            )
            citacion.detalle_recepcion_terramar.RTD_CCONTENEDOR_CRT = None
            filas = views._datos_sistema_pesaje_entrada(citacion, {}, '', '', '', '', '')
        self.assertEqual(
            {fila['label']: fila['value'] for fila in filas}['Contenedor / CRT'],
            'Sin información',
        )

    def test_transportista_declarado_precede_marcador_cliente(self):
        citacion = SimpleNamespace(
            EP_NID_id=2,
            CI_CTIPO='RECEPCION',
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH'),
            PRO_NID='Proveedor',
            SN_NID=None,
            CI_CCOMENTARIO='',
        )
        camion = SimpleNamespace(
            CPA_CCLIENTE_DECLARADO='Cliente real', CPA_CPROVEEDOR_DECLARADO='',
            CPA_CTRANSPORTISTA_DECLARADO='Transportes ABC',
            CPA_CNOMBRE_CONDUCTOR='Chofer patio', CPA_CNUMERO_GUIA='123',
            CPA_COBSERVACION='Observación patio',
        )
        with patch.object(views, '_camion_patio_asociado_citacion', return_value=camion):
            filas = views._datos_sistema_pesaje_entrada(
                citacion, {'transportista': 'CLIENTE', 'conductor': 'Chofer vigente'},
                'AG386OU', '950063', 'OLEINA', '3274', 'Observación operacional',
            )
        datos = {fila['label']: fila['value'] for fila in filas}
        self.assertEqual(datos['Transportista'], 'Transportes ABC')
        self.assertEqual(datos['Cliente'], 'Cliente real')
        self.assertEqual(datos['Código'], '950063')
        self.assertEqual(datos['Producto'], 'OLEINA')
        self.assertEqual(datos['Observaciones'], 'Observación operacional')

    def test_despacho_terramar_usa_transportista_real_y_datos_sap(self):
        citacion = SimpleNamespace(
            EP_NID_id=1,
            CI_CTIPO='DESPACHO',
            SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR'),
            PRO_NID=None,
            SN_NID='Cliente genérico',
            CI_CCOMENTARIO='',
        )
        camion = SimpleNamespace(
            CPA_CCLIENTE_DECLARADO='', CPA_CPROVEEDOR_DECLARADO='',
            CPA_CTRANSPORTISTA_DECLARADO='', CPA_CNOMBRE_CONDUCTOR='',
            CPA_CNUMERO_GUIA='', CPA_COBSERVACION='',
            transporte_a_cargo='CLIENTE',
        )
        detalle = {
            'sap_cliente_nombre': 'Ewos Chile Alimentos Limitada',
            'sap_codigo_producto': '500029',
            'sap_nombre_producto': 'HARINA DE PLUMA SS',
            'conductor': 'JOSE BARRA',
            'empresa_transporte': 'TRANSPORTES SAEZ LIMITADA',
            'patente': 'ABC1223',
        }
        with patch.object(views, '_camion_patio_asociado_citacion', return_value=camion), \
             patch.object(views, 'detalle_despacho_resumen_dict', return_value=detalle):
            filas = views._datos_sistema_pesaje_entrada(
                citacion,
                {'transportista': 'CLIENTE', 'conductor': ''},
                'ABC1223', '', '', '', '',
            )
        datos = {fila['label']: fila['value'] for fila in filas}
        self.assertEqual(datos['Cliente'], 'Ewos Chile Alimentos Limitada')
        self.assertEqual(datos['Código'], '500029')
        self.assertEqual(datos['Producto'], 'HARINA DE PLUMA SS')
        self.assertEqual(datos['RUT conductor'], 'Sin información')
        self.assertEqual(datos['Transportista'], 'TRANSPORTES SAEZ LIMITADA')
        self.assertEqual(datos['Patente'], 'ABC1223')
        self.assertEqual(datos['Guía(s)'], 'Sin información')

    def test_nombre_conductor_se_puede_copiar_en_terramar_y_sbh(self):
        for empresa, tipo, secuencia in (
            (1, 'RECEPCION', 'RECEPCION_TERRAMAR'),
            (2, 'RECEPCION', 'RECEPCION_ESTANQUE_SBH'),
        ):
            with self.subTest(empresa=empresa):
                citacion = SimpleNamespace(
                    EP_NID_id=empresa, CI_CTIPO=tipo,
                    SC_NID=SimpleNamespace(SE_CCODIGO=secuencia),
                )
                with patch.object(views, '_camion_patio_asociado_citacion', return_value=None):
                    datos = views._datos_sistema_pesaje_entrada(
                        citacion, {'conductor': 'CARLOS JAVIER DORADO'},
                        '', '', '', '', '',
                    )
                self.assertEqual(datos[3], {
                    'label': 'Nombre conductor', 'value': 'CARLOS JAVIER DORADO',
                })
                html = render_to_string(
                    'home/CITACION/_operacion_planta_pesaje_entrada.html',
                    {'datos_sistema_pesaje': datos},
                )
                self.assertIn('aria-label="Copiar Nombre conductor"', html)
                self.assertIn('copiar-datos-pesaje-todo', html)
                self.assertIn('flex-wrap align-items-center', html)


class TicketEntradaFlujosObjetivoTests(SimpleTestCase):
    @staticmethod
    def _citacion(empresa, tipo, secuencia):
        return SimpleNamespace(
            EP_NID_id=empresa,
            CI_CTIPO=tipo,
            PL_NID=None,
            SC_NID=SimpleNamespace(SE_CCODIGO=secuencia, SE_CNOMBRE=secuencia),
        )

    def test_recepcion_despacho_principal_y_despacho_bodega_externa_son_objetivo(self):
        recepcion = self._citacion(1, 'RECEPCION', 'RECEPCION_TERRAMAR')
        despacho = self._citacion(1, 'DESPACHO', 'DESPACHO_TERRAMAR')
        despacho_externo = self._citacion(1, 'DESPACHO', 'DESPACHO_TERRAMAR_BODEGA_EXTERNA')
        self.assertTrue(views._es_pesaje_entrada_objetivo(recepcion))
        self.assertTrue(views._es_pesaje_entrada_objetivo(despacho))
        self.assertTrue(views._es_pesaje_entrada_objetivo(despacho_externo))
        self.assertFalse(views._es_pesaje_entrada_objetivo(despacho, 'Pesaje Salida'))

    def test_incluye_otros_flujos_con_pesaje_entrada(self):
        flujos_con_pesaje = [
            self._citacion(1, 'RECEPCION', 'RECEPCION_TERRAMAR_BODEGA_EXTERNA'),
            self._citacion(2, 'RECEPCION', 'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'),
            self._citacion(2, 'RECEPCION', 'RECEPCION_NEW_JERSEY_P3_RETIRO_VACIO'),
            self._citacion(2, 'RECEPCION', 'RECEPCION_PROSESA_PISO_1'),
            self._citacion(2, 'RECEPCION', 'RECEPCION_PROSESA_PISO_2'),
            self._citacion(2, 'DESPACHO', 'EST_SBH_CLIENTE'),
        ]
        for citacion in flujos_con_pesaje:
            with self.subTest(secuencia=citacion.SC_NID.SE_CCODIGO):
                self.assertTrue(views._es_pesaje_entrada_objetivo(citacion))

    def test_sin_pesaje_entrada_no_aplica(self):
        for secuencia in ('RECEPCION_NEW_JERSEY_P2_OPERACION_INTERNA', 'RECEPCION_SERVICIO'):
            with self.subTest(secuencia=secuencia):
                citacion = self._citacion(2, 'RECEPCION', secuencia)
                self.assertFalse(views._es_pesaje_entrada_objetivo(citacion))

    def test_recepcion_estanque_sbh_conserva_comportamiento_existente(self):
        citacion = self._citacion(2, 'RECEPCION', 'RECEPCION_ESTANQUE_SBH')
        self.assertTrue(views._es_pesaje_entrada_objetivo(citacion))

    def test_panel_comun_renderiza_todos_los_flujos_y_datos_faltantes(self):
        flujos = [
            (1, 'RECEPCION', 'RECEPCION_TERRAMAR'),
            (1, 'DESPACHO', 'DESPACHO_TERRAMAR'),
            (1, 'RECEPCION', 'RECEPCION_TERRAMAR_BODEGA_EXTERNA'),
            (2, 'RECEPCION', 'RECEPCION_ESTANQUE_SBH'),
            (2, 'RECEPCION', 'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD'),
            (2, 'RECEPCION', 'RECEPCION_PROSESA_PISO_1'),
            (2, 'DESPACHO', 'EST_SBH_CLIENTE'),
        ]
        for empresa, tipo, secuencia in flujos:
            with self.subTest(secuencia=secuencia):
                citacion = self._citacion(empresa, tipo, secuencia)
                with patch.object(views, '_camion_patio_asociado_citacion', return_value=None), \
                     patch.object(views, 'detalle_despacho_resumen_dict', return_value={}):
                    datos = views._datos_sistema_pesaje_entrada(
                        citacion, {}, '', '', '', '', '',
                    )
                self.assertTrue(views._es_pesaje_entrada_objetivo(citacion))
                self.assertEqual(len(datos), 10)
                self.assertTrue(all(dato['value'] == 'Sin información' for dato in datos))
                html = render_to_string(
                    'home/CITACION/_operacion_planta_pesaje_entrada.html',
                    {'datos_sistema_pesaje': datos},
                )
                self.assertIn('Datos para sistema de pesaje', html)
                self.assertEqual(html.count('class="btn btn-outline-secondary btn-sm copiar-dato-pesaje"'), 10)
                self.assertIn('copiar-datos-pesaje-todo', html)
                self.assertIn('Guía(s)', html)

class TicketEntradaValidacionTerramarTests(SimpleTestCase):
    fecha_actual = date(2026, 10, 13)

    def _citacion(self, secuencia='DESPACHO_TERRAMAR'):
        return SimpleNamespace(
            id=38798,
            EP_NID_id=1,
            CI_CTIPO='DESPACHO',
            PL_NID=None,
            SC_NID=SimpleNamespace(SE_CCODIGO=secuencia, SE_CNOMBRE=secuencia),
        )

    def test_ticket_valido_exige_patente_operacional_coincidente(self):
        with TemporaryDirectory() as base:
            ruta = Path(base) / 'citacion_38798' / 'COM_ENT_ABC1223_26_10_13_12_00.pdf'
            ruta.parent.mkdir(parents=True)
            ruta.write_bytes(b'%PDF-1.4')
            metadata = {
                'folio': '351273', 'peso_neto': 42550, 'tipo_ticket': 'ENT',
                'paso_operacion': 'Pesaje Entrada', 'patente': 'ABC1223',
                'citacion_id': 38798,
                'ruta_real_pdf': str(ruta), 'nombre_archivo_pdf': ruta.name,
            }
            dato = SimpleNamespace(DO_CVALOR=json.dumps(metadata))
            with patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', base), \
                 patch.object(views, '_dato_ticket_pesaje', return_value=dato), \
                 patch.object(views.timezone, 'localdate', return_value=self.fecha_actual), \
                 patch.object(views, 'obtener_patente_operacional_vigente', return_value='ABC-1223'):
                self.assertTrue(views._ticket_pesaje_obligatorio_guardado(
                    self._citacion(), 'Pesaje Entrada',
                ))
            with patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', base), \
                 patch.object(views, '_dato_ticket_pesaje', return_value=dato), \
                 patch.object(views.timezone, 'localdate', return_value=self.fecha_actual), \
                 patch.object(views, 'obtener_patente_operacional_vigente', return_value='OTRA999'):
                self.assertFalse(views._ticket_pesaje_obligatorio_guardado(
                    self._citacion(), 'Pesaje Entrada',
                ))

    @override_settings(QA_PESAJE=False)
    def test_bodega_externa_historico_permanece_visible_y_qa_define_si_finaliza(self):
        citacion = self._citacion('DESPACHO_TERRAMAR_BODEGA_EXTERNA')
        with TemporaryDirectory() as base:
            ruta = Path(base) / 'citacion_38798' / 'COM_ENT_ABC1223_26_10_12_12_00.pdf'
            ruta.parent.mkdir(parents=True)
            ruta.write_bytes(b'%PDF-1.4')
            metadata = {
                'folio': '351273', 'peso_neto': 42550, 'tipo_ticket': 'ENT',
                'paso_operacion': 'Pesaje Entrada', 'patente': 'ABC1223',
                'citacion_id': 38798,
                'ruta_real_pdf': str(ruta), 'nombre_archivo_pdf': ruta.name,
            }
            dato = SimpleNamespace(id=10, DO_NPESO=42550, DO_CVALOR=json.dumps(metadata))
            with patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', base), \
                 patch.object(views, '_dato_ticket_pesaje', return_value=dato), \
                 patch.object(views.timezone, 'localdate', return_value=self.fecha_actual), \
                 patch.object(views, 'obtener_patente_operacional_vigente', return_value='ABC1223'):
                self.assertFalse(views._ticket_pesaje_obligatorio_guardado(
                    citacion, 'Pesaje Entrada',
                ))
                payload = views._payload_ticket_pesaje_guardado(citacion, 'Pesaje Entrada')
                self.assertIsNotNone(payload)
                self.assertTrue(payload['historico_bloqueado'])
                with override_settings(QA_PESAJE=True):
                    self.assertTrue(views._ticket_pesaje_obligatorio_guardado(
                        citacion, 'Pesaje Entrada',
                    ))

    def test_ticket_objetivo_exige_citacion_y_carpeta_congelada_correctas(self):
        with TemporaryDirectory() as base:
            ruta = Path(base) / 'citacion_38798' / 'COM_ENT_ABC1223_26_10_13_12_00.pdf'
            ruta.parent.mkdir(parents=True)
            ruta.write_bytes(b'%PDF-1.4')
            metadata = {
                'folio': '351273', 'peso_neto': 42550, 'tipo_ticket': 'ENT',
                'paso_operacion': 'Pesaje Entrada', 'patente': 'ABC1223',
                'citacion_id': 99999,
                'ruta_real_pdf': str(ruta), 'nombre_archivo_pdf': ruta.name,
            }
            dato = SimpleNamespace(DO_CVALOR=json.dumps(metadata))
            parches = (
                patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', base),
                patch.object(views, '_dato_ticket_pesaje', return_value=dato),
                patch.object(views.timezone, 'localdate', return_value=self.fecha_actual),
                patch.object(views, 'obtener_patente_operacional_vigente', return_value='ABC1223'),
            )
            with parches[0], parches[1], parches[2], parches[3]:
                self.assertFalse(views._ticket_pesaje_obligatorio_guardado(
                    self._citacion(), 'Pesaje Entrada',
                ))

            metadata['citacion_id'] = 38798
            ruta_fuera = Path(base) / 'COM_ENT_ABC1223_26_10_13_12_00.pdf'
            ruta_fuera.write_bytes(b'%PDF-1.4')
            metadata['ruta_real_pdf'] = str(ruta_fuera)
            dato.DO_CVALOR = json.dumps(metadata)
            with patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', base), \
                 patch.object(views, '_dato_ticket_pesaje', return_value=dato), \
                 patch.object(views.timezone, 'localdate', return_value=self.fecha_actual), \
                 patch.object(views, 'obtener_patente_operacional_vigente', return_value='ABC1223'):
                self.assertFalse(views._ticket_pesaje_obligatorio_guardado(
                    self._citacion(), 'Pesaje Entrada',
                ))
