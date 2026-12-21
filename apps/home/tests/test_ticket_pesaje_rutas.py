import os
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from types import SimpleNamespace
from apps.home.services import ticket_pesaje as servicio

from django.test import SimpleTestCase, override_settings
from django.conf import settings

from apps.home import views


class TicketPesajeRutasCompartidasTests(SimpleTestCase):
    ruta_compartida = servicio.ruta_compartida_tickets()
    fecha_actual = date(2026, 10, 21)

    def test_existe_una_sola_fuente_de_verdad_para_la_unc(self):
        self.assertEqual(views.TICKET_PESAJE_SHARED_PATH, self.ruta_compartida)

    def test_sin_setting_ni_variable_conserva_la_unc_productiva(self):
        with override_settings(TICKET_PESAJE_SHARED_PATH=None), patch.dict(os.environ):
            del settings.TICKET_PESAJE_SHARED_PATH
            os.environ.pop('TICKET_PESAJE_SHARED_PATH', None)
            self.assertEqual(servicio.ruta_compartida_tickets(), r'\\10.98.100.26\tickets')

    @override_settings(TICKET_PESAJE_SHARED_PATH='')
    def test_variable_de_entorno_funciona_sin_settings_locales_actualizados(self):
        with patch.dict(os.environ, {'TICKET_PESAJE_SHARED_PATH': r'\\romana\historico'}):
            self.assertEqual(servicio.ruta_compartida_tickets(), r'\\romana\historico')

    @override_settings(TICKET_PESAJE_SHARED_PATH=r'\\romana\configurada')
    def test_setting_explicito_tiene_prioridad(self):
        with patch.dict(os.environ, {'TICKET_PESAJE_SHARED_PATH': r'\\romana\historico'}):
            self.assertEqual(servicio.ruta_compartida_tickets(), r'\\romana\configurada')

    def test_ent_y_sal_deduplican_por_fuente_y_eligen_por_fecha(self):
        with TemporaryDirectory() as base:
            compartida, local = Path(base) / 'share', Path(base) / 'local'
            compartida.mkdir()
            local.mkdir()
            for tipo in ('ENT', 'SAL'):
                with self.subTest(tipo=tipo):
                    duplicado = f'COM_{tipo}_RBXG51_26_10_19_10_20.pdf'
                    mas_nuevo = f'COM_{tipo}_RBXG51_26_10_19_11_20.pdf'
                    for carpeta, nombre in ((compartida, duplicado), (local, duplicado), (local, mas_nuevo)):
                        (carpeta / nombre).write_bytes(b'%PDF-1.4')
                    candidatos = servicio.descubrir_candidatos((compartida, local), 'RBXG51', tipo)
                    self.assertEqual([Path(c.ruta) for c in candidatos], [local / mas_nuevo, compartida / duplicado])

    @override_settings(QA_PESAJE=True)
    def test_com_ent_intenta_unc_y_continua_al_fallback_local_si_falla(self):
        with TemporaryDirectory() as base:
            local = Path(base) / 'tickets'
            local.mkdir()
            nombre = 'COM_ENT_RBXG51_26_10_19_10_20.pdf'
            esperado = local / nombre
            esperado.write_bytes(b'%PDF-1.4')
            listar_real = os.listdir
            carpetas_listadas = []

            def listar(carpeta):
                carpeta = str(carpeta)
                carpetas_listadas.append(carpeta)
                if carpeta == self.ruta_compartida:
                    raise OSError('UNC no disponible')
                return listar_real(carpeta)

            with patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', str(local)), patch.object(
                views.os, 'listdir', side_effect=listar,
            ), patch.object(
                servicio, '_nombres_ticket', side_effect=lambda carpeta, *_: listar(carpeta),
            ), patch.object(
                views.timezone, 'localdate', return_value=self.fecha_actual,
            ), self.assertLogs('apps.home.services.ticket_pesaje', level='WARNING') as logs:
                seleccionado = views._buscar_ticket_pesaje_mas_reciente('RBXG51', 'ENT')

        self.assertEqual(seleccionado, str(esperado))
        self.assertEqual(carpetas_listadas, [self.ruta_compartida, str(local)])
        self.assertIn(self.ruta_compartida, '\n'.join(logs.output))

    @override_settings(QA_PESAJE=True)
    def test_com_sal_historico_rbxg51_es_candidato_en_la_nueva_unc(self):
        nombre = 'COM_SAL_RBXG51_26_10_19_14_37.pdf'
        local = r'C:\Producción\TERRAVIEW\apps\tickets'
        carpetas_listadas = []

        def listar(carpeta):
            carpeta = str(carpeta)
            carpetas_listadas.append(carpeta)
            return [nombre] if carpeta == self.ruta_compartida else []

        with patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', local), patch.object(
            views.os, 'listdir', side_effect=listar,
        ), patch.object(
            servicio, '_nombres_ticket', side_effect=lambda carpeta, *_: listar(carpeta),
        ), patch.object(
            views.os.path, 'isfile', return_value=True,
        ), patch.object(
            views.os.path, 'getmtime', return_value=1,
        ), patch.object(
            views.timezone, 'localdate', return_value=self.fecha_actual,
        ):
            seleccionado = views._buscar_ticket_pesaje_mas_reciente('RBXG51', 'SAL')

        self.assertEqual(seleccionado, os.path.join(self.ruta_compartida, nombre))
        self.assertEqual(carpetas_listadas, [self.ruta_compartida, local])

    @override_settings(QA_PESAJE=False)
    def test_com_sal_historico_en_la_nueva_unc_se_rechaza_sin_qa(self):
        fecha = datetime(2026, 10, 19, 14, 37)
        candidato = servicio.TicketCandidato(
            ruta='NO_SE_ABRE.pdf', nombre='COM_SAL_RBXG51_26_10_19_14_37.pdf',
            tipo='SAL', patente='RBXG51', timestamp=fecha,
            timestamp_nombre=fecha, timestamp_origen='PDF', mtime=1,
            folio='77', patente_pdf='RBXG51',
        )
        entrada = {'fecha_hora_ticket': '2026-10-19T10:20:00', 'folio': '77'}
        with patch.object(servicio, 'descubrir_candidatos', return_value=[candidato]), \
             patch.object(views, '_metadata_ticket_entrada_asociada', return_value=entrada), \
             patch.object(views.timezone, 'now', return_value=datetime(2026, 10, 21, 12)), \
             patch.object(views, '_citacion_que_ya_usa_ticket', return_value=None):
            resultado = views._seleccionar_ticket_operacional(SimpleNamespace(id=1), 'SAL', 'RBXG51')
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.descartes[0].motivo, 'FUERA_VENTANA_8H')

    @override_settings(QA_PESAJE=True)
    def test_com_sal_y_ejes_o_mop_se_resuelven_desde_la_misma_unc(self):
        for tipo in ('EJES', 'MOP'):
            with self.subTest(tipo=tipo), TemporaryDirectory() as base:
                shared = Path(base) / 'shared'
                local = Path(base) / 'local'
                shared.mkdir()
                nombre_sal = 'COM_SAL_RBXG51_26_10_19_14_37.pdf'
                nombre_mop = f'{tipo}_RBXG51_26_10_19_14_37.pdf'
                (shared / nombre_sal).write_bytes(b'%PDF-1.4')
                (shared / nombre_mop).write_bytes(b'%PDF-1.4')

                with patch.object(views, 'TICKET_PESAJE_SHARED_PATH', str(shared)), patch.object(
                    views, 'TICKET_PESAJE_LOCAL_PATH', str(local),
                ), patch.object(
                    views.timezone, 'localdate', return_value=self.fecha_actual,
                ), patch.object(
                    views.timezone, 'localtime', return_value=datetime(2026, 10, 19, 15),
                ):
                    salida = views._buscar_ticket_pesaje_mas_reciente('RBXG51', 'SAL')
                    timestamp_salida = views._timestamp_base_ticket_salida(Path(salida).name)
                    candidato, estado, _ = views._buscar_ticket_mop_ejes_despacho_terramar(
                        'RBXG51', timestamp_salida,
                    )

                self.assertEqual(Path(salida).parent, shared)
                self.assertEqual(estado, 'MOP_ENCONTRADO')
                self.assertEqual(candidato['ruta'], str(shared / nombre_mop))
                self.assertEqual(candidato['tipo'], tipo)

    @override_settings(QA_PESAJE=False)
    def test_mop_registra_warning_y_usa_fallback_si_la_unc_no_se_puede_listar(self):
        with TemporaryDirectory() as base:
            local = Path(base) / 'tickets'
            local.mkdir()
            nombre = 'MOP_RBXG51_26_10_19_14_37.pdf'
            esperado = local / nombre
            esperado.write_bytes(b'%PDF-1.4')
            listar_real = os.listdir
            carpetas_listadas = []

            def listar(carpeta):
                carpeta = str(carpeta)
                carpetas_listadas.append(carpeta)
                if carpeta == self.ruta_compartida:
                    raise OSError('UNC no disponible')
                return listar_real(carpeta)

            with patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', str(local)), patch.object(
                views.os, 'listdir', side_effect=listar,
            ), patch.object(
                views.timezone, 'localtime', return_value=datetime(2026, 10, 19, 15),
            ), self.assertLogs('apps.home.views', level='WARNING') as logs:
                candidato, estado, _ = views._buscar_ticket_mop_ejes_despacho_terramar(
                    'RBXG51', views._timestamp_base_ticket_salida(
                        'COM_SAL_RBXG51_26_10_19_14_37.pdf'
                    ),
                )

        self.assertEqual(estado, 'MOP_ENCONTRADO')
        self.assertEqual(candidato['ruta'], str(esperado))
        self.assertEqual(carpetas_listadas, [self.ruta_compartida, str(local)])
        self.assertIn(self.ruta_compartida, '\n'.join(logs.output))
