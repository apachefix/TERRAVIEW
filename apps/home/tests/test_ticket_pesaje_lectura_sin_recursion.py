"""Integra lectura, patente y ticket congelado con la BD como único límite simulado."""

import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, override_settings

from apps.home import views


@override_settings(TIME_ZONE='America/Santiago', USE_TZ=True)
class LecturaTicketSinRecursionTests(SimpleTestCase):
    def setUp(self):
        self.base = TemporaryDirectory()
        self.addCleanup(self.base.cleanup)
        carpeta = Path(self.base.name) / 'citacion_39443'
        carpeta.mkdir()
        self.citacion = SimpleNamespace(
            id=39443, pk=39443, EP_NID_id=1, CI_CTIPO='RECEPCION',
            CI_CESTADO='EN PROCESO', SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_TERRAMAR'),
            CON_NID=None, CA_NID=None,
        )
        self.ahora = datetime(2026, 11, 30, 20, 41, tzinfo=ZoneInfo('America/Santiago'))
        self.metadatos = {}
        self.datos = {}
        for tipo, fecha, peso in (
            ('ENT', '2026-11-29T19:42:00', 44470),
            ('SAL', '2026-11-30T19:42:00', 25770),
        ):
            nombre = f'COM_{tipo}_JHBS20_{datetime.fromisoformat(fecha):%y_%m_%d_%H_%M}.pdf'
            ruta = carpeta / nombre
            ruta.write_bytes(b'%PDF-1.4')
            meta = dict(folio='354758', peso_neto=peso, tipo_ticket=tipo,
                        paso_operacion='Pesaje Entrada' if tipo == 'ENT' else 'Pesaje Salida',
                        patente='JHBS20', citacion_id=39443, fecha_hora_ticket=fecha,
                        ruta_real_pdf=str(ruta), nombre_archivo_pdf=nombre)
            self.metadatos[tipo] = meta
            self.datos[tipo] = self._dato(10 if tipo == 'ENT' else 11,
                                          f'OP_TICKET_PESAJE_{tipo}', json.dumps(meta))
        self.ingreso = self._dato(12, 'ING_PATENTE', 'JHBS20')
        self.registros = [self.datos['ENT'], self.datos['SAL'], self.ingreso,
                          self._dato(13, 'ING_BL', 'CONTENEDOR_ACTUAL')]
        self.patio_estado = None
        self.patio_patente = 'JHBS20'
        self.usos = []
        self.filtros = self._patch(views.DATO_OPERACION.objects, 'filter', side_effect=self._filtrar)
        patio = self._patch(views.CAMION_PATIO.objects, 'select_related')
        patio.return_value.filter.return_value.order_by.return_value.first.side_effect = self._patio_activo
        self._patch(views, 'TICKET_PESAJE_LOCAL_PATH', self.base.name)
        self._patch(views.timezone, 'now', return_value=self.ahora)

    def _patch(self, objetivo, nombre, *args, **kwargs):
        parche = patch.object(objetivo, nombre, *args, **kwargs)
        valor = parche.start()
        self.addCleanup(parche.stop)
        return valor

    @staticmethod
    def _dato(id_dato, codigo, valor):
        return SimpleNamespace(id=id_dato, DO_CVALOR=valor, DO_NPESO=25770,
                               CAMP_NID=SimpleNamespace(id=id_dato, CA_CCODIGO=codigo, CA_CTIPO='NUMERO'),
                               ET_NID=None, DO_FFECHAREGISTRO=None, US_NID_id=None)

    def _filtrar(self, *args, **kwargs):
        consulta = MagicMock()
        codigo = kwargs.get('CAMP_NID__CA_CCODIGO')
        if codigo:
            tipo = 'SAL' if codigo.endswith('_SAL') else 'ENT'
            dato = self.datos.get(tipo)
            if dato:
                dato.DO_CVALOR = json.dumps(self.metadatos[tipo])
            consulta.select_related.return_value.order_by.return_value.first.return_value = dato
        elif 'CAMP_NID__CA_CCODIGO__in' in kwargs:
            consulta.filter.return_value.exclude.return_value.select_related.return_value.order_by.return_value = self.usos
        else:
            consulta.select_related.return_value.order_by.return_value = self.registros
        return consulta

    def _patio_activo(self):
        if self.patio_estado == 'ASOCIADO_CITACION':
            return SimpleNamespace(CPA_CPATENTE=self.patio_patente)
        return None

    def test_sal_sin_patio_activo_lee_datos_y_documentos_sin_recursion(self):
        datos, documentos = views.obtener_datos_operacion_citacion(self.citacion)
        self.assertEqual(datos['ING_PATENTE'].DO_CVALOR, 'JHBS20')
        self.assertEqual([d['id'] for d in documentos], [self.datos['SAL'].id])
        self.assertLessEqual(self.filtros.call_count, 6)

    def test_sal_con_salida_confirmada_terminada_o_patio_historico(self):
        for estado_citacion, estado_patio in (
            ('EN PROCESO', 'SALIDA_CONFIRMADA'), ('TERMINADO', 'SALIDA_CONFIRMADA'),
            ('TERMINADO', None), ('EN PROCESO', 'CANCELADO'),
        ):
            with self.subTest(citacion=estado_citacion, patio=estado_patio):
                self.citacion.CI_CESTADO = estado_citacion
                self.patio_estado = estado_patio
                self.assertEqual(views.obtener_valores_ingreso_camion(self.citacion)['patente'], 'JHBS20')
                self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))

    def test_lectura_cruda_no_valida_documentos_y_conserva_valor_mas_reciente(self):
        self.registros.insert(0, self._dato(99, 'ING_PATENTE', 'ACTUAL99'))
        with patch.object(views, '_ticket_pesaje_obligatorio_guardado', side_effect=AssertionError('Lectura circular')):
            self.assertEqual(views.obtener_valores_ingreso_camion(self.citacion)['patente'], 'ACTUAL99')
        self.assertEqual(self.filtros.call_count, 1)

    def test_patio_activo_conserva_prioridad_de_patente(self):
        self.patio_estado = 'ASOCIADO_CITACION'
        self.ingreso.DO_CVALOR = 'ANTIGUA99'
        self.assertEqual(views.obtener_patente_operacional_vigente(self.citacion), 'JHBS20')
        self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))

    def test_sin_patente_ingresada_se_resuelve_desde_camion_estructurado(self):
        self.ingreso.DO_CVALOR = ''
        self.citacion.CA_NID = SimpleNamespace(CAM_CPATENTE='JHBS20')
        self.assertEqual(views.obtener_patente_operacional_vigente(self.citacion), 'JHBS20')
        self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))

    def test_patente_real_distinta_rechaza_ticket_sin_usar_metadata_como_fuente(self):
        self.ingreso.DO_CVALOR = 'OTRA99'
        self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))

    def test_folio_incorrecto_citacion_distinta_o_ticket_reutilizado_se_rechazan(self):
        for clave, valor in (('folio', '999999'), ('citacion_id', 99)):
            with self.subTest(clave=clave):
                original = self.metadatos['SAL'][clave]
                self.metadatos['SAL'][clave] = valor
                self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))
                self.metadatos['SAL'][clave] = original
        self.usos = [SimpleNamespace(CI_NID_id=99, DO_CVALOR=json.dumps(self.metadatos['SAL']))]
        self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))

    def test_ent_de_otro_ciclo_no_se_acepta_como_referencia(self):
        self.metadatos['ENT']['citacion_id'] = 99
        self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))

    def test_sal_vencido_anterior_al_ent_o_futuro_se_rechaza_sin_recursion(self):
        for fecha in ('2026-11-30T12:40:59', '2026-11-28T19:42:00', '2026-11-30T20:41:01'):
            with self.subTest(fecha=fecha):
                self.metadatos['SAL']['fecha_hora_ticket'] = fecha
                self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))

    def test_pdf_congelado_inexistente_no_se_acepta(self):
        self.metadatos['SAL']['ruta_real_pdf'] = str(Path(self.base.name) / 'inexistente.pdf')
        self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))

    def test_sin_metadata_sal_se_conserva_lectura_operacional(self):
        self.datos['SAL'] = None
        self.assertEqual(views.obtener_valores_ingreso_camion(self.citacion)['patente'], 'JHBS20')
        self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))
