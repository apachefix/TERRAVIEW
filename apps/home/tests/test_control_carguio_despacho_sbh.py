from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import CITACION_DOCUMENTO, DATO_OPERACION, OPERACION_PLANTA_LOG, SYSLOGGER, USERS_EMPRESA
from apps.home.tests.test_carga_por_estanque_sbh import CargaEstanqueFixture


class ControlCarguioDespachoSbhTests(CargaEstanqueFixture, TestCase):
    contenido = b'%PDF-1.4 Control de carga QA'

    def setUp(self):
        self.preparar_carga()
        OPERACION_PLANTA_LOG.objects.create(CI_NID=self.citacion, EP_NID=self.empresa,
            PL_NID=self.planificacion, US_NID=self.guardia, OPL_CPASO='Habilitar Operacion Planta',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO)
        self.estanque()
        self.assertEqual(self.iniciar().status_code, 200)
        self.assertEqual(self.finalizar().status_code, 200)
        self.assertEqual(self.avanzar().status_code, 200)
        OPERACION_PLANTA_LOG.objects.create(CI_NID=self.citacion, EP_NID=self.empresa, PL_NID=self.planificacion,
            US_NID=self.usuario, OPL_CPASO='Pesaje Salida', OPL_CPERFIL_RESPONSABLE='OPERADOR ROMANA',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_CIERRE_CARGA)
        temporal = TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.raiz = Path(temporal.name)
        parche = patch.object(views, 'EXPEDIENTE_CITACION_ROOT', str(self.raiz))
        parche.start()
        self.addCleanup(parche.stop)
        self.client.force_login(self.usuario)
        self.url = reverse('operacion_planta_citacion', args=[self.citacion.pk]) + '?_empresa_id=2'
        self.url_guardar = reverse('ajax_operacion_planta_guardar_control_carguio', args=[self.citacion.pk])
        self.url_cerrar = reverse('operacion_planta_guardar_paso', args=[self.citacion.pk])

    def archivo(self, nombre='control_carga.pdf', contenido=None):
        return SimpleUploadedFile(nombre, self.contenido if contenido is None else contenido, content_type='application/pdf')

    def guardar(self, archivo=None, empresa=2):
        return self.client.post(self.url_guardar, {'_empresa_id': empresa, 'control_carguio': archivo or self.archivo()})

    def cerrar(self, **datos):
        return self.client.post(self.url_cerrar, {'_empresa_id': 2, 'paso': views.PASO_CIERRE_CARGA,
            'despacho_cierre_nro_sellos': '12345', 'despacho_cierre_temperatura': '24.5', **datos})

    def documentos(self):
        return CITACION_DOCUMENTO.objects.filter(CI_NID=self.citacion, CD_CTIPO=CITACION_DOCUMENTO.TIPO_CONTROL_CARGUIO)

    def log_cierre(self):
        return OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO=views.PASO_CIERRE_CARGA)

    def pantalla(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        paso = next(paso for paso in respuesta.context['pasos'] if paso['nombre'] == views.PASO_CIERRE_CARGA)
        return respuesta, paso

    def descargar(self, documento):
        url = reverse('expediente_citacion_documento_descargar', args=[documento.pk]) + '?_empresa_id=2'
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('attachment;', respuesta['Content-Disposition'])
        # El cliente de Django cierra el FileResponse al agotar streaming_content.
        self.assertEqual(b''.join(respuesta.streaming_content), self.contenido)
        return url

    def test_flujo_guardar_recargar_cerrar_y_descargar_historico(self):
        respuesta, paso = self.pantalla()
        self.assertTrue(paso['cierre_carga_despacho']['requiere_control_carguio'])
        self.assertFalse(paso['cierre_carga_despacho']['control_carguio']['guardado'])
        self.assertContains(respuesta, 'data-control-carguio-guardado="false"')
        self.assertContains(respuesta, 'btn-guardar-control-carguio')
        for datos in ({}, {'control_carguio': self.archivo()}):
            bloqueo = self.cerrar(**datos)
            self.assertEqual(bloqueo.status_code, 400, bloqueo.content)
            self.assertEqual(bloqueo.json()['message'], views.CONTROL_CARGUIO_OBLIGATORIO)
        self.assertFalse(self.documentos().exists())
        self.assertFalse(self.log_cierre().exists())
        self.assertFalse(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=views.DESPACHO_CIERRE_NRO_SELLOS).exists())
        guardado = self.guardar()
        self.assertEqual(guardado.status_code, 200, guardado.content)
        self.assertTrue(guardado.json()['control_carguio']['guardado'])
        documento = self.documentos().get(CD_BACTIVO=True)
        self.assertEqual((documento.EP_NID_id, documento.CD_CETAPA, documento.CD_CORIGEN),
                         (2, views.PASO_CIERRE_CARGA, 'OPERACION_PLANTA'))
        self.assertEqual(documento.US_SUBE_NID, self.usuario)
        self.assertTrue(SYSLOGGER.objects.filter(EP_NID_id=2, LOG_CADD1=str(self.citacion.pk), LOG_COPERACION='DOC_CIT_CARGA').exists())
        self.assertFalse(self.log_cierre().exists())
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_CIERRE_CARGA)
        respuesta, paso = self.pantalla()
        self.assertTrue(paso['cierre_carga_despacho']['control_carguio']['guardado'])
        self.assertContains(respuesta, 'data-control-carguio-guardado="true"')
        adjuntos = [d for d in respuesta.context['documentos_operacion'] if d.get('tipo_codigo') == documento.CD_CTIPO]
        self.assertEqual(len(adjuntos), 1)
        self.assertEqual(adjuntos[0]['etapa'], views.PASO_CIERRE_CARGA)
        self.descargar(documento)
        self.assertEqual(self.cerrar(despacho_cierre_nro_sellos='').status_code, 400)
        self.assertEqual(self.cerrar(despacho_cierre_temperatura='').status_code, 400)
        self.assertEqual(self.cerrar(despacho_cierre_temperatura='caliente').status_code, 400)
        self.assertEqual(self.cerrar().status_code, 200)
        self.assertEqual(self.log_cierre().count(), 1)
        self.assertNotEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_CIERRE_CARGA)
        self.assertEqual(self.guardar().status_code, 409)
        # Estado terminado sintetico; ninguna contabilizacion SAP para probar la consulta historica.
        self.citacion.CI_CESTADO = 'TERMINADO'
        self.citacion.CI_FFECHATERMINO = timezone.now()
        self.citacion.save(update_fields=['CI_CESTADO', 'CI_FFECHATERMINO'])
        OPERACION_PLANTA_LOG.objects.create(CI_NID=self.citacion, EP_NID=self.empresa,
            PL_NID=self.planificacion, US_NID=self.guardia, OPL_CPASO=views.PASO_CONFIRMAR_SALIDA,
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO)
        lista = self.client.get(reverse('cit_listall_recepciones') + '?contexto=operacion_planta_terminadas&tipo=DESPACHO&_empresa_id=2')
        self.assertEqual(lista.status_code, 200)
        self.assertIn(self.citacion.pk, [c.pk for c in lista.context['object_list']])
        self.assertContains(lista, 'Ver historial')
        respuesta, paso = self.pantalla()
        self.assertTrue(respuesta.context['operacion_solo_lectura'])
        self.assertTrue(paso['cierre_carga_despacho']['control_carguio']['guardado'])
        self.assertNotContains(respuesta, 'class="form-control control-carguio-archivo')
        self.descargar(documento)

    def test_carga_invalidada_no_cuenta_y_fallo_db_no_deja_documento(self):
        for archivo in (self.archivo('control.exe'), self.archivo(contenido=b'')):
            self.assertEqual(self.guardar(archivo).status_code, 400)
        with patch.object(views, 'registrar_documento_expediente', side_effect=RuntimeError('fallo QA')):
            self.assertEqual(self.guardar().status_code, 500)
        self.assertFalse(self.documentos().exists())
        self.assertFalse(list(self.raiz.rglob('*.pdf')))
        self.assertEqual(self.cerrar().json()['message'], views.CONTROL_CARGUIO_OBLIGATORIO)
        self.assertEqual(self.guardar().status_code, 200)
        documento = self.documentos().get(CD_BACTIVO=True)
        Path(documento.CD_CRUTA_ARCHIVO).unlink()
        self.assertEqual(self.cerrar().json()['message'], views.CONTROL_CARGUIO_OBLIGATORIO)
        respuesta, paso = self.pantalla()
        self.assertFalse(paso['cierre_carga_despacho']['control_carguio']['guardado'])
        adjunto = next(d for d in respuesta.context['documentos_operacion'] if d.get('tipo_codigo') == documento.CD_CTIPO)
        self.assertEqual(adjunto['download_url'], '')

    def test_reemplazo_y_permisos_empresa_etapa(self):
        self.client.force_login(self.guardia)
        self.assertEqual(self.guardar().status_code, 403)
        self.client.force_login(self.usuario)
        self.assertNotEqual(self.guardar(empresa=1).status_code, 200)
        self.assertEqual(self.guardar().status_code, 200)
        anterior = self.documentos().get(CD_BACTIVO=True)
        self.assertEqual(self.guardar(self.archivo('segundo.pdf')).status_code, 200)
        anterior.refresh_from_db()
        self.assertFalse(anterior.CD_BACTIVO)
        nuevo = self.documentos().get(CD_BACTIVO=True)
        self.assertEqual(nuevo.CD_CNOMBRE_ARCHIVO, 'segundo.pdf')
        self.assertEqual(self.documentos().count(), 2)
        url = self.descargar(nuevo)
        self.assertEqual(self.client.get(url.replace('_empresa_id=2', '_empresa_id=1')).status_code, 404)
        # El reemplazo gen?rico del expediente no debe saltarse el guardado de la etapa.
        administrador = get_user_model().objects.create_superuser('admin_control', password='qa')
        USERS_EMPRESA.objects.create(US_NID=administrador, EP_NID=self.empresa)
        self.client.force_login(administrador)
        reemplazo = reverse('expediente_citacion_documento_reemplazar', args=[nuevo.pk]) + '?_empresa_id=2'
        self.assertEqual(self.client.post(reemplazo, {'archivo': self.archivo('tercero.pdf')}).status_code, 302)
        self.assertEqual(self.documentos().get(CD_BACTIVO=True).pk, nuevo.pk)

    def test_otro_flujo_no_exige_control(self):
        self.secuencia.SE_CCODIGO = 'TRASVASIJE_CLIENTE'
        self.secuencia.save(update_fields=['SE_CCODIGO'])
        self.assertEqual(self.guardar().status_code, 404)
        self.assertEqual(self.cerrar().status_code, 200)
        self.assertEqual(self.log_cierre().count(), 1)
        self.assertFalse(self.documentos().exists())
