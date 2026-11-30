import json
from contextlib import nullcontext
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings

from apps.home import views
from apps.home.services import ticket_pesaje as servicio


def candidato(nombre):
    timestamp = servicio.timestamp_desde_nombre(nombre)
    return servicio.TicketCandidato(
        ruta=str(Path('tickets') / nombre),
        nombre=nombre,
        tipo='ENT' if '_ENT_' in nombre else 'SAL',
        patente=nombre.split('_')[2],
        timestamp=timestamp,
        timestamp_nombre=timestamp,
        timestamp_origen='NOMBRE_ARCHIVO',
        mtime=1,
    )


class SeleccionTicketPesajeGlobalTests(SimpleTestCase):
    def test_incidente_watcher_descarta_sal_anterior_y_reintento_toma_nuevo(self):
        entrada = datetime(2026, 11, 18, 13, 46)
        sal_anterior = candidato('COM_SAL_BRDL97_26_11_18_08_54.pdf')

        inicial = servicio.seleccionar_candidato(
            [sal_anterior], 'SAL', timestamp_entrada=entrada,
        )
        self.assertIsNone(inicial.candidato)
        self.assertEqual(inicial.descartes[0].motivo, 'ANTERIOR_AL_ENT')

        sal_nuevo = candidato('COM_SAL_BRDL97_26_11_18_15_26.pdf')
        reintento = servicio.seleccionar_candidato(
            sorted([sal_anterior, sal_nuevo], key=lambda item: item.timestamp, reverse=True),
            'SAL', timestamp_entrada=entrada,
        )
        self.assertEqual(reintento.candidato.nombre, sal_nuevo.nombre)

    def test_siempre_evalua_mas_reciente_y_limita_sal_a_ocho_horas(self):
        entrada = datetime(2026, 11, 18, 7, 0)
        dentro = candidato('COM_SAL_BRDL97_26_11_18_14_59.pdf')
        fuera = candidato('COM_SAL_BRDL97_26_11_18_15_01.pdf')
        resultado = servicio.seleccionar_candidato(
            [fuera, dentro], 'SAL', timestamp_entrada=entrada,
        )
        self.assertEqual(resultado.descartes[0].motivo, 'FUERA_VENTANA_8H')
        self.assertEqual(resultado.candidato, dentro)

    def test_ticket_ya_usado_en_otra_citacion_se_descarta(self):
        actual = candidato('COM_ENT_GPPZ45_26_11_17_13_10.pdf')
        resultado = servicio.seleccionar_candidato(
            [actual], 'ENT', referencia_entrada=datetime(2026, 11, 17, 13, 15),
            buscar_uso=lambda item: 39009,
        )
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.descartes[0].motivo, 'YA_ASOCIADO_OTRA_CITACION')
        self.assertEqual(resultado.descartes[0].citacion_asociada, 39009)

    def test_ent_anterior_fuera_de_ventana_no_se_puede_congelar(self):
        anterior = candidato('COM_ENT_BRDL97_26_11_18_07_58.pdf')
        resultado = servicio.seleccionar_candidato(
            [anterior], 'ENT', referencia_entrada=datetime(2026, 11, 18, 16, 0),
        )
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.descartes[0].motivo, 'FUERA_VENTANA_8H')

    def test_descubrimiento_fisico_reordena_al_agregar_ticket_del_watcher(self):
        with TemporaryDirectory() as base, patch.object(
            servicio, 'timestamp_real_ticket',
            side_effect=lambda ruta, tipo, timestamp: (timestamp, 'NOMBRE_ARCHIVO'),
        ):
            carpeta = Path(base)
            viejo = carpeta / 'COM_SAL_BRDL97_26_11_18_08_54.pdf'
            nuevo = carpeta / 'COM_SAL_BRDL97_26_11_18_15_26.pdf'
            viejo.write_bytes(b'%PDF-1.4')
            primera = servicio.descubrir_candidatos((base,), 'BRDL97', 'SAL')
            self.assertEqual([item.nombre for item in primera], [viejo.name])

            nuevo.write_bytes(b'%PDF-1.4')
            segunda = servicio.descubrir_candidatos((base,), 'BRDL97', 'SAL')
            self.assertEqual([item.nombre for item in segunda], [nuevo.name, viejo.name])

    def test_qa_pesaje_no_cambia_reglas_temporales(self):
        viejo = candidato('COM_SAL_BRDL97_26_11_18_08_54.pdf')
        entrada = datetime(2026, 11, 18, 13, 46)
        resultados = []
        for qa in (False, True):
            with override_settings(QA_PESAJE=qa):
                resultados.append(servicio.seleccionar_candidato(
                    [viejo], 'SAL', timestamp_entrada=entrada,
                ).descartes[0].motivo)
        self.assertEqual(resultados, ['ANTERIOR_AL_ENT', 'ANTERIOR_AL_ENT'])


