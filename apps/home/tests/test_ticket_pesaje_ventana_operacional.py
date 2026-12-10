"""Regresiones de antigüedad, ciclo y confirmación; sin acceso a base de datos."""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.template import Context, Template
from django.test import SimpleTestCase, override_settings

from apps.home import views
from apps.home.services import ticket_pesaje as servicio


def ticket(fecha, tipo='SAL', patente='JHBS20', folio='354758'):
    nombre = f'COM_{tipo}_{patente}_{fecha:%y_%m_%d_%H_%M}.pdf'
    return servicio.TicketCandidato(
        ruta=nombre, nombre=nombre, tipo=tipo, patente=patente,
        timestamp=fecha, timestamp_nombre=fecha,
        timestamp_origen='PDF', mtime=0, folio=folio,
    )


@override_settings(TIME_ZONE='America/Santiago', USE_TZ=True)
class VentanaOperacionalTicketTests(SimpleTestCase):
    ahora = datetime(2026, 11, 30, 20, 41)
    entrada = datetime(2026, 11, 30, 11, 35)
    salida = datetime(2026, 11, 30, 19, 42)

    def seleccionar(self, candidatos, tipo='SAL', **kwargs):
        contexto = dict(ahora=self.ahora, patente='JHBS20')
        if tipo == 'SAL':
            contexto.update(timestamp_entrada=self.entrada, folio_entrada='354758')
        else:
            contexto['referencia_entrada'] = self.entrada
        contexto.update(kwargs)
        return servicio.seleccionar_candidato(candidatos, tipo, **contexto)

    def test_incidente_39443_acepta_sal_de_59_minutos_con_permanencia_8h7(self):
        candidato = ticket(self.salida)
        self.assertEqual(self.seleccionar([candidato]).candidato, candidato)
        self.assertEqual(servicio.antiguedad(self.salida, self.ahora), timedelta(minutes=59))

    def test_permanencia_de_24_horas_acepta_salida_reciente(self):
        candidato = ticket(self.salida)
        resultado = self.seleccionar([candidato], timestamp_entrada=self.salida - timedelta(hours=24))
        self.assertEqual(resultado.candidato, candidato)

    def test_antiguedad_inclusiva_de_ocho_horas_y_rechazo_por_un_segundo(self):
        for edad, esperado in ((timedelta(hours=8), True),
                               (timedelta(hours=8, seconds=1), False)):
            with self.subTest(edad=edad):
                resultado = self.seleccionar([ticket(self.ahora - edad)])
                self.assertEqual(resultado.candidato is not None, esperado)
                if not esperado:
                    self.assertEqual(resultado.descartes[0].motivo, 'FUERA_VENTANA_8H')

    def test_sal_anterior_o_igual_al_ent_rechazada(self):
        for fecha in (self.entrada - timedelta(minutes=1), self.entrada):
            with self.subTest(fecha=fecha):
                resultado = self.seleccionar([ticket(fecha)])
                self.assertIsNone(resultado.candidato)
                self.assertEqual(resultado.descartes[0].motivo, 'ANTERIOR_AL_ENT')

    def test_ticket_asociado_a_otra_citacion_rechazado(self):
        resultado = self.seleccionar([ticket(self.salida)], buscar_uso=lambda _: 39440)
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.descartes[0].motivo, 'YA_ASOCIADO_OTRA_CITACION')
        self.assertEqual(resultado.descartes[0].citacion_asociada, 39440)

    def test_patente_de_nombre_o_pdf_incorrecta_rechazada(self):
        for candidato in (ticket(self.salida, patente='OTRA99'),
                          replace(ticket(self.salida), patente_pdf='OTRA99')):
            with self.subTest(candidato=candidato):
                resultado = self.seleccionar([candidato])
                self.assertIsNone(resultado.candidato)
                self.assertEqual(resultado.descartes[0].motivo, 'PATENTE_NO_COINCIDE')

    def test_folio_distinto_o_ausente_no_pertenece_al_ciclo_ent(self):
        for folio, motivo in (('354759', 'FOLIO_NO_COINCIDE'), ('', 'SIN_FOLIO_CICLO')):
            with self.subTest(folio=folio):
                resultado = self.seleccionar([ticket(self.salida, folio=folio)])
                self.assertIsNone(resultado.candidato)
                self.assertEqual(resultado.descartes[0].motivo, motivo)

    def test_sin_ent_no_hay_fallback(self):
        resultado = self.seleccionar([ticket(self.salida)], timestamp_entrada=None)
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.descartes[0].motivo, 'SIN_TICKET_ENTRADA')

    def test_fecha_futura_rechazada_tanto_ent_como_sal(self):
        for tipo in ('ENT', 'SAL'):
            with self.subTest(tipo=tipo):
                resultado = self.seleccionar([ticket(self.ahora + timedelta(seconds=1), tipo)], tipo)
                self.assertIsNone(resultado.candidato)
                self.assertEqual(resultado.descartes[0].motivo, 'FECHA_FUTURA')

    def test_ordena_candidatos_y_selecciona_el_valido_mas_reciente(self):
        antiguo = ticket(self.ahora - timedelta(hours=2))
        ultimo = ticket(self.salida)
        usado = ticket(self.ahora - timedelta(minutes=20))
        otro_ciclo = ticket(self.ahora - timedelta(minutes=10), folio='999999')
        futuro = ticket(self.ahora + timedelta(minutes=1))
        resultado = self.seleccionar([antiguo, futuro, ultimo, usado, otro_ciclo],
                                     buscar_uso=lambda c: 99 if c == usado else None)
        self.assertEqual(resultado.candidato, ultimo)
        self.assertEqual([d.motivo for d in resultado.descartes],
                         ['FECHA_FUTURA', 'FOLIO_NO_COINCIDE', 'YA_ASOCIADO_OTRA_CITACION'])

    def test_no_usa_futuros_o_historicos_como_fallback_incluso_con_qa(self):
        for qa in (False, True):
            with self.subTest(qa=qa), override_settings(QA_PESAJE=qa):
                resultado = self.seleccionar([
                    ticket(self.ahora + timedelta(minutes=1)),
                    ticket(self.ahora - timedelta(hours=9)),
                ], timestamp_entrada=self.entrada - timedelta(days=1))
                self.assertIsNone(resultado.candidato)

    def test_ent_reciente_de_operacion_actual_aceptado(self):
        candidato = ticket(self.ahora - timedelta(minutes=10), 'ENT')
        self.assertEqual(self.seleccionar([candidato], 'ENT',
                         referencia_entrada=self.ahora - timedelta(minutes=20)).candidato, candidato)

    def test_ent_con_referencia_antigua_no_elude_antiguedad_actual(self):
        candidato = ticket(self.entrada, 'ENT')
        resultado = self.seleccionar([candidato], 'ENT')
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.descartes[0].motivo, 'FUERA_VENTANA_8H')

    def test_ent_de_operacion_anterior_incluso_dentro_de_ocho_horas(self):
        resultado = self.seleccionar([ticket(self.ahora - timedelta(hours=1), 'ENT')], 'ENT',
                                     referencia_entrada=self.ahora - timedelta(minutes=20))
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.descartes[0].motivo, 'ANTERIOR_A_OPERACION')

    def test_ent_con_precision_de_minuto_del_mismo_ingreso_se_acepta(self):
        candidato = ticket(datetime(2026, 11, 30, 20, 40), 'ENT')
        self.assertEqual(self.seleccionar([candidato], 'ENT',
                         referencia_entrada=datetime(2026, 11, 30, 20, 40, 59)).candidato, candidato)

    def test_ent_sin_referencia_no_recupera_un_ticket_de_otro_ingreso(self):
        resultado = self.seleccionar([ticket(self.salida, 'ENT')], 'ENT', referencia_entrada=None)
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.descartes[0].motivo, 'SIN_REFERENCIA_OPERACIONAL')

    def test_ahora_por_defecto_usa_reloj_del_sistema(self):
        with patch.object(servicio.timezone, 'now', return_value=self.ahora) as reloj:
            resultado = servicio.seleccionar_candidato([ticket(self.salida)], 'SAL',
                                                       timestamp_entrada=self.entrada)
        self.assertIsNotNone(resultado.candidato)
        reloj.assert_called_once()

    def test_timestamps_locales_y_utc_identifican_el_mismo_instante(self):
        ahora_utc = datetime(2026, 11, 30, 23, 41, tzinfo=dt_timezone.utc)
        entrada_utc = datetime(2026, 11, 30, 14, 35, tzinfo=dt_timezone.utc)
        resultado = self.seleccionar([ticket(self.salida)], ahora=ahora_utc, timestamp_entrada=entrada_utc)
        self.assertIsNotNone(resultado.candidato)
        self.assertEqual(servicio.antiguedad(self.salida, ahora_utc), timedelta(minutes=59))

    def test_antiguedad_cruza_medianoche(self):
        candidato = ticket(datetime(2026, 11, 30, 23, 50))
        self.assertIsNotNone(self.seleccionar([candidato], ahora=datetime(2026, 12, 1, 0, 10)).candidato)

    def test_zona_de_planta_no_depende_de_zona_activa_del_usuario(self):
        with views.timezone.override('Asia/Tokyo'):
            self.assertIsNotNone(self.seleccionar([ticket(self.salida)],
                                 ahora=datetime(2026, 11, 30, 23, 41, tzinfo=dt_timezone.utc)).candidato)

    def test_cambio_dst_se_mide_en_horas_reales(self):
        zona = ZoneInfo('America/Santiago')
        candidato = ticket(datetime(2026, 4, 4, 20, 30))
        contexto = dict(timestamp_entrada=datetime(2026, 4, 3, 12),
                        ahora=datetime(2026, 4, 5, 3, 30, tzinfo=zona))
        self.assertIsNotNone(self.seleccionar([candidato], **contexto).candidato)
        contexto['ahora'] += timedelta(seconds=1)
        self.assertEqual(self.seleccionar([candidato], **contexto).descartes[0].motivo, 'FUERA_VENTANA_8H')

    def test_horas_locales_ambiguas_o_inexistentes_sin_offset_se_rechazan(self):
        for fecha in (datetime(2026, 4, 4, 23, 30), datetime(2026, 9, 6, 0, 30)):
            with self.subTest(fecha=fecha):
                self.assertIsNone(servicio.instante_ticket(fecha))
                self.assertEqual(self.seleccionar([ticket(fecha)]).descartes[0].motivo, 'FECHA_INVALIDA')

    def test_hora_ambigua_con_offset_explicito_es_valida(self):
        fecha = datetime.fromisoformat('2026-04-04T23:30:00-03:00')
        resultado = self.seleccionar([ticket(fecha)], timestamp_entrada=datetime(2026, 4, 4, 12),
                                     ahora=datetime.fromisoformat('2026-04-05T00:30:00-04:00'))
        self.assertIsNotNone(resultado.candidato)

    def test_hora_inexistente_con_zona_santiago_se_rechaza(self):
        fecha = datetime(2026, 9, 6, 0, 30, tzinfo=ZoneInfo('America/Santiago'))
        self.assertIsNone(servicio.instante_ticket(fecha))


