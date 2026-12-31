from contextlib import ExitStack
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import fitz
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.home import views as v
from apps.home.models import OPERACION_PLANTA_LOG as Log, PERFIL, PERFIL_USUARIO, USERS_EMPRESA
from apps.home.services import salida_rechazo_sbh as ruta, calidad_service
from apps.home.tests import test_transferencia_sbh_v2 as v2


class SalidaRechazoTests(TestCase):
    request = v2.TransferenciaV2Tests.request

    @classmethod
    def setUpTestData(cls):
        v2.TransferenciaV2Tests.setUpTestData.__func__(cls)
        for rol, codigo in (('romana', 'OPERADOR_ROMANA'), ('guardia', 'GUARDIA_PORTERIA')):
            user = get_user_model().objects.create_user(rol)
            perfil = PERFIL.objects.create(US_NID=cls.ar, PR_CCODIGO=codigo, PR_CNOMBRE=codigo, PR_BHABILITADO=True)
            PERFIL_USUARIO.objects.create(US_NID=user, PR_NID=perfil)
            USERS_EMPRESA.objects.create(US_NID=user, EP_NID=cls.empresa)
            setattr(cls, rol, user)

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.enter = self.stack.enter_context
        self.enter(patch.object(v, 'Verificar_empresa', return_value=2))

        self.enter(patch.object(v, 'get_goods_receipt_draft_update_status', side_effect=AssertionError('Ingreso SAP')))
        self.enter(patch.object(v.sap_tsbh, 'validar_continuacion', side_effect=AssertionError('Traslado SAP')))
        self.enter(patch.object(v.sap_tsbh, 'aprobar_calidad', side_effect=AssertionError('Solicitud SAP')))
        carpeta = self.enter(TemporaryDirectory())
        self.enter(self.settings(MEDIA_ROOT=carpeta))
        self.pdf = Path(carpeta) / 'SAL.pdf'
        with fitz.open() as documento:
            documento.new_page().insert_text((45, 44), 'SAL 123 · ticket de prueba')
            documento.save(str(self.pdf))
        self.enter(patch.object(v, 'TICKET_PESAJE_LOCAL_PATH', carpeta))
        self.enter(patch.object(v, 'obtener_patente_operacional_vigente', return_value='TEST12'))
        entrada = self.pdf.with_name('ENT.pdf')
        with fitz.open() as documento:
            documento.new_page().insert_text((45, 44), 'ENT 122')
            documento.save(str(entrada))
        for tipo, paso, minutos in (('ENT', 'Pesaje Entrada', 20), ('SAL', ruta.PESAJE, 5)):
            archivo = entrada if tipo == 'ENT' else self.pdf
            fecha = v.timezone.localtime() - timedelta(minutes=minutos)
            campo = v._obtener_campo_ticket_pesaje(self.citacion, tipo, self.romana)
            v.DATO_OPERACION.objects.create(
                CI_NID=self.citacion, SC_NID=self.secuencia, EP_NID=self.empresa,
                ET_NID=self.etapas[1], CAMP_NID=campo, US_NID=self.romana, DO_NPESO=21,
                DO_CVALOR=json.dumps({
                    'citacion_id': self.citacion.id, 'tipo_ticket': tipo, 'paso_operacion': paso,
                    'ruta_real_pdf': str(archivo), 'nombre_archivo_pdf': archivo.name,
                    'fecha_hora_ticket': fecha.isoformat(), 'patente': 'TEST12',
                    'peso_neto': 21000, 'folio': str(90000 + minutos),
                }),
            )
        v2.flujo.guardar_dato(self.citacion, self.ar, v2.flujo.CAMPO_GUIA, v2.guia())
        v.SYSLOGGER.objects.create(US_NID=self.ar, EP_NID=self.empresa,
                                   LOG_COPERACION='AUTORIZA_INGRESO_PLANTA', LOG_CADD1=str(self.citacion.pk))
        self.log('Pesaje Entrada')
        self.calidad, _ = calidad_service.asegurar_calidad_iniciada(self.citacion, self.qa)
        self.log(v.PASO_TOMA_MUESTRA)
        self.motivo = 'Fuera de especificación. FFA: 11.2, 13.5 y 13.7'

    def log(self, paso):
        return Log.objects.create(
            CI_NID=self.citacion, EP_NID=self.empresa, PL_NID=self.citacion.PL_NID,
            OPL_CPASO=paso, US_NID=self.qa, OPL_CESTADO=Log.ESTADO_COMPLETADO,
            OPL_CPERFIL_RESPONSABLE='CALIDAD',
        )

    def decidir(self, motivo):
        return v.ajax_operacion_planta_registrar_resultado_calidad(self.request(self.qa, data={
            'resultado_calidad': 'RECHAZADO', 'comentario': motivo,
        }), self.citacion.pk)

    def paso(self, usuario, nombre):
        return v.OPERACION_PLANTA_GUARDAR_PASO(self.request(usuario, data={
            'paso': nombre, 'citacion_id': self.citacion.pk,
        }), self.citacion.pk)

    def timbrar(self, usuario):
        return v.ajax_operacion_planta_timbrar_documentos_terramar(self.request(usuario), self.citacion.pk)

    def autorizar(self, usuario):
        return v.ajax_operacion_planta_autorizar_salida(
            self.request(usuario, data={'accion': 'autorizar_rechazo'}), self.citacion.pk,
        )
    def activo(self):
        self.citacion.refresh_from_db()
        return v.obtener_paso_activo_operacion(self.citacion)[0]

    def ok(self, respuesta):
        self.assertEqual(respuesta.status_code, 200, respuesta.content[:350])
        return json.loads(respuesta.content)

    def rechazar(self):
        self.ok(self.decidir(self.motivo))
        self.assertEqual(self.activo(), ruta.PESAJE)

    def test_transferencia_hasta_porteria(self):
        self.rechazar()
        self.assertEqual(self.paso(self.qa, ruta.PESAJE).status_code, 403)
        self.ok(self.paso(self.romana, ruta.PESAJE))
        self.assertEqual(self.activo(), ruta.DOCUMENTACION)
        self.assertEqual(self.paso(self.guardia, ruta.PORTERIA).status_code, 409)
        self.assertEqual(self.timbrar(self.guardia).status_code, 403)
        ticket = self.ok(self.timbrar(self.ar))
        self.assertEqual(self.activo(), ruta.AUTORIZACION)
        repetido = self.ok(self.timbrar(self.ar))
        self.assertEqual(repetido['generados'], 0)
        self.assertEqual(ticket['codigo_validacion'], repetido['codigo_validacion'])
        self.assertEqual(Log.objects.filter(CI_NID=self.citacion, OPL_CPASO=ruta.DOCUMENTACION).count(), 1)
        with fitz.open(next(self.pdf.parent.rglob('*timbrado.pdf'))) as sal:
            texto = ' '.join(sal[0].get_text().split())
            for esperado in ('CARGA RECHAZADA', self.motivo, self.qa.username, ticket['codigo_validacion']):
                self.assertIn(esperado, texto)
        self.assertEqual(self.paso(self.guardia, ruta.PORTERIA).status_code, 409)
        self.assertEqual(self.autorizar(self.guardia).status_code, 403)
        self.ok(self.autorizar(self.ar))
        self.ok(self.paso(self.guardia, ruta.PORTERIA))
        self.citacion.refresh_from_db()
        self.assertEqual(self.citacion.CI_CESTADO, v.CIT_TERMINADO)

    def test_motivo_y_bloqueo(self):
        self.assertEqual(self.decidir('   ').status_code, 400)
        self.rechazar()
        self.calidad.refresh_from_db()
        self.assertFalse(self.calidad.RCO_BAUTORIZA_SALIDA)
        self.assertEqual(self.calidad.US_NID, self.qa)
        self.assertIsNotNone(self.calidad.RCO_FRESOLUCION_FINAL)
        for paso in (v.PASO_CICLO_DESCARGA, v.PASO_RESULTADO_CALIDAD, v.PASO_AUTORIZAR_SALIDA,
                     ruta.DOCUMENTACION, ruta.PORTERIA):
            self.assertEqual(self.paso(self.guardia, paso).status_code, 409)
        self.assertEqual(v.ajax_operacion_planta_finalizar_ciclo_descarga(
            self.request(self.cd), self.citacion.pk).status_code, 409)
        self.pdf.unlink()
        self.assertEqual(self.paso(self.romana, ruta.PESAJE).status_code, 400)
        self.assertEqual(self.activo(), ruta.PESAJE)

    def pantalla(self, usuario):
        from django.contrib.messages.storage.fallback import FallbackStorage
        peticion = self.request(usuario, 'get')
        peticion.session = {}
        peticion._messages = FallbackStorage(peticion)
        response = v.OPERACION_PLANTA_CITACION(peticion, self.citacion.pk)
        self.assertEqual(response.status_code, 200, response.get('Location'))
        return response.content.decode()

    def test_pantallas_de_salida(self):
        self.rechazar()
        html = self.pantalla(self.romana)
        self.assertIn(ruta.PENDIENTE, html)
        self.assertIn('data-etapa-nombre="Ciclo Descarga"', html)
        self.assertIn('Omitida por rechazo de Calidad', html)
        self.ok(self.paso(self.romana, ruta.PESAJE))
        html = self.pantalla(self.ar)
        self.assertIn('Timbrar ticket SAL', html)
        self.assertIn(self.motivo, html)
        timbre = self.ok(self.timbrar(self.ar))
        self.ok(self.autorizar(self.ar))
        html = self.pantalla(self.guardia)
        self.assertIn(timbre['codigo_validacion'], html)
        self.assertIn('Confirmar Salida', html)

    def test_sustitucion_ticket_bloquea_salida(self):
        self.rechazar()
        self.ok(self.paso(self.romana, ruta.PESAJE))
        self.ok(self.timbrar(self.ar))
        self.pdf.write_bytes(self.pdf.read_bytes() + b' cambio')
        self.assertEqual(self.paso(self.guardia, ruta.PORTERIA).status_code, 409)
        self.assertFalse(Log.objects.filter(CI_NID=self.citacion, OPL_CPASO=ruta.PORTERIA).exists())

    def test_post_directo_no_envia_a_sap_ni_inicia_descarga(self):
        self.rechazar()
        with patch('requests.sessions.Session.request', side_effect=AssertionError('Llamada externa')):
            for accion in (
                v.ajax_operacion_planta_iniciar_ciclo_descarga,
                v.ajax_operacion_planta_guardar_preparacion_descarga,
                v.ajax_operacion_planta_autorizar_salida,
                v.ajax_operacion_planta_actualizar_sap_recepcion,
            ):
                with self.subTest(accion=accion.__name__):
                    peticion = self.request(self.ar)
                    peticion._dont_enforce_csrf_checks = True
                    respuesta = accion(peticion, self.citacion.pk)
                    self.assertIn(respuesta.status_code, {403, 409})
            self.assertEqual(self.activo(), ruta.PESAJE)

    def test_post_antes_de_pesar_no_permite_timbrar_ni_confirmar(self):
        self.rechazar()
        self.assertEqual(self.timbrar(self.ar).status_code, 409)
        self.assertEqual(self.paso(self.guardia, ruta.PORTERIA).status_code, 409)
        self.assertFalse(Log.objects.filter(
            CI_NID=self.citacion, OPL_CPASO__in=[ruta.PORTERIA, ruta.DOCUMENTACION],
        ).exists())

    def test_rechazo_persistido_en_recepciones_empresa_dos(self):
        # Simula una decisión ya registrada, incluso en secuencias sin panel de Calidad.
        self.rechazar()
        for codigo in (
            'RECEPCION_ESTANQUE_SBH',
            'RECEPCION_BODEGA_EXTERNA',
            'RECEPCION_TRASVASIJE',
            'RECEPCION_PATIO_LF_CON_CALIDAD',
            'RECEPCION_PATIO_LF_SIN_CALIDAD',
            'RECEPCION_TRANSFERENCIA_SBH',
            'RECEPCION_PROSESA_PISO_1',
            'RECEPCION_PROSESA_PISO_2',
            'RECEPCION_NEW_JERSEY_P1_CON_CALIDAD',
            'RECEPCION_NEW_JERSEY_P1_SIN_CALIDAD',
            'RECEPCION_NEW_JERSEY_P2_OPERACION_INTERNA',
            'RECEPCION_NEW_JERSEY_P3_RETIRO_VACIO',
            'RECEPCION_SERVICIO',
        ):
            with self.subTest(secuencia=codigo), v.transaction.atomic(), ExitStack() as contexto:
                if 'NEW_JERSEY' in codigo:
                    # La planta ya está habilitada al inicio del ensayo. No se recrea el ingreso especial P1/P2/P3.
                    contexto.enter_context(patch.object(v, 'citacion_habilitada_operacion', return_value=True))
                self.secuencia.SE_CCODIGO = codigo
                self.secuencia.SE_CNOMBRE = codigo.replace('_', ' ')
                self.secuencia.save()
                self.citacion.refresh_from_db()
                self.assertEqual(self.activo(), ruta.PESAJE)
                self.assertIn('CARGA RECHAZADA', self.pantalla(self.romana))
                self.ok(self.paso(self.romana, ruta.PESAJE))
                self.assertIn('Timbrar ticket SAL', self.pantalla(self.ar))
                self.ok(self.timbrar(self.ar))
                self.ok(self.autorizar(self.ar))
                self.assertIn('Confirmar Salida', self.pantalla(self.guardia))
                self.assertEqual(self.autorizar(self.ar).status_code, 409)
                self.assertEqual(Log.objects.filter(
                    CI_NID=self.citacion, OPL_CPASO=ruta.AUTORIZACION,
                ).count(), 1)
                self.ok(self.paso(self.guardia, ruta.PORTERIA))
                self.assertTrue(v.operacion_planta_esta_terminada(self.citacion))
                v.transaction.set_rollback(True)
    def test_historica_estanque(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_ESTANQUE_SBH'
        self.secuencia.SE_CNOMBRE = 'Recepción Estanque SBH'
        self.secuencia.save()
        self.citacion.CI_CESTADO = 'RECHAZADO'
        self.citacion.CI_FFECHATERMINO = v.timezone.now()
        self.citacion.save()
        self.calidad.RCO_CESTADO = 'RECHAZADO'
        self.calidad.RCO_BAUTORIZA_SALIDA = True
        self.calidad.RCO_FRESOLUCION_FINAL = v.timezone.now()
        self.calidad.RCO_COBSERVACION = (
            'Rechazado por parámetros fuera de calidad establecida.\n'
            '1 er muestreo FFA: 11.2\n2do muestreo FFA: 13.5\n3er muestreo FFA: 13.7'
        )
        self.calidad.save()
        self.log(v.PASO_ANALISIS_CALIDAD)
        self.log('CALIDAD_SALIDA_AUTORIZADA')
        self.assertEqual(self.activo(), ruta.PESAJE)
        html = self.pantalla(self.romana)
        self.assertIn('3er muestreo FFA: 13.7', html)
        self.assertNotIn('autorizado para salir de planta por rechazo', html)
        self.assertEqual(self.paso(self.guardia, ruta.PORTERIA).status_code, 409)
        self.ok(self.paso(self.romana, ruta.PESAJE))
        self.ok(self.timbrar(self.ar))
        self.ok(self.autorizar(self.ar))
        self.ok(self.paso(self.guardia, ruta.PORTERIA))

    def test_sin_rechazo_conserva_la_ruta(self):
        self.assertEqual(self.activo(), v.PASO_ANALISIS_CALIDAD)
        self.calidad.RCO_CESTADO = 'APROBADO'
        self.calidad.save()
        self.log(v.PASO_ANALISIS_CALIDAD)
        self.assertEqual(self.activo(), v.PASO_RESULTADO_CALIDAD)
        self.assertIn(v.PASO_CICLO_DESCARGA, dict(v.obtener_pasos_operacion_citacion(self.citacion)[1]))
        self.assertNotIn(ruta.DOCUMENTACION, dict(v.obtener_pasos_operacion_citacion(self.citacion)[1]))

    def test_falta_salida_enviada_por_post_o_log_sin_sello(self):
        self.rechazar()
        self.assertEqual(self.timbrar(self.ar).status_code, 409)
        self.ok(self.paso(self.romana, ruta.PESAJE))
        self.log(ruta.DOCUMENTACION)
        self.assertEqual(self.paso(self.guardia, ruta.PORTERIA).status_code, 409)
        self.assertFalse(v.operacion_planta_esta_terminada(self.citacion))

    def test_timbre_corrupto_y_sin_pesaje(self):
        self.rechazar()
        self.ok(self.paso(self.romana, ruta.PESAJE))
        self.ok(self.timbrar(self.ar))
        ticket = next(self.pdf.parent.rglob('*timbrado.pdf'))
        ticket.write_bytes(ticket.read_bytes() + b'alteracion')
        self.assertEqual(self.paso(self.guardia, ruta.PORTERIA).status_code, 409)
        self.ok(self.timbrar(self.ar))
        Log.objects.filter(CI_NID=self.citacion, OPL_CPASO=ruta.PESAJE).delete()
        self.assertEqual(self.paso(self.guardia, ruta.PORTERIA).status_code, 409)
        self.assertEqual(self.activo(), ruta.PESAJE)

    def test_otras_empresas_y_despacho(self):
        self.rechazar()
        for empresa, tipo in [(1, 'RECEPCION'), (2, 'DESPACHO')]:
            c = v.CITACION.objects.get(pk=self.citacion.pk)
            c.EP_NID_id = empresa
            c.CI_CTIPO = tipo
            self.assertIsNone(ruta.resultado(c))

    def leer_adjunto(self, url, usuario):
        from urllib.parse import urlsplit
        from django.urls import resolve
        ruta_http = urlsplit(url)
        destino = resolve(ruta_http.path)
        peticion = self.request(usuario, 'get')
        from django.http import QueryDict
        peticion.GET = QueryDict(ruta_http.query)
        respuesta = destino.func(peticion, **destino.kwargs)
        self.assertEqual(respuesta.status_code, 200, url)
        with respuesta.file_to_stream:
            return b''.join(respuesta.streaming_content)

    def comprobar_consulta(self, usuario, historico=False):
        from html import unescape
        import re

        pagina = self.pantalla(usuario)
        nombres = [nombre for nombre, _ in self.configuracion]
        for nombre in nombres:
            self.assertIn('data-etapa-nombre="' + nombre + '"', pagina)
        barra = pagina.split('id="operacion-tabs"', 1)[1].split('</ul>', 1)[0]
        self.assertNotIn('Omitida por rechazo de Calidad', barra)
        self.assertNotIn('op-rechazo-consulta', pagina)
        self.assertIn('Omitida por rechazo de Calidad', pagina)
        self.assertIn('Muestra de estanque 16', pagina)
        self.assertIn(self.motivo, pagina)
        self.assertIn(self.qa.username, pagina)
        self.assertIn(self.fecha_rechazo, pagina)
        for etapa in ('Pesaje Entrada', v.PASO_TOMA_MUESTRA, v.PASO_ANALISIS_CALIDAD, v.PASO_CICLO_DESCARGA):
            panel = pagina.split('role="tabpanel" data-etapa-codigo=')
            tab = next(p for p in panel if 'data-etapa-nombre="' + etapa + '"' in p.split('>',1)[0])
            self.assertIn('data-solo-lectura="true"', tab)
            self.assertIn('<fieldset class="m-0 p-0 border-0" disabled>', tab)
            if etapa == 'Pesaje Entrada':
                self.assertIn('Ticket de pesaje de entrada', tab)
                self.assertIn('operacion-ticket-peso', tab)
                self.assertIn('operacion-ticket-folio', tab)
                self.assertIn('operacion-ticket-observacion', tab)
            elif etapa == v.PASO_ANALISIS_CALIDAD:
                self.assertIn('operacion-calidad-box', tab)
                self.assertIn('Historial de estados', tab)
            elif etapa == v.PASO_CICLO_DESCARGA:
                self.assertIn('Omitida por rechazo de Calidad', tab)
        links = [unescape(href) for href in re.findall(r'href="([^"]+)"', pagina)]
        for paso in ('Pesaje Entrada', ruta.PESAJE):
            dato = v._dato_ticket_pesaje(self.citacion, paso)
            meta = v._leer_metadata_ticket_dato(dato)
            clave = v._clave_documento_terramar('TICKET_PESAJE', dato.pk)
            url = next(l for l in links if clave in l and 'accion=descargar' in l and 'version=timbrado' not in l)
            self.assertEqual(self.leer_adjunto(url, usuario), Path(meta['ruta_real_pdf']).read_bytes())
        sal = next(l for l in links if 'version=timbrado' in l and 'accion=descargar' in l)
        informe = next(l for l in links if 'citacion_id=' in l and 'accion=descargar' in l)
        self.assertEqual(self.leer_adjunto(informe, usuario), self.informe.read_bytes())
        self.assertEqual(self.leer_adjunto(sal, usuario), self.timbrado)
        self.assertIn(self.codigo, pagina)
        if historico:
            for boton in ('Timbrar ticket SAL', '>Autorizar salida</button>', 'class="op-confirmar-salida-form"'):
                self.assertNotIn(boton, pagina)

    def registrar_informe_calidad(self):
        self.informe = self.pdf.with_name('calidad.pdf')
        self.informe.write_bytes(self.pdf.read_bytes() + b' Informe de Calidad')
        campo = v._obtener_campo_resultado_calidad(self.citacion, self.qa)
        v.DATO_OPERACION.objects.create(
            CI_NID=self.citacion, SC_NID=self.secuencia, EP_NID=self.empresa,
            ET_NID=self.etapas[1], CAMP_NID=campo, US_NID=self.qa,
            DO_CVALOR=json.dumps({
                'resultado_calidad': 'RECHAZADO',
                'documento_nombre': self.informe.name,
                'documento_ruta': str(self.informe),
            }),
        )

    def test_consulta_antes_y_despues_del_cierre(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_ESTANQUE_SBH'
        self.secuencia.SE_CNOMBRE = 'Recepción Estanque SBH'
        self.secuencia.save()
        self.citacion.refresh_from_db()
        self.registrar_informe_calidad()
        self.configuracion = v.obtener_pasos_operacion_citacion(self.citacion)[1]
        Log.objects.filter(CI_NID=self.citacion, OPL_CPASO=v.PASO_TOMA_MUESTRA).update(
            OPL_COBSERVACION='Muestra de estanque 16')
        self.calidad.RCO_CESTADO = 'RECHAZADO'
        self.calidad.RCO_BAUTORIZA_SALIDA = True
        self.calidad.RCO_FRESOLUCION_FINAL = v.timezone.now()
        self.calidad.RCO_COBSERVACION = self.motivo
        self.calidad.save()
        self.log(v.PASO_ANALISIS_CALIDAD)
        self.log('CALIDAD_SALIDA_AUTORIZADA')
        self.fecha_rechazo = ruta.datos(self.calidad)['fecha']
        self.assertEqual(self.activo(), ruta.PESAJE)
        self.ok(self.paso(self.romana, ruta.PESAJE))
        self.codigo = self.ok(self.timbrar(self.ar))['codigo_validacion']
        self.timbrado = next(self.pdf.parent.rglob('*timbrado.pdf')).read_bytes()
        self.comprobar_consulta(self.ar)
        self.ok(self.autorizar(self.ar))
        self.assertEqual(self.activo(), ruta.PORTERIA)
        self.ok(self.paso(self.guardia, ruta.PORTERIA))
        self.citacion.refresh_from_db()
        self.assertTrue(v.operacion_planta_esta_terminada(self.citacion))
        self.comprobar_consulta(self.guardia, historico=True)
        self.assertEqual(self.autorizar(self.ar).status_code, 409)
        self.assertEqual(self.timbrar(self.ar).status_code, 409)

    def preparar_salida_pendiente(self, rechazada):
        if rechazada:
            self.rechazar()
        else:
            self.calidad.RCO_CESTADO = 'APROBADO'
            self.calidad.save()
            for paso, _ in v.obtener_pasos_operacion_citacion(self.citacion)[1]:
                if paso == ruta.PESAJE:
                    break
                self.log(paso)
        self.assertEqual(self.activo(), ruta.PESAJE)
        v._dato_ticket_pesaje(self.citacion, ruta.PESAJE).delete()
        self.enter(self.settings(TICKET_MANUAL=True))
        self.enter(patch.object(v, 'TICKET_PESAJE_LOCAL_PATH', str(self.pdf.parent)))
        # El camión ya no está en el patio. La patente se conserva en el ingreso.
        self.enter(patch.object(v, '_camion_patio_asociado_citacion', return_value=None))
        self.enter(patch.object(v, 'obtener_valores_ingreso_camion', return_value={'patente': 'TEST12'}))
        self.enter(patch.object(v, '_qa_sbh_tickets_sin_ventana', return_value=False))
        self.enter(patch.object(v, '_permitir_tickets_historicos', return_value=False))
        self.citacion.refresh_from_db()
        self.folio = v._leer_metadata_ticket_dato(v._dato_ticket_pesaje(self.citacion, 'Pesaje Entrada'))['folio']
        with fitz.open() as pdf:
            pdf.new_page().insert_text((38, 54), f'Ticket SAL\nFolio Nro: {self.folio}\nPatente: TEST12\nPeso Neto: 21.490 kg')
            self.contenido_sal = pdf.tobytes()

    def cargar_sal(self, usuario, **cambios):
        from django.core.files.uploadedfile import SimpleUploadedFile

        valores = {
            'accion': 'cargar_manual', 'paso_nombre': ruta.PESAJE, 'citacion_id': self.citacion.pk,
            'peso': '21490', 'folio': self.folio, 'motivo': 'Falla del enlace con romana',
            'pdf': SimpleUploadedFile('SAL.pdf', self.contenido_sal, content_type='application/pdf'),
        }
        valores.update(cambios)
        peticion = self.request(usuario, data=valores)
        return v.ajax_operacion_planta_obtener_ticket_pesaje(peticion)

    def comprobar_sal_manual(self):
        pagina = self.pantalla(self.romana)
        self.assertIn('Cargar ticket manualmente', pagina)
        self.assertIn('Buscar / Actualizar ticket', pagina)
        self.assertNotIn('btn-cargar-sal-manual"', self.pantalla(self.qa))
        resultado = self.ok(self.cargar_sal(self.romana))
        dato = v._dato_ticket_pesaje(self.citacion, ruta.PESAJE)
        self.assertEqual(dato.DO_NPESO, 21490)
        self.assertEqual(dato.US_NID, self.romana)
        meta = v._leer_metadata_ticket_dato(dato)
        self.assertEqual(meta['origen'], 'MANUAL')
        self.assertEqual(meta['motivo_carga_manual'], 'Falla del enlace con romana')
        self.assertEqual(meta['folio'], self.folio)
        self.assertEqual(meta['peso_neto'], 21490)
        self.assertEqual(meta['tipo_ticket'], 'SAL')
        self.assertEqual(meta['usuario_id'], self.romana.id)
        self.assertTrue(meta['fecha_confirmacion'])
        self.assertEqual(Path(meta['ruta_real_pdf']).read_bytes(), self.contenido_sal)
        self.assertTrue(v._ticket_pesaje_obligatorio_guardado(self.citacion, ruta.PESAJE))
        self.assertEqual(self.leer_adjunto(resultado['download_url'], self.romana), self.contenido_sal)
        self.assertTrue(v.SYSLOGGER.objects.filter(
            US_NID=self.romana, LOG_CADD1=str(self.citacion.pk),
            LOG_COPERACION='TICKET_SAL_MANUAL', LOG_CDESCRIPCION__contains='Falla del enlace',
        ).exists())
        self.assertEqual(self.activo(), ruta.PESAJE)
        self.assertEqual(self.cargar_sal(self.romana).status_code, 409)
        self.assertNotIn('btn-cargar-sal-manual"', self.pantalla(self.romana))
        self.assertEqual(v._dato_ticket_pesaje(self.citacion, ruta.PESAJE).id, dato.id)

    def test_busqueda_confirmacion_sal_automatica(self):
        self.preparar_salida_pendiente(False)
        archivo = self.pdf.with_name('COM_SAL_TEST12.pdf')
        archivo.write_bytes(self.contenido_sal)
        fecha = v.timezone.now() - timedelta(minutes=3)
        ticket = v.ticket_pesaje_service.TicketCandidato(
            ruta=str(archivo), nombre=archivo.name, tipo='SAL', patente='TEST12',
            timestamp=fecha, timestamp_nombre=fecha, timestamp_origen='PDF',
            mtime=archivo.stat().st_mtime, folio=self.folio, patente_pdf='TEST12',
        )
        candidatos = v.ticket_pesaje_service.ResultadoSeleccion(ticket, (), ticket)
        valores = {'citacion_id': self.citacion.pk, 'paso_nombre': ruta.PESAJE}
        with patch.object(v, '_seleccionar_ticket_operacional', return_value=candidatos):
            pre = self.request(self.romana, 'get', data=valores)
            vista = self.ok(v.ajax_operacion_planta_obtener_ticket_pesaje(pre))
            self.assertIsNone(v._dato_ticket_pesaje(self.citacion, ruta.PESAJE))
            valores.update(accion='confirmar', preview_token=vista['preview_token'])
            confirmado = self.ok(v.ajax_operacion_planta_obtener_ticket_pesaje(
                self.request(self.romana, data=valores),
            ))
        self.assertEqual(confirmado['folio'], self.folio)
        self.assertEqual(confirmado['peso_neto'], 21490)
        self.assertEqual(self.leer_adjunto(confirmado['download_url'], self.romana), self.contenido_sal)
        self.assertNotEqual(confirmado['origen'], 'MANUAL')
        self.assertEqual(self.cargar_sal(self.romana).status_code, 409)
        self.assertEqual(self.activo(), ruta.PESAJE)

    def adjuntar_documento(self, nombre, tipo):
        destino = self.pdf.parent / nombre
        with fitz.open() as original:
            original.new_page().insert_text((45, 44), 'Evidencia original ' + nombre)
            original.save(str(destino))
        registro = v.CITACION_DOCUMENTO.objects.create(
            CI_NID=self.citacion, EP_NID=self.empresa, US_SUBE_NID=self.ar,
            CD_CTIPO=tipo, CD_CRUTA_ARCHIVO=nombre, CD_CNOMBRE_ARCHIVO=nombre,
        )
        return v._clave_documento_terramar('CITACION_DOCUMENTO', registro.pk), destino.read_bytes()

    def timbrar_adjunto(self, clave, usuario):
        return v.ajax_operacion_planta_timbrar_documentos_terramar(
            self.request(usuario, data={'documento_key': clave}), self.citacion.pk,
        )

    def comprobar_paquete_rechazo(self, usuario, codigos, originales):
        from html import unescape
        import re

        pagina = self.pantalla(usuario)
        panel = next(p for p in pagina.split('role="tabpanel"') if 'data-etapa-nombre="Documentación"' in p.split('>', 1)[0])
        enlaces = [unescape(href) for href in re.findall(r'href="([^"]+)"', panel)]
        self.assertEqual(panel.count('Descargar guía timbrada'), 2)
        self.assertIn('Descargar SAL timbrado', panel)
        for clave, codigo in codigos.items():
            self.assertIn(codigo, panel)
            url = next(link for link in enlaces if clave in link and 'version=timbrado' in link and 'accion=descargar' in link)
            pdf = self.leer_adjunto(url, usuario)
            with fitz.open(stream=pdf, filetype='pdf') as sellado:
                texto = ' '.join(sellado[0].get_text().split())
                for valor in ('CARGA RECHAZADA', self.motivo, self.qa.username, self.fecha_calidad, codigo):
                    self.assertIn(valor, texto)
            descarga = next(link for link in enlaces if clave in link and 'version=original' in link and 'accion=descargar' in link)
            self.assertEqual(self.leer_adjunto(descarga, usuario), originales[clave])

    def test_historial_resuelve_solo_la_carpeta_local_de_su_citacion(self):
        self.rechazar()
        self.citacion.refresh_from_db()
        prefijo = self.pdf.parent.parent / 'otra_instalacion'
        with TemporaryDirectory() as local, patch.object(v, 'TICKET_PESAJE_LOCAL_PATH', local):
            carpeta = f'citacion_{self.citacion.pk}'
            for segmentos in ((carpeta,), ('calidad', str(self.citacion.pk))):
                ruta = prefijo.joinpath('tickets', *segmentos, 'caso.pdf')
                self.assertEqual(v._ruta_archivo_rechazo(self.citacion, str(ruta)),
                                 str(Path(local).joinpath(*segmentos, 'caso.pdf')))
            for segmento in ('citacion_9999999', '..'):
                otra = prefijo / 'tickets' / segmento / 'archivo.pdf'
                self.assertFalse(v._ruta_archivo_rechazo(self.citacion, str(otra)))

    def test_historial_filtra_por_confirmacion_y_no_por_decision_o_cierre_administrativo(self):
        from django.urls import reverse

        self.rechazar()
        self.citacion.refresh_from_db()
        ahora = v.timezone.now()
        anterior = ahora - timedelta(days=3)
        v.CITACION.objects.filter(pk=self.citacion.pk).update(
            CI_FFECHACITACION=anterior, CI_CESTADO=v.CIT_TERMINADO, CI_FFECHATERMINO=anterior,
        )
        self.client.force_login(self.ar)
        listado = reverse('cit_listall_recepciones')
        filtros = dict(contexto='operacion_planta_terminadas', tipo='RECEPCION',
                       _empresa_id=2, buscar=f'#{self.citacion.pk}')
        def ids():
            response = self.client.get(listado, filtros)
            self.assertEqual(response.status_code, 200)
            return [fila.pk for fila in response.context['object_list']]

        for pendiente in ruta.ETAPAS_SALIDA:
            self.assertEqual(ids(), [], pendiente)
            self.log(pendiente)
        filtros.update(fecha_desde=v.timezone.localdate().isoformat(),
                       fecha_hasta=v.timezone.localdate().isoformat(), page='1')
        self.assertEqual(ids(), [self.citacion.pk])
        filtros['fecha_hasta'] = filtros['fecha_desde'] = v.timezone.localtime(anterior).date().isoformat()
        self.assertEqual(ids(), [])

    def test_lectura_historica_por_empresa_sin_permisos_operativos(self):
        from html import unescape
        import re
        from urllib.parse import urlsplit
        from django.http import QueryDict
        from django.urls import resolve, reverse

        self.rechazar()
        self.registrar_informe_calidad()
        self.citacion.refresh_from_db()
        clave, original = self.adjuntar_documento('guia-lectura.pdf', v.CITACION_DOCUMENTO.TIPO_GUIA)
        self.ok(self.paso(self.romana, ruta.PESAJE))
        guia = self.ok(self.timbrar_adjunto(clave, self.ar))
        self.ok(self.timbrar(self.ar))
        self.ok(self.autorizar(self.ar))
        self.ok(self.paso(self.guardia, ruta.PORTERIA))
        self.citacion.refresh_from_db()

        consulta = get_user_model().objects.create_user('consulta_historial_sbh')
        USERS_EMPRESA.objects.create(US_NID=consulta, EP_NID=self.empresa)
        otra = get_user_model().objects.create_user('consulta_otra_empresa')
        sin_perfil = get_user_model().objects.create_user('sin_perfil_historial')
        USERS_EMPRESA.objects.create(US_NID=sin_perfil, EP_NID=self.empresa)

        def get(url, usuario):
            dest = resolve(urlsplit(url).path)
            req = self.request(usuario, 'get')
            req.GET = QueryDict(urlsplit(url).query)
            return dest.func(req, **dest.kwargs)

        perfil = PERFIL.objects.create(
            US_NID=self.ar, PR_CCODIGO='MAESC', PR_CNOMBRE='Consulta', PR_BHABILITADO=True,
        )
        for usuario in (consulta, otra):
            PERFIL_USUARIO.objects.create(US_NID=usuario, PR_NID=perfil)

        self.assertTrue(v.usuario_puede_consultar_operaciones_terminadas(consulta, 2))
        self.assertFalse(v.usuario_puede_leer_documento_operacion_planta(consulta, 2))
        pagina = self.pantalla(consulta)
        links = [unescape(url) for url in re.findall('href="([^"]+)"', pagina)]
        self.assertIn(guia['codigo_validacion'], pagina)
        self.assertNotIn('data-documento-key=', pagina)
        original_url = next(l for l in links if clave in l and 'version=original' in l and 'accion=descargar' in l)
        self.assertEqual(self.leer_adjunto(original_url, consulta), original)
        timbrados = [l for l in links if 'version=timbrado' in l and 'accion=descargar' in l]
        self.assertEqual(len(timbrados), 3)
        informe = next(l for l in links if 'citacion_id=' in l and 'accion=descargar' in l)
        self.assertEqual(self.leer_adjunto(informe, consulta), self.informe.read_bytes())
        self.assertIn(get(informe, otra).status_code, (403, 404))
        for link in timbrados:
            self.assertTrue(self.leer_adjunto(link, consulta).startswith(b'%PDF'))
        for paso in ('Pesaje Entrada', ruta.PESAJE):
            dato = v._dato_ticket_pesaje(self.citacion, paso)
            link = reverse('ajax_operacion_planta_descargar_ticket_pesaje') + f'?dato_id={dato.pk}'
            self.assertEqual(self.leer_adjunto(link, consulta),
                             Path(v._leer_metadata_ticket_dato(dato)['ruta_real_pdf']).read_bytes())
            self.assertIn(link, pagina)
            self.assertIn(get(link, otra).status_code, (403, 404))
            self.assertIn(get(link, sin_perfil).status_code, (403, 404))
        for link in [*timbrados, original_url]:
            self.assertIn(get(link, otra).status_code, (403, 404))
            self.assertIn(get(link, sin_perfil).status_code, (403, 404))
        self.assertEqual(self.timbrar(consulta).status_code, 403)
        self.assertNotEqual(self.autorizar(consulta).status_code, 200)
        self.assertNotEqual(self.paso(consulta, ruta.PORTERIA).status_code, 200)
        sellada = next(l for l in timbrados if clave in l)
        fuente = next(d for d in v._documentos_fuente_terramar(self.citacion) if d['key'] == clave)
        Path(fuente['_ruta']).unlink()
        self.assertEqual(get(original_url, consulta).status_code, 404)
        self.assertIn('Archivo no disponible', self.pantalla(consulta))
        self.assertTrue(self.leer_adjunto(sellada, consulta).startswith(b'%PDF'))
        sal = v._sal_timbrado_rechazo(self.citacion)
        Path(sal['stamped_path']).unlink()
        self.assertIn('SAL timbrado · copia no disponible', self.pantalla(consulta))
        self.assertEqual(get(sellada.replace(clave, sal['key']), consulta).status_code, 404)
        Log.objects.filter(CI_NID=self.citacion, OPL_CPASO=ruta.PORTERIA).delete()
        self.assertEqual(get(sellada, consulta).status_code, 403)

    def test_guias_y_sal_independientes_hasta_historico(self):
        self.rechazar()
        self.citacion.refresh_from_db()
        self.fecha_calidad = ruta.datos(ruta.resultado(self.citacion))['fecha']
        primera, pdf_1 = self.adjuntar_documento('guia-001.pdf', v.CITACION_DOCUMENTO.TIPO_GUIA)
        segunda, pdf_2 = self.adjuntar_documento('guia-002.pdf', v.CITACION_DOCUMENTO.TIPO_GUIA)
        otro, _ = self.adjuntar_documento('otro.pdf', v.CITACION_DOCUMENTO.TIPO_TICKET_ORIGEN)
        self.assertEqual(self.timbrar_adjunto(primera, self.ar).status_code, 409)
        self.ok(self.paso(self.romana, ruta.PESAJE))
        self.assertEqual(self.timbrar_adjunto(primera, self.guardia).status_code, 403)
        self.assertEqual(self.timbrar_adjunto(otro, self.ar).status_code, 404)
        self.assertEqual(self.timbrar_adjunto('fuera-de-la-citacion', self.ar).status_code, 404)
        self.assertEqual(self.pantalla(self.ar).count('data-documento-key='), 2)
        primero = self.ok(self.timbrar_adjunto(primera, self.ar))
        self.assertEqual(self.activo(), ruta.DOCUMENTACION)
        self.assertFalse(v._salida_rechazada_documentada(self.citacion))
        self.assertEqual(self.autorizar(self.ar).status_code, 409)
        repetido = self.ok(self.timbrar_adjunto(primera, self.ar))
        self.assertEqual(primero['codigo_validacion'], repetido['codigo_validacion'])
        self.assertEqual(repetido['generados'], 0)
        sal = self.ok(self.timbrar(self.ar))
        self.assertEqual(self.activo(), ruta.AUTORIZACION)
        self.assertIn(f'data-documento-key="{segunda}"', self.pantalla(self.ar))
        segundo = self.ok(self.timbrar_adjunto(segunda, self.ar))
        clave_sal = v._sal_timbrado_rechazo(self.citacion)['key']
        codigos = {primera: primero['codigo_validacion'], segunda: segundo['codigo_validacion'], clave_sal: sal['codigo_validacion']}
        originales = {primera: pdf_1, segunda: pdf_2, clave_sal: self.pdf.read_bytes()}
        self.assertEqual(len(set(codigos.values())), 3)
        for clave, codigo in codigos.items():
            res = self.ok(self.timbrar_adjunto(clave, self.ar))
            self.assertEqual(res['codigo_validacion'], codigo)
            self.assertEqual(res['generados'], 0)
        self.assertEqual(Log.objects.filter(CI_NID=self.citacion, OPL_CPASO=ruta.DOCUMENTACION).count(), 1)
        self.comprobar_paquete_rechazo(self.ar, codigos, originales)
        self.ok(self.autorizar(self.ar))
        self.assertEqual(self.timbrar_adjunto(primera, self.ar).status_code, 409)
        self.ok(self.paso(self.guardia, ruta.PORTERIA))
        self.citacion.refresh_from_db()
        self.comprobar_paquete_rechazo(self.guardia, codigos, originales)
        self.assertEqual(self.timbrar_adjunto(segunda, self.ar).status_code, 409)

    def test_ticket_manual_configuracion_django_y_post(self):
        import os
        import runpy

        self.preparar_salida_pendiente(True)
        for valor in (None, 'False', 'incorrecto', '1', 'True'):
            with self.subTest(valor=valor), patch.dict(os.environ):
                if valor is None:
                    os.environ.pop('TICKET_MANUAL', None)
                else:
                    os.environ['TICKET_MANUAL'] = valor
                habilitado = runpy.run_module('core.settings_development')['TICKET_MANUAL']
                self.assertIs(habilitado, valor == 'True')
                with self.settings(TICKET_MANUAL=habilitado):
                    pagina = self.pantalla(self.romana)
                    self.assertIn('btn-obtener-ticket-pesaje', pagina)
                    self.assertEqual('btn-cargar-sal-manual"' in pagina, habilitado)
                    respuesta = self.cargar_sal(self.romana)
                    if habilitado:
                        self.ok(respuesta)
                    else:
                        self.assertEqual(respuesta.status_code, 403)
                        self.assertIsNone(v._dato_ticket_pesaje(self.citacion, ruta.PESAJE))

    def preparar_sal_fuera_ventana(self):
        self.secuencia.SE_CCODIGO = 'RECEPCION_ESTANQUE_SBH'
        self.secuencia.SE_CNOMBRE = 'Recepción Estanque SBH'
        self.secuencia.save()
        self.citacion.refresh_from_db()
        self.preparar_salida_pendiente(True)
        self.folio = '356343'
        self.fecha_sal = (v.timezone.localtime() - timedelta(days=1)).replace(
            hour=12, minute=29, second=0, microsecond=0, tzinfo=None,
        )
        self.fecha_ent = self.fecha_sal - timedelta(hours=16, minutes=13)
        entrada = v._dato_ticket_pesaje(self.citacion, 'Pesaje Entrada')
        datos = v._leer_metadata_ticket_dato(entrada)
        datos.update(folio=self.folio, fecha_hora_ticket=self.fecha_ent.isoformat())
        entrada.DO_CVALOR = json.dumps(datos)
        entrada.save(update_fields=['DO_CVALOR'])

    def pdf_sal_con_fecha(self, fecha, patente='TEST12'):
        with fitz.open() as pdf:
            pdf.new_page().insert_text((38, 54), (
                f'Ticket SAL\nFolio Nro: {self.folio}\nPatente: {patente}\n'
                f'{self.fecha_ent:%d-%m-%Y %H:%M:%S} 42.000 kg\n'
                f'{fecha:%d-%m-%Y %H:%M:%S} 20.510 kg\nPeso Neto: 21.490 kg'
            ))
            return pdf.tobytes()

    def test_sal_antiguo_solo_manual_ciclo_y_cierre(self):
        self.preparar_sal_fuera_ventana()
        self.contenido_sal = self.pdf_sal_con_fecha(self.fecha_sal)
        archivo = self.pdf.with_name('COM_SAL_TEST12.pdf')
        archivo.write_bytes(self.contenido_sal)
        candidato = v.ticket_pesaje_service.TicketCandidato(
            ruta=str(archivo), nombre=archivo.name, tipo='SAL', patente='TEST12',
            timestamp=self.fecha_sal, timestamp_nombre=None, timestamp_origen='PDF',
            mtime=archivo.stat().st_mtime, folio=self.folio, patente_pdf='TEST12',
        )
        with patch.object(v.ticket_pesaje_service, 'descubrir_candidatos', return_value=[candidato]):
            automatico = v._seleccionar_ticket_operacional(self.citacion, 'SAL', 'TEST12')
        self.assertIsNone(automatico.candidato)
        self.assertEqual(automatico.descartes[0].motivo, 'FUERA_VENTANA_8H')
        self.comprobar_sal_manual()
        dato = v._dato_ticket_pesaje(self.citacion, ruta.PESAJE)
        metadata = v._leer_metadata_ticket_dato(dato)
        self.assertEqual(metadata['fecha_hora_ticket'], self.fecha_sal.isoformat())
        self.assertEqual(metadata['timestamp_origen'], 'PDF')
        confirmacion = v.parse_datetime(metadata['fecha_confirmacion'])
        self.assertLess(abs((dato.DO_FFECHAREGISTRO - confirmacion).total_seconds()), 5)
        self.assertGreater(confirmacion - v.ticket_pesaje_service.instante_ticket(self.fecha_sal), timedelta(hours=8))
        tarjeta = self.pantalla(self.romana).split(
            'data-etapa-nombre="Pesaje Salida"'
        )[-1].split('role="tabpanel"')[0]
        self.assertIn(self.folio, tarjeta)
        self.assertIn('Falla del enlace con romana', tarjeta)
        self.assertIn('finalizar-pesaje-btn', tarjeta)
        self.assertFalse(v._payload_ticket_pesaje_guardado(self.citacion, ruta.PESAJE)['rechazo_validacion'])
        self.ok(self.paso(self.romana, ruta.PESAJE))
        self.assertEqual(self.activo(), ruta.DOCUMENTACION)
        self.assertTrue(v._ticket_pesaje_obligatorio_guardado(self.citacion, ruta.PESAJE, validar_en_cierre=True))

    def test_sal_guardado_antiguo_exige_origen_manual_y_opcion_activa(self):
        self.preparar_sal_fuera_ventana()
        self.contenido_sal = self.pdf_sal_con_fecha(self.fecha_sal)
        self.ok(self.cargar_sal(self.romana))
        dato = v._dato_ticket_pesaje(self.citacion, ruta.PESAJE)
        with self.settings(TICKET_MANUAL=False):
            self.assertFalse(v._ticket_pesaje_obligatorio_guardado(self.citacion, ruta.PESAJE))
        datos = v._leer_metadata_ticket_dato(dato)
        datos.pop('origen')
        dato.DO_CVALOR = json.dumps(datos)
        dato.save(update_fields=['DO_CVALOR'])
        self.assertFalse(v._ticket_pesaje_obligatorio_guardado(self.citacion, ruta.PESAJE))
        self.assertEqual(self.activo(), ruta.PESAJE)

    def test_sal_manual_antiguo_no_omite_identidad_ni_orden(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.preparar_sal_fuera_ventana()
        for fecha, patente, error in (
            (self.fecha_sal, 'ABCD34', 'PATENTE_NO_COINCIDE'),
            (self.fecha_ent - timedelta(minutes=1), 'TEST12', 'ANTERIOR_AL_ENT'),
            (self.fecha_sal + timedelta(days=2), 'TEST12', 'FECHA_FUTURA'),
        ):
            with self.subTest(error=error):
                evidencia = self.pdf_sal_con_fecha(fecha, patente)
                respuesta = self.cargar_sal(self.romana, pdf=SimpleUploadedFile('SAL.pdf', evidencia))
                self.assertEqual(respuesta.status_code, 400)
                self.assertIn(error, json.loads(respuesta.content)['msg'])
                self.assertIsNone(v._dato_ticket_pesaje(self.citacion, ruta.PESAJE))
        self.assertEqual(self.activo(), ruta.PESAJE)

    def test_sal_manual_recepcion_aprobada(self):
        self.preparar_salida_pendiente(False)
        self.comprobar_sal_manual()
        with patch.object(v.sap_tsbh, 'validar_continuacion', return_value=None):
            self.ok(self.paso(self.romana, ruta.PESAJE))

    def test_sal_manual_rechazo_con_observacion_historica(self):
        self.preparar_salida_pendiente(True)
        self.comprobar_sal_manual()
        self.ok(self.paso(self.romana, ruta.PESAJE))
        self.ok(self.timbrar(self.ar))
        self.assertIn('id="observacion-autorizar-rechazo" name="observacion"', self.pantalla(self.ar))
        self.assertNotIn('class="op-rechazo-autorizacion"', self.pantalla(self.guardia))
        comentario = 'Retiro de la carga con sello íntegro.'
        respuesta = v.ajax_operacion_planta_autorizar_salida(self.request(self.ar, data={
            'accion': 'autorizar_rechazo', 'observacion': comentario,
        }), self.citacion.pk)
        self.ok(respuesta)
        registro = Log.objects.get(CI_NID=self.citacion, OPL_CPASO=ruta.AUTORIZACION)
        self.assertEqual(registro.US_NID, self.ar)
        self.assertEqual(json.loads(registro.OPL_COBSERVACION)['observacion'], comentario)
        self.assertTrue(v._salida_rechazada_documentada(self.citacion, exigir_autorizacion=True))
        self.ok(self.paso(self.guardia, ruta.PORTERIA))
        self.citacion.refresh_from_db()
        pagina = self.pantalla(self.guardia)
        panel = next(p for p in pagina.split('role="tabpanel"') if 'data-etapa-nombre="Autorizar Salida"' in p.split('>',1)[0])
        self.assertIn(comentario, panel)
        self.assertIn(self.ar.username, panel)
        self.assertIn(v.timezone.localtime(registro.OPL_FFECHAREGISTRO).strftime('%d/%m/%Y %H:%M'), panel)
        self.assertNotIn('name="observacion"', panel)
        self.assertIn(self.motivo, pagina)
        self.assertIn('Falla del enlace con romana', pagina)

    def test_sal_manual_permisos_y_validaciones(self):
        self.preparar_salida_pendiente(True)
        self.assertEqual(self.cargar_sal(self.guardia).status_code, 403)
        from django.core.files.uploadedfile import SimpleUploadedFile
        for cambio in (
            {'peso': ''}, {'peso': '0'}, {'peso': '-21000'}, {'peso': '21.49'},
            {'peso': '21491'}, {'folio': ''}, {'folio': '30000'},
            {'motivo': '  '}, {'pdf': ''}, {'pdf': SimpleUploadedFile('SAL.pdf', b'abc')},
            {'paso_nombre': 'Pesaje Entrada'},
        ):
            with self.subTest(campo=next(iter(cambio))):
                self.assertIn(self.cargar_sal(self.romana, **cambio).status_code, (400, 409))
        self.assertIsNone(v._dato_ticket_pesaje(self.citacion, ruta.PESAJE))
        self.assertFalse(v.SYSLOGGER.objects.filter(LOG_COPERACION='TICKET_SAL_MANUAL').exists())

    def test_sal_manual_bloquea_duplicado_y_estado_cerrado(self):
        self.preparar_salida_pendiente(True)
        with patch.object(v, '_citacion_que_ya_usa_ticket', return_value=300):
            self.assertEqual(self.cargar_sal(self.romana).status_code, 409)
        self.assertIsNone(v._dato_ticket_pesaje(self.citacion, ruta.PESAJE))
        self.citacion.CI_BARCHIVADO = True
        self.citacion.save(update_fields=['CI_BARCHIVADO'])
        self.assertIn(self.cargar_sal(self.romana).status_code, (400, 409))
        self.assertIsNone(v._dato_ticket_pesaje(self.citacion, ruta.PESAJE))

    def test_observacion_en_blanco_y_autorizacion_anterior(self):
        self.rechazar()
        self.ok(self.paso(self.romana, ruta.PESAJE))
        self.ok(self.timbrar(self.ar))
        self.ok(v.ajax_operacion_planta_autorizar_salida(self.request(self.ar, data={
            'accion': 'autorizar_rechazo', 'observacion': '  ',
        }), self.citacion.pk))
        log = Log.objects.get(CI_NID=self.citacion, OPL_CPASO=ruta.AUTORIZACION)
        datos = json.loads(log.OPL_COBSERVACION)
        self.assertEqual(datos['observacion'], '')
        log.OPL_COBSERVACION = datos['codigo_validacion']
        log.save()
        self.assertEqual(self.activo(), ruta.PORTERIA)
        self.ok(self.paso(self.guardia, ruta.PORTERIA))
