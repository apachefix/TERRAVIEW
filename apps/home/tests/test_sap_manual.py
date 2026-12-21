from datetime import timedelta
from io import BytesIO
from pypdf import PdfWriter
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.home import models as m, views
from apps.home.services import sap_manual as manual
from apps.home.services.permisos_planificacion import PERFIL_PRIORIZAR_PLANIFICACION_SBH


class SAPManualTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa = m.EMPRESA.objects.create(id=2, EP_CRAZONSOCIAL='ACEITES SBH', EP_CRUT='2-9',
            EP_CBASEDATOS='sintetica', EP_CUSUARIOSBD='test', EP_CPORT='5432')
        cls.otra = m.EMPRESA.objects.create(id=1, EP_CRAZONSOCIAL='TERRAMAR', EP_CRUT='1-9',
            EP_CBASEDATOS='sintetica1', EP_CUSUARIOSBD='test', EP_CPORT='5432')
        m.ITEM.objects.create(EP_NID=cls.empresa, IT_CCODIGO='SINT', IT_CNOMBRE='Aceite sintetico', IT_BTRAZABILIDAD_SERNAPESCA=True)
        cls.actores = {}
        for nombre, perfiles in {
            'plan': ['PLAN', PERFIL_PRIORIZAR_PLANIFICACION_SBH],
            'recepcion': ['ASISTENTE RECEPCION'],
            'despacho': ['ASISTENTE DESPACHO'],
            'guardia': ['GUARDIA'],
            'porteria': ['GUARDIA PORTERIA'],
            'romana': ['OPERADOR ROMANA'],
            'cd': ['ASISTENTE C D'],
            'sala': ['SALA CONTROL'],
            'calidad': ['CALIDAD'],
            'solo_despacho': ['PLAN', 'ASISTENTE DESPACHO'],
        }.items():
            user = get_user_model().objects.create_user('sintetico_' + nombre)
            m.USERS_EMPRESA.objects.create(US_NID=user, EP_NID=cls.empresa)
            for codigo in perfiles:
                perfil, _ = m.PERFIL.objects.get_or_create(PR_CCODIGO=codigo,
                    defaults={'US_NID': user, 'PR_CNOMBRE': codigo, 'PR_BHABILITADO': True})
                m.PERFIL_USUARIO.objects.create(US_NID=user, PR_NID=perfil, PE_BHABILITADO=True)
            cls.actores[nombre] = user
        m.USERS_EMPRESA.objects.create(US_NID=cls.actores['plan'], EP_NID=cls.otra)

    def setUp(self):
        self.ahora = timezone.now().replace(second=0, microsecond=0) - timedelta(hours=2)
        carpeta = TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        parche = patch.object(views, 'EXPEDIENTE_CITACION_ROOT', carpeta.name)
        parche.start()
        self.addCleanup(parche.stop)
        # Ninguna llamada de red durante el recorrido de negocio.
        red = patch('socket.socket.connect', side_effect=AssertionError('Conexion externa'))
        red.start()
        self.addCleanup(red.stop)
        for funcion in ('obtener_clientes_aceite', 'crear_borrador_sap_recepcion_interno',
                        '_actualizar_sap_despacho_post_pesaje', '_seleccionar_ticket_operacional'):
            parche = patch.object(views, funcion, side_effect=AssertionError('Integracion llamada: ' + funcion))
            parche.start()
            self.addCleanup(parche.stop)

    def login(self, clave, empresa=2):
        self.client.force_login(self.actores[clave])
        sesion = self.client.session
        sesion['empresa_id'] = empresa
        sesion.save()

    def crear(self, tipo, variante=None, apertura=True):
        self.login('plan')
        url = reverse('sap_manual_planificar', args=[tipo.lower()])
        datos = {'fecha': (timezone.localtime() + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M'),
            'socio':'Socio sintetico','codigo':'SINT','producto':'Aceite sintetico','cantidad':'20000',
            'almacen':'SBH','ubicacion':'TK05','destino':'Destino sintetico','apertura_lote':'SI' if apertura else 'NO',
            'observacion':'Movimiento fuera de integracion','clave':str(uuid4())}
        if variante:
            datos.update(variante=variante, bodega_externa='BODEGA SINTETICA')
        respuesta = self.client.post(url, datos)
        self.assertEqual(respuesta.status_code, 302, respuesta.context['form'].errors if respuesta.context else respuesta.content[:500])
        codigo = manual.VARIANTES[tipo][variante][0] if variante else manual.CODIGOS[tipo]
        citacion = m.CITACION.objects.get(SC_NID__SE_CCODIGO=codigo)
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.assertEqual(m.CITACION.objects.filter(SC_NID=citacion.SC_NID).count(), 1)
        self.assertTrue(manual.es_manual(citacion))
        self.assertContains(self.client.get(reverse('seguimiento_operacional')), 'SAP manual')
        return citacion

    def pdf(self, nombre):
        salida = BytesIO()
        escritor = PdfWriter()
        escritor.add_blank_page(width=200, height=200)
        escritor.add_metadata({'/Title': nombre})
        escritor.write(salida)
        return SimpleUploadedFile(nombre+'.pdf', salida.getvalue(), content_type='application/pdf')

    def registrar(self, citacion, actor, datos, esperado=302, transicion=True):
        self.login(actor)
        citacion.refresh_from_db()
        url = reverse('sap_manual_citacion', args=[citacion.pk])
        etapa = citacion.ETAPA_ACTUAL
        self.ahora += timedelta(minutes=1)
        with patch('django.utils.timezone.now', return_value=self.ahora):
            respuesta = self.client.post(url, {'etapa':etapa.pk, 'observacion':'Prueba', **datos})
        self.assertEqual(respuesta.status_code, esperado, respuesta.context['form'].errors if respuesta.context and respuesta.context['form'] else respuesta.content[:700])
        citacion.refresh_from_db()
        if esperado == 302 and transicion:
            self.assertTrue(m.ETAPA_LOG.objects.filter(CI_NID=citacion, ET_NID=etapa, US_FIN_ID=self.actores[actor]).exists())
            self.assertFalse(m.NOTIFICACION.objects.filter(NOT_CURL=manual._url(citacion, etapa), NOT_BREAD=False).exists())
        return etapa

    def recorrido(self, tipo, variante=None, apertura=True):
        citacion = self.crear(tipo, variante, apertura)
        equivalente = manual.variante_citacion(citacion)
        externa = manual.es_bodega_externa(equivalente)
        patio = equivalente == 'RECEPCION_ESTANQUE_SBH_PATIO'
        requiere_mop = manual.requiere_mop(citacion)
        inspeccion = equivalente == 'EST_SBH_CLIENTE'
        recepcion = tipo == 'RECEPCION'
        asistente = 'recepcion' if recepcion else 'despacho'
        self.login(asistente)
        bandeja = self.client.get(reverse('cit_listall_recepciones'), {'contexto':'operacion_planta','tipo':tipo})
        self.assertContains(bandeja, 'SAP manual')
        self.assertTrue(m.NOTIFICACION.objects.filter(USER_RECEIVER_ID=self.actores[asistente],
            NOT_CURL=manual._url(citacion, citacion.ETAPA_ACTUAL)).exists())
        llegada = {'patente':'SINT12','conductor':'Persona Sintetica','rut_conductor':'11111111-1',
            'telefono':'912345678','ejes':'5','transportista':'Transporte cliente','rut_transportista':'11111111-1','modalidad':'CLIENTE'}
        if recepcion:
            llegada.update({'folio':'123','guia':self.pdf('guia')})
            if apertura:
                llegada['sui']='SUI-SINT'
        self.registrar(citacion, 'plan', llegada, esperado=403)
        if recepcion:
            llegada['guia'] = self.pdf('guia')
        etapa = self.registrar(citacion, asistente, llegada)
        cantidad = m.NOTIFICACION.objects.count()
        self.login(asistente)
        self.assertNotEqual(self.client.post(reverse('sap_manual_citacion', args=[citacion.pk]), {'etapa':etapa.pk}).status_code, 302)
        self.assertEqual(m.NOTIFICACION.objects.count(), cantidad)
        self.registrar(citacion, 'guardia', {'conforme':'on'})
        if patio:
            self.registrar(citacion, 'calidad', {'conforme':'on'})
            self.registrar(citacion, 'calidad', {'conforme':'on'})
            self.registrar(citacion, 'calidad', {'resultado':'APROBADO','calidad':self.pdf('calidad')})
            self.registrar(citacion, 'cd', {'conforme':'on'})
            self.assertEqual(citacion.muestreos_patio.get().resultado,'APROBADO')
        self.registrar(citacion, 'porteria', {'conforme':'on'})
        entrada = '32000' if recepcion else '12000'
        salida = '12000' if recepcion else '32000'
        self.registrar(citacion, 'romana', {'peso':entrada,'folio':'ENT-1','patente':'SINT12','fecha_ticket':self.ahora.isoformat()}, esperado=400)
        self.registrar(citacion, 'romana', {'peso':entrada,'folio':'ENT-1','patente':'SINT12','fecha_ticket':self.ahora.isoformat(),'ticket':self.pdf('ent')})
        if recepcion and not patio:
            self.registrar(citacion, 'cd', {'conforme':'on'})
            self.registrar(citacion, 'calidad', {'resultado':'APROBADO','calidad':self.pdf('calidad')})
            self.registrar(citacion, 'cd', {'conforme':'on'})
        elif inspeccion:
            self.registrar(citacion, 'cd', {key:'CUMPLE' for key, _, _ in views.CRITERIOS_INICIO_CARGA})
        if externa:
            self.registrar(citacion, 'cd' if recepcion else 'recepcion',
                {'lote':'LOTE-1','conforme':'on'})
            self.assertEqual(citacion.camiones_patio.get().CPA_CESTADO, m.CAMION_PATIO.ESTADO_FUERA_TEMPORAL)
            self.registrar(citacion, 'porteria', {'conforme':'on'})
            self.assertEqual(citacion.camiones_patio.get().CPA_CESTADO, m.CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        else:
            carga = 'cd' if recepcion or inspeccion else 'sala'
            self.registrar(citacion, carga, {'ubicacion':'TK05','lote':'LOTE-1','conforme':'on',
                'accion':'inicio','inicio_ciclo':self.ahora.isoformat()}, transicion=False)
            if recepcion:
                self.assertTrue(m.ESTANQUE_RESERVA.objects.filter(CI_NID=citacion,
                    ER_CESTADO=m.ESTANQUE_RESERVA.ESTADO_OCUPADO).exists())
            self.registrar(citacion, carga, {'accion':'fin','fin_ciclo':self.ahora.isoformat(),'conforme':'on'})
        datos = {'peso':entrada,'folio':'SAL-1','patente':'SINT12','fecha_ticket':self.ahora.isoformat(),'ticket':self.pdf('sal')}
        if requiere_mop:
            datos['mop'] = self.pdf('mop')
        self.registrar(citacion, 'romana', datos, esperado=409)
        datos.update({'peso':salida,'fecha_ticket':self.ahora.isoformat(),'ticket':self.pdf('sal')})
        if requiere_mop:
            datos['mop'] = self.pdf('mop')
        self.registrar(citacion, 'romana', datos)
        if not recepcion:
            if not externa:
                self.registrar(citacion, 'cd', {'sellos':'SELLO-1','conforme':'on'})
            self.registrar(citacion, 'cd', {'tipo_documento':'FE','folio':'456','guia':self.pdf('factura'),'lote':'LOTE-1'})
            self.assertEqual(citacion.documentos_expediente.filter(CD_CTIPO='TICKET_MOP_MANUAL').exists(), requiere_mop)
        actor_sap = 'recepcion' if recepcion else 'cd'
        self.registrar(citacion, actor_sap, {'conforme':'on'}, esperado=400)
        sufijo = ' | 44970 | 2026-01-01 | 2027-01-01' if recepcion and apertura else ''
        if recepcion and apertura:
            self.registrar(citacion, actor_sap, {'referencia':'SAP-123',
                'lotes_finales':'LOTE-1 | 20000 | 44970 | 2027-01-01 | 2026-01-01','conforme':'on'}, esperado=409)
        self.registrar(citacion, actor_sap, {'referencia':'SAP-123','lotes_finales':'LOTE-1 | 10000'+sufijo,'conforme':'on'}, esperado=409)
        self.registrar(citacion, actor_sap, {'referencia':'SAP-123','lotes_finales':'LOTE-1 | 20000'+sufijo,'conforme':'on'})
        if recepcion:
            self.assertEqual(bool(manual.valor(citacion, 'MANUAL_LOTES_TRAZABILIDAD')), apertura)
        self.registrar(citacion, asistente if recepcion or inspeccion else 'recepcion', {'conforme':'on'})
        self.registrar(citacion, 'porteria', {'conforme':'on'})
        self.assertEqual(citacion.CI_CESTADO, 'TERMINADO')
        self.assertTrue(citacion.CI_BCONFORME)
        self.assertEqual(citacion.camiones_patio.get().CPA_CESTADO, m.CAMION_PATIO.ESTADO_SALIDA_CONFIRMADA)
        dato = m.DATO_OPERACION.objects.get(CI_NID=citacion, CAMP_NID__CA_CCODIGO='MANUAL_REFERENCIA_SAP')
        self.assertEqual(dato.DO_CVALOR, 'SAP-123')
        self.assertEqual(dato.US_NID, self.actores[actor_sap])
        self.assertIsNotNone(dato.DO_FFECHAREGISTRO)
        self.assertEqual(float(manual.valor(citacion, 'MANUAL_PESO_NETO')), 20000)
        self.assertEqual(m.DATO_OPERACION.objects.get(CI_NID=citacion, CAMP_NID__CA_CCODIGO='MANUAL_PESO_NETO').DO_NPESO, 20000)
        self.assertEqual(m.NOTIFICACION.objects.filter(NOT_BREAD=False).count(), 0)

    def test_recepcion_completa(self):
        self.recorrido('RECEPCION')

    def test_despacho_completo(self):
        self.recorrido('DESPACHO')

    def test_permisos_empresa_y_alcance(self):
        self.login('plan', 1)
        self.assertEqual(self.client.get(reverse('sap_manual_planificar', args=['recepcion'])).status_code, 403)
        self.login('solo_despacho')
        self.assertEqual(self.client.get(reverse('sap_manual_planificar', args=['recepcion'])).status_code, 403)
        respuesta = self.client.get(reverse('sap_manual_planificar', args=['despacho']))
        self.assertContains(respuesta, 'SAP manual')
        self.assertNotContains(respuesta, reverse('sap_manual_planificar', args=['recepcion']))
        self.login('plan')
        respuesta = self.client.get(reverse('sap_manual_planificar', args=['recepcion']))
        self.assertContains(respuesta, reverse('sap_manual_planificar', args=['recepcion']))
        self.assertContains(respuesta, reverse('sap_manual_planificar', args=['despacho']))
        self.login('recepcion')
        self.assertEqual(self.client.get(reverse('sap_manual_planificar', args=['recepcion'])).status_code, 403)

    def test_rechazo_inspeccion_y_salida(self):
        citacion = self.crear('DESPACHO')
        self.registrar(citacion, 'despacho', {'patente':'RECH12','conductor':'Persona Sintetica',
            'rut_conductor':'11111111-1','telefono':'912345678','ejes':'5',
            'transportista':'Transporte cliente','rut_transportista':'11111111-1','modalidad':'CLIENTE'})
        self.registrar(citacion, 'guardia', {'conforme':'on'})
        self.registrar(citacion, 'porteria', {'conforme':'on'})
        self.registrar(citacion, 'romana', {'peso':'12000','folio':'ENT-2','patente':'RECH12',
            'fecha_ticket':self.ahora.isoformat(),'ticket':self.pdf('ent')})
        controles = {key:'CUMPLE' for key, _, _ in views.CRITERIOS_INICIO_CARGA}
        controles['limpieza_equipo'] = 'NO_CUMPLE'
        self.registrar(citacion, 'cd', controles)
        self.assertEqual(manual.paso_actual(citacion)[0], manual.AUTORIZAR)
        self.registrar(citacion, 'despacho', {'conforme':'on'})
        self.registrar(citacion, 'porteria', {'conforme':'on'})
        self.assertEqual(citacion.CI_CESTADO, 'RECHAZADO')
        self.assertFalse(citacion.CI_BCONFORME)
        self.assertFalse(manual.valor(citacion, 'MANUAL_REFERENCIA_SAP'))

    def test_bloqueo_operaciones_integradas_y_empresa(self):
        citacion = self.crear('RECEPCION')
        self.login('plan', 1)
        url = reverse('sap_manual_citacion', args=[citacion.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(reverse('cit_listone', args=[citacion.pk])).status_code, 403)
        self.login('plan')
        self.assertEqual(self.client.get(reverse('cit_listone', args=[citacion.pk])).status_code, 302)
        self.assertEqual(self.client.get(reverse('cit_iniciar_secuencia', args=[citacion.pk])).status_code, 409)
        self.assertFalse(views.queryset_secuencias_recepcion_sbh_por_flujo(2, 'INGRESO_MERCADERIA').filter(pk=citacion.SC_NID_id).exists())

    def test_recepcion_bodega_externa(self):
        self.recorrido('RECEPCION', 'RECEPCION_BODEGA_EXTERNA')

    def test_recepcion_trasvasije(self):
        self.recorrido('RECEPCION', 'RECEPCION_TRASVASIJE')

    def test_despacho_bodega_externa(self):
        self.recorrido('DESPACHO', 'BODEGA_EXTERNA_CLIENTE')

    def test_despacho_trasvasije(self):
        self.recorrido('DESPACHO', 'TRASVASIJE_CLIENTE')

    def test_despacho_patio(self):
        self.recorrido('DESPACHO', 'BODEGA_PATIO_CLIENTE')

    def test_recepcion_estanque_calidad_patio(self):
        self.recorrido('RECEPCION', 'RECEPCION_ESTANQUE_SBH_PATIO')

    def test_recepcion_sin_apertura_forzada_por_maestro(self):
        m.ITEM.objects.filter(EP_NID=self.empresa,IT_CCODIGO='SINT').update(IT_BTRAZABILIDAD_SERNAPESCA=False)
        self.recorrido('RECEPCION', apertura=False)
