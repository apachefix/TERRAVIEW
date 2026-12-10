"""Regresión #39728: registro tardío de Servicio, sin atribuir ciclos por patente."""

import json
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase, override_settings

from apps.home import views
from apps.home.services import ticket_pesaje as servicio


@override_settings(TIME_ZONE='America/Santiago', USE_TZ=True)
class TicketEntradaServicioTests(SimpleTestCase):
    def setUp(self):
        self.base = self.enterContext(TemporaryDirectory())
        self.factory = RequestFactory()
        self.usuario = SimpleNamespace(id=7, username='romana')
        self.citacion = SimpleNamespace(
            id=39728, EP_NID_id=1, EP_NID=SimpleNamespace(id=1),
            CI_CTIPO='DESPACHO', SC_NID_id=10,
            SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_SERVICIO'),
            CI_FFECHAINICIO=datetime.fromisoformat('2026-12-07T19:52:55.438307+00:00'),
            ETAPA_ACTUAL=SimpleNamespace(id=20),
        )
        self.log = SimpleNamespace(
            LOG_FFECHAREGISTRO=datetime.fromisoformat('2026-12-07T19:52:55.437175+00:00'),
        )
        self.camion = SimpleNamespace(
            CPA_FFECHALLEGADA=datetime.fromisoformat('2026-12-07T19:52:55.305108+00:00'),
        )
        self.dato = None
        self.nombre_ent = 'COM_ENT_TPTZ90_26_12_07_15_57.pdf'
        self.textos = {}
        for tipo, hora, folio, entrada in (
            ('ENT', '09_29', '355199', '09:29'),
            ('ENT', '15_57', '355258', '15:57'),
            ('SAL', '09_40', '355199', '09:29'),
            ('SAL', '16_30', '355258', '15:57'),
            ('SAL', '16_30_conflicto_abc', '355258', '15:57'),
        ):
            nombre = f'COM_{tipo}_TPTZ90_26_12_07_{hora}.pdf'
            texto = (f'Folio Nro\nPatente Camion\n{folio}\nTPTZ90\n'
                     f'07-12-2026 {entrada} 12.690 PJE/AUTO\n')
            if tipo == 'SAL':
                texto += f'07-12-2026 {hora[:5].replace("_", ":")} 14.250 PJE/AUTO\n'
            self.textos[nombre] = texto
            (Path(self.base) / nombre).write_bytes(b'%PDF-controlled-test')

        def lector(archivo):
            texto = self.textos[Path(archivo.name).name]
            return SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: texto)])

        self.enterContext(patch.object(servicio, 'PdfReader', side_effect=lector))
        self.enterContext(patch.object(views, 'PdfReader', side_effect=lector))
        self.enterContext(patch.object(views, 'TICKET_PESAJE_SHARED_PATH', self.base))
        self.enterContext(patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', self.base))
        self.enterContext(patch.object(views.timezone, 'now', return_value=datetime.fromisoformat('2026-12-07T20:00:00+00:00')))
        self.logs = self.enterContext(patch.object(views.SYSLOGGER.objects, 'filter'))
        self.logs.return_value.order_by.return_value.first.return_value = self.log
        self.enterContext(patch.object(views, '_camion_patio_asociado_citacion', return_value=self.camion))
        self.enterContext(patch.object(views, '_dato_ticket_pesaje', side_effect=lambda *args: self.dato))
        self.enterContext(patch.object(views, 'obtener_patente_operacional_vigente', return_value='TPTZ90'))
        self.enterContext(patch.object(views, 'obtener_valores_ingreso_camion', return_value={}))
        self.enterContext(patch.object(views, 'resolver_numero_guia_operacion', return_value=''))
        self.enterContext(patch.object(views, '_citacion_que_ya_usa_ticket', return_value=None))
        self.enterContext(patch.object(views, '_nombres_ticket_reemplazados', return_value=[]))
        self.enterContext(patch.object(views, '_es_pesaje_entrada_objetivo', return_value=True))
        self.enterContext(patch.object(views, '_validar_operacion_planta_ticket_request', return_value=(self.citacion, 'ENT', None)))

    def request(self, metodo='get', **extra):
        datos = {'citacion_id': '39728', 'paso_nombre': 'Pesaje Entrada', **extra}
        request = getattr(self.factory, metodo)('/ticket/', datos)
        request.user = self.usuario
        return request

    def guardar(self, candidato, **cambios):
        carpeta = Path(self.base) / 'citacion_39728'
        carpeta.mkdir(exist_ok=True)
        ruta = carpeta / candidato.nombre
        ruta.write_bytes(b'%PDF-controlled-frozen')
        metadata = {
            'citacion_id': 39728, 'tipo_ticket': candidato.tipo,
            'paso_operacion': 'Pesaje Entrada', 'patente': 'TPTZ90',
            'patente_pdf': candidato.patente_pdf, 'folio': candidato.folio,
            'peso_neto': 12690, 'nombre_archivo_pdf': candidato.nombre,
            'ruta_real_pdf': str(ruta), 'fecha_hora_ticket': candidato.timestamp.isoformat(),
            'timestamp_origen': candidato.timestamp_origen, **cambios,
        }
        self.dato = SimpleNamespace(id=1, DO_CVALOR=json.dumps(metadata), DO_NPESO=12690)
        return metadata

    def test_39728_rechaza_ent_real_antes_del_registro_en_get_post_y_cierre(self):
        resultado = views._seleccionar_ticket_operacional(self.citacion, 'ENT', 'TPTZ90')
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.ultimo_disponible.nombre, self.nombre_ent)
        self.assertEqual(resultado.ultimo_disponible.timestamp, datetime(2026, 12, 7, 15, 57))
        self.assertEqual(resultado.ultimo_disponible.folio, '355258')
        self.assertTrue(all(d.motivo == 'ANTERIOR_A_OPERACION' for d in resultado.descartes))
        with patch.object(views, '_congelar_ticket_pesaje_citacion') as copiar, \
             patch.object(views.DATO_OPERACION.objects, 'update_or_create') as persistir:
            for metodo in ('get', 'post'):
                response = views.ajax_operacion_planta_obtener_ticket_pesaje(self.request(metodo, accion='confirmar'))
                self.assertEqual(response.status_code, 404, response.content)
                msg = json.loads(response.content)['msg']
                self.assertIn('PDF encontrado: ' + self.nombre_ent, msg)
                self.assertIn('2026-12-07 15:57:00-03:00', msg)
                self.assertIn('2026-12-07 16:52:55.437175-03:00', msg)
                self.assertIn('autorización de ingreso a planta', msg)
                self.assertNotIn('8 horas', msg)
            copiar.assert_not_called()
            persistir.assert_not_called()
        self.guardar(resultado.ultimo_disponible)
        self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Entrada'))
        self.assertEqual(views._mensaje_ticket_pesaje_no_valido(self.citacion, 'Pesaje Entrada'), msg)
        request = self.factory.post('/finalizar/', {'paso': 'Pesaje Entrada'})
        request.user = self.usuario
        with patch.object(views, 'Verificar_empresa', return_value=1), \
             patch.object(views, 'usuario_puede_acceder_operacion_planta_empresa', return_value=True), \
             patch.object(views.CITACION.objects, 'select_related') as citaciones, \
             patch.object(views, 'citacion_habilitada_operacion', return_value=True), \
             patch.object(views, 'operacion_planta_esta_terminada', return_value=False), \
             patch.object(views, 'obtener_pasos_operacion_citacion', return_value=(
                 'DESPACHO_SERVICIO', [('Pesaje Entrada', ['OPERADOR_ROMANA'])],
             )), \
             patch.object(views.OPERACION_PLANTA_LOG.objects, 'filter') as logs, \
             patch.object(views.OPERACION_PLANTA_LOG.objects, 'create') as completar, \
             patch.object(views, 'resolver_estado_operacional_visible', return_value='Pesaje Entrada'), \
             patch.object(views.ds, 'usuario_puede_paso', return_value=True):
            citaciones.return_value.get.return_value = self.citacion
            logs.return_value.values_list.return_value = []
            response = views.OPERACION_PLANTA_GUARDAR_PASO(request, 39728)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(json.loads(response.content)['message'], msg)
        completar.assert_not_called()

    def test_viaje_anterior_misma_patente_sigue_rechazado_sin_fallback_sal(self):
        (Path(self.base) / self.nombre_ent).unlink()
        resultado = views._seleccionar_ticket_operacional(self.citacion, 'ENT', 'TPTZ90')
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.ultimo_disponible.folio, '355199')
        self.assertEqual(resultado.descartes[0].motivo, 'ANTERIOR_A_OPERACION')
        self.guardar(resultado.ultimo_disponible)
        self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Entrada'))
        for ruta in Path(self.base).glob('COM_ENT_*'):
            ruta.unlink()
        resultado = views._seleccionar_ticket_operacional(self.citacion, 'ENT', 'TPTZ90')
        self.assertIsNone(resultado.ultimo_disponible)
        self.assertIsNone(resultado.candidato)

    def test_sal_no_puede_guardarse_como_ent(self):
        candidato = servicio.descubrir_candidatos([self.base], 'TPTZ90', 'SAL')[0]
        self.guardar(candidato)
        self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Entrada'))
        self.assertEqual(servicio.motivo_invalidez(candidato, 'ENT', datetime(2026, 12, 7, 17)), 'TIPO_INVALIDO')

    def test_precision_de_minuto_y_utc_coinciden_en_busqueda_confirmacion_y_cierre(self):
        self.log.LOG_FFECHAREGISTRO = datetime.fromisoformat('2026-12-07T18:57:55.437175+00:00')
        response = views.ajax_operacion_planta_obtener_ticket_pesaje(self.request())
        self.assertEqual(response.status_code, 200, response.content)
        preview = json.loads(response.content)
        self.assertEqual(preview['nombre_archivo_pdf'], self.nombre_ent)
        self.assertFalse(preview['guardado'])
        self.assertTrue(preview['requiere_confirmacion'])
        ruta = Path(self.base) / 'citacion_39728' / self.nombre_ent
        ruta.parent.mkdir()
        ruta.write_bytes(b'%PDF-controlled-frozen')

        def persistir(**kwargs):
            self.dato = SimpleNamespace(id=1, **kwargs['defaults'])
            return self.dato, True

        with patch.object(views.transaction, 'atomic', side_effect=lambda: nullcontext()), \
             patch.object(views, '_bloquear_confirmacion_ticket_pesaje'), \
             patch.object(views, '_congelar_ticket_pesaje_citacion', return_value=str(ruta)), \
             patch.object(views, '_obtener_campo_ticket_pesaje', return_value=SimpleNamespace(id=9)), \
             patch.object(views.DATO_OPERACION.objects, 'update_or_create', side_effect=persistir), \
             patch.object(views, 'registrar_log_camion_no_planificado'):
            response = views.ajax_operacion_planta_obtener_ticket_pesaje(self.request(
                'post', accion='confirmar', preview_token=preview['preview_token'],
            ))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(json.loads(response.content)['guardado'])
        self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Entrada'))

    def test_citacion_patente_pdf_y_uso_en_otra_operacion_se_conservan(self):
        candidato = servicio.descubrir_candidatos([self.base], 'TPTZ90', 'ENT')[0]
        self.log.LOG_FFECHAREGISTRO = datetime.fromisoformat('2026-12-07T18:56:00+00:00')
        for cambios in ({'citacion_id': 99}, {'patente': 'OTRA99'}, {'patente_pdf': 'OTRA99'}):
            with self.subTest(cambios=cambios):
                self.guardar(candidato, **cambios)
                self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Entrada'))
        self.guardar(candidato)
        with patch.object(views, '_citacion_que_ya_usa_ticket', return_value=99):
            self.assertIsNone(views._seleccionar_ticket_operacional(self.citacion, 'ENT', 'TPTZ90').candidato)
            self.assertFalse(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Entrada'))

    def test_referencia_conserva_evento_y_origen_en_ambos_servicios(self):
        for tipo, secuencia in (('DESPACHO', 'DESPACHO_SERVICIO'), ('RECEPCION', 'RECEPCION_SERVICIO')):
            with self.subTest(secuencia=secuencia):
                self.citacion.CI_CTIPO = tipo
                self.citacion.SC_NID.SE_CCODIGO = secuencia
                self.assertEqual(views._hito_ingreso_ticket_entrada(self.citacion), (
                    self.log.LOG_FFECHAREGISTRO, 'SYSLOGGER.AUTORIZA_INGRESO_PLANTA',
                ))
                self.assertEqual(views._referencia_operacional_ticket_entrada(self.citacion), self.log.LOG_FFECHAREGISTRO)
        self.logs.return_value.order_by.return_value.first.return_value = None
        self.assertEqual(views._hito_ingreso_ticket_entrada(self.citacion), (
            self.camion.CPA_FFECHALLEGADA, 'CAMION_PATIO.CPA_FFECHALLEGADA',
        ))
        self.camion.CPA_FFECHALLEGADA = None
        self.assertEqual(views._hito_ingreso_ticket_entrada(self.citacion), (
            self.citacion.CI_FFECHAINICIO, 'CITACION.CI_FFECHAINICIO',
        ))

    def test_pdf_existente_rechazado_se_muestra_con_la_causa_correcta(self):
        candidato = servicio.descubrir_candidatos([self.base], 'TPTZ90', 'ENT')[0]
        self.guardar(candidato)
        payload = views._payload_ticket_pesaje_guardado(self.citacion, 'Pesaje Entrada')
        self.assertTrue(payload['historico_bloqueado'])
        self.assertIn('Rechazado por fecha', payload['rechazo_validacion'])
        contenido = (Path(views.__file__).resolve().parents[1] / 'templates/home/CITACION/operacion_planta.html').read_text(encoding='utf-8')
        inicio = contenido.index('<div class="operacion-ticket-actions">')
        fin = contenido.index('<div class="operacion-ticket-info', inicio)
        html = Template(contenido[inicio:fin]).render(Context({'paso': {
            'tipo_ticket_pesaje': 'ENT', 'ticket_pesaje': payload,
        }}))
        self.assertIn('Rechazado por fecha', html)
        self.assertNotIn('PDF del ticket asociado no está disponible', html)
        self.assertNotIn('fuera de la ventana operacional de 8 horas', html)
        Path(json.loads(self.dato.DO_CVALOR)['ruta_real_pdf']).unlink()
        self.assertIn('no existe o no está disponible', views._mensaje_ticket_pesaje_no_valido(self.citacion, 'Pesaje Entrada'))

    def test_recepcion_servicio_actual_no_incorpora_pesajes(self):
        for empresa in (1, 2):
            self.assertNotIn('Pesaje Entrada', [paso for paso, _ in views.rs.pasos_operacion(empresa)])