class CoberturaFlujosTicketPesajeTests(SimpleTestCase):
    def test_componente_comun_cubre_recepcion_despacho_y_flujo_adicional(self):
        flujos = (
            ('RECEPCION', 'RECEPCION_TERRAMAR'),
            ('RECEPCION', 'RECEPCION_TERRAMAR_BODEGA_EXTERNA'),
            ('DESPACHO', 'DESPACHO_TERRAMAR'),
            ('DESPACHO', 'DESPACHO_TERRAMAR_BODEGA_EXTERNA'),
            ('RECEPCION', 'RECEPCION_ESTANQUE_SBH'),
        )
        for tipo, secuencia in flujos:
            with self.subTest(tipo=tipo, secuencia=secuencia), patch.object(
                views, 'obtener_pasos_operacion_citacion',
                return_value=(secuencia, [('Pesaje Entrada', ['OPERADOR ROMANA']),
                                          ('Pesaje Salida', ['OPERADOR ROMANA'])]),
            ):
                citacion = SimpleNamespace(CI_CTIPO=tipo, SC_NID=SimpleNamespace(SE_CCODIGO=secuencia))
                self.assertTrue(views._es_pesaje_entrada_objetivo(citacion))
                self.assertEqual(views._tipo_ticket_pesaje('Pesaje Entrada'), 'ENT')
                self.assertEqual(views._tipo_ticket_pesaje('Pesaje Salida'), 'SAL')

    def test_ui_comun_exige_confirmacion_y_ofrece_buscar_nuevamente(self):
        ruta = Path(__file__).resolve().parents[3] / 'apps' / 'templates' / 'home' / 'CITACION' / 'operacion_planta.html'
        contenido = ruta.read_text(encoding='utf-8')
        self.assertIn('CONFIRMAR TICKET DE PESAJE DE ', contenido)
        self.assertIn("denyButtonText: 'Buscar nuevamente'", contenido)
        self.assertIn('Confirmar ticket', contenido)
        self.assertIn('Fecha:</strong>', contenido)
        self.assertIn('Hora:</strong>', contenido)
        self.assertIn('Archivo:</strong>', contenido)


class ConfirmacionTicketPesajeEndpointTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.usuario = SimpleNamespace(id=7, username='operador')
        self.citacion = SimpleNamespace(
            id=39076, EP_NID_id=1, EP_NID=SimpleNamespace(id=1),
            CI_CTIPO='RECEPCION',
            SC_NID=SimpleNamespace(id=10, SE_CCODIGO='RECEPCION_TERRAMAR'),
            ETAPA_ACTUAL=SimpleNamespace(id=20),
        )
        self.candidato = candidato('COM_SAL_BRDL97_26_11_18_15_26.pdf')
        self.resultado = servicio.ResultadoSeleccion(self.candidato, (), self.candidato)

    def _request(self, metodo='get', data=None):
        data = data or {
            'citacion_id': '39076', 'paso_nombre': 'Pesaje Salida',
        }
        request = getattr(self.factory, metodo)('/ticket/', data)
        request.user = self.usuario
        return request

    def _parches_base(self):
        return (
            patch.object(views, '_validar_operacion_planta_ticket_request',
                         return_value=(self.citacion, 'SAL', None)),
            patch.object(views, 'obtener_valores_ingreso_camion', return_value={}),
            patch.object(views, 'obtener_patente_operacional_vigente', return_value='BRDL97'),
            patch.object(views, '_dato_ticket_pesaje', return_value=None),
            patch.object(views, '_payload_ticket_pesaje_guardado', return_value=None),
            patch.object(views, '_nombres_ticket_reemplazados', return_value=[]),
            patch.object(views, '_seleccionar_ticket_operacional', return_value=self.resultado),
        )

    def test_get_solo_previsualiza_y_no_congela(self):
        p = self._parches_base()
        with p[0], p[1], p[2], p[3], p[4], p[5], p[6], patch.object(
            views, '_extraer_datos_ticket_pesaje',
            return_value={'folio': '354999', 'peso_neto': 42820, 'observacion': '', 'guia': ''},
        ), patch.object(
            views, '_payload_previsualizacion_ticket',
            return_value={'valid': True, 'guardado': False, 'requiere_confirmacion': True},
        ), patch.object(views, '_congelar_ticket_pesaje_citacion') as congelar:
            response = views.ajax_operacion_planta_obtener_ticket_pesaje(self._request())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(json.loads(response.content)['requiere_confirmacion'])
        congelar.assert_not_called()

    def test_cancelar_no_copia_pdf_ni_persiste(self):
        request = self._request('post', {
            'citacion_id': '39076', 'paso_nombre': 'Pesaje Salida',
            'accion': 'cancelar', 'preview_token': 'token',
        })
        p = self._parches_base()
        with p[0], p[1], p[2], patch.object(views, '_congelar_ticket_pesaje_citacion') as congelar, \
             patch.object(views.DATO_OPERACION.objects, 'update_or_create') as guardar:
            response = views.ajax_operacion_planta_obtener_ticket_pesaje(request)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)['cancelado'])
        congelar.assert_not_called()
        guardar.assert_not_called()

    def test_token_cuyo_candidato_ya_no_es_el_mas_reciente_se_rechaza(self):
        request = self._request('post', {
            'citacion_id': '39076', 'paso_nombre': 'Pesaje Salida',
            'accion': 'confirmar', 'preview_token': 'token-viejo',
        })
        p = self._parches_base()
        token_viejo = {
            'citacion_id': 39076, 'paso': 'Pesaje Salida', 'tipo': 'SAL',
            'archivo': 'COM_SAL_BRDL97_26_11_18_08_54.pdf',
            'timestamp': '2026-11-18T08:54:00',
        }
        with p[0], p[1], p[2], p[3], p[4], p[5], p[6], patch.object(
            views.signing, 'loads', return_value=token_viejo,
        ), patch.object(views, '_congelar_ticket_pesaje_citacion') as congelar:
            response = views.ajax_operacion_planta_obtener_ticket_pesaje(request)
        self.assertEqual(response.status_code, 409)
        congelar.assert_not_called()

    def test_confirmar_es_la_unica_accion_que_congela_y_persiste(self):
        request = self._request('post', {
            'citacion_id': '39076', 'paso_nombre': 'Pesaje Salida',
            'accion': 'confirmar', 'preview_token': 'token-vigente',
        })
        token = {
            'citacion_id': 39076, 'paso': 'Pesaje Salida', 'tipo': 'SAL',
            'archivo': self.candidato.nombre,
            'timestamp': self.candidato.timestamp.isoformat(),
        }
        dato = SimpleNamespace(id=88)
        p = self._parches_base()
        with p[0], p[1], p[2], p[3], p[4], p[5], p[6], \
             patch.object(views.signing, 'loads', return_value=token), \
             patch.object(views, '_extraer_datos_ticket_pesaje', return_value={
                 'folio': '354999', 'peso_neto': 42820, 'observacion': '', 'guia': '',
             }), \
             patch.object(views, '_bloquear_confirmacion_ticket_pesaje'), \
             patch.object(views, '_citacion_que_ya_usa_ticket', return_value=None), \
             patch.object(views, '_congelar_ticket_pesaje_citacion', return_value='apps/tickets/citacion_39076/ticket.pdf') as congelar, \
             patch.object(views, '_ruta_ticket_permitida', return_value=True), \
             patch.object(views, '_obtener_campo_ticket_pesaje', return_value=SimpleNamespace(id=9)), \
             patch.object(views.DATO_OPERACION.objects, 'update_or_create', return_value=(dato, True)) as guardar, \
             patch.object(views, 'registrar_log_camion_no_planificado'), \
             patch.object(views, '_payload_ticket_pesaje_guardado', return_value={
                 'peso_neto': 42820, 'folio': '354999', 'nombre_archivo_pdf': self.candidato.nombre,
             }), \
             patch.object(views.transaction, 'atomic', side_effect=lambda: nullcontext()):
            response = views.ajax_operacion_planta_obtener_ticket_pesaje(request)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(json.loads(response.content)['guardado'])
        congelar.assert_called_once_with(self.candidato.ruta, self.citacion)
        guardar.assert_called_once()
        metadata = json.loads(guardar.call_args.kwargs['defaults']['DO_CVALOR'])
        self.assertTrue(metadata['confirmado_por_operador'])
        self.assertEqual(metadata['archivo_origen'], self.candidato.nombre)
