"""MOP/EJES compartido con Terramar: solo Estanque SBH, sin operar datos reales."""
import json
import os
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CAMION_PATIO, CITACION, CITACION_DESPACHO_DETALLE, DATO_OPERACION, OPERACION_PLANTA_LOG,
    PERFIL, PERFIL_USUARIO, USERS_EMPRESA,
)
from apps.home.tests.test_carga_por_estanque_sbh import CargaEstanqueFixture
from apps.home.tests.test_ticket_pesaje_empresas import escribir_ticket


class AlcanceMopSbhTests(SimpleTestCase):
    def test_identificador_real_sin_depender_de_etiqueta_ni_qa(self):
        for empresa, tipo, codigo, esperado in (
            (2, 'DESPACHO', 'EST_SBH_CLIENTE', True),
            (2, 'DESPACHO', 'TRASVASIJE_CLIENTE', False),
            (2, 'DESPACHO', 'BODEGA_PATIO_CLIENTE', False),
            (2, 'DESPACHO', 'DESPACHO_SERVICIO', False),
            (2, 'DESPACHO', 'OTRO', False),
            (2, 'RECEPCION', 'EST_SBH_CLIENTE', False),
            (3, 'DESPACHO', 'EST_SBH_CLIENTE', False),
            (1, 'DESPACHO', 'DESPACHO_TERRAMAR', True),
            (1, 'DESPACHO', 'DESPACHO_TERRAMAR_BODEGA_EXTERNA', True),
            (1, 'DESPACHO', 'DESPACHO_SERVICIO', False),
        ):
            c = SimpleNamespace(EP_NID_id=empresa, CI_CTIPO=tipo,
                SC_NID=SimpleNamespace(SE_CCODIGO=codigo, SE_CNOMBRE='Etiqueta independiente'))
            with self.subTest(empresa=empresa, tipo=tipo, codigo=codigo), patch.object(
                views, '_qa_pesaje_habilitado', side_effect=AssertionError('El alcance no depende de QA'),
            ):
                self.assertEqual(views.es_pesaje_salida_mop_despacho_terramar(c, 'Pesaje Salida', 'SAL'), esperado)
                self.assertFalse(views.es_pesaje_salida_mop_despacho_terramar(c, 'Pesaje Entrada', 'ENT'))
                self.assertFalse(views.es_pesaje_salida_mop_despacho_terramar(c, 'Pesaje Salida', 'ENT'))


