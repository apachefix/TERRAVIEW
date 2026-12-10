"""Contrato del POST de asociación: fila elegida, permisos y empresa, sin escrituras."""

import json
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from apps.home import views


class DestinoAsociacionPatioTests(SimpleTestCase):
    def ejecutar(self, empresa=1, tipo='RECEPCION', destino=39504, permiso=True,
                 estado='PENDIENTE_ASOCIACION', otra_empresa=False, destino_ocupado=False, metodo='post'):
        camion = SimpleNamespace(
            id=633, pk=633, EP_NID_id=empresa, EP_NID=SimpleNamespace(id=empresa),
            CI_NID_id=None, CPA_CESTADO=estado, CPA_CPATENTE='QA633',
            CPA_CRUT_CONDUCTOR='12345678-5', CPA_CCODIGO_PAIS_TELEFONO='+56',
            solicitudes_no_planificado=MagicMock(),
        )
        camion.solicitudes_no_planificado.filter.return_value.exists.return_value = False
        citacion = SimpleNamespace(
            id=destino, pk=destino, EP_NID_id=empresa, CI_CTIPO=tipo, CON_NID_id=41,
            SC_NID=SimpleNamespace(SE_CCODIGO='RECEPCION_TERRAMAR_BODEGA_EXTERNA'
                                   if tipo == 'RECEPCION' else 'DESPACHO_TERRAMAR_BODEGA_EXTERNA'),
            PL_NID=None, save=MagicMock(),
        )
        request = getattr(RequestFactory(), metodo)(f'/camiones-patio/{camion.id}/asociar/',
                                                   {'citacion_id': str(destino), '_empresa_id': str(empresa)})
        request.user = SimpleNamespace(id=7, username='operador_qa', is_authenticated=True,
                                       is_active=True, is_superuser=False)
        with ExitStack() as stack:
            def parche(objeto, nombre, **kwargs):
                return stack.enter_context(patch.object(objeto, nombre, **kwargs))
            parche(views, 'Verificar_empresa', return_value=empresa)
            parche(views.transaction, 'atomic', side_effect=lambda: nullcontext())
            lock_camion = parche(views.CAMION_PATIO.objects, 'select_for_update')
            get_camion = lock_camion.return_value.select_related.return_value.prefetch_related.return_value.get
            get_camion.return_value = camion
            duplicados = parche(views.CAMION_PATIO.objects, 'filter')
            duplicados.return_value.exclude.return_value.exists.return_value = destino_ocupado
            lock_citacion = parche(views.CITACION.objects, 'select_for_update')
            get_citacion = lock_citacion.return_value.select_related.return_value.get
            get_citacion.return_value = citacion
            if otra_empresa:
                get_citacion.side_effect = views.CITACION.DoesNotExist
            parche(views.CITACION.objects, 'filter').return_value.exists.return_value = False
            parche(views, 'usuario_puede_asociar_camion_patio', return_value=permiso)
            parche(views, '_es_camion_despacho_patio', return_value=tipo == 'DESPACHO')
            parche(views, 'usuario_es_asistente_despacho_empresa', return_value=tipo == 'DESPACHO')
            parche(views, '_es_camion_despacho_terramar_principal', return_value=False)
            parche(views, '_trazabilidad_guardia_multiple_sin_destino', return_value=None)
            parche(views, 'citacion_disponible_para_asociar_camion_patio', return_value=True)
            parche(views, '_validar_datos_asociacion_camion_despacho_sbh', return_value={
                'valido': True, 'errores': [], 'campos': [], 'conductor': SimpleNamespace(id=41),
            })
            parche(views, 'resolver_notificaciones_camion_patio_asistente_despacho', return_value=0)
            asociar = parche(views, '_asociar_camion_patio_a_citacion', return_value={
                'datos_guardados': [1], 'adjuntos_guardados': [],
                'log_asociacion': SimpleNamespace(id=1), 'siguiente_etapa': SimpleNamespace(ET_CCODIGO='REVISION'),
            })
            respuesta = views.CAMION_PATIO_ASOCIAR(request, camion.id)
            return respuesta, asociar, get_camion, get_citacion

    def test_recepcion_y_despacho_ambas_empresas_envian_fila_seleccionada(self):
        for empresa in (1, 2):
            for tipo in ('RECEPCION', 'DESPACHO'):
                with self.subTest(empresa=empresa, tipo=tipo):
                    respuesta, asociar, get_camion, get_citacion = self.ejecutar(empresa=empresa, tipo=tipo, destino=39492)
                    self.assertEqual(respuesta.status_code, 200, respuesta.content)
                    self.assertEqual(json.loads(respuesta.content)['citacion_id'], 39492)
                    get_camion.assert_called_once_with(pk=633, EP_NID_id=empresa)
                    get_citacion.assert_called_once_with(pk='39492', EP_NID_id=empresa, CI_BHABILITADO=True)
                    self.assertEqual(asociar.call_args.kwargs['citacion'].id, 39492)
                    self.assertEqual(asociar.call_args.kwargs['camion'].id, 633)
                    self.assertEqual(asociar.call_args.kwargs['empresa'].id, empresa)

    def test_sin_permiso_no_asocia(self):
        respuesta, asociar, _, _ = self.ejecutar(permiso=False)
        self.assertEqual(respuesta.status_code, 403)
        asociar.assert_not_called()

    def test_patio_previamente_asociado_o_retirado_no_se_reutiliza(self):
        for estado in ('ASOCIADO_CITACION', 'RECHAZADO', 'CANCELADO'):
            with self.subTest(estado=estado):
                respuesta, asociar, _, _ = self.ejecutar(estado=estado)
                self.assertEqual(respuesta.status_code, 409)
                asociar.assert_not_called()

    def test_citacion_de_otra_empresa_no_se_recupera_ni_asocia(self):
        respuesta, asociar, _, get_citacion = self.ejecutar(otra_empresa=True)
        self.assertEqual(respuesta.status_code, 404)
        get_citacion.assert_called_once_with(pk='39504', EP_NID_id=1, CI_BHABILITADO=True)
        asociar.assert_not_called()

    def test_destino_con_otro_patio_asociado_no_se_sobrescribe(self):
        respuesta, asociar, _, _ = self.ejecutar(destino_ocupado=True)
        self.assertEqual(respuesta.status_code, 409)
        asociar.assert_not_called()

    def test_abrir_mediante_get_no_asocia(self):
        respuesta, asociar, _, _ = self.ejecutar(metodo='get')
        self.assertEqual(respuesta.status_code, 405)
        asociar.assert_not_called()
