import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings

from apps.home import views


@patch.dict(os.environ, {'SAP_TERRAMAR_ENVIRONMENT': 'QA', 'SAP_TERRAMAR_COMPANY_DB': 'TESTTERRACHILE'})
class TicketMopDespachoTerramarHelpersTests(SimpleTestCase):
    def test_condicion_autoritativa_excluye_servicio_y_conserva_despachos_logisticos(self):
        def citacion(empresa=1, tipo='DESPACHO', secuencia='DESPACHO_TERRAMAR'):
            return SimpleNamespace(
                EP_NID_id=empresa,
                CI_CTIPO=tipo,
                SC_NID=SimpleNamespace(SE_CCODIGO=secuencia),
            )

        aplica = views.es_pesaje_salida_mop_despacho_terramar
        for secuencia in (
            'DESPACHO_TERRAMAR',
            'DESPACHO_TERRAMAR_BODEGA_EXTERNA',
            'BODEGA_EXTERNA_CLIENTE',
            'TRASVASIJE_CLIENTE',
            'BODEGA_PATIO_CLIENTE',
            'OTRO_DESPACHO_ACTIVO',
        ):
            with self.subTest(secuencia=secuencia):
                self.assertTrue(aplica(citacion(secuencia=secuencia), 'Pesaje Salida', 'SAL'))
        self.assertFalse(aplica(citacion(secuencia='DESPACHO_SERVICIO'), 'Pesaje Salida', 'SAL'))
        self.assertFalse(aplica(citacion(), 'Pesaje Entrada', 'ENT'))
        self.assertFalse(aplica(citacion(), 'Pesaje Entrada', 'SAL'))
        self.assertFalse(aplica(citacion(), 'Pesaje Salida', 'ENT'))
        self.assertFalse(aplica(citacion(tipo='RECEPCION'), 'Pesaje Entrada', 'ENT'))
        self.assertFalse(aplica(citacion(tipo='RECEPCION'), 'Pesaje Salida', 'SAL'))
        self.assertFalse(aplica(citacion(empresa=2, tipo='RECEPCION'), 'Pesaje Entrada', 'ENT'))
        self.assertFalse(aplica(citacion(empresa=2), 'Pesaje Salida', 'SAL'))

    def test_payload_mop_no_renderiza_panel_en_recepcion_ni_otros_flujos_sbh(self):
        casos = (
            SimpleNamespace(EP_NID_id=1, CI_CTIPO='RECEPCION', SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_TERRAMAR')),
            SimpleNamespace(EP_NID_id=1, CI_CTIPO='DESPACHO', SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_SERVICIO')),
            SimpleNamespace(EP_NID_id=2, CI_CTIPO='RECEPCION', SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_ESTANQUE_SBH')),
            SimpleNamespace(EP_NID_id=2, CI_CTIPO='DESPACHO', SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_SERVICIO')),
        )

        for citacion in casos:
            with self.subTest(empresa=citacion.EP_NID_id, tipo=citacion.CI_CTIPO, secuencia=citacion.SC_NID.SE_CCODIGO):
                self.assertFalse(views._payload_ticket_mop_guardado(citacion)['requerido'])

    def test_payload_mop_es_requerido_en_despachos_logisticos_empresa_uno(self):
        for secuencia in ('DESPACHO_TERRAMAR', 'DESPACHO_TERRAMAR_BODEGA_EXTERNA', 'OTRO_DESPACHO'):
            citacion = SimpleNamespace(
                EP_NID_id=1,
                CI_CTIPO='DESPACHO',
                SC_NID=SimpleNamespace(SE_CCODIGO=secuencia),
            )
            with self.subTest(secuencia=secuencia), patch.object(
                views, '_dato_ticket_mop_despacho_terramar', return_value=None,
            ):
                self.assertTrue(views._payload_ticket_mop_guardado(citacion)['requerido'])
    def test_parser_ejes_normaliza_patente_y_timestamp(self):
        datos = views._extraer_timestamp_ticket_ejes('EJES_DP-BV30_26_07_30_20_03.pdf')
        self.assertEqual(datos['tipo'], 'EJES')
        self.assertEqual(datos['patente'], 'DPBV30')
        self.assertEqual(datos['timestamp'], datetime(2026, 7, 30, 20, 3))

    def test_parser_mop_normaliza_patente_y_timestamp(self):
        datos = views._extraer_timestamp_ticket_ejes('mop_DP-BV30_26_07_30_20_03.PDF')
        self.assertEqual(datos['tipo'], 'MOP')
        self.assertEqual(datos['patente'], 'DPBV30')
        self.assertEqual(datos['timestamp'], datetime(2026, 7, 30, 20, 3))

    def test_parser_rechaza_prefijo_antes_de_mop(self):
        self.assertIsNone(
            views._extraer_timestamp_ticket_ejes('123_MOP_DPBV30_26_07_30_20_03.pdf')
        )

    @override_settings(QA_PESAJE=True)
    def test_busqueda_acepta_mop_y_descarta_patente_distinta(self):
        with TemporaryDirectory() as base:
            carpeta = Path(base)
            esperado = carpeta / 'MOP_DPBV30_26_07_30_20_03.pdf'
            esperado.touch()
            (carpeta / 'MOP_OTRA99_26_07_30_20_03.pdf').touch()
            with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(carpeta)), patch.object(
                views, 'TICKET_PESAJE_LOCAL_PATH', str(carpeta / 'fallback-inexistente'),
            ):
                candidato, estado, candidatos = views._buscar_ticket_mop_ejes_despacho_terramar(
                    'DP-BV30', datetime(2026, 7, 30, 20, 3),
                )

        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], esperado.name)
        self.assertEqual(candidato['tipo'], 'MOP')
        self.assertEqual(len(candidatos), 1)

    def test_mop_sin_com_sal_no_es_valido_para_finalizar(self):
        with TemporaryDirectory() as base:
            ruta = Path(base) / 'MOP_DPBV30_26_07_30_20_03.pdf'
            ruta.touch()
            metadata = {
                'nombre': ruta.name,
                'tipo': 'MOP',
                'ruta_local': str(ruta),
                'patente': 'DPBV30',
                'paso': 'Pesaje Salida',
                'ticket_salida_nombre': 'COM_SAL_DPBV30_26_07_30_20_03.pdf',
                'ticket_salida_timestamp': '2026-07-30T20:03:00',
            }
            with patch.object(
                views, 'es_pesaje_salida_mop_despacho_terramar', return_value=True,
            ), patch.object(views, '_ruta_ticket_permitida', return_value=True):
                valido = views._ticket_mop_guardado_valido(
                    object(), metadata, ticket_salida_metadata={},
                )

        self.assertFalse(valido)

    def test_nombres_simulados_asocian_con_diferencia_cero(self):
        salida = views._timestamp_base_ticket_salida('COM_SAL_DPBV30_26_07_30_20_03.pdf')
        ejes = views._extraer_timestamp_ticket_ejes('EJES_DPBV30_26_07_30_20_03.pdf')
        candidato, estado, _ = views._seleccionar_candidato_ticket_mop([
            {'nombre': 'EJES_DPBV30_26_07_30_20_03.pdf', 'timestamp': ejes['timestamp'], 'mtime': 1},
        ], salida)
        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['diferencia_segundos'], 0)

    def test_diferencia_con_com_sal_es_solo_informativa(self):
        salida = datetime(2026, 7, 30, 20, 3)
        candidato, estado, _ = views._seleccionar_candidato_ticket_mop([
            {'nombre': 'EJES_DPBV30_26_07_30_18_00.pdf', 'timestamp': datetime(2026, 7, 30, 18, 0), 'mtime': 1},
        ], salida)
        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], 'EJES_DPBV30_26_07_30_18_00.pdf')
        self.assertEqual(candidato['diferencia_segundos'], 7380)

    @override_settings(QA_PESAJE=True)
    def test_pareja_com_sal_y_ejes_rbxg51_con_un_minuto_de_diferencia(self):
        timestamp_salida = views._timestamp_base_ticket_salida(
            'COM_SAL_RBXG51_26_10_15_12_50.pdf'
        )
        with TemporaryDirectory() as base:
            shared = Path(base) / 'shared'
            shared.mkdir()
            ejes = shared / 'EJES_RBXG51_26_10_15_12_49.pdf'
            ejes.write_bytes(b'%PDF-1.4')
            with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(shared)), patch.object(
                views, 'TICKET_PESAJE_LOCAL_PATH', str(Path(base) / 'local'),
            ):
                candidato, estado, _ = views._buscar_ticket_mop_ejes_despacho_terramar(
                    'RBXG51', timestamp_salida,
                )

        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], ejes.name)
        self.assertEqual(candidato['diferencia_segundos'], 60)

    def test_selecciona_timestamp_mas_reciente_y_no_el_mas_cercano_al_com_sal(self):
        salida = datetime(2026, 7, 30, 20, 3)
        candidatos = [
            {'nombre': 'EJES_DPBV30_26_07_30_20_01.pdf', 'timestamp': salida - timedelta(minutes=2), 'mtime': 1},
            {'nombre': 'EJES_DPBV30_26_07_30_20_07.pdf', 'timestamp': salida + timedelta(minutes=4), 'mtime': 2},
        ]
        candidato, estado, _ = views._seleccionar_candidato_ticket_mop(candidatos, salida)
        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], 'EJES_DPBV30_26_07_30_20_07.pdf')

    def test_cercania_equivalente_no_es_ambigua_y_gana_timestamp_mas_reciente(self):
        salida = datetime(2026, 7, 30, 20, 3)
        candidatos = [
            {'nombre': 'EJES_DPBV30_26_07_30_20_02.pdf', 'timestamp': salida - timedelta(minutes=1), 'mtime': 1},
            {'nombre': 'EJES_DPBV30_26_07_30_20_04.pdf', 'timestamp': salida + timedelta(minutes=1), 'mtime': 2},
        ]
        candidato, estado, _ = views._seleccionar_candidato_ticket_mop(candidatos, salida)
        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], 'EJES_DPBV30_26_07_30_20_04.pdf')

    def test_mop_exacto_tiene_prioridad_sobre_ejes_exacto(self):
        salida = datetime(2026, 7, 30, 20, 3)
        candidatos = [
            {
                'nombre': 'EJES_DPBV30_26_07_30_20_03.pdf',
                'tipo': 'EJES',
                'timestamp': salida,
                'mtime': 2,
            },
            {
                'nombre': 'MOP_DPBV30_26_07_30_20_03.pdf',
                'tipo': 'MOP',
                'timestamp': salida,
                'mtime': 1,
            },
        ]
        candidato, estado, _ = views._seleccionar_candidato_ticket_mop(candidatos, salida)
        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], 'MOP_DPBV30_26_07_30_20_03.pdf')

    def test_entre_mop_y_ejes_gana_el_timestamp_mas_reciente(self):
        salida = datetime(2026, 7, 30, 20, 3)
        candidatos = [
            {
                'nombre': 'EJES_DPBV30_26_07_30_20_02.pdf',
                'tipo': 'EJES',
                'timestamp': salida - timedelta(minutes=1),
                'mtime': 2,
            },
            {
                'nombre': 'MOP_DPBV30_26_07_30_20_04.pdf',
                'tipo': 'MOP',
                'timestamp': salida + timedelta(minutes=1),
                'mtime': 1,
            },
        ]
        candidato, estado, _ = views._seleccionar_candidato_ticket_mop(candidatos, salida)
        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], 'MOP_DPBV30_26_07_30_20_04.pdf')

    def test_ejes_posterior_gana_a_mop(self):
        candidatos = [
            {
                'nombre': 'MOP_TV3819_26_10_17_09_44.pdf',
                'tipo': 'MOP',
                'timestamp': datetime(2026, 10, 17, 9, 44),
                'mtime': 999,
            },
            {
                'nombre': 'EJES_TV3819_26_10_17_10_15.pdf',
                'tipo': 'EJES',
                'timestamp': datetime(2026, 10, 17, 10, 15),
                'mtime': 1,
            },
        ]
        candidato, estado, _ = views._seleccionar_candidato_ticket_mop(
            candidatos, datetime(2026, 10, 17, 9, 14),
        )
        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], 'EJES_TV3819_26_10_17_10_15.pdf')

    @override_settings(QA_PESAJE=False)
    def test_qa_false_acepta_mop_de_hace_dos_horas(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            shared.mkdir()
            local.mkdir()
            nombre = 'MOP_TV3819_26_10_21_22_30.pdf'
            (shared / nombre).write_bytes(b'%PDF-1.4')
            with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(shared)), patch.object(
                views, 'TICKET_PESAJE_LOCAL_PATH', str(local),
            ), patch.object(
                views.timezone, 'localtime', return_value=datetime(2026, 10, 22, 0, 30),
            ):
                candidato, estado, _ = views._buscar_ticket_mop_ejes_despacho_terramar(
                    'TV3819', datetime(2026, 10, 20, 8, 0),
                )
        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], nombre)

    @override_settings(QA_PESAJE=False)
    def test_qa_false_acepta_ejes_de_hace_23h59(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            shared.mkdir()
            local.mkdir()
            nombre = 'EJES_TV3819_26_10_21_10_01.pdf'
            (shared / nombre).write_bytes(b'%PDF-1.4')
            with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(shared)), patch.object(
                views, 'TICKET_PESAJE_LOCAL_PATH', str(local),
            ), patch.object(
                views.timezone, 'localtime', return_value=datetime(2026, 10, 22, 10, 0),
            ):
                candidato, estado, _ = views._buscar_ticket_mop_ejes_despacho_terramar(
                    'TV3819', datetime(2026, 10, 22, 9, 0),
                )
        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], nombre)

    @override_settings(QA_PESAJE=False)
    def test_qa_false_rechaza_mop_de_hace_24h01(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            shared.mkdir()
            local.mkdir()
            (shared / 'MOP_TV3819_26_10_21_09_59.pdf').write_bytes(b'%PDF-1.4')
            with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(shared)), patch.object(
                views, 'TICKET_PESAJE_LOCAL_PATH', str(local),
            ), patch.object(
                views.timezone, 'localtime', return_value=datetime(2026, 10, 22, 10, 0),
            ):
                candidato, estado, candidatos = views._buscar_ticket_mop_ejes_despacho_terramar(
                    'TV3819', datetime(2026, 10, 22, 9, 0),
                )
        self.assertIsNone(candidato)
        self.assertEqual(estado, 'MOP_NO_ENCONTRADO')
        self.assertEqual(candidatos, [])

    @override_settings(QA_PESAJE=True)
    def test_qa_true_historico_elige_el_mas_reciente_absoluto(self):
        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            shared.mkdir()
            local.mkdir()
            esperado = 'EJES_TV3819_26_09_20_12_00.pdf'
            for nombre in (
                'MOP_TV3819_26_08_01_12_00.pdf',
                'MOP_TV3819_26_09_19_18_00.pdf',
                esperado,
            ):
                (shared / nombre).write_bytes(b'%PDF-1.4')
            with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(shared)), patch.object(
                views, 'TICKET_PESAJE_LOCAL_PATH', str(local),
            ), patch.object(views.os.path, 'getmtime', return_value=1):
                candidato, estado, _ = views._buscar_ticket_mop_ejes_despacho_terramar(
                    'TV3819', datetime(2026, 10, 17, 9, 14),
                )
        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['nombre'], esperado)

    @override_settings(QA_PESAJE=True)
    def test_tv3819_encuentra_y_persiste_mop_a_30_minutos_del_com_sal(self):
        citacion = SimpleNamespace(
            id=38646,
            EP_NID_id=1,
            EP_NID=object(),
            SC_NID=object(),
            ETAPA_ACTUAL=object(),
        )
        usuario = SimpleNamespace(id=12, username='operador')
        dato = SimpleNamespace(id=91)
        campo_mop = object()

        with TemporaryDirectory() as base:
            shared, local = Path(base) / 'shared', Path(base) / 'local'
            shared.mkdir()
            local.mkdir()
            nombre = 'MOP_TV3819_26_10_17_09_44.pdf'
            (shared / nombre).write_bytes(b'%PDF-1.4')
            with patch.object(
                views, 'TICKET_PESAJE_SHARED_PATH', str(shared),
            ), patch.object(
                views, 'TICKET_PESAJE_LOCAL_PATH', str(local),
            ), patch.object(
                views,
                '_payload_ticket_mop_guardado',
                side_effect=[
                    {'requerido': True, 'ok': False},
                    {'requerido': True, 'ok': True, 'download_url': '/ticket-mop/'},
                ],
            ), patch.object(
                views,
                '_copiar_ticket_mop_local',
                return_value=r'C:\tickets\mop\38646\uuid_MOP_TV3819_26_10_17_09_44.pdf',
            ), patch.object(
                views, '_ruta_ticket_permitida', return_value=True,
            ), patch.object(
                views, '_obtener_campo_ticket_mop_despacho_terramar', return_value=campo_mop,
            ), patch.object(
                views.DATO_OPERACION.objects, 'update_or_create', return_value=(dato, True),
            ) as guardar:
                resultado = views._resolver_ticket_mop_despacho_terramar(
                    citacion,
                    'TV3819',
                    {'nombre_archivo_pdf': 'COM_SAL_TV3819_26_10_17_09_14.pdf'},
                    usuario,
                )

        metadata = json.loads(guardar.call_args.kwargs['defaults']['DO_CVALOR'])
        self.assertEqual(resultado['tipo'], 'MOP')
        self.assertEqual(metadata['tipo'], 'MOP')
        self.assertEqual(metadata['nombre'], 'MOP_TV3819_26_10_17_09_44.pdf')
        self.assertEqual(metadata['patente'], 'TV3819')
        self.assertEqual(metadata['ticket_salida_nombre'], 'COM_SAL_TV3819_26_10_17_09_14.pdf')
        self.assertEqual(metadata['diferencia_segundos'], 1800)
        self.assertTrue(metadata['fecha_captura'])
        self.assertIs(guardar.call_args.kwargs['CAMP_NID'], campo_mop)

    def test_mensaje_sin_candidato_refleja_qa(self):
        citacion = SimpleNamespace(id=38646, EP_NID_id=1)
        usuario = SimpleNamespace(id=12, username='operador')
        esperados = (
            (
                False,
                'No se encontró un Ticket MOP / Pesaje por Ejes válido para la patente '
                'TV3819 en las últimas 24 horas.',
            ),
            (
                True,
                'No se encontró un Ticket MOP / Pesaje por Ejes para la patente TV3819.',
            ),
        )
        for qa, esperado in esperados:
            with self.subTest(qa=qa), override_settings(QA_PESAJE=qa), patch.object(
                views, '_payload_ticket_mop_guardado', return_value={'requerido': True, 'ok': False},
            ), patch.object(
                views, '_buscar_ticket_mop_ejes_despacho_terramar',
                return_value=(None, 'MOP_NO_ENCONTRADO', []),
            ):
                resultado = views._resolver_ticket_mop_despacho_terramar(
                    citacion,
                    'TV3819',
                    {'nombre_archivo_pdf': 'COM_SAL_TV3819_26_10_17_09_14.pdf'},
                    usuario,
                )
            self.assertEqual(resultado['mensaje'], esperado)
class TicketMopDespachoTerramarEndpointTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.usuario = SimpleNamespace(id=12, username='operador')

    @staticmethod
    def _citacion(empresa, tipo, secuencia, citacion_id=1):
        return SimpleNamespace(
            id=citacion_id,
            EP_NID_id=empresa,
            EP_NID=SimpleNamespace(id=empresa),
            CI_CTIPO=tipo,
            SC_NID=SimpleNamespace(SE_CCODIGO=secuencia, SE_CNOMBRE=secuencia),
            ETAPA_ACTUAL=None,
            CA_NID=None,
        )

    def test_pesaje_entrada_recepcion_y_despacho_terramar_solo_buscan_com_ent(self):
        for tipo in ('RECEPCION', 'DESPACHO'):
            with self.subTest(tipo=tipo):
                citacion = self._citacion(1, tipo, tipo + '_TERRAMAR')
                request = self.factory.get('/ticket/', {'citacion_id': citacion.id, 'paso_nombre': 'Pesaje Entrada'})
                request.user = self.usuario
                from apps.home.services.ticket_pesaje import ResultadoSeleccion
                with patch.object(views, '_validar_operacion_planta_ticket_request', return_value=(citacion, 'ENT', None)), \
                     patch.object(views, 'obtener_valores_ingreso_camion', return_value={}), \
                     patch.object(views, 'obtener_patente_operacional_vigente', return_value='DRHZ32'), \
                     patch.object(views, '_dato_ticket_pesaje', return_value=None), \
                     patch.object(views, '_payload_ticket_pesaje_guardado', return_value=None), \
                     patch.object(views, '_nombres_ticket_reemplazados', return_value=[]), \
                     patch.object(views, '_seleccionar_ticket_operacional', return_value=ResultadoSeleccion(None, (), None)) as buscar, \
                     patch.object(views, '_resolver_ticket_mop_despacho_terramar') as resolver_mop:
                    response = views.ajax_operacion_planta_obtener_ticket_pesaje(request)
                self.assertEqual(response.status_code, 404, response.content)
                self.assertEqual(buscar.call_args.args, (citacion, 'ENT', 'DRHZ32'))
                resolver_mop.assert_not_called()
                self.assertNotIn('mop_requerido', json.loads(response.content))

    def test_boton_salida_previsualiza_solo_com_sal_sin_persistir(self):
        from apps.home.services.ticket_pesaje import ResultadoSeleccion, TicketCandidato
        citacion = self._citacion(1, 'DESPACHO', 'DESPACHO_TERRAMAR', citacion_id=38646)
        request = self.factory.get('/ticket/', {'citacion_id': citacion.id, 'paso_nombre': 'Pesaje Salida'})
        request.user = self.usuario
        candidato = TicketCandidato('NO_SE_ABRE.pdf', 'COM_SAL_DRHZ32_26_07_30_16_34.pdf',
            'SAL', 'DRHZ32', datetime(2026, 7, 30, 16, 34), datetime(2026, 7, 30, 16, 34), 'PDF', 1)
        with patch.object(views, '_validar_operacion_planta_ticket_request', return_value=(citacion, 'SAL', None)), \
             patch.object(views, 'obtener_valores_ingreso_camion', return_value={}), \
             patch.object(views, 'obtener_patente_operacional_vigente', return_value='DRHZ32'), \
             patch.object(views, '_dato_ticket_pesaje', return_value=None), \
             patch.object(views, '_payload_ticket_pesaje_guardado', return_value=None), \
             patch.object(views, '_nombres_ticket_reemplazados', return_value=[]), \
             patch.object(views, '_seleccionar_ticket_operacional', return_value=ResultadoSeleccion(candidato, (), candidato)) as buscar, \
             patch.object(views, '_extraer_datos_ticket_pesaje', return_value={'peso_neto': 1000, 'folio': '77'}), \
             patch.object(views, 'resolver_numero_guia_operacion', return_value=''), \
             patch.object(views, '_congelar_ticket_pesaje_citacion') as congelar, \
             patch.object(views.DATO_OPERACION.objects, 'update_or_create') as guardar, \
             patch.object(views, '_resolver_ticket_mop_despacho_terramar') as resolver_mop:
            response = views.ajax_operacion_planta_obtener_ticket_pesaje(request)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(buscar.call_args.args, (citacion, 'SAL', 'DRHZ32'))
        self.assertFalse(json.loads(response.content)['guardado'])
        self.assertTrue(json.loads(response.content)['requiere_confirmacion'])
        resolver_mop.assert_not_called()
        congelar.assert_not_called()
        guardar.assert_not_called()

    def test_endpoint_mop_bloquea_si_no_existe_com_sal(self):
        citacion = self._citacion(1, 'DESPACHO', 'DESPACHO_TERRAMAR', citacion_id=38646)
        request = self.factory.post('/ajax/operacion-planta/ticket-mop/', {
            'citacion_id': citacion.id,
            '_empresa_id': 1,
        })
        request.user = self.usuario
        with patch.object(
            views, '_validar_operacion_planta_ticket_request', return_value=(citacion, 'SAL', None),
        ), patch.object(
            views, 'citacion_habilitada_operacion', return_value=True,
        ), patch.object(
            views, '_dato_ticket_pesaje', return_value=None,
        ), patch.object(
            views, '_payload_ticket_pesaje_guardado', return_value=None,
        ), patch.object(views, '_resolver_ticket_mop_despacho_terramar') as resolver:
            response = views.ajax_operacion_planta_obtener_ticket_mop(request)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            json.loads(response.content)['msg'],
            'Primero debe obtener el Ticket de Pesaje de Salida.',
        )
        resolver.assert_not_called()

    def test_endpoint_mop_rechaza_despacho_servicio_sin_intentar_resolver_ticket(self):
        citacion = self._citacion(1, 'DESPACHO', 'DESPACHO_SERVICIO', citacion_id=38871)
        request = self.factory.post('/ajax/operacion-planta/ticket-mop/', {
            'citacion_id': citacion.id, '_empresa_id': 1,
        })
        request.user = self.usuario
        with patch.object(
            views, '_validar_operacion_planta_ticket_request', return_value=(citacion, 'SAL', None),
        ), patch.object(
            views, 'citacion_habilitada_operacion', return_value=True,
        ), patch.object(views, '_resolver_ticket_mop_despacho_terramar') as resolver:
            response = views.ajax_operacion_planta_obtener_ticket_mop(request)
        self.assertEqual(response.status_code, 403)
        resolver.assert_not_called()

    def test_endpoint_mop_usa_com_sal_congelado_sin_reemplazarlo(self):
        citacion = self._citacion(1, 'DESPACHO', 'OTRO_DESPACHO_ACTIVO', citacion_id=38646)
        request = self.factory.post('/ajax/operacion-planta/ticket-mop/', {
            'citacion_id': citacion.id,
            '_empresa_id': 1,
        })
        request.user = self.usuario
        dato_salida = SimpleNamespace(id=10)
        metadata_salida = {
            'nombre_archivo_pdf': 'COM_SAL_DRHZ32_26_07_30_16_34.pdf',
            'tipo_ticket': 'SAL',
            'paso_operacion': 'Pesaje Salida',
            'patente': 'DRHZ32',
        }
        resultado = {
            'estado': 'MOP_ENCONTRADO',
            'ok': True,
            'nombre': 'EJES_DRHZ32_26_07_30_16_33.pdf',
            'tipo': 'EJES',
            'diferencia_segundos': 60,
            'diferencia_minutos': 1,
            'download_url': '/ticket-mop/',
            'mensaje': 'Ticket MOP obtenido correctamente.',
        }
        with patch.object(
            views, '_validar_operacion_planta_ticket_request', return_value=(citacion, 'SAL', None),
        ), patch.object(
            views, 'citacion_habilitada_operacion', return_value=True,
        ), patch.object(
            views, '_dato_ticket_pesaje', return_value=dato_salida,
        ), patch.object(
            views, '_leer_metadata_ticket_dato', return_value=metadata_salida,
        ), patch.object(
            views, '_payload_ticket_pesaje_guardado', return_value={'dato_id': 10},
        ), patch.object(
            views, 'obtener_valores_ingreso_camion', return_value={'patente': 'DRHZ32'},
        ), patch.object(
            views, 'obtener_patente_operacional_vigente', return_value='DRHZ32',
        ), patch.object(
            views, '_resolver_ticket_mop_despacho_terramar', return_value=resultado,
        ) as resolver, patch.object(
            views, '_buscar_ticket_pesaje_mas_reciente',
            side_effect=AssertionError('El endpoint MOP no debe buscar otro COM_SAL.'),
        ):
            response = views.ajax_operacion_planta_obtener_ticket_mop(request)

        self.assertEqual(response.status_code, 200, response.content)
        payload = json.loads(response.content)
        self.assertEqual(payload['mop_tipo'], 'EJES')
        self.assertEqual(payload['mop_diferencia_minutos'], 1)
        resolver.assert_called_once_with(
            citacion, 'DRHZ32', metadata_salida, self.usuario, request,
        )

    def test_endpoint_mop_rechaza_recepcion_y_otros_despachos_sbh(self):
        casos = (
            self._citacion(1, 'RECEPCION', 'RECEPCION_TERRAMAR'),
            self._citacion(2, 'DESPACHO', 'TRASVASIJE_CLIENTE', citacion_id=2),
        )
        for citacion in casos:
            with self.subTest(empresa=citacion.EP_NID_id, tipo=citacion.CI_CTIPO):
                request = self.factory.post('/ajax/operacion-planta/ticket-mop/', {
                    'citacion_id': citacion.id,
                    '_empresa_id': citacion.EP_NID_id,
                })
                request.user = self.usuario
                with patch.object(
                    views, '_validar_operacion_planta_ticket_request', return_value=(citacion, 'SAL', None),
                ), patch.object(
                    views, 'citacion_habilitada_operacion', return_value=True,
                ), patch.object(views, '_resolver_ticket_mop_despacho_terramar') as resolver:
                    response = views.ajax_operacion_planta_obtener_ticket_mop(request)

                self.assertEqual(response.status_code, 403)
                resolver.assert_not_called()
