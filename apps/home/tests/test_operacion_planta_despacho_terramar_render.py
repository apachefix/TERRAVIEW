import json
import re
from datetime import time
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.home import views
from apps.home.models import (
    CALENDARIO,
    CAMPO,
    CITACION,
    CITACION_DESPACHO_DETALLE,
    DATO_OPERACION,
    DETALLE_SECUENCIA,
    EMPRESA,
    ETAPA,
    OPERACION_PLANTA_LOG,
    NOTIFICACION,
    PERFIL,
    PERFIL_USUARIO,
    PLANIFICACION,
    SECUENCIA,
    SYSLOGGER,
    USERS_EMPRESA,
)


class OperacionPlantaDespachoTerramarRenderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        propietario = User.objects.create_user('owner_despacho_terramar_render')
        cls.propietario = propietario
        cls.bodega = User.objects.create_user('CVALENZUELA_RENDER', password='test')
        cls.romana = User.objects.create_user('OPERADOR_ROMANA_RENDER', password='test')
        cls.guardia = User.objects.create_user('GUARDIA_RELLENO_RENDER', password='test')
        cls.bodega_dos = User.objects.create_user('BODEGA_RELLENO_RENDER_2', password='test')
        cls.recepcion = User.objects.create_user('RECEPCION_RELLENO_RENDER', password='test')
        cls.despacho = User.objects.create_user('DESPACHO_RELLENO_RENDER', password='test')
        cls.empresa = EMPRESA.objects.create(
            id=1,
            EP_CRAZONSOCIAL='TERRAMAR CHILE',
            EP_CRUT='1-9',
            EP_CBASEDATOS='terramar_test',
            EP_CUSUARIOSBD='test',
            EP_CPORT='5432',
        )
        USERS_EMPRESA.objects.create(US_NID=cls.bodega, EP_NID=cls.empresa)
        USERS_EMPRESA.objects.create(US_NID=cls.romana, EP_NID=cls.empresa)
        for usuario in (cls.guardia, cls.bodega_dos, cls.recepcion, cls.despacho):
            USERS_EMPRESA.objects.create(US_NID=usuario, EP_NID=cls.empresa)
        perfil = PERFIL.objects.create(
            US_NID=propietario,
            PR_CCODIGO='ASISTENTE_BODEGA',
            PR_CNOMBRE='Asistente Bodega',
            PR_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=cls.bodega,
            PR_NID=perfil,
            PE_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(US_NID=cls.bodega_dos, PR_NID=perfil, PE_BHABILITADO=True)
        perfil_romana = PERFIL.objects.create(
            US_NID=propietario,
            PR_CCODIGO='OPERADOR ROMANA',
            PR_CNOMBRE='Operador Romana',
            PR_BHABILITADO=True,
        )
        PERFIL_USUARIO.objects.create(
            US_NID=cls.romana,
            PR_NID=perfil_romana,
            PE_BHABILITADO=True,
        )
        for usuario, codigo, nombre in (
            (cls.guardia, 'GUARDIA_PORTERIA', 'Guardia Porteria'),
            (cls.recepcion, 'ASISTENTE_RECEPCION', 'Asistente Recepcion'),
            (cls.despacho, 'ASISTENTE_DESPACHO', 'Asistente Despacho'),
        ):
            perfil_usuario = PERFIL.objects.create(
                US_NID=propietario,
                PR_CCODIGO=codigo,
                PR_CNOMBRE=nombre,
                PR_BHABILITADO=True,
            )
            PERFIL_USUARIO.objects.create(
                US_NID=usuario,
                PR_NID=perfil_usuario,
                PE_BHABILITADO=True,
            )
        calendario = CALENDARIO.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            CA_CNOMBRE='Despacho Terramar render',
            CA_FHORA_APERTURA=time(8),
            CA_FHORA_CIERRE=time(18),
            CA_NDIA=1,
            CA_NMES=1,
            CA_NANO=2026,
            CA_NCANTIDADCUPOS=1,
        )
        planificacion = PLANIFICACION.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            CAL_NID=calendario,
            PL_CTIPOCUPO='DESPACHO',
            PL_FFECHAINICIO=timezone.now(),
            PL_NCANTIDADCUPOS=1,
        )
        secuencia = SECUENCIA.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            SE_CTIPO='DESPACHO',
            SE_CCODIGO='DESPACHO_TERRAMAR',
            SE_CNOMBRE='Despacho Terramar',
            SE_BHABILITADO=True,
        )
        etapa = ETAPA.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            ET_CTIPO='OPERACION',
            ET_CCODIGO='INICIO_CARGA',
            ET_CNOMBRE='Inicio Carga',
            ET_NCANTIDADMAXIMA=1,
            ET_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            SC_NID=secuencia,
            ET_NID=etapa,
            SE_NPASO=1,
            SE_BHABILITADO=True,
            SE_BOBLIGATORIO=True,
        )
        cls.citacion = CITACION.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            PL_NID=planificacion,
            SC_NID=secuencia,
            CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=1,
            CI_CTIPO='DESPACHO',
            CI_CESTADO='EN PROCESO',
        )
        CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID=cls.citacion,
            EP_NID=cls.empresa,
            US_NID=propietario,
            CDD_CPATENTE='ABC1223',
            CDD_CCONDUCTOR='JOSE BARRA',
            CDD_CEMPRESA_TRANSPORTE='TRANSPORTES SAEZ LIMITADA',
            CDD_CTRANSPORTE_A_CARGO='CLIENTE',
            CDD_CDESTINO='Coronel',
            CDD_CBODEGA='T2',
            CDD_CCONTENEDOR_CRT='1',
            CDD_CSAP_CLIENTE_NOMBRE='Ewos Chile Alimentos Limitada',
            CDD_CSAP_CODIGO_PRODUCTO='500029',
            CDD_CSAP_NOMBRE_PRODUCTO='HARINA DE PLUMA SS',
        )
        SYSLOGGER.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            LOG_FFECHAREGISTRO=timezone.now(),
            LOG_CMODULO='TEST',
            LOG_CDESCRIPCION='Ingreso autorizado',
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(cls.citacion.id),
        )
        secuencia_externa = SECUENCIA.objects.create(
            id=77,
            US_NID=propietario,
            EP_NID=cls.empresa,
            SE_CTIPO='DESPACHO',
            SE_CCODIGO='DESPACHO_TERRAMAR_BODEGA_EXTERNA',
            SE_CNOMBRE='Despacho Bodega externa',
            SE_BHABILITADO=True,
        )
        DETALLE_SECUENCIA.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            SC_NID=secuencia_externa,
            ET_NID=etapa,
            SE_NPASO=1,
            SE_BHABILITADO=True,
            SE_BOBLIGATORIO=True,
        )
        cls.citacion_externa = CITACION.objects.create(
            id=38808,
            US_NID=propietario,
            EP_NID=cls.empresa,
            PL_NID=planificacion,
            SC_NID=secuencia_externa,
            CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=2,
            CI_CTIPO='DESPACHO',
            CI_CESTADO='EN PROCESO',
        )
        CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID=cls.citacion_externa,
            EP_NID=cls.empresa,
            US_NID=propietario,
            CDD_CPATENTE='GHDS3332',
            CDD_CCONDUCTOR='Pedro Ruiz',
            CDD_CEMPRESA_TRANSPORTE='Sergio Rojas',
            CDD_CTRANSPORTE_A_CARGO='CLIENTE',
            CDD_CDESTINO='Bodega externa',
            CDD_CBODEGA='Externa',
            CDD_CCONTENEDOR_CRT='1',
            CDD_CSAP_CLIENTE_NOMBRE='Ewos Chile Alimentos Limitada',
            CDD_CSAP_CODIGO_PRODUCTO='500030',
            CDD_CSAP_NOMBRE_PRODUCTO='HARINA Y CARNE DE HUESO DE BOVINO 45% SS',
            CDD_BRELLENO=False,
        )
        SYSLOGGER.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            LOG_FFECHAREGISTRO=timezone.now(),
            LOG_CMODULO='TEST',
            LOG_CDESCRIPCION='Ingreso autorizado',
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(cls.citacion_externa.id),
        )
        cls.citacion_relleno = CITACION.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            PL_NID=planificacion,
            SC_NID=secuencia_externa,
            CI_FFECHAREGISTRO=timezone.now(),
            CI_FFECHACITACION=timezone.now(),
            CI_NCUPO=3,
            CI_CTIPO='DESPACHO',
            CI_CESTADO='EN PROCESO',
        )
        CITACION_DESPACHO_DETALLE.objects.create(
            CI_NID=cls.citacion_relleno,
            EP_NID=cls.empresa,
            US_NID=propietario,
            CDD_CPATENTE='RLLN123',
            CDD_CCONDUCTOR='Conductor Relleno',
            CDD_CEMPRESA_TRANSPORTE='Transporte Relleno',
            CDD_CTRANSPORTE_A_CARGO='CLIENTE',
            CDD_CDESTINO='Bodega externa',
            CDD_CBODEGA='Externa',
            CDD_CCONTENEDOR_CRT='CONT-1',
            CDD_CCONTENEDOR_2_CRT='CONT-2',
            CDD_BRELLENO=True,
        )
        SYSLOGGER.objects.create(
            US_NID=propietario,
            EP_NID=cls.empresa,
            LOG_FFECHAREGISTRO=timezone.now(),
            LOG_CMODULO='TEST',
            LOG_CDESCRIPCION='Ingreso autorizado',
            LOG_COPERACION='AUTORIZA_INGRESO_PLANTA',
            LOG_CADD1=str(cls.citacion_relleno.id),
        )

    @staticmethod
    def _html_paso(response, nombre_paso):
        html = response.content.decode()
        marcador = f'data-etapa-nombre="{nombre_paso}"'
        primera = html.index(marcador)
        segunda = html.index(marcador, primera + len(marcador))
        inicio = html.rfind('<div class="tab-pane', 0, segunda)
        fin = html.find('<div class="tab-pane', segunda + len(marcador))
        return html[inicio:fin if fin >= 0 else len(html)]

    def test_asistente_bodega_renderiza_despacho_terramar_y_sus_etapas(self):
        self.client.force_login(self.bodega)
        session = self.client.session
        session['empresa_id'] = 1
        session.save()

        response = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion.id]),
            {'empresa_id': 1, '_empresa_id': 1},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['nombre_flujo'], 'Despacho Terramar')
        self.assertEqual(
            [paso['nombre'] for paso in response.context['pasos']],
            [
                'Pesaje Entrada',
                'Ciclo Carga',
                'Pesaje Salida',
                'Documentación',
                'Confirmar Salida',
            ],
        )
        self.assertEqual(
            [paso['nombre'] for paso in response.context['pasos'] if paso['activo']],
            ['Pesaje Entrada'],
        )
        self.assertContains(response, 'ABC1223')
        pesaje_entrada = next(
            paso for paso in response.context['pasos']
            if paso['nombre'] == 'Pesaje Entrada'
        )
        self.assertFalse(pesaje_entrada['puede_editar'])
        self.assertFalse(pesaje_entrada['puede_obtener_ticket_pesaje'])

    def test_operador_romana_ve_panel_y_puede_obtener_ticket_entrada(self):
        self.client.force_login(self.romana)
        response = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion.id]),
            {'_empresa_id': 1},
        )

        self.assertEqual(response.status_code, 200)
        datos = {
            fila['label']: fila['value']
            for fila in response.context['datos_sistema_pesaje']
        }
        self.assertEqual(datos['Cliente'], 'Ewos Chile Alimentos Limitada')
        self.assertEqual(datos['Código'], '500029')
        self.assertEqual(datos['Producto'], 'HARINA DE PLUMA SS')
        self.assertEqual(datos['RUT conductor'], 'Sin información')
        self.assertEqual(datos['Contenedor / CRT'], '1')
        self.assertEqual(datos['Transportista'], 'TRANSPORTES SAEZ LIMITADA')
        self.assertEqual(datos['Patente'], 'ABC1223')
        pesaje_entrada = next(
            paso for paso in response.context['pasos']
            if paso['nombre'] == 'Pesaje Entrada'
        )
        self.assertTrue(pesaje_entrada['activo'])
        self.assertTrue(pesaje_entrada['puede_editar'])
        self.assertTrue(pesaje_entrada['puede_obtener_ticket_pesaje'])
        self.assertContains(response, 'Datos para sistema de pesaje')
        self.assertContains(response, 'Obtener ticket')

    def test_bodega_externa_38808_muestra_panel_real_y_conserva_permisos_romana(self):
        self.client.force_login(self.romana)
        response = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion_externa.id]),
            {'_empresa_id': 1},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.citacion_externa.SC_NID_id, 77)
        self.assertTrue(views._es_pesaje_entrada_objetivo(self.citacion_externa))
        datos = {
            fila['label']: fila['value']
            for fila in response.context['datos_sistema_pesaje']
        }
        self.assertEqual(datos, {
            'Cliente': 'Ewos Chile Alimentos Limitada',
            'Código': '500030',
            'Producto': 'HARINA Y CARNE DE HUESO DE BOVINO 45% SS',
            'Nombre conductor': 'Sin información',
            'RUT conductor': 'Sin información',
            'Transportista': 'Sergio Rojas',
            'Patente': 'GHDS3332',
            'Contenedor / CRT': '1',
            'Guía(s)': 'Sin información',
            'Observaciones': 'Sin información',
        })
        pesaje = next(paso for paso in response.context['pasos'] if paso['nombre'] == 'Pesaje Entrada')
        self.assertEqual(pesaje['responsable'], 'Operador Romana')
        self.assertTrue(pesaje['puede_editar'])
        self.assertTrue(pesaje['puede_obtener_ticket_pesaje'])
        self.assertContains(response, 'Datos para sistema de pesaje')
        self.assertContains(response, 'Copiar todo')

        self.client.force_login(self.bodega)
        solo_lectura = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion_externa.id]),
            {'_empresa_id': 1},
        )
        pesaje_bodega = next(
            paso for paso in solo_lectura.context['pasos'] if paso['nombre'] == 'Pesaje Entrada'
        )
        self.assertFalse(pesaje_bodega['puede_editar'])
        self.assertFalse(pesaje_bodega['puede_obtener_ticket_pesaje'])

    def test_bodega_externa_obtiene_congela_y_reemplaza_solo_ent(self):
        self.client.force_login(self.romana)
        fecha = timezone.localdate()
        nombre = f'COM_ENT_GHDS3332_{fecha:%y_%m_%d}_12_30.pdf'
        with TemporaryDirectory() as base:
            compartido = Path(base) / 'shared' / nombre
            compartido.parent.mkdir(parents=True)
            compartido.write_bytes(b'%PDF-1.4 ticket prueba')
            local = Path(base) / 'local'
            with patch('apps.home.views.TICKET_PESAJE_LOCAL_PATH', str(local)), \
                 patch('apps.home.views._buscar_ticket_pesaje_mas_reciente', return_value=str(compartido)), \
                 patch('apps.home.views._extraer_datos_ticket_pesaje', return_value={
                     'folio': '351274', 'peso_neto': 42600, 'observacion': 'PJE/AUTO',
                 }):
                obtener = self.client.get(
                    reverse('ajax_operacion_planta_obtener_ticket_pesaje'),
                    {
                        '_empresa_id': 1,
                        'citacion_id': self.citacion_externa.id,
                        'paso_nombre': 'Pesaje Entrada',
                    },
                )

                self.assertEqual(obtener.status_code, 200, obtener.content)
                payload = obtener.json()
                self.assertTrue(payload['valid'])
                dato_ent = DATO_OPERACION.objects.get(
                    CI_NID=self.citacion_externa,
                    CAMP_NID__CA_CCODIGO='OP_TICKET_PESAJE_ENT',
                )
                metadata = json.loads(dato_ent.DO_CVALOR)
                ruta_congelada = Path(metadata['ruta_real_pdf'])
                self.assertEqual(ruta_congelada.parent, local / 'citacion_38808')
                self.assertTrue(ruta_congelada.is_file())
                self.assertEqual(metadata['citacion_id'], 38808)
                self.assertEqual(metadata['patente'], 'GHDS3332')
                self.assertEqual(metadata['tipo_ticket'], 'ENT')
                self.assertEqual(metadata['paso_operacion'], 'Pesaje Entrada')

                with patch(
                    'apps.home.views._buscar_ticket_pesaje_mas_reciente',
                    side_effect=AssertionError('No debe buscar si ya existe un ENT congelado.'),
                ):
                    existente = self.client.get(
                        reverse('ajax_operacion_planta_obtener_ticket_pesaje'),
                        {
                            '_empresa_id': 1,
                            'citacion_id': self.citacion_externa.id,
                            'paso_nombre': 'Pesaje Entrada',
                        },
                    )
                self.assertEqual(existente.status_code, 200, existente.content)
                self.assertTrue(existente.json()['guardado'])
                self.assertEqual(existente.json()['dato_id'], dato_ent.id)
                pantalla = self.client.get(
                    reverse('operacion_planta_citacion', args=[self.citacion_externa.id]),
                    {'_empresa_id': 1},
                )
                self.assertContains(pantalla, 'Ticket ya congelado')

                campo_sal = CAMPO.objects.create(
                    US_NID=self.propietario,
                    EP_NID=self.empresa,
                    CA_CTIPO='NUMERO',
                    CA_CCODIGO='OP_TICKET_PESAJE_SAL',
                    CA_CETIQUETA='Ticket pesaje SAL',
                    CA_BHABILITADO=True,
                )
                dato_sal = DATO_OPERACION.objects.create(
                    US_NID=self.propietario,
                    EP_NID=self.empresa,
                    SC_NID=self.citacion_externa.SC_NID,
                    ET_NID=self.citacion_externa.ETAPA_ACTUAL,
                    CAMP_NID=campo_sal,
                    CI_NID=self.citacion_externa,
                    DO_CVALOR='{"tipo_ticket":"SAL"}',
                    DO_NPESO=50000,
                )
                log = OPERACION_PLANTA_LOG.objects.create(
                    US_NID=self.propietario,
                    EP_NID=self.empresa,
                    PL_NID=self.citacion_externa.PL_NID,
                    CI_NID=self.citacion_externa,
                    OPL_CPASO='LOG DE CONTROL',
                    OPL_CPERFIL_RESPONSABLE='SISTEMA',
                    OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
                )
                reemplazar = self.client.post(
                    reverse('ajax_operacion_planta_reemplazar_ticket_entrada'),
                    {'_empresa_id': 1, 'citacion_id': self.citacion_externa.id},
                )

                self.assertEqual(reemplazar.status_code, 200, reemplazar.content)
                self.assertFalse(DATO_OPERACION.objects.filter(pk=dato_ent.pk).exists())
                self.assertTrue(DATO_OPERACION.objects.filter(pk=dato_sal.pk).exists())
                self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(pk=log.pk).exists())
                self.assertTrue(ruta_congelada.is_file())

    def test_bodega_externa_finalizar_exige_ticket_valido(self):
        self.client.force_login(self.romana)
        url_finalizar = (
            reverse('operacion_planta_guardar_paso', args=[self.citacion_externa.id])
            + '?_empresa_id=1'
        )
        sin_ticket = self.client.post(url_finalizar, {'paso': 'Pesaje Entrada'})
        self.assertEqual(sin_ticket.status_code, 400, sin_ticket.content)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion_externa,
            OPL_CPASO='Pesaje Entrada',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        ).exists())

        fecha = timezone.localdate()
        nombre = f'COM_ENT_GHDS3332_{fecha:%y_%m_%d}_12_30.pdf'
        with TemporaryDirectory() as base:
            compartido = Path(base) / 'shared' / nombre
            compartido.parent.mkdir(parents=True)
            compartido.write_bytes(b'%PDF-1.4 ticket prueba')
            local = Path(base) / 'local'
            with patch('apps.home.views.TICKET_PESAJE_LOCAL_PATH', str(local)), \
                 patch('apps.home.views._buscar_ticket_pesaje_mas_reciente', return_value=str(compartido)), \
                 patch('apps.home.views._extraer_datos_ticket_pesaje', return_value={
                     'folio': '351274', 'peso_neto': 42600, 'observacion': '',
                 }):
                obtener = self.client.get(
                    reverse('ajax_operacion_planta_obtener_ticket_pesaje'),
                    {'_empresa_id': 1, 'citacion_id': 38808, 'paso_nombre': 'Pesaje Entrada'},
                )
                self.assertEqual(obtener.status_code, 200, obtener.content)
                finalizar = self.client.post(url_finalizar, {'paso': 'Pesaje Entrada'})

                self.assertEqual(finalizar.status_code, 200, finalizar.content)
                self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(
                    CI_NID=self.citacion_externa,
                    OPL_CPASO='Pesaje Entrada',
                    OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
                ).exists())

    def test_obtiene_congela_y_reemplaza_solo_ent_en_despacho_terramar(self):
        self.client.force_login(self.romana)
        fecha = timezone.localdate()
        nombre = f'COM_ENT_ABC1223_{fecha:%y_%m_%d}_12_30.pdf'
        with TemporaryDirectory() as base:
            compartido = Path(base) / 'shared' / nombre
            compartido.parent.mkdir(parents=True)
            compartido.write_bytes(b'%PDF-1.4 ticket prueba')
            local = Path(base) / 'local'
            with patch('apps.home.views.TICKET_PESAJE_LOCAL_PATH', str(local)), \
                 patch('apps.home.views._buscar_ticket_pesaje_mas_reciente', return_value=str(compartido)), \
                 patch('apps.home.views._extraer_datos_ticket_pesaje', return_value={
                     'folio': '351273', 'peso_neto': 42550, 'observacion': 'PJE/AUTO',
                 }):
                response = self.client.get(
                    reverse('ajax_operacion_planta_obtener_ticket_pesaje'),
                    {
                        '_empresa_id': 1,
                        'citacion_id': self.citacion.id,
                        'paso_nombre': 'Pesaje Entrada',
                    },
                )

                self.assertEqual(response.status_code, 200)
                payload = response.json()
                self.assertTrue(payload['valid'])
                dato_ent = DATO_OPERACION.objects.get(
                    CI_NID=self.citacion,
                    CAMP_NID__CA_CCODIGO='OP_TICKET_PESAJE_ENT',
                )
                metadata = json.loads(dato_ent.DO_CVALOR)
                ruta_congelada = Path(metadata['ruta_real_pdf'])
                self.assertEqual(ruta_congelada.parent.name, f'citacion_{self.citacion.id}')
                self.assertTrue(ruta_congelada.is_file())
                self.assertEqual(metadata['patente'], 'ABC1223')

                campo_sal = CAMPO.objects.create(
                    US_NID=self.propietario,
                    EP_NID=self.empresa,
                    CA_CTIPO='NUMERO',
                    CA_CCODIGO='OP_TICKET_PESAJE_SAL',
                    CA_CETIQUETA='Ticket pesaje SAL',
                    CA_BHABILITADO=True,
                )
                dato_sal = DATO_OPERACION.objects.create(
                    US_NID=self.propietario,
                    EP_NID=self.empresa,
                    SC_NID=self.citacion.SC_NID,
                    ET_NID=self.citacion.ETAPA_ACTUAL,
                    CAMP_NID=campo_sal,
                    CI_NID=self.citacion,
                    DO_CVALOR='{"tipo_ticket":"SAL"}',
                    DO_NPESO=50000,
                )
                log = OPERACION_PLANTA_LOG.objects.create(
                    US_NID=self.propietario,
                    EP_NID=self.empresa,
                    PL_NID=self.citacion.PL_NID,
                    CI_NID=self.citacion,
                    OPL_CPASO='LOG DE CONTROL',
                    OPL_CPERFIL_RESPONSABLE='SISTEMA',
                    OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
                )
                response_reemplazo = self.client.post(
                    reverse('ajax_operacion_planta_reemplazar_ticket_entrada'),
                    {'_empresa_id': 1, 'citacion_id': self.citacion.id},
                )

                self.assertEqual(response_reemplazo.status_code, 200)
                self.assertFalse(DATO_OPERACION.objects.filter(pk=dato_ent.pk).exists())
                self.assertTrue(DATO_OPERACION.objects.filter(pk=dato_sal.pk).exists())
                self.assertTrue(OPERACION_PLANTA_LOG.objects.filter(pk=log.pk).exists())
                self.assertTrue(ruta_congelada.is_file())

    def test_avanza_de_pesaje_entrada_a_bodega_y_luego_a_pesaje_salida(self):
        self.client.force_login(self.bodega)
        session = self.client.session
        session['empresa_id'] = 1
        session.save()
        url = reverse('operacion_planta_citacion', args=[self.citacion.id])

        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.propietario,
            EP_NID=self.empresa,
            PL_NID=self.citacion.PL_NID,
            CI_NID=self.citacion,
            OPL_CPASO='Pesaje Entrada',
            OPL_CPERFIL_RESPONSABLE='OPERADOR ROMANA',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        response_bodega = self.client.get(url, {'_empresa_id': 1})
        paso_bodega = next(paso for paso in response_bodega.context['pasos'] if paso['activo'])

        self.assertEqual(response_bodega.status_code, 200)
        self.assertEqual(paso_bodega['nombre'], 'Ciclo Carga')
        self.assertTrue(paso_bodega['puede_editar'])
        html_ciclo = self._html_paso(response_bodega, 'Ciclo Carga')
        self.assertIn('placeholder="Observación opcional"', html_ciclo)
        self.assertIn('Completar Ciclo Carga', html_ciclo)
        self.assertNotIn('operacion-observacion', html_ciclo)
        self.assertNotIn('btn-guardar-observacion', html_ciclo)
        self.assertNotIn('Observaci&oacute;n registrada', html_ciclo)

        html_pesaje_salida = self._html_paso(response_bodega, 'Pesaje Salida')
        self.assertIn('operacion-observacion', html_pesaje_salida)

        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.bodega,
            EP_NID=self.empresa,
            PL_NID=self.citacion.PL_NID,
            CI_NID=self.citacion,
            OPL_CPASO='Ciclo Carga',
            OPL_CPERFIL_RESPONSABLE='ASISTENTE BODEGA',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        response_pesaje = self.client.get(url, {'_empresa_id': 1})
        paso_pesaje = next(paso for paso in response_pesaje.context['pasos'] if paso['activo'])

        self.assertEqual(response_pesaje.status_code, 200)
        self.assertEqual(paso_pesaje['nombre'], 'Pesaje Salida')
        self.assertEqual(paso_pesaje['responsable'], 'Operador Romana')
        self.assertFalse(paso_pesaje['puede_editar'])

    def test_pesaje_salida_muestra_botones_separados_y_exige_mop_para_finalizar(self):
        for paso, responsable in (
            ('Pesaje Entrada', 'OPERADOR ROMANA'),
            ('Ciclo Carga', 'ASISTENTE BODEGA'),
        ):
            OPERACION_PLANTA_LOG.objects.create(
                US_NID=self.propietario,
                EP_NID=self.empresa,
                PL_NID=self.citacion.PL_NID,
                CI_NID=self.citacion,
                OPL_CPASO=paso,
                OPL_CPERFIL_RESPONSABLE=responsable,
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            )
        self.client.force_login(self.romana)
        url = reverse('operacion_planta_citacion', args=[self.citacion.id])
        pantalla = self.client.get(url, {'_empresa_id': 1})
        html_salida = self._html_paso(pantalla, 'Pesaje Salida')

        self.assertIn('btn-obtener-ticket-pesaje', html_salida)
        self.assertIn('Obtener ticket de salida', html_salida)
        self.assertIn('btn-obtener-ticket-mop', html_salida)
        self.assertIn('Obtener Ticket MOP / Ejes', html_salida)
        self.assertIn('Pendiente: primero debe obtener el Ticket de Pesaje de Salida.', html_salida)
        self.assertTrue(next(
            paso for paso in pantalla.context['pasos'] if paso['nombre'] == 'Pesaje Salida'
        )['bloqueo_finalizar_ticket_pesaje'])

        url_guardar = reverse('operacion_planta_guardar_paso', args=[self.citacion.id])
        with patch('apps.home.views._ticket_pesaje_obligatorio_guardado', return_value=True), patch(
            'apps.home.views._ticket_mop_guardado_valido', return_value=False,
        ):
            sin_mop = self.client.post(url_guardar, {'_empresa_id': 1, 'paso': 'Pesaje Salida'})
        self.assertEqual(sin_mop.status_code, 400, sin_mop.content)
        self.assertIn('Ticket MOP', sin_mop.json()['message'])

        with patch('apps.home.views._ticket_pesaje_obligatorio_guardado', return_value=True), patch(
            'apps.home.views._ticket_mop_guardado_valido', return_value=True,
        ):
            con_mop = self.client.post(url_guardar, {'_empresa_id': 1, 'paso': 'Pesaje Salida'})
        self.assertEqual(con_mop.status_code, 200, con_mop.content)

    def test_documentos_completos_habilitan_boton_y_conservan_comentario_del_ciclo(self):
        self.client.force_login(self.bodega)
        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.propietario,
            EP_NID=self.empresa,
            PL_NID=self.citacion.PL_NID,
            CI_NID=self.citacion,
            OPL_CPASO='Pesaje Entrada',
            OPL_CPERFIL_RESPONSABLE='OPERADOR ROMANA',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        with TemporaryDirectory() as base:
            for codigo, etiqueta in views.DOCUMENTOS_CICLO_CARGA_TERRAMAR.items():
                ruta = Path(base) / f'{codigo}.pdf'
                ruta.write_bytes(b'%PDF-1.4 documento prueba')
                campo = CAMPO.objects.create(
                    US_NID=self.propietario,
                    EP_NID=self.empresa,
                    CA_CTIPO='ARCHIVO',
                    CA_CCODIGO=codigo,
                    CA_CETIQUETA=etiqueta,
                    CA_BHABILITADO=True,
                )
                DATO_OPERACION.objects.create(
                    US_NID=self.bodega,
                    EP_NID=self.empresa,
                    SC_NID=self.citacion.SC_NID,
                    ET_NID=self.citacion.ETAPA_ACTUAL,
                    CAMP_NID=campo,
                    CI_NID=self.citacion,
                    DO_CVALOR=json.dumps({'ruta': str(ruta), 'nombre': ruta.name}),
                    DO_FFECHAREGISTRO=timezone.now(),
                )

            response = self.client.get(
                reverse('operacion_planta_citacion', args=[self.citacion.id]),
                {'_empresa_id': 1},
            )
            html_ciclo = self._html_paso(response, 'Ciclo Carga')
            boton = re.search(
                r'<button class="btn btn-success" type="submit"([^>]*)>Completar Ciclo Carga</button>',
                html_ciclo,
            )
            self.assertIsNotNone(boton)
            self.assertNotIn('disabled', boton.group(1))
            self.assertNotIn('operacion-observacion', html_ciclo)

            comentario = 'Carga documental completada sin novedades.'
            response_completar = self.client.post(
                reverse(
                    'ajax_operacion_planta_ciclo_carga_terramar_completar',
                    args=[self.citacion.id],
                ),
                {'_empresa_id': 1, 'observacion': comentario},
            )
            self.assertEqual(response_completar.status_code, 200)
            log = OPERACION_PLANTA_LOG.objects.get(
                CI_NID=self.citacion,
                OPL_CPASO='Ciclo Carga',
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            )
            self.assertEqual(log.OPL_COBSERVACION, comentario)

    def test_ciclo_carga_permite_cargar_ver_y_reemplazar_en_ambas_secuencias(self):
        self.client.force_login(self.bodega)
        for citacion in (self.citacion, self.citacion_externa):
            with self.subTest(secuencia=citacion.SC_NID.SE_CCODIGO), TemporaryDirectory() as base:
                for paso in (
                    ('Pesaje Entrada',)
                    if citacion == self.citacion else
                    ('Pesaje Entrada', views.PASO_SALIDA_BODEGA_EXTERNA_RELLENO)
                ):
                    OPERACION_PLANTA_LOG.objects.create(
                        US_NID=self.propietario, EP_NID=self.empresa,
                        PL_NID=citacion.PL_NID, CI_NID=citacion,
                        OPL_CPASO=paso, OPL_CPERFIL_RESPONSABLE='TEST',
                        OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
                    )
                codigo = 'DESP_TERR_FOTO_CAMION_LADO_1'
                url = reverse('ajax_operacion_planta_ciclo_carga_terramar_documento', args=[citacion.id])
                with patch.object(views, 'obtener_base_folder_campo', return_value=base):
                    pendiente = self.client.get(
                        reverse('operacion_planta_citacion', args=[citacion.id]),
                        {'_empresa_id': 1},
                    )
                    html_pendiente = self._html_paso(pendiente, 'Ciclo Carga')
                    self.assertIn('>Cargar</button>', html_pendiente)

                    primera = self.client.post(url, {
                        '_empresa_id': 1, 'codigo_documento': codigo,
                        'archivo': SimpleUploadedFile('anterior.pdf', b'%PDF-1.4 anterior'),
                    })
                    self.assertEqual(primera.status_code, 200, primera.content)
                    dato = DATO_OPERACION.objects.get(CI_NID=citacion, CAMP_NID__CA_CCODIGO=codigo)
                    ruta_anterior = json.loads(dato.DO_CVALOR)['ruta']
                    cargado = self.client.get(
                        reverse('operacion_planta_citacion', args=[citacion.id]),
                        {'_empresa_id': 1},
                    )
                    html_cargado = self._html_paso(cargado, 'Ciclo Carga')
                    self.assertIn('anterior.pdf', html_cargado)
                    self.assertIn('>Ver / Descargar</a>', html_cargado)
                    self.assertIn('>Reemplazar</button>', html_cargado)
                    self.assertIn(f'name="dato_id" value="{dato.id}"', html_cargado)

                    repetida = self.client.post(url, {
                        '_empresa_id': 1, 'codigo_documento': codigo,
                        'archivo': SimpleUploadedFile('duplicado.pdf', b'%PDF-1.4 duplicado'),
                    })
                    self.assertEqual(repetida.status_code, 409)
                    reemplazo = self.client.post(url, {
                        '_empresa_id': 1, 'codigo_documento': codigo,
                        'reemplazar': '1', 'dato_id': dato.id,
                        'archivo': SimpleUploadedFile('nuevo.pdf', b'%PDF-1.4 nuevo'),
                    })
                    self.assertEqual(reemplazo.status_code, 200, reemplazo.content)
                    self.assertEqual(DATO_OPERACION.objects.filter(
                        CI_NID=citacion, CAMP_NID__CA_CCODIGO=codigo,
                    ).count(), 1)
                    dato.refresh_from_db()
                    meta = json.loads(dato.DO_CVALOR)
                    self.assertEqual(meta['nombre'], 'nuevo.pdf')
                    self.assertEqual(meta['codigo'], codigo)
                    self.assertEqual(meta['citacion_id'], citacion.id)
                    self.assertEqual(dato.SC_NID_id, citacion.SC_NID_id)
                    self.assertTrue(Path(ruta_anterior).exists())
                    self.assertTrue(Path(meta['ruta']).exists())
                    self.assertTrue(SYSLOGGER.objects.filter(
                        LOG_COPERACION='REEMPLAZA_DOC_CARGA',
                        LOG_CADD1=str(citacion.id), LOG_CADD2=codigo,
                    ).exists())
                    actualizado = self.client.get(
                        reverse('operacion_planta_citacion', args=[citacion.id]),
                        {'_empresa_id': 1},
                    )
                    html_actualizado = self._html_paso(actualizado, 'Ciclo Carga')
                    self.assertIn('nuevo.pdf', html_actualizado)
                    self.assertNotIn('anterior.pdf', html_actualizado)

    def test_reemplazo_ciclo_carga_exige_responsable_empresa_y_etapa_activa(self):
        self.client.force_login(self.bodega)
        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.propietario, EP_NID=self.empresa,
            PL_NID=self.citacion.PL_NID, CI_NID=self.citacion,
            OPL_CPASO='Pesaje Entrada', OPL_CPERFIL_RESPONSABLE='TEST',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        codigo = 'DESP_TERR_FOTO_CAMION_LADO_1'
        url = reverse('ajax_operacion_planta_ciclo_carga_terramar_documento', args=[self.citacion.id])
        with TemporaryDirectory() as base, patch.object(views, 'obtener_base_folder_campo', return_value=base):
            creada = self.client.post(url, {
                '_empresa_id': 1, 'codigo_documento': codigo,
                'archivo': SimpleUploadedFile('original.pdf', b'%PDF-1.4 original'),
            })
            self.assertEqual(creada.status_code, 200, creada.content)
            dato = DATO_OPERACION.objects.get(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=codigo)
            payload = {
                '_empresa_id': 1, 'codigo_documento': codigo,
                'reemplazar': '1', 'dato_id': dato.id,
            }
            self.client.force_login(self.guardia)
            sin_perfil = self.client.post(url, {
                **payload, 'archivo': SimpleUploadedFile('guardia.pdf', b'%PDF-1.4 guardia'),
            })
            self.assertEqual(sin_perfil.status_code, 403)

            self.client.force_login(self.bodega)
            with patch.object(views, 'Verificar_empresa', return_value=2):
                otra_empresa = self.client.post(url, {
                    **payload, 'archivo': SimpleUploadedFile('otra.pdf', b'%PDF-1.4 otra'),
                })
            self.assertEqual(otra_empresa.status_code, 404)
            documento_ajeno = self.client.post(url, {
                **payload, 'dato_id': dato.id + 1,
                'archivo': SimpleUploadedFile('ajeno.pdf', b'%PDF-1.4 ajeno'),
            })
            self.assertEqual(documento_ajeno.status_code, 409)
            OPERACION_PLANTA_LOG.objects.create(
                US_NID=self.propietario, EP_NID=self.empresa,
                PL_NID=self.citacion.PL_NID, CI_NID=self.citacion,
                OPL_CPASO='Ciclo Carga', OPL_CPERFIL_RESPONSABLE='TEST',
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            )
            etapa_cerrada = self.client.post(url, {
                **payload, 'archivo': SimpleUploadedFile('cerrada.pdf', b'%PDF-1.4 cerrada'),
            })
            self.assertEqual(etapa_cerrada.status_code, 409)
            dato.refresh_from_db()
            self.assertEqual(json.loads(dato.DO_CVALOR)['nombre'], 'original.pdf')

    def _crear_documentos_relleno(self, base, configuracion):
        for codigo, etiqueta in configuracion.items():
            ruta = Path(base) / f'{codigo}.pdf'
            ruta.write_bytes(b'%PDF-1.4 documento fase relleno')
            campo, _ = CAMPO.objects.get_or_create(
                EP_NID=self.empresa,
                CA_CCODIGO=codigo,
                defaults={
                    'US_NID': self.propietario,
                    'CA_CTIPO': 'ARCHIVO',
                    'CA_CETIQUETA': etiqueta,
                    'CA_BHABILITADO': True,
                },
            )
            DATO_OPERACION.objects.create(
                US_NID=self.bodega,
                EP_NID=self.empresa,
                SC_NID=self.citacion_relleno.SC_NID,
                ET_NID=self.citacion_relleno.ETAPA_ACTUAL,
                CAMP_NID=campo,
                CI_NID=self.citacion_relleno,
                DO_CVALOR=json.dumps({'ruta': str(ruta), 'nombre': ruta.name}),
                DO_FFECHAREGISTRO=timezone.now(),
            )

    def test_bodega_externa_separa_rama_por_relleno_y_muestra_condicion(self):
        self.client.force_login(self.romana)

        sin_relleno = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion_externa.id]),
            {'_empresa_id': 1},
        )
        con_relleno = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion_relleno.id]),
            {'_empresa_id': 1},
        )

        self.assertEqual(sin_relleno.status_code, 200)
        self.assertEqual(sin_relleno.context['carga_relleno']['valor'], 'No')
        self.assertEqual(
            [paso['nombre'] for paso in sin_relleno.context['pasos']],
            ['Pesaje Entrada', 'Salida a Bodega Externa', 'Ciclo Carga', 'Retorno a Planta', 'Pesaje Salida', 'Documentación', 'Confirmar Salida'],
        )
        self.assertContains(sin_relleno, 'Carga con relleno')
        self.assertContains(sin_relleno, '<span>Carga con relleno</span> No', html=True)

        self.assertEqual(con_relleno.status_code, 200)
        self.assertEqual(con_relleno.context['carga_relleno']['valor'], 'Sí')
        self.assertEqual(
            [paso['nombre'] for paso in con_relleno.context['pasos']],
            [
                'Pesaje Entrada', 'Salida a Bodega Externa',
                'Carga Bodega Externa', 'Retorno a Planta', 'Carga Planta', 'Pesaje Salida',
                'Documentación', 'Confirmar Salida',
            ],
        )
        self.assertContains(con_relleno, 'Fase 1: carga en Bodega Externa')
        self.assertEqual(
            [responsables for _, responsables in views.obtener_pasos_operacion_citacion(self.citacion_relleno)[1]],
            [
                ['OPERADOR ROMANA'], ['GUARDIA PORTERIA'],
                [views.PERFIL_TERRAMAR_ASISTENTE_BODEGA_CANONICO], ['GUARDIA PORTERIA'],
                [views.PERFIL_TERRAMAR_ASISTENTE_BODEGA_CANONICO], ['OPERADOR ROMANA'],
                [views.PERFIL_TERRAMAR_ASISTENTE_DESPACHO],
                ['GUARDIA PORTERIA'],
            ],
        )
        self.assertContains(con_relleno, 'Carga y documentación - Planta Terramar')
        self.assertContains(con_relleno, 'Carga y documentación - Bodega Externa')
        self.assertTrue(views.es_pesaje_salida_mop_despacho_terramar(
            self.citacion_relleno, 'Pesaje Salida', 'SAL',
        ))

    def test_cabecera_relleno_muestra_pesos_y_maxis_en_ambos_despachos_terramar(self):
        self.client.force_login(self.romana)
        for citacion in (self.citacion, self.citacion_relleno):
            with self.subTest(flujo=citacion.SC_NID.SE_CCODIGO):
                CITACION_DESPACHO_DETALLE.objects.filter(CI_NID=citacion).update(
                    CDD_BRELLENO=True,
                    CDD_NPESO_1=Decimal('27.50000'), CDD_NMAXIS_1=24,
                    CDD_NPESO_2=Decimal('3.00000'), CDD_NMAXIS_2=2,
                    CDD_CCONTENEDOR_2_CRT='CRT-RELLENO',
                )
                respuesta = self.client.get(
                    reverse('operacion_planta_citacion', args=[citacion.id]),
                    {'_empresa_id': 1},
                )
                self.assertEqual(respuesta.status_code, 200)
                for etiqueta, valor in (
                    ('Carga con relleno', 'Sí'),
                    ('N° Maxis principal', '24'), ('Peso 1', '27,50000'),
                    ('N° Maxis relleno', '2'), ('Peso 2', '3,00000'),
                    ('Contenedor relleno', 'CRT-RELLENO'),
                ):
                    self.assertContains(
                        respuesta,
                        f'<div class="operacion-hero-chip"><span>{etiqueta}</span> {valor}</div>',
                        html=True,
                    )

    def test_cabecera_sin_relleno_no_muestra_datos_de_segunda_carga(self):
        self.client.force_login(self.romana)
        respuesta = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion_externa.id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '<span>Carga con relleno</span> No', html=True)
        for etiqueta in ('Peso 2', 'N° Maxis relleno'):
            self.assertNotContains(respuesta, f'<span>{etiqueta}</span>')

    def test_cabecera_relleno_incompleto_usa_no_informado(self):
        self.client.force_login(self.romana)
        respuesta = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion_relleno.id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(respuesta.status_code, 200)
        for etiqueta in ('N° Maxis principal', 'Peso 1', 'N° Maxis relleno', 'Peso 2'):
            self.assertContains(
                respuesta,
                f'<div class="operacion-hero-chip"><span>{etiqueta}</span> No informado</div>',
                html=True,
            )

    def test_cabecera_empresa_dos_no_hereda_datos_de_terramar(self):
        citacion_empresa_dos = SimpleNamespace(EP_NID_id=2, CI_CTIPO='DESPACHO')
        with patch.object(views, 'build_datos_planificacion_terramar') as resumen:
            self.assertEqual(
                views.resumen_relleno_planificado_despacho_terramar(citacion_empresa_dos),
                {'con_relleno': False},
            )
        resumen.assert_not_called()

    def test_bodega_externa_sin_relleno_registrado_muestra_estado_y_usa_legacy(self):
        CITACION_DESPACHO_DETALLE.objects.filter(CI_NID=self.citacion_externa).update(CDD_BRELLENO=None)
        self.citacion_externa.refresh_from_db()
        self.client.force_login(self.romana)

        response = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion_externa.id]),
            {'_empresa_id': 1},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['carga_relleno']['valor'], 'Sin registrar')
        self.assertEqual(
            [paso['nombre'] for paso in response.context['pasos']],
            ['Pesaje Entrada', 'Salida a Bodega Externa', 'Ciclo Carga', 'Retorno a Planta', 'Pesaje Salida', 'Documentación', 'Confirmar Salida'],
        )

    def test_rama_relleno_no_se_activa_en_empresa_dos(self):
        citacion_empresa_dos = SimpleNamespace(
            EP_NID_id=2,
            CI_CTIPO='DESPACHO',
            SC_NID=SimpleNamespace(SE_CCODIGO='DESPACHO_TERRAMAR_BODEGA_EXTERNA'),
        )

        self.assertFalse(views.es_despacho_terramar_bodega_externa_con_relleno(citacion_empresa_dos))
        self.assertFalse(views.es_documentacion_despacho_terramar(citacion_empresa_dos))
        self.assertFalse(views.es_pesaje_salida_mop_despacho_terramar(
            citacion_empresa_dos, 'Pesaje Salida', 'SAL',
        ))

    def test_relleno_nuevo_asigna_salida_a_guardia_y_punto_de_accion(self):
        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.romana, EP_NID=self.empresa, PL_NID=self.citacion_relleno.PL_NID,
            CI_NID=self.citacion_relleno, OPL_CPASO='Pesaje Entrada',
            OPL_CPERFIL_RESPONSABLE='OPERADOR ROMANA',
        )
        paso, responsables, _ = views.obtener_paso_activo_operacion(self.citacion_relleno)
        self.assertEqual(paso, 'Salida a Bodega Externa')
        self.assertEqual(responsables, ['GUARDIA PORTERIA'])
        self.assertTrue(views.requiere_accion_operacion_planta(
            self.citacion_relleno, self.guardia, 1,
            operacion_habilitada=True, etapa_preoperacional='',
        ))
        self.assertEqual(self.citacion_relleno.nombre_paso_activo, 'Salida a Bodega Externa')
        self.assertTrue(self.citacion_relleno.requiere_accion_usuario)
        self.assertFalse(views.requiere_accion_operacion_planta(
            self.citacion_relleno, self.bodega, 1,
            operacion_habilitada=True, etapa_preoperacional='',
        ))

    def test_relleno_historico_con_carga_planta_previa_conserva_orden_y_avanza(self):
        for paso, usuario, perfil in (
            ('Pesaje Entrada', self.romana, 'OPERADOR ROMANA'),
            ('Carga Planta', self.bodega, 'ASISTENTE_BODEGA'),
        ):
            OPERACION_PLANTA_LOG.objects.create(
                US_NID=usuario, EP_NID=self.empresa, PL_NID=self.citacion_relleno.PL_NID,
                CI_NID=self.citacion_relleno, OPL_CPASO=paso,
                OPL_CPERFIL_RESPONSABLE=perfil,
            )
        self.assertTrue(views.usa_orden_historico_despacho_terramar_bodega_externa(self.citacion_relleno))
        self.assertEqual(
            [nombre for nombre, _ in views.obtener_pasos_operacion_citacion(self.citacion_relleno)[1]][:5],
            ['Pesaje Entrada', 'Carga Planta', 'Salida a Bodega Externa', 'Carga Bodega Externa', 'Retorno a Planta'],
        )
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Salida a Bodega Externa')
        self.client.force_login(self.guardia)
        pantalla_historica = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion_relleno.id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(pantalla_historica.status_code, 200)
        self.assertEqual(pantalla_historica.context['pasos'][1]['nombre'], 'Carga Planta')
        self.assertTrue(pantalla_historica.context['carga_relleno']['orden_historico'])
        salida = self.client.post(
            reverse('ajax_operacion_planta_relleno_salida_bodega_externa', args=[self.citacion_relleno.id]),
            {'_empresa_id': 1},
        )
        self.assertEqual(salida.status_code, 200, salida.content)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Carga Bodega Externa')
        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.bodega, EP_NID=self.empresa, PL_NID=self.citacion_relleno.PL_NID,
            CI_NID=self.citacion_relleno, OPL_CPASO='Carga Bodega Externa',
            OPL_CPERFIL_RESPONSABLE='ASISTENTE_BODEGA',
        )
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Retorno a Planta')
        retorno = self.client.post(
            reverse('ajax_operacion_planta_relleno_retorno_planta', args=[self.citacion_relleno.id]),
            {'_empresa_id': 1, 'patente': 'RLLN123'},
        )
        self.assertEqual(retorno.status_code, 200, retorno.content)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Pesaje Salida')
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion_relleno, OPL_CPASO='Carga Planta',
        ).count(), 1)

    def test_relleno_historico_con_documentos_planta_aun_sin_cierre_conserva_orden(self):
        campo = CAMPO.objects.create(
            US_NID=self.propietario, EP_NID=self.empresa,
            CA_CTIPO='ARCHIVO', CA_CCODIGO='DESP_TERR_ZEBRA_DESPACHO',
            CA_CETIQUETA='Zebra de despacho', CA_BHABILITADO=True,
        )
        DATO_OPERACION.objects.create(
            US_NID=self.bodega, EP_NID=self.empresa, SC_NID=self.citacion_relleno.SC_NID,
            ET_NID=self.citacion_relleno.ETAPA_ACTUAL, CAMP_NID=campo,
            CI_NID=self.citacion_relleno, DO_CVALOR='{}',
        )
        self.assertTrue(views.usa_orden_historico_despacho_terramar_bodega_externa(self.citacion_relleno))
        OPERACION_PLANTA_LOG.objects.create(
            US_NID=self.romana, EP_NID=self.empresa, PL_NID=self.citacion_relleno.PL_NID,
            CI_NID=self.citacion_relleno, OPL_CPASO='Pesaje Entrada',
            OPL_CPERFIL_RESPONSABLE='OPERADOR ROMANA',
        )
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Carga Planta')

    def test_relleno_dos_fases_salida_retorno_notificaciones_y_pesajes_separados(self):
        url_paso = reverse('operacion_planta_guardar_paso', args=[self.citacion_relleno.id])
        self.client.force_login(self.romana)
        with patch('apps.home.views._ticket_pesaje_obligatorio_guardado', return_value=True):
            entrada = self.client.post(
                url_paso,
                {'_empresa_id': 1, 'paso': 'Pesaje Entrada'},
            )
        self.assertEqual(entrada.status_code, 200, entrada.content)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Salida a Bodega Externa')
        self.assertTrue(NOTIFICACION.objects.filter(
            EP_NID=self.empresa, NOT_CURL__contains='evento=relleno_salida_bodega',
            NOT_BREAD=False, USER_RECEIVER_ID=self.guardia,
        ).exists())

        with TemporaryDirectory() as base:
            self.client.force_login(self.bodega)
            planta_anticipada = self.client.post(
                reverse('ajax_operacion_planta_ciclo_carga_terramar_completar', args=[self.citacion_relleno.id]),
                {'_empresa_id': 1, 'observacion': 'No debe completar planta'},
            )
            self.assertEqual(planta_anticipada.status_code, 409)
            self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
                CI_NID=self.citacion_relleno, OPL_CPASO='Carga Planta',
            ).exists())

            self.client.force_login(self.guardia)
            salida = self.client.post(
                reverse('ajax_operacion_planta_relleno_salida_bodega_externa', args=[self.citacion_relleno.id]),
                {'_empresa_id': 1, 'observacion': 'Sale a completar carga'},
            )
            self.assertEqual(salida.status_code, 200, salida.content)
            self.citacion_relleno.refresh_from_db()
            self.assertEqual(self.citacion_relleno.CI_CESTADO, 'EN PROCESO')
            self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Carga Bodega Externa')
            self.assertEqual(
                NOTIFICACION.objects.filter(
                    NOT_CURL__contains='evento=relleno_carga_bodega', NOT_BREAD=False,
                ).count(),
                2,
            )

            self.client.force_login(self.bodega)
            documento_planta_anticipado = self.client.post(
                reverse('ajax_operacion_planta_ciclo_carga_terramar_documento', args=[self.citacion_relleno.id]),
                {
                    '_empresa_id': 1,
                    'codigo_documento': 'DESP_TERR_ZEBRA_DESPACHO',
                    'archivo': SimpleUploadedFile('zebra.pdf', b'%PDF-1.4 prueba', content_type='application/pdf'),
                },
            )
            self.assertEqual(documento_planta_anticipado.status_code, 400)
            self.assertFalse(DATO_OPERACION.objects.filter(
                CI_NID=self.citacion_relleno,
                CAMP_NID__CA_CCODIGO='DESP_TERR_ZEBRA_DESPACHO',
            ).exists())

            self._crear_documentos_relleno(base, views.DOCUMENTOS_CARGA_BODEGA_EXTERNA_RELLENO)
            self.client.force_login(self.bodega)
            completar_bodega = self.client.post(
                reverse('ajax_operacion_planta_ciclo_carga_terramar_completar', args=[self.citacion_relleno.id]),
                {'_empresa_id': 1, 'observacion': 'Relleno completo'},
            )
            self.assertEqual(completar_bodega.status_code, 200, completar_bodega.content)
            self.assertFalse(NOTIFICACION.objects.filter(
                NOT_CURL__contains='evento=relleno_carga_bodega', NOT_BREAD=False,
            ).exists())
            self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Retorno a Planta')

            self.client.force_login(self.guardia)
            retorno_invalido = self.client.post(
                reverse('ajax_operacion_planta_relleno_retorno_planta', args=[self.citacion_relleno.id]),
                {'_empresa_id': 1, 'patente': 'OTRA999'},
            )
            self.assertEqual(retorno_invalido.status_code, 400)
            retorno = self.client.post(
                reverse('ajax_operacion_planta_relleno_retorno_planta', args=[self.citacion_relleno.id]),
                {'_empresa_id': 1, 'patente': 'RLLN-123'},
            )
            self.assertEqual(retorno.status_code, 200, retorno.content)
            self.assertEqual(retorno.json()['trayecto']['patente'], 'RLLN123')
            self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Carga Planta')
            self.assertEqual(NOTIFICACION.objects.filter(
                NOT_CURL__contains='evento=relleno_carga_planta', NOT_BREAD=False,
            ).count(), 2)

            retorno_repetido = self.client.post(
                reverse('ajax_operacion_planta_relleno_retorno_planta', args=[self.citacion_relleno.id]),
                {'_empresa_id': 1, 'patente': 'RLLN123'},
            )
            self.assertEqual(retorno_repetido.status_code, 409)

            self._crear_documentos_relleno(base, views.DOCUMENTOS_CICLO_CARGA_TERRAMAR)
            estado_planta = views.obtener_documentos_ciclo_carga_terramar(
                self.citacion_relleno, fase='PLANTA',
            )
            estado_bodega = views.obtener_documentos_ciclo_carga_terramar(
                self.citacion_relleno, fase='BODEGA_EXTERNA',
            )
            self.assertTrue(estado_planta['todos_cargados'])
            self.assertTrue(estado_bodega['todos_cargados'])
            self.client.force_login(self.bodega)
            completar_planta = self.client.post(
                reverse('ajax_operacion_planta_ciclo_carga_terramar_completar', args=[self.citacion_relleno.id]),
                {'_empresa_id': 1, 'observacion': 'Carga final lista'},
            )
            self.assertEqual(completar_planta.status_code, 200, completar_planta.content)
            self.assertFalse(NOTIFICACION.objects.filter(
                NOT_CURL__contains='evento=relleno_carga_planta', NOT_BREAD=False,
            ).exists())
            self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Pesaje Salida')
            self.assertTrue(NOTIFICACION.objects.filter(
                NOT_CURL__contains='evento=relleno_pesaje_salida', NOT_BREAD=False,
                USER_RECEIVER_ID=self.romana,
            ).exists())

        campo_ent, _ = CAMPO.objects.get_or_create(
            EP_NID=self.empresa, CA_CCODIGO='OP_TICKET_PESAJE_ENT',
            defaults={'US_NID': self.propietario, 'CA_CTIPO': 'ARCHIVO', 'CA_CETIQUETA': 'Ticket entrada', 'CA_BHABILITADO': True},
        )
        campo_sal, _ = CAMPO.objects.get_or_create(
            EP_NID=self.empresa, CA_CCODIGO='OP_TICKET_PESAJE_SAL',
            defaults={'US_NID': self.propietario, 'CA_CTIPO': 'ARCHIVO', 'CA_CETIQUETA': 'Ticket salida', 'CA_BHABILITADO': True},
        )
        dato_ent = DATO_OPERACION.objects.create(
            US_NID=self.romana, EP_NID=self.empresa, SC_NID=self.citacion_relleno.SC_NID,
            ET_NID=self.citacion_relleno.ETAPA_ACTUAL,
            CAMP_NID=campo_ent, CI_NID=self.citacion_relleno,
            DO_CVALOR=json.dumps({'citacion_id': self.citacion_relleno.id, 'tipo_ticket': 'ENT'}),
        )
        dato_sal = DATO_OPERACION.objects.create(
            US_NID=self.romana, EP_NID=self.empresa, SC_NID=self.citacion_relleno.SC_NID,
            ET_NID=self.citacion_relleno.ETAPA_ACTUAL,
            CAMP_NID=campo_sal, CI_NID=self.citacion_relleno,
            DO_CVALOR=json.dumps({'citacion_id': self.citacion_relleno.id, 'tipo_ticket': 'SAL'}),
        )
        self.assertNotEqual(dato_ent.id, dato_sal.id)
        self.assertEqual(
            set(DATO_OPERACION.objects.filter(
                CI_NID=self.citacion_relleno,
                CAMP_NID__CA_CCODIGO__in=['OP_TICKET_PESAJE_ENT', 'OP_TICKET_PESAJE_SAL'],
            ).values_list('CAMP_NID__CA_CCODIGO', flat=True)),
            {'OP_TICKET_PESAJE_ENT', 'OP_TICKET_PESAJE_SAL'},
        )
        self.client.force_login(self.romana)
        with patch('apps.home.views._ticket_pesaje_obligatorio_guardado', return_value=True), \
             patch('apps.home.views._ticket_mop_guardado_valido', return_value=True):
            cerrar_romana = self.client.post(
                url_paso,
                {'_empresa_id': 1, 'paso': 'Pesaje Salida'},
            )
        self.assertEqual(cerrar_romana.status_code, 200, cerrar_romana.content)
        self.assertTrue(DATO_OPERACION.objects.filter(pk=dato_ent.pk).exists())
        self.assertTrue(DATO_OPERACION.objects.filter(pk=dato_sal.pk).exists())
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_relleno)[0], 'Documentación')
        self.assertTrue(views._payload_ticket_mop_guardado(self.citacion_relleno)['requerido'])
        self.assertEqual(
            NOTIFICACION.objects.filter(
                NOT_CURL__contains='evento=relleno_documentacion_final', NOT_BREAD=False,
                USER_RECEIVER_ID=self.despacho,
            ).count(),
            1,
        )

    @override_settings(QA_PESAJE=False)
    def test_eliminar_com_sal_conserva_mop_y_entrada(self):
        etapa = DETALLE_SECUENCIA.objects.filter(SC_NID=self.citacion.SC_NID).first().ET_NID
        datos = {}
        for tipo, campo in (
            ('SAL', views._obtener_campo_ticket_pesaje(self.citacion, 'SAL', self.romana)),
            ('ENT', views._obtener_campo_ticket_pesaje(self.citacion, 'ENT', self.romana)),
            ('MOP', views._obtener_campo_ticket_mop_despacho_terramar(self.citacion, self.romana)),
        ):
            datos[tipo] = DATO_OPERACION.objects.create(
                US_NID=self.romana, EP_NID=self.empresa, SC_NID=self.citacion.SC_NID,
                ET_NID=etapa, CAMP_NID=campo, CI_NID=self.citacion,
                DO_CVALOR=json.dumps({'nombre_archivo_pdf': f'COM_{tipo}_ABC1223.pdf'}),
            )
        self.client.force_login(self.romana)
        with patch('apps.home.views._validar_operacion_planta_ticket_request', return_value=(self.citacion, 'SAL', None)), \
             patch('apps.home.views.citacion_habilitada_operacion', return_value=True):
            respuesta = self.client.post(reverse('ajax_operacion_planta_reemplazar_ticket_salida'), {
                '_empresa_id': 1, 'citacion_id': self.citacion.id,
                'dato_id': datos['SAL'].id, 'accion': 'eliminar',
            })
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertFalse(DATO_OPERACION.objects.filter(pk=datos['SAL'].id).exists())
        self.assertTrue(DATO_OPERACION.objects.filter(pk=datos['MOP'].id).exists())
        self.assertTrue(DATO_OPERACION.objects.filter(pk=datos['ENT'].id).exists())

    @override_settings(QA_PESAJE=True)
    def test_reemplazo_qa_com_sal_invalida_mop_sin_borrar_entrada(self):
        etapa = DETALLE_SECUENCIA.objects.filter(SC_NID=self.citacion.SC_NID).first().ET_NID
        campo_sal = views._obtener_campo_ticket_pesaje(self.citacion, 'SAL', self.romana)
        campo_ent = views._obtener_campo_ticket_pesaje(self.citacion, 'ENT', self.romana)
        campo_mop = views._obtener_campo_ticket_mop_despacho_terramar(self.citacion, self.romana)
        datos = {}
        for tipo, campo in (('SAL', campo_sal), ('ENT', campo_ent), ('MOP', campo_mop)):
            datos[tipo] = DATO_OPERACION.objects.create(
                US_NID=self.romana, EP_NID=self.empresa, SC_NID=self.citacion.SC_NID,
                ET_NID=etapa, CAMP_NID=campo, CI_NID=self.citacion,
                DO_CVALOR=json.dumps({
                    'nombre_archivo_pdf': f'COM_{tipo}_ABC1223_26_10_24_10_00.pdf',
                    'tipo_ticket': tipo,
                }),
            )
        self.client.force_login(self.romana)
        with patch('apps.home.views._validar_operacion_planta_ticket_request', return_value=(self.citacion, 'SAL', None)), \
             patch('apps.home.views.citacion_habilitada_operacion', return_value=True):
            obsoleto = self.client.post(reverse('ajax_operacion_planta_reemplazar_ticket_salida'), {
                '_empresa_id': 1, 'citacion_id': self.citacion.id, 'dato_id': datos['ENT'].id,
            })
            self.assertEqual(obsoleto.status_code, 409)
            self.assertTrue(DATO_OPERACION.objects.filter(pk=datos['SAL'].id).exists())
            self.assertTrue(DATO_OPERACION.objects.filter(pk=datos['MOP'].id).exists())
            respuesta = self.client.post(reverse('ajax_operacion_planta_reemplazar_ticket_salida'), {
                '_empresa_id': 1, 'citacion_id': self.citacion.id, 'dato_id': datos['SAL'].id,
            })
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertFalse(DATO_OPERACION.objects.filter(pk=datos['SAL'].id).exists())
        self.assertFalse(DATO_OPERACION.objects.filter(pk=datos['MOP'].id).exists())
        self.assertTrue(DATO_OPERACION.objects.filter(pk=datos['ENT'].id).exists())
        self.assertTrue(SYSLOGGER.objects.filter(
            LOG_COPERACION='REEMPLAZO_TICKET_QA', LOG_CADD1=str(self.citacion.id),
            US_NID=self.romana,
        ).exists())

    def _habilitar_documentacion(self, citacion):
        _, pasos = views.obtener_pasos_operacion_citacion(citacion)
        for nombre, responsables in pasos:
            if nombre == views.PASO_DOCUMENTACION_TERRAMAR:
                break
            OPERACION_PLANTA_LOG.objects.get_or_create(
                CI_NID=citacion, OPL_CPASO=nombre,
                defaults={
                    'US_NID': self.romana, 'EP_NID': self.empresa,
                    'PL_NID': citacion.PL_NID,
                    'OPL_CPERFIL_RESPONSABLE': responsables[0],
                    'OPL_CESTADO': OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
                },
            )
        self.assertEqual(views.obtener_paso_activo_operacion(citacion)[:2], (
            views.PASO_DOCUMENTACION_TERRAMAR, [views.PERFIL_TERRAMAR_ASISTENTE_DESPACHO],
        ))

    def test_documentacion_asigna_despacho_en_todas_las_variantes_terramar(self):
        for citacion in (self.citacion, self.citacion_externa, self.citacion_relleno):
            with self.subTest(citacion=citacion.pk):
                self._habilitar_documentacion(citacion)
                self.client.force_login(self.despacho)
                response = self.client.get(
                    reverse('operacion_planta_citacion', args=[citacion.pk]), {'_empresa_id': 1},
                )
                self.assertEqual(response.status_code, 200)
                paso = next(p for p in response.context['pasos'] if p['nombre'] == 'Documentación')
                self.assertEqual(paso['responsable'], 'Asistente Despacho')
                self.assertTrue(paso['puede_editar'])
                self.assertTrue(paso['activo'])
                self.assertEqual(paso['solo_lectura_msg'], '')
                self.assertFalse(paso['puede_autorizar_salida_despacho_terramar'])
                self.assertFalse(paso['autorizacion_salida_despacho_terramar']['aplicable'])
                panel = self._html_paso(response, 'Documentación')
                self.assertIn('DESPACHO CONFORME', panel)
                self.assertNotIn('RECEPCIÓN CONFORME', panel)
                self.assertIn('¿Confirmar despacho conforme?', response.content.decode())
                self.assertNotIn('Solo lectura: este paso corresponde a ASISTENTE RECEPCION', panel)
                botones = re.findall(r'<button\b[^>]*>(.*?)</button>', panel, flags=re.DOTALL)
                self.assertFalse(any('autorizar salida' in re.sub(r'<[^>]+>', '', texto).casefold() for texto in botones))
                self.assertNotIn('form-autorizar-salida-despacho-terramar', panel)
                self.assertNotIn('btn-autorizar-salida-operacion', panel)
                if paso['requiere_documentacion_despacho_terramar']:
                    self.assertIn('Responsable: Asistente Despacho', panel)
                    for form in ('encarpe', 'guia'):
                        self.assertIn(f'form-documentacion-despacho-terramar-{form}', panel)
                    self.assertEqual(panel.count('class="form-conformidad-documentacion-terramar"'), 1)
                    self.assertNotIn('btn-guardar-operacion', panel)
                views.requiere_accion_operacion_planta(citacion, self.despacho, 1)
                self.assertTrue(citacion.requiere_accion_usuario)
                views.requiere_accion_operacion_planta(citacion, self.recepcion, 1)
                self.assertFalse(citacion.requiere_accion_usuario)

    def test_documentacion_relleno_historico_conserva_orden_y_asigna_despacho(self):
        OPERACION_PLANTA_LOG.objects.create(
            CI_NID=self.citacion_relleno, US_NID=self.bodega, EP_NID=self.empresa,
            PL_NID=self.citacion_relleno.PL_NID, OPL_CPASO='Carga Planta',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        self.assertTrue(views.usa_orden_historico_despacho_terramar_bodega_externa(self.citacion_relleno))
        self._habilitar_documentacion(self.citacion_relleno)

    def test_documentacion_rechaza_posts_de_perfiles_no_responsables(self):
        self._habilitar_documentacion(self.citacion)
        for usuario in (self.recepcion, self.bodega, self.romana, self.guardia):
            self.client.force_login(usuario)
            for endpoint in (
                'ajax_operacion_planta_documentacion_despacho_terramar_encarpe',
                'ajax_operacion_planta_documentacion_despacho_terramar_guia',
                'ajax_operacion_planta_documentacion_despacho_terramar_completar',
                'ajax_operacion_planta_guardar_observacion',
                'operacion_planta_guardar_paso',
            ):
                with self.subTest(usuario=usuario.pk, endpoint=endpoint):
                    response = self.client.post(reverse(endpoint, args=[self.citacion.pk]), {
                        '_empresa_id': 1, 'paso': 'Documentación', 'observacion': 'No autorizado',
                    })
                    self.assertEqual(response.status_code, 403, response.content)
            response = self.client.get(
                reverse('operacion_planta_citacion', args=[self.citacion.pk]), {'_empresa_id': 1},
            )
            paso = next(p for p in response.context['pasos'] if p['nombre'] == 'Documentación')
            self.assertFalse(paso['puede_editar'])
            panel = self._html_paso(response, 'Documentación')
            self.assertIn('Solo lectura: este paso corresponde a ASISTENTE DESPACHO', panel)
            self.assertNotIn('form-documentacion-despacho-terramar-encarpe', panel)
        self.assertFalse(DATO_OPERACION.objects.filter(
            CI_NID=self.citacion, CAMP_NID__CA_CCODIGO__in=[
                views.CAMPO_DESP_TERR_ENCARPE_OK, views.CAMPO_DESP_TERR_GUIA_SALIDA,
            ],
        ).exists())
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO='Documentación',
        ).exists())

    def test_documentacion_guardado_y_finalizacion_con_despacho_conservan_trazabilidad(self):
        for citacion in (self.citacion, self.citacion_relleno, self.citacion_externa):
            with self.subTest(citacion=citacion.pk), TemporaryDirectory() as base:
                self._habilitar_documentacion(citacion)
                views.asegurar_temporizador_documentacion_despacho_terramar(citacion, self.romana)
                self.client.force_login(self.despacho)
                datos = {'_empresa_id': 1, 'recepcion_conforme': 'SI', 'guia': '41062'}
                completar_url = reverse(
                    'ajax_operacion_planta_documentacion_despacho_terramar_completar', args=[citacion.pk],
                )
                no_conforme = self.client.post(completar_url, {
                    '_empresa_id': 1, 'recepcion_conforme': 'NO', 'observacion_descarga': 'Guía por corregir',
                })
                self.assertEqual(no_conforme.status_code, 200, no_conforme.content)
                self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], 'Documentación')
                self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO='Documentación').exists())
                self.assertFalse(NOTIFICACION.objects.filter(
                    USER_RECEIVER_ID=self.guardia,
                    NOT_CURL=views._url_notificacion_relleno(citacion, 'autorizar_salida'),
                ).exists())
                self.assertEqual(self.client.post(completar_url, datos).status_code, 409)
                encarpado = self.client.post(reverse(
                    'ajax_operacion_planta_documentacion_despacho_terramar_encarpe', args=[citacion.pk],
                ), datos)
                self.assertEqual(encarpado.status_code, 200, encarpado.content)
                self.assertEqual(self.client.post(completar_url, datos).status_code, 409)
                ruta = str(Path(base) / 'guia-prueba.pdf')
                with patch.object(views, 'obtener_base_folder_campo', return_value=base), patch.object(
                    views, 'guardar_archivo_dato_operacion', return_value=ruta,
                ):
                    Path(ruta).write_bytes(b'%PDF-1.4 guia de prueba')
                    guia = self.client.post(reverse(
                        'ajax_operacion_planta_documentacion_despacho_terramar_guia', args=[citacion.pk],
                    ), {**datos, 'archivo': SimpleUploadedFile('guia.pdf', b'%PDF-1.4 prueba', 'application/pdf')})
                    self.assertEqual(guia.status_code, 200, guia.content)
                    resultado = self.client.post(completar_url, {**datos, 'observacion': 'Guía verificada'})
                self.assertEqual(resultado.status_code, 200, resultado.content)
                log = OPERACION_PLANTA_LOG.objects.get(CI_NID=citacion, OPL_CPASO='Documentación')
                self.assertEqual(log.OPL_CPERFIL_RESPONSABLE, views.PERFIL_TERRAMAR_ASISTENTE_DESPACHO)
                self.assertEqual(log.US_NID_id, self.despacho.pk)
                self.assertEqual(log.OPL_COBSERVACION, 'Guía verificada')
                self.assertEqual(log.OPL_CESTADO, OPERACION_PLANTA_LOG.ESTADO_COMPLETADO)
                citacion.detalle_despacho.refresh_from_db()
                self.assertEqual(citacion.detalle_despacho.CDD_CGUIA, '41062')
                self.assertIsNotNone(log.OPL_FFECHAREGISTRO)
                reloj = views._payload_temporizador_documentacion_despacho_terramar(citacion)
                self.assertTrue(reloj['finalizado'])
                self.assertEqual(reloj['usuario_inicio'], self.romana.username)
                self.assertEqual(reloj['usuario_fin'], self.despacho.username)
                self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], 'Confirmar Salida')
                self.assertEqual(views.obtener_paso_activo_operacion(citacion)[1], ['GUARDIA PORTERIA'])
                self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO='Autorizar Salida').exists())
                self.assertFalse(DATO_OPERACION.objects.filter(
                    CI_NID=citacion, CAMP_NID__CA_CCODIGO__in=[
                        'OP_AUTORIZAR_SALIDA', views.CAMPO_DESP_TERR_AUTORIZACION_SALIDA,
                    ],
                ).exists())
                self.assertEqual(views._leer_revision_conformidad_sbh(citacion)['historial'][0]['recepcion_conforme'], 'NO')
                reintento = self.client.post(completar_url, datos)
                self.assertEqual(reintento.status_code, 200, reintento.content)
                self.assertFalse(reintento.json()['creado'])
                self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO='Documentación').count(), 1)
                self.assertEqual(NOTIFICACION.objects.filter(
                    USER_RECEIVER_ID=self.guardia,
                    NOT_CURL=views._url_notificacion_relleno(citacion, 'confirmar_salida'),
                    NOT_BREAD=False,
                ).count(), 1)

    def test_documentacion_externa_sin_relleno_valida_permiso_en_cierre_generico(self):
        self._habilitar_documentacion(self.citacion_externa)
        url = reverse('operacion_planta_guardar_paso', args=[self.citacion_externa.pk])
        datos = {'_empresa_id': 1, 'paso': 'Documentación', 'observacion': 'Documentos revisados'}
        self.client.force_login(self.recepcion)
        self.assertEqual(self.client.post(url, datos).status_code, 403)
        self.client.force_login(self.despacho)
        response = self.client.post(url, datos)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion_externa, OPL_CPASO='Documentación',
        ).exists())

    def test_documentacion_multiperfil_suma_permiso_y_relacion_deshabilitada_no_autoriza(self):
        self._habilitar_documentacion(self.citacion)
        perfil = PERFIL_USUARIO.objects.get(US_NID=self.despacho).PR_NID
        relacion = PERFIL_USUARIO.objects.create(US_NID=self.recepcion, PR_NID=perfil, PE_BHABILITADO=True)
        self.client.force_login(self.recepcion)
        url = reverse('ajax_operacion_planta_documentacion_despacho_terramar_encarpe', args=[self.citacion.pk])
        response = self.client.post(url, {'_empresa_id': 1})
        self.assertEqual(response.status_code, 200, response.content)
        relacion.PE_BHABILITADO = False
        relacion.save(update_fields=['PE_BHABILITADO'])
        self.assertEqual(self.client.post(url, {'_empresa_id': 1}).status_code, 403)

    def test_documentacion_historica_pendiente_revision_no_duplica_log_ni_reinicia_tiempo(self):
        self._habilitar_documentacion(self.citacion_externa)
        log = OPERACION_PLANTA_LOG.objects.create(
            CI_NID=self.citacion_externa, US_NID=self.recepcion, EP_NID=self.empresa,
            PL_NID=self.citacion_externa.PL_NID, OPL_CPASO='Documentación',
            OPL_CPERFIL_RESPONSABLE='ASISTENTE RECEPCION',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        fecha_original = log.OPL_FFECHAREGISTRO
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_externa)[0], 'Documentación')
        self.client.force_login(self.despacho)
        pantalla = self.client.get(reverse('operacion_planta_citacion', args=[self.citacion_externa.pk]), {'_empresa_id': 1})
        self.assertIn('Solo falta la revisión'.lower(), pantalla.content.decode().lower())
        self.assertFalse(DATO_OPERACION.objects.filter(
            CI_NID=self.citacion_externa, CAMP_NID__CA_CCODIGO=views.CAMPO_DESP_TERR_DOC_TEMPORIZADOR,
        ).exists())
        resultado = self.client.post(reverse(
            'ajax_operacion_planta_documentacion_despacho_terramar_completar', args=[self.citacion_externa.pk],
        ), {'_empresa_id': 1, 'recepcion_conforme': 'SI', 'observacion_descarga': 'Conforme con la evidencia histórica'})
        self.assertEqual(resultado.status_code, 200, resultado.content)
        log.refresh_from_db()
        self.assertEqual(log.OPL_FFECHAREGISTRO, fecha_original)
        self.assertEqual(log.US_NID_id, self.recepcion.pk)
        self.assertEqual(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion_externa, OPL_CPASO='Documentación').count(), 1)
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion_externa)[:2], ('Confirmar Salida', ['GUARDIA PORTERIA']))

    def test_conformidad_si_falla_notificacion_revierte_log_revision_y_tiempo(self):
        self._habilitar_documentacion(self.citacion)
        views.asegurar_temporizador_documentacion_despacho_terramar(self.citacion, self.romana)
        self.client.force_login(self.despacho)
        self.client.post(reverse(
            'ajax_operacion_planta_documentacion_despacho_terramar_encarpe', args=[self.citacion.pk],
        ), {'_empresa_id': 1})
        with patch.object(views, '_payload_documentacion_despacho_terramar', return_value={'guia_cargada': True}), patch.object(
            views, '_notificar_transicion_relleno', side_effect=RuntimeError('fallo simulado'),
        ), self.assertRaises(RuntimeError):
            self.client.post(reverse(
                'ajax_operacion_planta_documentacion_despacho_terramar_completar', args=[self.citacion.pk],
            ), {'_empresa_id': 1, 'recepcion_conforme': 'SI', 'guia': '41062'})
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO='Documentación').exists())
        self.assertFalse(views._leer_revision_conformidad_sbh(self.citacion))
        self.assertFalse(views._payload_temporizador_documentacion_despacho_terramar(self.citacion)['finalizado'])

    def test_despacho_terramar_historico_en_autorizacion_avanza_sin_revalidar_ticket_entrada(self):
        self._habilitar_documentacion(self.citacion)
        documentacion = OPERACION_PLANTA_LOG.objects.create(
            CI_NID=self.citacion, US_NID=self.despacho, EP_NID=self.empresa,
            PL_NID=self.citacion.PL_NID, OPL_CPASO='Documentación',
            OPL_CPERFIL_RESPONSABLE='ASISTENTE DESPACHO',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        views._guardar_revision_conformidad_sbh(self.citacion, self.despacho, 'SI', paso_operacion='Documentación')
        logs_previos = list(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion,
        ).order_by('id').values_list('id', 'OPL_CPASO', 'OPL_CESTADO'))

        self.assertFalse(DATO_OPERACION.objects.filter(
            CI_NID=self.citacion,
            CAMP_NID__CA_CCODIGO='OP_TICKET_PESAJE_ENT',
        ).exists())
        self.assertEqual(
            views.obtener_paso_activo_operacion(self.citacion)[:2],
            ('Confirmar Salida', ['GUARDIA PORTERIA']),
        )
        self.client.force_login(self.despacho)
        self.assertFalse(views.requiere_accion_operacion_planta(self.citacion, self.despacho, 1))
        self.assertTrue(views.requiere_accion_operacion_planta(self.citacion, self.guardia, 1))
        self.client.force_login(self.guardia)
        pantalla = self.client.get(reverse('operacion_planta_citacion', args=[self.citacion.pk]), {'_empresa_id': 1})
        self.assertNotIn('Autorizar Salida', [paso['nombre'] for paso in pantalla.context['pasos']])
        panel = self._html_paso(pantalla, 'Confirmar Salida')
        self.assertIn('Responsable: Guardia Portería', panel)
        with patch.object(
            views, '_validar_dependencias_autorizacion_despacho_terramar',
            side_effect=AssertionError('Confirmar Salida no debe revalidar tickets de Autorizar Salida'),
        ):
            resultado = self.client.post(
                reverse('operacion_planta_guardar_paso', args=[self.citacion.pk]),
                {'_empresa_id': 1, 'paso': 'Confirmar Salida', 'observacion': 'Salida confirmada'},
            )
        self.assertEqual(resultado.status_code, 200, resultado.content)
        self.assertEqual(
            list(OPERACION_PLANTA_LOG.objects.filter(
                CI_NID=self.citacion,
            ).exclude(OPL_CPASO='Confirmar Salida').order_by('id').values_list('id', 'OPL_CPASO', 'OPL_CESTADO')),
            logs_previos,
        )
        documentacion.refresh_from_db()
        self.assertEqual(documentacion.US_NID_id, self.despacho.pk)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=self.citacion, OPL_CPASO='Autorizar Salida',
        ).exists())
        confirmacion = OPERACION_PLANTA_LOG.objects.get(
            CI_NID=self.citacion, OPL_CPASO='Confirmar Salida',
        )
        self.assertEqual(confirmacion.OPL_CPERFIL_RESPONSABLE, 'GUARDIA PORTERIA')
        self.assertEqual(confirmacion.US_NID_id, self.guardia.pk)

    def test_autorizacion_historica_de_despacho_conserva_confirmar_salida(self):
        self._habilitar_documentacion(self.citacion)
        for paso in ('Documentación', 'Autorizar Salida'):
            OPERACION_PLANTA_LOG.objects.create(
                CI_NID=self.citacion, US_NID=self.despacho, EP_NID=self.empresa,
                PL_NID=self.citacion.PL_NID, OPL_CPASO=paso,
                OPL_CPERFIL_RESPONSABLE='ASISTENTE DESPACHO',
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            )
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[:2], ('Confirmar Salida', ['GUARDIA PORTERIA']))

    def test_revision_historica_con_reloj_finalizado_conserva_su_metadata_exacta(self):
        self._habilitar_documentacion(self.citacion)
        views.asegurar_temporizador_documentacion_despacho_terramar(self.citacion, self.romana)
        reloj, _ = views._metadata_documentacion_despacho_terramar(self.citacion, views.CAMPO_DESP_TERR_DOC_TEMPORIZADOR)
        reloj.update(fin_iso=timezone.now().isoformat(), usuario_fin=self.recepcion.username, duracion_legible='00:01:00', duracion_segundos=60)
        views._guardar_metadata_documentacion_despacho_terramar(
            self.citacion, self.recepcion, views.CAMPO_DESP_TERR_DOC_TEMPORIZADOR,
            views.ETIQUETA_DESP_TERR_DOC_TEMPORIZADOR, reloj,
        )
        original = DATO_OPERACION.objects.get(CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=views.CAMPO_DESP_TERR_DOC_TEMPORIZADOR)
        valor_original = original.DO_CVALOR
        OPERACION_PLANTA_LOG.objects.create(
            CI_NID=self.citacion, US_NID=self.recepcion, EP_NID=self.empresa,
            PL_NID=self.citacion.PL_NID, OPL_CPASO='Documentación',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        )
        self.client.force_login(self.despacho)
        self.client.post(reverse('ajax_operacion_planta_documentacion_despacho_terramar_encarpe', args=[self.citacion.pk]), {'_empresa_id': 1})
        with patch.object(views, '_payload_documentacion_despacho_terramar', return_value={'guia_cargada': True}):
            respuesta = self.client.post(reverse(
                'ajax_operacion_planta_documentacion_despacho_terramar_completar', args=[self.citacion.pk],
            ), {'_empresa_id': 1, 'recepcion_conforme': 'SI', 'guia': '41062'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        original.refresh_from_db()
        self.assertEqual(original.DO_CVALOR, valor_original)
        self.assertEqual(original.US_NID_id, self.recepcion.pk)

    def test_observacion_doc_se_puede_revisar_sin_cerrar_ni_autorizar(self):
        self._habilitar_documentacion(self.citacion)
        self.client.force_login(self.despacho)
        url = reverse('ajax_operacion_planta_documentacion_despacho_terramar_completar', args=[self.citacion.pk])
        for observacion in ('Primera revisión', 'Revisión corregida'):
            respuesta = self.client.post(url, {
                '_empresa_id': 1, 'accion': 'guardar_observacion',
                'guia': '41062', 'observacion_descarga': observacion,
            })
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.citacion.detalle_despacho.refresh_from_db()
        self.assertEqual(self.citacion.detalle_despacho.CDD_CGUIA, '41062')
        registros = DATO_OPERACION.objects.filter(
            CI_NID=self.citacion, CAMP_NID__CA_CCODIGO=views.CAMPO_OBSERVACION_ETAPA,
        )
        self.assertEqual(registros.count(), 2)
        self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=self.citacion, OPL_CPASO__in=['Documentación', 'Autorizar Salida']).exists())
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], 'Documentación')

        pantalla = self.client.get(
            reverse('operacion_planta_citacion', args=[self.citacion.pk]), {'_empresa_id': 1},
        )
        self.assertContains(pantalla, 'name="guia"')
        self.assertContains(pantalla, 'value="41062"')

        sin_guia = self.client.post(url, {
            '_empresa_id': 1,
            'recepcion_conforme': 'SI',
            'guia': '',
            'observacion_descarga': 'La observación no reemplaza la guía.',
        })
        self.assertEqual(sin_guia.status_code, 409, sin_guia.content)
        self.assertEqual(
            sin_guia.json()['error'],
            'Debe ingresar el número de Guía antes de finalizar Documentación.',
        )
        self.assertEqual(views.obtener_paso_activo_operacion(self.citacion)[0], 'Documentación')

    def test_post_manipulado_y_control_guardia_en_76_y_77(self):
        for citacion in (self.citacion, self.citacion_externa, self.citacion_relleno):
            with self.subTest(secuencia=citacion.SC_NID.SE_CCODIGO, citacion=citacion.pk):
                self._habilitar_documentacion(citacion)
                OPERACION_PLANTA_LOG.objects.create(
                    CI_NID=citacion, US_NID=self.despacho, EP_NID=self.empresa,
                    PL_NID=citacion.PL_NID, OPL_CPASO='Documentación',
                    OPL_CPERFIL_RESPONSABLE='ASISTENTE DESPACHO',
                    OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
                )
                views._guardar_revision_conformidad_sbh(citacion, self.despacho, 'SI', paso_operacion='Documentación')
                self.client.force_login(self.despacho)
                url = reverse('ajax_operacion_planta_autorizar_salida_despacho_terramar', args=[citacion.pk])
                datos = {'_empresa_id': 1, 'documentacion_validada': '1', 'recepcion_conforme': 'SI'}
                self.assertEqual(self.client.post(url, datos).status_code, 403)
                self.assertEqual(self.client.post(reverse('ajax_operacion_planta_autorizar_salida', args=[citacion.pk]), datos).status_code, 409)
                self.assertEqual(self.client.post(reverse('operacion_planta_guardar_paso', args=[citacion.pk]), {
                    **datos, 'paso': 'Autorizar Salida',
                }).status_code, 400)
                self.assertFalse(OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO='Autorizar Salida').exists())
                self.assertFalse(DATO_OPERACION.objects.filter(
                    CI_NID=citacion, CAMP_NID__CA_CCODIGO=views.CAMPO_DESP_TERR_AUTORIZACION_SALIDA,
                ).exists())
                self.client.force_login(self.guardia)
                pantalla = self.client.get(reverse('operacion_planta_citacion', args=[citacion.pk]), {'_empresa_id': 1})
                self.assertNotIn('Autorizar Salida', [paso['nombre'] for paso in pantalla.context['pasos']])
                self.assertEqual(views.obtener_paso_activo_operacion(citacion)[0], 'Confirmar Salida')
                self.assertEqual(self.client.post(url, datos).status_code, 409)
