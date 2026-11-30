from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, TestCase

from apps.home import views


class CamionPatioRetirarViewTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.url = '/camiones-patio/17/retirar/'
        self.admin = SimpleNamespace(id=1, is_superuser=True, has_perm=lambda perm: False)
        self.normal = SimpleNamespace(id=2, is_superuser=False, has_perm=lambda perm: False)

    def test_get_no_elimina(self):
        request = self.factory.get(self.url)
        request.user = self.admin
        with patch.object(views, 'Verificar_empresa') as empresa, patch.object(
            views.CAMION_PATIO.objects, 'select_for_update'
        ) as manager:
            response = views.CAMION_PATIO_RETIRAR(request, 17)
        self.assertEqual(response.status_code, 405)
        empresa.assert_not_called()
        manager.assert_not_called()

    def test_usuario_normal_no_puede_retirar(self):
        request = self.factory.post(self.url)
        request.user = self.normal
        with patch.object(views, 'Verificar_empresa') as empresa:
            response = views.CAMION_PATIO_RETIRAR(request, 17)
        self.assertEqual(response.status_code, 403)
        empresa.assert_not_called()

    def test_admin_retiro_con_historial_cancela_y_audita(self):
        request = self.factory.post(self.url)
        request.user = self.admin
        empresa = MagicMock(id=1)
        camion = MagicMock(
            id=17,
            pk=17,
            EP_NID_id=1,
            EP_NID=empresa,
            CI_NID_id=38629,
            CPA_CPATENTE='JWRS50',
            CPA_CESTADO=views.CAMION_PATIO.ESTADO_ASOCIADO_CITACION,
            CPA_FFECHALLEGADA='2026-08-04 10:00',
        )
        manager = MagicMock()
        manager.select_related.return_value.select_for_update.return_value.get.return_value = camion
        with patch.object(views, 'Verificar_empresa', return_value=1), patch.object(
            views.CAMION_PATIO, 'objects', manager
        ), patch.object(
            views, '_condicion_eliminacion_camion_patio', return_value=(False, 'Tiene citacion asociada.')
        ), patch.object(views, 'registrar_log_camion_no_planificado') as audit:
            response = views.CAMION_PATIO_RETIRAR(request, 17)

        self.assertEqual(response.status_code, 200)
        payload = __import__('json').loads(response.content)
        self.assertTrue(payload['success'])
        self.assertEqual(payload['accion'], 'CANCELADO')
        self.assertEqual(camion.CPA_CESTADO, views.CAMION_PATIO.ESTADO_CANCELADO)
        camion.save.assert_called_once_with(
            update_fields=['CPA_CESTADO', 'CPA_FFECHAACTUALIZACION']
        )
        camion.delete.assert_not_called()
        audit.assert_called_once()
        self.assertIn('CAMION_PATIO #17', audit.call_args.args[3])
        self.assertIn('citaciones asociadas o históricas #38629', audit.call_args.args[3])
        self.assertEqual(audit.call_args.args[4], 17)
        self.assertEqual(audit.call_args.args[5], 'JWRS50')

    def test_registro_sin_historial_se_elimina_fisicamente(self):
        request = self.factory.post(self.url)
        request.user = self.admin
        empresa = MagicMock(id=1)
        camion = MagicMock(
            id=17,
            pk=17,
            EP_NID_id=1,
            EP_NID=empresa,
            CI_NID_id=None,
            CPA_CPATENTE='JWRS50',
            CPA_CESTADO=views.CAMION_PATIO.ESTADO_PENDIENTE_ASOCIACION,
            CPA_FFECHALLEGADA='2026-08-04 10:00',
        )
        manager = MagicMock()
        manager.select_related.return_value.select_for_update.return_value.get.return_value = camion
        with patch.object(views, 'Verificar_empresa', return_value=1), patch.object(
            views.CAMION_PATIO, 'objects', manager
        ), patch.object(
            views, '_condicion_eliminacion_camion_patio', return_value=(True, '')
        ), patch.object(
            views.CAMION_PATIO_ADJUNTO.objects, 'filter'
        ) as adjuntos_filter, patch.object(
            views.CAMION_PATIO_TRAZABILIDAD_PLANIFICACION.objects, 'filter'
        ) as trazas_filter, patch.object(
            views.transaction, 'on_commit'
        ), patch.object(views, 'registrar_log_camion_no_planificado'):
            adjuntos_filter.return_value.only.return_value = []
            trazas_filter.return_value.count.return_value = 0
            response = views.CAMION_PATIO_RETIRAR(request, 17)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(__import__('json').loads(response.content)['accion'], 'ELIMINADO')
        manager.select_related.assert_called_once_with('EP_NID', 'CI_NID', 'US_ASOCIA_ID')
        manager.select_related.return_value.select_for_update.assert_called_once_with(of=('self',))
        camion.delete.assert_called_once_with()

    def test_empresa_distinta_no_se_elimina(self):
        request = self.factory.post(self.url)
        request.user = self.admin
        manager = MagicMock()
        manager.select_related.return_value.select_for_update.return_value.get.side_effect = views.CAMION_PATIO.DoesNotExist
        with patch.object(views, 'Verificar_empresa', return_value=1), patch.object(
            views.CAMION_PATIO, 'objects', manager
        ):
            response = views.CAMION_PATIO_RETIRAR(request, 17)
        self.assertEqual(response.status_code, 404)