class DescubrimientoTicketVentanaTests(SimpleTestCase):
    @override_settings(TIME_ZONE='America/Santiago', USE_TZ=True)
    def test_sal_reemitido_reciente_del_mismo_ciclo_selecciona_version_corregida(self):
        pesaje = datetime(2026, 12, 3, 18, 24)
        entrada = datetime(2026, 12, 3, 16, 36)
        base_nombre = 'COM_SAL_DDSC91_26_12_03_18_24.pdf'
        nuevo_nombre = 'COM_SAL_DDSC91_26_12_03_18_24_conflicto_abc.pdf'
        cuerpo = ('Folio Nro\nPatente Camion\n355045\nDDSC91\n'
                  '03-12-2026 16:36 14.470 PJE/AUTO\n'
                  '03-12-2026 18:24 41.260 PJE/AUTO\n')
        def lector(archivo):
            texto = cuerpo + ('04-12-2026 8:49:\n03' if 'conflicto' in archivo.name
                              else '03-12-2026 18:24\n:22')
            return SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: texto)])
        with TemporaryDirectory() as base, patch.object(servicio, 'PdfReader', side_effect=lector):
            for nombre in (base_nombre, nuevo_nombre):
                (Path(base) / nombre).write_bytes(b'%PDF-1.4')
            candidatos = servicio.descubrir_candidatos([base], 'DDSC91', 'SAL')
            self.assertEqual(servicio.timestamp_real_ticket(candidatos[0].ruta, 'SAL', pesaje)[0], pesaje)
        self.assertEqual(candidatos[0].nombre, nuevo_nombre)
        self.assertEqual(candidatos[0].timestamp, pesaje)
        self.assertEqual(candidatos[0].fecha_emision, datetime(2026, 12, 4, 8, 49, 3))
        resultado = servicio.seleccionar_candidato(candidatos, 'SAL',
            timestamp_entrada=entrada, folio_entrada='355045', patente='DDSC91',
            ahora=datetime(2026, 12, 4, 9))
        self.assertEqual(resultado.candidato.nombre, nuevo_nombre)
        self.assertEqual(resultado.descartes, ())
        self.assertEqual(servicio.seleccionar_candidato([candidatos[0]], 'SAL',
            timestamp_entrada=entrada, folio_entrada='355045', patente='DDSC91',
            ahora=datetime(2026, 12, 4, 9), buscar_uso=lambda _: 123).descartes[0].motivo,
            'YA_ASOCIADO_OTRA_CITACION')
        self.assertEqual(servicio.seleccionar_candidato([candidatos[0]], 'SAL',
            timestamp_entrada=entrada, folio_entrada='355045', patente='DDSC91',
            ahora=datetime(2026, 12, 4, 16, 49, 4)).descartes[0].motivo,
            'FUERA_VENTANA_8H')
        guardado = views._candidato_ticket_metadata({
            'nombre_archivo_pdf': nuevo_nombre, 'ruta_real_pdf': nuevo_nombre,
            'tipo_ticket': 'SAL', 'patente': 'DDSC91', 'patente_pdf': 'DDSC91',
            'folio': '355045', 'fecha_hora_ticket': pesaje.isoformat(),
            'fecha_emision': candidatos[0].fecha_emision.isoformat(),
            'timestamp_origen': 'PDF',
        })
        self.assertEqual(servicio.seleccionar_candidato([guardado], 'SAL',
            timestamp_entrada=entrada, folio_entrada='355045', patente='DDSC91',
            ahora=datetime(2026, 12, 4, 9)).candidato, guardado)
        self.assertIsNone(views._fecha_ticket_desde_nombre(nuevo_nombre))
        self.assertEqual(servicio.seleccionar_candidato(
            [replace(guardado, timestamp_nombre=None)], 'SAL',
            timestamp_entrada=entrada, folio_entrada='355045', patente='DDSC91',
            ahora=datetime(2026, 12, 4, 9),
        ).descartes[0].motivo, 'FUERA_VENTANA_8H')

        for cambios in ({'folio': 'otro'}, {'patente_pdf': 'OTRA99'},
                        {'fecha_emision': datetime(2026, 12, 3, 18, 24)},
                        {'timestamp_origen': 'NOMBRE_ARCHIVO'},
                        {'nombre': base_nombre}):
            with self.subTest(cambios=cambios):
                alterado = replace(candidatos[0], **cambios)
                self.assertIsNone(servicio.seleccionar_candidato([alterado], 'SAL',
                    timestamp_entrada=entrada, folio_entrada='355045', patente='DDSC91',
                    ahora=datetime(2026, 12, 4, 9)).candidato)

    def test_nombres_de_dos_y_cuatro_digitos_segundos_y_conflictos(self):
        nombres = (
            'COM_SAL_JHBS20_26_11_30_19_42.pdf',
            'COM_SAL_JHBS20_2026_11_30_19_42.pdf',
            'COM_SAL_JHBS20_26_11_30_19_42_35.pdf',
            'COM_SAL_JHBS20_2026_11_30_19_42_conflicto_abc.pdf',
            'COM_SAL_JHBS20_26_11_30_19_42_20261130_194235_conflicto_abc.pdf',
        )
        for nombre in nombres:
            with self.subTest(nombre=nombre):
                fecha = servicio.timestamp_desde_nombre(nombre)
                self.assertEqual(fecha.replace(second=0), datetime(2026, 11, 30, 19, 42))

    def test_fechas_invalidas_no_se_descubren(self):
        for nombre in ('COM_SAL_JHBS20_26_02_30_19_42.pdf', 'COM_SAL_JHBS20_26_11_30_25_42.pdf',
                       'COM_SAL_JHBS20_0000_11_30_19_42.pdf'):
            with self.subTest(nombre=nombre):
                self.assertIsNone(servicio.timestamp_desde_nombre(nombre))

    def test_anio_de_cuatro_digitos_no_se_reinterpreta_como_anio_de_dos(self):
        self.assertEqual(servicio.timestamp_desde_nombre('COM_ENT_JHBS20_0026_11_30_19_42.pdf').year, 26)

    def test_fecha_real_del_pdf_prevalece_sobre_nombre_y_mtime(self):
        texto = ('Folio Nro\nPatente Camion\nRut Chofer\n354758\nJHBS20\n'
                 '30-11-2026 11:35 44.470 PJE/AUTO\n30-11-2026 19:42 18.700 PJE/AUTO')
        lector = SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: texto)])
        with TemporaryDirectory() as base, patch.object(servicio, 'PdfReader', return_value=lector):
            ruta = Path(base) / 'COM_SAL_JHBS20_26_11_30_20_41.pdf'
            ruta.write_bytes(b'%PDF-1.4')
            candidatos = servicio.descubrir_candidatos([base], 'JHBS20', 'SAL')
        self.assertEqual(candidatos[0].timestamp, datetime(2026, 11, 30, 19, 42))
        self.assertEqual(candidatos[0].folio, '354758')
        self.assertEqual(candidatos[0].patente_pdf, 'JHBS20')
        self.assertEqual(candidatos[0].timestamp_origen, 'PDF')

    def test_pdf_historico_con_nombre_reciente_se_rechaza(self):
        texto = 'Folio Nro: 354758\nPatente JHBS20\n29-11-2026 19:42 18.700 PJE/AUTO'
        lector = SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: texto)])
        with TemporaryDirectory() as base, patch.object(servicio, 'PdfReader', return_value=lector):
            (Path(base) / 'COM_SAL_JHBS20_26_11_30_19_42.pdf').write_bytes(b'%PDF-1.4')
            candidatos = servicio.descubrir_candidatos([base], 'JHBS20', 'SAL')
            resultado = servicio.seleccionar_candidato(candidatos, 'SAL',
                timestamp_entrada=datetime(2026, 11, 29, 12), ahora=datetime(2026, 11, 30, 20, 41))
        self.assertIsNone(resultado.candidato)
        self.assertEqual(resultado.descartes[0].motivo, 'FUERA_VENTANA_8H')

    def test_fecha_invalida_en_pdf_no_utiliza_el_nombre_como_fallback(self):
        texto = 'Folio Nro: 354758\nPatente JHBS20\n31-11-2026 19:42 18.700 PJE/AUTO'
        lector = SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: texto)])
        with TemporaryDirectory() as base, patch.object(servicio, 'PdfReader', return_value=lector):
            (Path(base) / 'COM_SAL_JHBS20_26_11_30_19_42.pdf').write_bytes(b'%PDF-1.4')
            self.assertEqual(servicio.descubrir_candidatos([base], 'JHBS20', 'SAL'), [])