@override_settings(QA_PESAJE=False, QA_PESAJE_SBH=False, QA_PESAJE_TERRAMAR=False)
class TicketMopEstanqueSbhTests(CargaEstanqueFixture, TestCase):
    def setUp(self):
        self.preparar_carga()
        self.estanque('TK05')
        self.assertEqual(self.iniciar('TK05').status_code, 200)
        self.assertEqual(self.finalizar('TK05').status_code, 200)
        self.assertEqual(self.avanzar().status_code, 200)
        self.romana = get_user_model().objects.create_user('romana_ejes_sintetica')
        p = PERFIL.objects.create(US_NID=self.romana, PR_CCODIGO='OPERADOR ROMANA', PR_CNOMBRE='Operador Romana')
        PERFIL_USUARIO.objects.create(US_NID=self.romana, PR_NID=p)
        USERS_EMPRESA.objects.create(US_NID=self.romana, EP_NID=self.empresa)
        CITACION_DESPACHO_DETALLE.objects.create(CI_NID=self.citacion, EP_NID=self.empresa,
            US_NID=self.usuario, CDD_CPATENTE='SINT55', CDD_CTRANSPORTE_A_CARGO='TERRAMAR')
        CAMION_PATIO.objects.create(CI_NID=self.citacion, EP_NID=self.empresa, US_GUARDIA_ID=self.guardia,
            CPA_CPATENTE='SINT55', CPA_CNOMBRE_CONDUCTOR='Conductor sintetico',
            CPA_CESTADO=CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        self.client.force_login(self.romana)
        self.temp = TemporaryDirectory(prefix='tv-mop-sbh-')
        self.addCleanup(self.temp.cleanup)
        self.shared = Path(self.temp.name) / 'share'; self.shared.mkdir()
        self.local = Path(self.temp.name) / 'local'; self.local.mkdir()
        for nombre, valor in (('TICKET_PESAJE_SHARED_PATH', str(self.shared)), ('TICKET_PESAJE_LOCAL_PATH', str(self.local))):
            parche = patch.object(views, nombre, valor); parche.start(); self.addCleanup(parche.stop)
        self.ahora = timezone.localtime().replace(second=0, microsecond=0)
        fecha = self.ahora - timedelta(hours=2)
        entrada = escribir_ticket(self.local, 'ENT', 'SINT55', fecha, '111222')
        self.guardar_entrada(entrada, fecha)
        self.sal = escribir_ticket(self.shared, 'SAL', 'SINT55', self.ahora - timedelta(minutes=2), '111222')
        self.url = reverse('operacion_planta_citacion', args=[self.citacion.pk])

    def guardar_entrada(self, ruta, fecha):
        campo = views._obtener_campo_ticket_pesaje(self.citacion, 'ENT', self.romana)
        DATO_OPERACION.objects.create(CI_NID=self.citacion, EP_NID=self.empresa, SC_NID=self.secuencia,
            ET_NID=self.citacion.ETAPA_ACTUAL, CAMP_NID=campo, US_NID=self.romana, DO_NPESO=15000,
            DO_CVALOR=json.dumps({'citacion_id': self.citacion.pk, 'tipo_ticket': 'ENT',
                'paso_operacion': 'Pesaje Entrada', 'patente': 'SINT55', 'patente_pdf': 'SINT55',
                'folio': '111222', 'peso_neto': 15000, 'nombre_archivo_pdf': ruta.name,
                'ruta_real_pdf': str(ruta), 'fecha_hora_ticket': fecha.isoformat()}))

    def confirmar_sal(self):
        url = reverse('ajax_operacion_planta_obtener_ticket_pesaje')
        data = {'citacion_id': self.citacion.pk, 'paso_nombre': 'Pesaje Salida', '_empresa_id': 2}
        previo = self.client.get(url, data)
        self.assertEqual(previo.status_code, 200, previo.content)
        self.assertIsNone(views._dato_ticket_pesaje(self.citacion, 'Pesaje Salida'))
        response = self.client.post(url, {**data, 'accion': 'confirmar', 'preview_token': previo.json()['preview_token']})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['guardado'])
        self.assertTrue(views._ticket_pesaje_obligatorio_guardado(self.citacion, 'Pesaje Salida'))
        return views._dato_ticket_pesaje(self.citacion, 'Pesaje Salida')

    def crear_mop(self, tipo='MOP', fecha=None, patente='SINT55'):
        fecha = fecha or self.ahora - timedelta(minutes=1)
        ruta = self.shared / f'{tipo}_{patente}_{fecha:%y_%m_%d_%H_%M}.pdf'
        # PDF sintetico valido, ya emitido por la romana; no se genera en el endpoint MOP.
        origen = escribir_ticket(self.shared, 'SAL', patente, fecha, '111222')
        ruta.write_bytes(origen.read_bytes()); origen.unlink()
        return ruta

    def obtener_mop(self, empresa=2):
        return self.client.post(reverse('ajax_operacion_planta_obtener_ticket_mop'),
            {'citacion_id': self.citacion.pk, '_empresa_id': empresa})

    def pantalla(self):
        response = self.client.get(self.url, {'_empresa_id': 2})
        self.assertEqual(response.status_code, 200, response.content)
        paso = next(p for p in response.context['pasos'] if p['nombre'] == 'Pesaje Salida')
        return response, paso

    def terminar(self):
        return self.client.post(reverse('operacion_planta_guardar_paso', args=[self.citacion.pk]),
            {'paso': 'Pesaje Salida', '_empresa_id': 2})

    def test_citacion_ya_en_salida_muestra_mop_sin_migrar_ni_activar_qa(self):
        # El paso ya fue alcanzado antes de consultar la nueva interfaz.
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], 'Pesaje Salida')
        response, paso = self.pantalla()
        self.assertFalse(views._qa_pesaje_habilitado(2))
        self.assertTrue(paso['ticket_mop']['requerido'])
        self.assertTrue(paso['puede_editar'])
        self.assertTrue(paso['bloqueo_finalizar_ticket_pesaje'])
        self.assertContains(response, 'Obtener Ticket MOP / Ejes')
        self.assertContains(response, 'Buscar / actualizar ticket')
        self.assertEqual(self.obtener_mop().status_code, 409)
        self.assertEqual(self.terminar().status_code, 400)

    def test_romana_consulta_asocia_recarga_descarga_y_finaliza_sin_qa(self):
        salida = self.confirmar_sal()
        original = DATO_OPERACION.objects.filter(pk=salida.pk).values().get()
        original_pdf = Path(json.loads(salida.DO_CVALOR)['ruta_real_pdf']).read_bytes()
        mop = self.crear_mop()
        response = self.obtener_mop()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['mop_ok'])
        self.assertEqual(response.json()['mop_nombre'], mop.name)
        guardado = views._dato_ticket_mop_despacho_terramar(self.citacion)
        metadata = json.loads(guardado.DO_CVALOR)
        self.assertEqual(metadata['usuario_id'], self.romana.pk)
        self.assertEqual(metadata['ticket_salida_nombre'], self.sal.name)
        self.assertTrue(Path(metadata['ruta_local']).is_file())
        self.assertEqual(guardado.EP_NID_id, 2)
        # Recarga con sesion nueva: solo evidencia persistida, sin repetir la busqueda.
        self.client.logout(); self.client.force_login(self.romana)
        with patch.object(views, '_buscar_ticket_mop_ejes_despacho_terramar', side_effect=AssertionError('Ya asociado')):
            pantalla, paso = self.pantalla()
            self.assertTrue(paso['ticket_mop']['ok'])
            self.assertFalse(paso['bloqueo_finalizar_ticket_pesaje'])
            self.assertContains(pantalla, mop.name)
            self.assertEqual(self.obtener_mop().status_code, 200)
        self.assertEqual(DATO_OPERACION.objects.filter(CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO=views.CAMPO_TICKET_MOP_SAL_DESP_TERRAMAR).count(), 1)
        for dato, esperado in ((salida, original_pdf), (guardado, mop.read_bytes())):
            pdf = self.client.get(reverse('ajax_operacion_planta_descargar_ticket_pesaje'),
                {'_empresa_id': 2, 'dato_id': dato.pk})
            self.assertEqual(pdf.status_code, 200)
            self.assertEqual(b''.join(pdf.streaming_content), esperado)
            pdf.close()
        self.assertEqual(DATO_OPERACION.objects.filter(pk=salida.pk).values().get(), original)
        terminado = self.terminar()
        self.assertEqual(terminado.status_code, 200, terminado.content)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], views.PASO_CIERRE_CARGA)

    def test_salida_confirmada_antes_del_cambio_se_recupera_sin_reprogramar(self):
        salida = self.confirmar_sal()
        previo = DATO_OPERACION.objects.filter(pk=salida.pk).values().get()
        with patch.object(views, 'es_pesaje_salida_mop_despacho_terramar', return_value=False):
            self.assertFalse(self.pantalla()[1]['ticket_mop']['requerido'])
        _, paso = self.pantalla()
        self.assertEqual(paso['ticket_pesaje']['dato_id'], salida.pk)
        self.assertTrue(paso['ticket_mop']['requerido'])
        self.assertTrue(paso['bloqueo_finalizar_ticket_pesaje'])
        self.crear_mop()
        self.assertEqual(self.obtener_mop().status_code, 200)
        self.assertTrue(self.pantalla()[1]['ticket_mop']['ok'])
        self.assertEqual(DATO_OPERACION.objects.filter(pk=salida.pk).values().get(), previo)

    def test_exige_mop_en_interfaz_y_servidor_aunque_com_sal_este_confirmado(self):
        self.confirmar_sal()
        _, paso = self.pantalla()
        self.assertTrue(paso['ticket_mop']['requerido'])
        self.assertTrue(paso['bloqueo_finalizar_ticket_pesaje'])
        response = self.terminar()
        self.assertEqual(response.status_code, 400)
        self.assertIn('Ticket MOP', response.json()['message'])
        self.assertEqual(self.obtener_mop().status_code, 404)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion,
            OPL_CPASO='Pesaje Salida').exists())

    def test_ejes_tambien_se_asocia_con_las_mismas_reglas(self):
        self.confirmar_sal(); ruta = self.crear_mop('EJES')
        response = self.obtener_mop()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['mop_tipo'], 'EJES')
        self.assertEqual(response.json()['mop_nombre'], ruta.name)
        self.assertTrue(views._ticket_mop_guardado_valido(self.citacion))

    def test_mop_otro_camion_antiguo_o_futuro_no_habilita_finalizacion(self):
        self.confirmar_sal()
        self.crear_mop(patente='OTRO99')
        self.crear_mop(fecha=self.ahora-timedelta(hours=25))
        self.crear_mop(fecha=self.ahora+timedelta(hours=1))
        self.assertEqual(self.obtener_mop().status_code, 404)
        self.assertIsNone(views._dato_ticket_mop_despacho_terramar(self.citacion))
        self.assertEqual(self.terminar().status_code, 400)

    @override_settings(QA_PESAJE=True)
    @patch.dict(os.environ, {
        'SAP_TERRAMAR_ENVIRONMENT': 'QA', 'SAP_TERRAMAR_COMPANY_DB': 'TESTTERRACHILE',
        'SAP_SBH_ENVIRONMENT': 'PROD', 'SAP_SBH_COMPANY_DB': 'SBO_SBH_USD',
    })
    def test_qa_terramar_no_habilita_historicos_sbh(self):
        self.confirmar_sal(); self.crear_mop(fecha=self.ahora-timedelta(days=3))
        self.assertTrue(views._qa_pesaje_habilitado(1))
        self.assertFalse(views._qa_pesaje_habilitado(2))
        self.assertEqual(self.obtener_mop().status_code, 404)

    def test_asistente_cd_solo_lectura_y_romana_sin_empresa_no_puede_asociar(self):
        self.confirmar_sal(); self.crear_mop()
        self.client.force_login(self.usuario)
        _, paso = self.pantalla()
        self.assertFalse(paso['puede_editar'])
        self.assertEqual(self.obtener_mop().status_code, 403)
        self.assertEqual(self.terminar().status_code, 403)
        self.client.force_login(self.romana)
        self.assertEqual(self.obtener_mop(empresa=1).status_code, 400)
        USERS_EMPRESA.objects.filter(US_NID=self.romana).delete()
        self.assertEqual(self.obtener_mop().status_code, 400)
        self.assertIsNone(views._dato_ticket_mop_despacho_terramar(self.citacion))

    def test_etapa_inactiva_no_permite_asociar(self):
        self.confirmar_sal(); self.crear_mop()
        OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO=views.PASO_CICLO_DESCARGA).delete()
        self.assertEqual(self.obtener_mop().status_code, 409)
        self.assertIsNone(views._dato_ticket_mop_despacho_terramar(self.citacion))

    def test_cambio_de_com_sal_invalida_la_asociacion_mop(self):
        salida = self.confirmar_sal(); self.crear_mop()
        self.assertEqual(self.obtener_mop().status_code, 200)
        meta = json.loads(salida.DO_CVALOR)
        meta['nombre_archivo_pdf'] = 'COM_SAL_SINT55_26_01_01_01_01.pdf'
        salida.DO_CVALOR = json.dumps(meta); salida.save(update_fields=['DO_CVALOR'])
        self.assertFalse(views._ticket_mop_guardado_valido(self.citacion))
        self.assertTrue(self.pantalla()[1]['bloqueo_finalizar_ticket_pesaje'])
        self.assertEqual(self.terminar().status_code, 400)

    def test_pdf_mop_eliminado_no_habilita_finalizacion(self):
        self.confirmar_sal(); self.crear_mop()
        self.assertEqual(self.obtener_mop().status_code, 200)
        dato = views._dato_ticket_mop_despacho_terramar(self.citacion)
        Path(json.loads(dato.DO_CVALOR)['ruta_local']).unlink()
        self.assertFalse(views._ticket_mop_guardado_valido(self.citacion))
        self.assertEqual(self.terminar().status_code, 400)
