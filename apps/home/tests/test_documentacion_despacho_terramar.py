import inspect
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils import timezone

from apps.home import views
from apps.home.general_postgres import get_list_citaciones_terminadas_proforma
from apps.home.models import CITACION_DESPACHO_DETALLE


class DocumentacionDespachoTerramarIsolationTests(SimpleTestCase):
    def _citacion(self, empresa=1, tipo='DESPACHO', secuencia='DESPACHO_TERRAMAR'):
        return SimpleNamespace(
            id=99,
            EP_NID_id=empresa,
            CI_CTIPO=tipo,
            PL_NID=None,
            SC_NID=SimpleNamespace(SE_CCODIGO=secuencia, SE_CNOMBRE=secuencia),
        )

    def test_aplica_a_todo_despacho_empresa_1_con_etapa_documentacion(self):
        self.assertTrue(views.es_documentacion_despacho_terramar(self._citacion()))
        self.assertTrue(views.es_documentacion_despacho_terramar(
            self._citacion(secuencia='DESPACHO_TERRAMAR_BODEGA_EXTERNA')
        ))
        self.assertFalse(views.es_documentacion_despacho_terramar(
            self._citacion(tipo='RECEPCION')
        ))
        self.assertFalse(views.es_documentacion_despacho_terramar(
            self._citacion(empresa=2)
        ))
        citacion_futura = self._citacion(secuencia='OTRO_FLUJO_EMPRESA_1')
        with patch.object(views, 'obtener_pasos_operacion_citacion', return_value=(
            'Otro flujo', [('Pesaje Entrada', ['OPERADOR ROMANA']), ('Documentación', ['ASISTENTE DESPACHO'])],
        )):
            self.assertTrue(views.es_documentacion_despacho_terramar(citacion_futura))

    def test_campo_guia_es_estructurado_nullable_y_de_128_caracteres(self):
        campo = CITACION_DESPACHO_DETALLE._meta.get_field('CDD_CGUIA')

        self.assertTrue(campo.null)
        self.assertTrue(campo.blank)
        self.assertEqual(campo.max_length, 128)

    def test_guia_estructurada_no_proviene_de_observacion(self):
        citacion = self._citacion()
        citacion.detalle_despacho = SimpleNamespace(
            CDD_CGUIA=' 41062 ',
            CDD_COBSERVACION='Documento revisado correctamente.',
        )

        self.assertEqual(views._guia_estructurada_documentacion_despacho(citacion), '41062')

    def test_selector_proforma_prioriza_guia_sin_excluir_historicos_null(self):
        consulta = inspect.getsource(get_list_citaciones_terminadas_proforma)
        self.assertIn('NULLIF(TRIM(cdd."CDD_CGUIA"), \'\')', consulta)
        self.assertIn('LEFT JOIN "CITACION_DESPACHO_DETALLE" AS cdd', consulta)
        bloque_where = consulta.split('WHERE', 1)[1]
        self.assertNotIn('cdd."CDD_CGUIA" IS NOT NULL', bloque_where)

    def test_payload_de_reloj_finalizado_conserva_duracion_persistida(self):
        inicio = timezone.now() - timedelta(minutes=3)
        fin = inicio + timedelta(seconds=95)
        metadata = {
            'inicio_iso': inicio.isoformat(),
            'fin_iso': fin.isoformat(),
            'duracion_segundos': 95,
            'duracion_legible': '00:01:35',
            'usuario_inicio': 'recepcion',
            'usuario_fin': 'recepcion',
        }
        with patch.object(views, '_metadata_documentacion_despacho_terramar', return_value=(metadata, None)):
            payload = views._payload_temporizador_documentacion_despacho_terramar(self._citacion())

        self.assertTrue(payload['finalizado'])
        self.assertFalse(payload['en_proceso'])
        self.assertEqual(payload['duracion_segundos'], 95)
        self.assertEqual(payload['duracion_legible'], '00:01:35')

    def test_codigos_de_persistencia_son_exclusivos(self):
        self.assertEqual(views.CAMPO_DESP_TERR_DOC_TEMPORIZADOR, 'DESP_TERR_DOC_TEMPORIZADOR')
        self.assertEqual(views.CAMPO_DESP_TERR_ENCARPE_OK, 'DESP_TERR_ENCARPE_OK')
        self.assertEqual(views.CAMPO_DESP_TERR_GUIA_SALIDA, 'DESP_TERR_GUIA_SALIDA')

    def test_responsables_recepcion_terramar_y_sbh_no_cambian(self):
        with patch.object(
            views, '_metadata_documentacion_despacho_terramar', return_value=({}, None),
        ), patch.object(
            views, 'usa_ciclo_historico_recepcion_terramar_bodega_externa', return_value=False,
        ):
            for empresa, tipo, secuencia, paso, responsables in (
                (1, 'RECEPCION', 'RECEPCION_TERRAMAR', 'Documentación', ['ASISTENTE RECEPCION']),
                (1, 'RECEPCION', 'RECEPCION_TERRAMAR_BODEGA_EXTERNA', 'Documentación', ['ASISTENTE RECEPCION']),
                (2, 'RECEPCION', 'RECEPCION_ESTANQUE_SBH', 'Autorizar Salida', ['ASISTENTE DE RECEPCION']),
                (2, 'DESPACHO', 'EST_SBH_CLIENTE', 'Autorizar Salida', ['ASISTENTE DESPACHO']),
                (2, 'DESPACHO', 'TRASVASIJE_CLIENTE', 'Autorizar Salida', ['ASISTENTE DE RECEPCION']),
                (2, 'DESPACHO', 'BODEGA_PATIO_CLIENTE', 'Autorizar Salida', ['ASISTENTE DE RECEPCION']),
                (2, 'DESPACHO', 'BODEGA_EXTERNA_CLIENTE', 'Autorizar Salida', ['ASISTENTE DE RECEPCION']),
            ):
                with self.subTest(empresa=empresa, secuencia=secuencia):
                    citacion = self._citacion(empresa=empresa, tipo=tipo, secuencia=secuencia)
                    _, pasos = views.obtener_pasos_operacion_citacion(citacion)
                    self.assertEqual(dict(pasos)[paso], responsables)

    def test_permiso_autorizacion_es_exclusivo_de_despacho_terramar_y_usuario_activo(self):
        usuario = SimpleNamespace(is_authenticated=True, is_active=True)
        with patch.object(views, '_usuario_tiene_acceso_empresa', return_value=True) as empresa, patch.object(
            views, 'usuario_puede_paso_operacion', return_value=True,
        ) as perfil:
            for citacion in (
                self._citacion(empresa=2),
                self._citacion(tipo='RECEPCION'),
            ):
                self.assertFalse(views.usuario_puede_autorizar_salida_despacho_terramar(citacion, usuario))
            with patch.object(views, 'obtener_pasos_operacion_citacion', return_value=(
                'DESPACHO SERVICIO', [('Documento', ['ASISTENTE DESPACHO'])],
            )):
                self.assertFalse(views.usuario_puede_autorizar_salida_despacho_terramar(
                    self._citacion(secuencia='DESPACHO_SERVICIO'), usuario,
                ))
            empresa.assert_not_called()
            perfil.assert_not_called()
            self.assertTrue(views.usuario_puede_autorizar_salida_despacho_terramar(self._citacion(), usuario))
            usuario.is_active = False
            self.assertFalse(views.usuario_puede_autorizar_salida_despacho_terramar(self._citacion(), usuario))