class TicketGuardadoVentanaTests(SimpleTestCase):
    def setUp(self):
        self.base = TemporaryDirectory()
        self.addCleanup(self.base.cleanup)
        self.citacion = SimpleNamespace(id=39443, EP_NID_id=1)
        self.entrada = {'folio': '354758', 'tipo_ticket': 'ENT', 'paso_operacion': 'Pesaje Entrada',
                        'citacion_id': 39443, 'patente': 'JHBS20', 'fecha_hora_ticket': '2026-11-30T11:35:00'}
        ruta = Path(self.base.name) / 'citacion_39443' / 'COM_SAL_JHBS20_26_11_30_19_42.pdf'
        ruta.parent.mkdir()
        ruta.write_bytes(b'%PDF-1.4')
        ruta_entrada = ruta.parent / 'COM_ENT_JHBS20_26_11_30_11_35.pdf'
        ruta_entrada.write_bytes(b'%PDF-1.4')
        self.entrada.update(peso_neto=44470, ruta_real_pdf=str(ruta_entrada), nombre_archivo_pdf=ruta_entrada.name)
        self.salida = {**self.entrada, 'tipo_ticket': 'SAL', 'paso_operacion': 'Pesaje Salida',
                       'fecha_hora_ticket': '2026-11-30T19:42:00', 'peso_neto': 25770,
                       'ruta_real_pdf': str(ruta), 'nombre_archivo_pdf': ruta.name}
        self.ahora = datetime(2026, 11, 30, 20, 41, tzinfo=ZoneInfo('America/Santiago'))

    def validar(self, usada=None, paso='Pesaje Salida', validar_en_cierre=False, cierre=None):
        def dato(_citacion, paso):
            return SimpleNamespace(DO_CVALOR=json.dumps(self.entrada if paso == 'Pesaje Entrada' else self.salida))
        with patch.object(views, '_dato_ticket_pesaje', side_effect=dato), \
             patch.object(views, 'TICKET_PESAJE_LOCAL_PATH', self.base.name), \
             patch.object(views, 'obtener_patente_operacional_vigente', return_value='JHBS20'), \
             patch.object(views.timezone, 'now', return_value=self.ahora), \
             patch.object(views, '_citacion_que_ya_usa_ticket', return_value=usada), \
             patch.object(views, '_es_pesaje_entrada_objetivo', return_value=paso == 'Pesaje Entrada'), \
             patch.object(views, '_referencia_operacional_ticket_entrada', return_value=datetime(2026, 11, 30, 11, 34)), \
             patch.object(views.OPERACION_PLANTA_LOG.objects, 'filter') as logs:
            logs.return_value.order_by.return_value.first.return_value = (
                SimpleNamespace(OPL_FFECHAREGISTRO=cierre) if cierre else None
            )
            return views._ticket_pesaje_obligatorio_guardado(
                self.citacion, paso, validar_en_cierre=validar_en_cierre,
            )

    def test_sal_guardado_del_incidente_puede_finalizar(self):
        self.assertTrue(self.validar())

    def test_mop_puede_validar_sal_reemitido_congelado_con_sufijo_conflicto(self):
        self.entrada['fecha_hora_ticket'] = '2026-12-03T16:36:00'
        self.salida.update({
            'nombre_archivo_pdf': 'COM_SAL_JHBS20_26_12_03_18_24_conflicto_abc.pdf',
            'fecha_hora_ticket': '2026-12-03T18:24:00',
            'fecha_emision': '2026-12-04T08:49:03',
            'timestamp_origen': 'PDF',
            'patente_pdf': 'JHBS20',
        })
        self.ahora = datetime(2026, 12, 4, 11, 32, tzinfo=ZoneInfo('America/Santiago'))
        self.assertTrue(self.validar())
        with patch.object(servicio, 'timestamp_desde_nombre', return_value=None):
            self.assertFalse(self.validar())

    def test_ent_guardado_de_24_horas_no_invalida_sal_reciente(self):
        self.entrada['fecha_hora_ticket'] = '2026-11-29T19:42:00'
        self.assertTrue(self.validar())

    def test_ent_pendiente_vencido_no_puede_finalizar(self):
        self.assertFalse(self.validar(paso='Pesaje Entrada'))

    def test_ent_guardado_reciente_puede_finalizar(self):
        self.ahora = datetime(2026, 11, 30, 12, tzinfo=ZoneInfo('America/Santiago'))
        self.assertTrue(self.validar(paso='Pesaje Entrada'))

    def test_ent_completado_conserva_validez_como_evidencia_sin_limitar_permanencia(self):
        self.assertTrue(self.validar(paso='Pesaje Entrada', validar_en_cierre=True,
                                    cierre=datetime(2026, 11, 30, 11, 36)))

    def test_evidencia_ent_requiere_cierre_real_con_ticket_valido_en_ese_instante(self):
        for cierre in (None, datetime(2026, 11, 30, 20, 41), datetime(2026, 11, 30, 11, 34),
                       datetime(2026, 11, 30, 20, 42)):
            with self.subTest(cierre=cierre):
                self.assertFalse(self.validar(paso='Pesaje Entrada', validar_en_cierre=True, cierre=cierre))

    def test_sal_guardado_vencido_o_futuro_no_puede_finalizar(self):
        for fecha in ('2026-11-30T12:40:59', '2026-11-30T20:41:01'):
            with self.subTest(fecha=fecha):
                self.salida['fecha_hora_ticket'] = fecha
                self.assertFalse(self.validar())

    def test_sal_guardado_rechaza_patente_citacion_folio_o_uso_incorrectos(self):
        for campo, valor in (('patente', 'OTRA99'), ('citacion_id', 99), ('folio', '999999')):
            with self.subTest(campo=campo):
                anterior = self.salida[campo]
                self.salida[campo] = valor
                self.assertFalse(self.validar())
                self.salida[campo] = anterior
        self.assertFalse(self.validar(usada=99))

    def test_ent_de_otra_operacion_no_se_usa_como_referencia_sal(self):
        self.entrada['citacion_id'] = 99
        self.assertFalse(self.validar())

    def test_metadata_con_fecha_invalida_no_usa_nombre_como_fallback(self):
        for fecha in ('2026-02-30T19:42:00', 'no-es-fecha'):
            with self.subTest(fecha=fecha):
                self.salida['fecha_hora_ticket'] = fecha
                self.assertFalse(self.validar())

    def test_utc_guardado_se_compara_con_hora_local(self):
        self.salida['fecha_hora_ticket'] = '2026-11-30T22:42:00+00:00'
        self.assertTrue(self.validar())

    def test_reutilizacion_por_folio_detecta_nombre_de_conflicto_en_otra_empresa(self):
        dato = SimpleNamespace(CI_NID_id=99, DO_CVALOR=json.dumps(self.salida))
        with patch.object(views.DATO_OPERACION.objects, 'filter') as filtrar:
            filtrar.return_value.filter.return_value.exclude.return_value.select_related.return_value.order_by.return_value = [dato]
            candidato = replace(ticket(datetime(2026, 11, 30, 19, 42)),
                                nombre='COM_SAL_JHBS20_2026_11_30_19_42_conflicto_abc.pdf')
            self.assertEqual(views._citacion_que_ya_usa_ticket(self.citacion, candidato), 99)
        self.assertNotIn('EP_NID_id', filtrar.call_args.kwargs)

    def test_selector_comun_aplica_la_misma_regla_en_todos_los_flujos(self):
        flujos = ('RECEPCION_TERRAMAR', 'DESPACHO_TERRAMAR',
                  'RECEPCION_TERRAMAR_BODEGA_EXTERNA', 'DESPACHO_TERRAMAR_BODEGA_EXTERNA',
                  'RECEPCION_ESTANQUE_SBH', 'EST_SBH_CLIENTE', 'DESPACHO_SERVICIO',
                  'TRANSFERENCIA_SBH', 'OTRO_FLUJO_CON_PESAJE')
        dato = SimpleNamespace(DO_CVALOR=json.dumps(self.entrada))
        candidato = ticket(datetime(2026, 11, 30, 19, 42))
        for flujo in flujos:
            self.citacion.SC_NID = SimpleNamespace(SE_CCODIGO=flujo)
            with self.subTest(flujo=flujo), \
                 patch.object(servicio, 'descubrir_candidatos', return_value=[candidato]), \
                 patch.object(views, '_dato_ticket_pesaje', return_value=dato), \
                 patch.object(views.timezone, 'now', return_value=self.ahora), \
                 patch.object(views, '_citacion_que_ya_usa_ticket', return_value=None):
                self.assertEqual(views._seleccionar_ticket_operacional(
                    self.citacion, 'SAL', 'JHBS20').candidato, candidato)


class AvisoTicketCongeladoTests(SimpleTestCase):
    def test_aviso_solo_se_muestra_con_ticket_guardado_y_finalizable(self):
        ruta = Path(views.__file__).resolve().parents[1] / 'templates/home/CITACION/operacion_planta.html'
        texto = ruta.read_text(encoding='utf-8')
        inicio = texto.index('        {% if paso_pesaje_activo_alt.ticket_pesaje')
        fin = texto.index('        <div class="row">', inicio)
        plantilla = Template(texto[inicio:fin])
        for guardado, bloqueado, visible in ((None, False, False), ({'dato_id': 1}, True, False),
                                             ({'dato_id': 1}, False, True)):
            with self.subTest(guardado=guardado, bloqueado=bloqueado):
                contexto = Context({'citacion': SimpleNamespace(id=39443),
                    'paso_pesaje_activo_alt': {'nombre': 'Pesaje Salida', 'ticket_pesaje': guardado,
                                             'bloqueo_finalizar_ticket_pesaje': bloqueado}})
                self.assertEqual('Ticket congelado detectado' in plantilla.render(contexto), visible)
