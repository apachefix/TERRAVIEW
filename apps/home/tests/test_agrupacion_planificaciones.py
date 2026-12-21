"""Agrupacion por plan con fechas iguales y reingreso de sesion."""
import copy
from django.test import TestCase
from django.urls import reverse
from apps.home.models import CITACION
from apps.home.tests import test_transferencia_sbh_peso_revision as fixture


class AgrupacionPlanificacionesTests(TestCase):
    setUpTestData = classmethod(fixture.TransferenciaSbhPesoRevisionTests.setUpTestData.__func__)

    def test_planes_distintos_misma_fecha_y_carpeta_original_con_tres_cupos(self):
        original = self.citacion.PL_NID
        original.PL_NCANTIDADCUPOS = 3
        original.save()
        self.secuencia.SE_CCODIGO = 'RECEPCION_PROSESA_PISO_1'
        self.secuencia.save()
        otra_secuencia = copy.copy(self.secuencia)
        otra_secuencia.pk = None
        otra_secuencia.SE_CCODIGO = 'RECEPCION_BODEGA_EXTERNA'
        otra_secuencia.save()
        ids = [self.citacion.pk]
        for cupo, secuencia in [(2, otra_secuencia), (3, self.secuencia)]:
            c = copy.copy(self.citacion)
            c.pk = None
            c.CI_NCUPO = cupo
            c.SC_NID = secuencia
            c.save()
            ids.append(c.pk)
        qa = copy.copy(original)
        qa.pk = None
        qa.PL_NCANTIDADCUPOS = 1
        qa.save()
        c = copy.copy(self.citacion)
        c.pk = None
        c.PL_NID = qa
        c.CI_CCOMENTARIO = 'QA'
        c.save()
        self.client.force_login(self.ar)
        url = reverse('pla_listall')
        params = {'_empresa_id': 2, 'tipo': 'RECEPCION', 'flujo': 'INGRESO_MERCADERIA'}
        for _ in range(2):
            response = self.client.get(url, params)
            self.assertEqual(response.status_code, 200)
            planes = list(response.context['object_list'])
            self.assertEqual([p.pk for p in planes], [original.pk, qa.pk])
            self.assertEqual([p.TOTAL_CITACIONES for p in planes], [3, 1])
            self.assertEqual([c.pk for c in planes[0]._citaciones_tipo_planificacion], ids)
            busqueda_citaciones = ', '.join(map(str, ids))
            self.assertContains(response, f'<td data-search="{original.pk} {busqueda_citaciones}">{original.pk}</td>', html=True)
            self.assertNotContains(response, '<th>CITACIONES</th>', html=True)
            self.assertContains(response, f'{reverse("pla_listone", args=[original.pk])}?_empresa_id=2&tipo=RECEPCION&flujo=INGRESO_MERCADERIA')
            self.client.logout()
            self.client.force_login(self.ar)
        self.assertEqual(CITACION.objects.filter(PL_NID=original).count(), 3)
        self.assertEqual(CITACION.objects.filter(PL_NID=qa).count(), 1)
