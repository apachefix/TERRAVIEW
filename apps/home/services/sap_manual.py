"""Planificación y operación local de movimientos SAP manuales en Aceites SBH."""
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import json
from hashlib import sha256
from pypdf import PdfReader
from PIL import Image

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.home import models as m
from apps.home.conductor_utils import normalizar_rut_chileno
from apps.home.recepcion_sbh_destinos import ALMACENES_DESTINO_RECEPCION_SBH, validar_destino_recepcion_sbh
from apps.home.services.camion_patio_modalidad import exigir_camion_patio_valido
from apps.home.services.notification_service import crear_notificacion_interna
from apps.home.services.permisos_planificacion import (
    ALCANCE_PLANIFICACION_COMPLETO, ALCANCE_PLANIFICACION_DESPACHO,
    alcance_planificacion_por_empresa,
)
from apps.home.services.ticket_pesaje import normalizar_patente, extraer_folio, extraer_patente
from apps.home.phone_utils import normalize_international_phone
from apps.home.vars import CIT_CREADO, CIT_EN_PROCESO, CIT_RECHAZADO, CIT_TERMINADO, ID_ACEITES_SBH

CODIGOS = {
    'RECEPCION': 'RECEPCION_SAP_MANUAL_SBH',
    'DESPACHO': 'DESPACHO_SAP_MANUAL_SBH',
}
# Cada variante conserva una secuencia propia: evita cambiar las etapas de
# citaciones manuales existentes al habilitar un nuevo recorrido.
VARIANTES = {
    'RECEPCION': {
        'RECEPCION_ESTANQUE_SBH': (CODIGOS['RECEPCION'], 'Estanque SBH'),
        'RECEPCION_ESTANQUE_SBH_PATIO': ('RECEPCION_SAP_MANUAL_SBH_PATIO_CALIDAD', 'Estanque SBH - Calidad en patio'),
        'RECEPCION_BODEGA_EXTERNA': ('RECEPCION_SAP_MANUAL_SBH_BODEGA_EXTERNA', 'Bodega externa'),
        'RECEPCION_TRASVASIJE': ('RECEPCION_SAP_MANUAL_SBH_TRASVASIJE', 'Trasvasije'),
    },
    'DESPACHO': {
        'EST_SBH_CLIENTE': (CODIGOS['DESPACHO'], 'Estanque SBH'),
        'BODEGA_EXTERNA_CLIENTE': ('DESPACHO_SAP_MANUAL_SBH_BODEGA_EXTERNA', 'Bodega externa'),
        'TRASVASIJE_CLIENTE': ('DESPACHO_SAP_MANUAL_SBH_TRASVASIJE', 'Trasvasije'),
        'BODEGA_PATIO_CLIENTE': ('DESPACHO_SAP_MANUAL_SBH_PATIO', 'Patio'),
    },
}
CODIGOS_MANUALES = tuple(codigo for variantes in VARIANTES.values() for codigo, _ in variantes.values())
NOMBRES = {'RECEPCION': 'Recepción SBH · SAP manual', 'DESPACHO': 'Despacho SBH · SAP manual'}
LLEGADA = 'Registro en patio'
GUARDIA = 'Guardia'
PORTERIA = 'Autorización ingreso planta'
ENTRADA = 'Pesaje Entrada'
SALIDA = 'Pesaje Salida'
MUESTRA = 'Toma de muestra'
PATIO_INICIO = 'Inicio muestreo patio'
PATIO_FIN = 'Finalizar muestreo patio'
PATIO_RESULTADO = 'Resultado Calidad patio'
PATIO_REVISION = 'Revision Calidad patio'
CALIDAD = 'Analisis y calidad'
RESULTADO = 'Resultado Calidad'
DESCARGA = 'Ciclo Descarga'
SALIDA_BODEGA = 'Autorizacion Salida Inicial'
REGRESO_BODEGA = 'Ingreso Planta'
INSPECCION = 'Aprobar Inicio de Carga'
CIERRE_CARGA = 'Cierre Proceso de Carga'
DOCUMENTOS = 'Emision de documentos'
SAP = 'Registro movimiento SAP manual'
AUTORIZAR = 'Autorizar Salida'
CONFIRMAR = 'Confirmar Salida'
RECHAZO = 'MANUAL_RECHAZO'
DOCUMENTOS_ETAPA = {
    'GUIA': 'Guía / factura',
    'TICKET_ENT_MANUAL': 'Ticket COM_ENT',
    'TICKET_SAL_MANUAL': 'Ticket COM_SAL',
    'TICKET_MOP_MANUAL': 'Ticket MOP/Ejes',
    'CALIDAD_MANUAL': 'Resultado Calidad',
}


def es_manual(citacion):
    return (
        getattr(citacion, 'EP_NID_id', None) == ID_ACEITES_SBH
        and getattr(getattr(citacion, 'SC_NID', None), 'SE_CCODIGO', '') in CODIGOS_MANUALES
    )


def puede_planificar(usuario, empresa_id, tipo):
    if str(empresa_id) != str(ID_ACEITES_SBH) or tipo not in CODIGOS:
        return False
    if not getattr(usuario, 'is_authenticated', False) or not usuario.is_active:
        return False
    if not m.USERS_EMPRESA.objects.filter(US_NID=usuario, EP_NID_id=ID_ACEITES_SBH).exists():
        return False
    alcance = alcance_planificacion_por_empresa(usuario, empresa_id)
    return usuario.is_superuser or alcance == ALCANCE_PLANIFICACION_COMPLETO or (
        alcance == ALCANCE_PLANIFICACION_DESPACHO and tipo == 'DESPACHO'
    )


def variante_citacion(citacion):
    return next(variante for variante, (codigo, _) in VARIANTES[citacion.CI_CTIPO].items()
                if codigo == citacion.SC_NID.SE_CCODIGO)


def codigos_tipo(tipo):
    return [codigo for codigo, _ in VARIANTES[tipo].values()]


def es_bodega_externa(variante):
    return variante in {'RECEPCION_BODEGA_EXTERNA', 'BODEGA_EXTERNA_CLIENTE'}


def requiere_mop(citacion):
    from apps.home.views import es_pesaje_salida_mop_despacho_terramar
    equivalente = SimpleNamespace(EP_NID_id=citacion.EP_NID_id, CI_CTIPO=citacion.CI_CTIPO,
        SC_NID=SimpleNamespace(SE_CCODIGO=variante_citacion(citacion)))
    return es_pesaje_salida_mop_despacho_terramar(equivalente, SALIDA, 'SAL')


def pasos(tipo, variante=None):
    from apps.home import views
    variante = variante or next(iter(VARIANTES[tipo]))
    recepcion = tipo == 'RECEPCION'
    asistente = 'ASISTENTE RECEPCION' if recepcion else 'ASISTENTE DESPACHO'
    previos = [(LLEGADA, [asistente]), (GUARDIA, ['GUARDIA'])]
    if variante == 'RECEPCION_ESTANQUE_SBH_PATIO':
        previos.extend([(PATIO_INICIO, ['CALIDAD']), (PATIO_FIN, ['CALIDAD']),
                        (PATIO_RESULTADO, ['CALIDAD']), (PATIO_REVISION, ['ASISTENTE C D'])])
    previos.append((PORTERIA, ['GUARDIA PORTERIA']))
    if recepcion:
        mapa = {
            'RECEPCION_ESTANQUE_SBH': 'RECEPCION ESTANQUE SBH',
            'RECEPCION_ESTANQUE_SBH_PATIO': 'RECEPCION ESTANQUE SBH',
            'RECEPCION_BODEGA_EXTERNA': 'RECEPCION BODEGA EXTERNA',
            'RECEPCION_TRASVASIJE': 'RECEPCION TRASVASIJE',
        }
        base = views.FLUJOS_OPERACION_PLANTA[mapa[variante]]
    else:
        base = views.FLUJOS_DESPACHO_OPERACION_PLANTA[variante]
    operativos = []
    for nombre, responsables in base:
        if variante == 'RECEPCION_ESTANQUE_SBH_PATIO' and nombre in (MUESTRA,CALIDAD,RESULTADO):
            continue
        if nombre == views.PASO_BORRADOR_SAP:
            operativos.append((SAP, responsables))
        elif nombre == AUTORIZAR and not recepcion:
            operativos.extend([(SAP, ['ASISTENTE C D']), (nombre, responsables)])
        elif recepcion and variante == 'RECEPCION_BODEGA_EXTERNA' and nombre == DESCARGA:
            # La calidad es paralela al muestreo en el flujo vigente. En la
            # modalidad manual se resuelve antes de salir a la bodega.
            operativos.extend([(CALIDAD, ['CALIDAD']), (RESULTADO, ['ASISTENTE C D']),
                               (SALIDA_BODEGA, ['ASISTENTE C D']), (REGRESO_BODEGA, ['GUARDIA PORTERIA'])])
        else:
            operativos.append((nombre, responsables))
    return previos + operativos


def pasos_citacion(citacion):
    return pasos(citacion.CI_CTIPO, variante_citacion(citacion))


def paso_actual(citacion):
    if citacion.CI_CESTADO in (CIT_TERMINADO, CIT_RECHAZADO) or citacion.CI_BARCHIVADO:
        return '', []
    etapa = citacion.ETAPA_ACTUAL
    return next((par for par in pasos_citacion(citacion) if par[0] == etapa.ET_CNOMBRE), ('', []))


def puede_operar(usuario, responsables):
    from apps.home import views
    if not responsables or not usuario.is_authenticated or not usuario.is_active:
        return False
    if not m.USERS_EMPRESA.objects.filter(US_NID=usuario, EP_NID_id=ID_ACEITES_SBH).exists():
        return False
    if responsables == ['GUARDIA']:
        return usuario.is_superuser or (views.usuario_es_guardia(usuario) and not views.usuario_es_guardia_porteria(usuario))
    return views.usuario_puede_paso_operacion(usuario, responsables)


def puede_operar_etapa(usuario, paso, responsables):
    if paso in (PATIO_INICIO, PATIO_FIN, PATIO_RESULTADO):
        from apps.home.services.muestreo_patio import puede_calidad
        return puede_calidad(usuario, ID_ACEITES_SBH)
    return puede_operar(usuario, responsables)


def puede_ver(usuario, citacion):
    return (
        puede_planificar(usuario, citacion.EP_NID_id, citacion.CI_CTIPO)
        or any(puede_operar_etapa(usuario, paso, responsables) for paso, responsables in pasos_citacion(citacion))
    )


class PlanificacionManualForm(forms.Form):
    fecha = forms.DateTimeField(label='Fecha y hora de citación', widget=forms.DateTimeInput(attrs={'type': 'datetime-local', 'step': '1'}, format='%Y-%m-%dT%H:%M:%S'))
    variante = forms.ChoiceField(label='Flujo operativo equivalente', required=False)
    socio = forms.CharField(label='Proveedor / cliente', max_length=256)
    socio_codigo = forms.CharField(label='Codigo proveedor / cliente', max_length=128, required=False)
    documento_base = forms.CharField(label='OC / contrato / documento base (si aplica)', max_length=128, required=False)
    codigo = forms.CharField(label='Código de producto', max_length=128)
    producto = forms.CharField(label='Producto', max_length=256)
    cantidad = forms.DecimalField(label='Cantidad estimada (kg)', min_value=Decimal('0.001'), max_digits=15, decimal_places=3)
    almacen = forms.ChoiceField(required=False, label='Almacén de operación', choices=[(k, k) for k in ALMACENES_DESTINO_RECEPCION_SBH])
    ubicacion = forms.ChoiceField(required=False, choices=[(almacen, [(u, u) for u in ubicaciones])
        for almacen, ubicaciones in ALMACENES_DESTINO_RECEPCION_SBH.items()], label='Ubicación / estanque')
    destino = forms.CharField(label='Destino del despacho', max_length=256, required=False)
    apertura_lote = forms.ChoiceField(label='Requiere apertura / trazabilidad de lote',
                                     choices=[('', 'Seleccione'), ('SI', 'Si'), ('NO', 'No')])
    observacion = forms.CharField(label='Motivo de operación manual', max_length=1024, widget=forms.Textarea(attrs={'rows': 2}))
    bodega_externa = forms.CharField(label='Bodega externa (si aplica)', max_length=128, required=False)
    clave = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, tipo, **kwargs):
        super().__init__(*args, **kwargs)
        self.tipo = tipo
        self.fields['variante'].choices = [(clave, etiqueta) for clave, (_, etiqueta) in VARIANTES[tipo].items()]
        self.fields['variante'].initial = next(iter(VARIANTES[tipo]))
        self.fields['almacen'].help_text = 'Seleccione almacen y ubicacion salvo para Bodega externa.'
        self.fields['bodega_externa'].help_text = 'Solo para Bodega externa. Indique el destino u origen efectivo.'
        if tipo == 'RECEPCION':
            self.fields.pop('destino')
        else:
            self.fields['destino'].required = True
            self.fields.pop('apertura_lote')
        for campo in self.visible_fields():
            campo.field.widget.attrs['class'] = 'form-control'

    def clean(self):
        datos = super().clean()
        variante = datos.get('variante') or next(iter(VARIANTES[self.tipo]))
        datos['variante'] = variante
        if es_bodega_externa(variante):
            if not datos.get('bodega_externa'):
                self.add_error('bodega_externa', 'Indique la bodega externa.')
            else:
                datos.update(almacen='BODEGA EXTERNA', ubicacion=datos['bodega_externa'])
        else:
            valido, error = validar_destino_recepcion_sbh(datos.get('almacen'), datos.get('ubicacion'))
            if not valido:
                self.add_error('ubicacion', error)
        if self.tipo == 'RECEPCION' and datos.get('codigo'):
            from apps.home.services.trazabilidad_sernapesca import condicion
            if condicion(datos['codigo'], ID_ACEITES_SBH) is True and datos.get('apertura_lote') != 'SI':
                self.add_error('apertura_lote', 'El SKU requiere trazabilidad de lote segun el maestro de TerraView.')
        return datos


def _url(citacion, etapa=None):
    url = reverse('sap_manual_citacion', args=[citacion.pk])
    return f'{url}?evento={etapa.pk}' if etapa else url


def _notificar(citacion, usuario, etapa):
    responsables = dict(pasos_citacion(citacion))[etapa.ET_CNOMBRE]
    usuarios = get_user_model().objects.filter(is_active=True, empresas_asignadas__EP_NID_id=ID_ACEITES_SBH).distinct()
    url = _url(citacion, etapa)
    for destinatario in usuarios:
        if destinatario.is_superuser or not puede_operar_etapa(destinatario, etapa.ET_CNOMBRE, responsables):
            continue
        if not m.NOTIFICACION.objects.filter(EP_NID=citacion.EP_NID, USER_RECEIVER_ID=destinatario, NOT_CURL=url).exists():
            crear_notificacion_interna(
                USER_SENDER_ID=usuario, USER_RECEIVER_ID=destinatario, EP_NID=citacion.EP_NID,
                NOT_CURL=url, NOT_CCONTENIDO=f'{citacion.SC_NID.SE_CNOMBRE} #{citacion.pk}: {etapa.ET_CNOMBRE}',
            )


def _auditar(citacion, usuario, operacion, descripcion):
    from apps.home.views import registrar_log_camion_no_planificado
    registrar_log_camion_no_planificado(usuario, citacion.EP_NID, operacion, descripcion,
                                        citacion.pk, citacion.SC_NID.SE_CCODIGO, raise_on_error=True)


def _guardar(citacion, usuario, codigo, valor, etiqueta=None):
    from apps.home.views import guardar_dato_operacion_codigo
    dato = guardar_dato_operacion_codigo(citacion, codigo, valor, usuario, etiqueta=etiqueta)
    if codigo in {'MANUAL_PESO_ENT', 'MANUAL_PESO_SAL', 'MANUAL_PESO_NETO'}:
        dato.DO_NPESO = int(valor)
        dato.save(update_fields=['DO_NPESO'])
    return dato


def valor(citacion, codigo):
    return m.DATO_OPERACION.objects.filter(CI_NID=citacion, EP_NID=citacion.EP_NID,
        CAMP_NID__CA_CCODIGO=codigo).order_by('-id').values_list('DO_CVALOR', flat=True).first() or ''


@transaction.atomic
def crear_planificacion(usuario, empresa_id, tipo, datos):
    if not puede_planificar(usuario, empresa_id, tipo):
        raise PermissionDenied
    variante = datos.get('variante') or next(iter(VARIANTES[tipo]))
    codigo, etiqueta = VARIANTES[tipo][variante]
    nombre_secuencia = NOMBRES[tipo] if codigo == CODIGOS[tipo] else f'{NOMBRES[tipo]} - {etiqueta}'
    empresa = m.EMPRESA.objects.select_for_update().get(pk=empresa_id)
    clave = str(datos['clave'])
    anterior = m.SYSLOGGER.objects.filter(EP_NID=empresa, US_NID=usuario,
        LOG_COPERACION='SAP_MANUAL_PLAN', LOG_CADD2=clave).first()
    if anterior:
        existente = m.CITACION.objects.filter(pk=int(anterior.LOG_CADD1), EP_NID=empresa,
            SC_NID__SE_CCODIGO=codigo).first()
        if not existente:
            raise ValueError('Clave de planificacion ya utilizada para otro movimiento.')
        return existente
    secuencia, _ = m.SECUENCIA.objects.get_or_create(EP_NID=empresa, SE_CCODIGO=codigo,
        defaults={'US_NID': usuario, 'SE_CTIPO': tipo, 'SE_CNOMBRE': nombre_secuencia,
                  'SE_BHABILITADO': True, 'SE_FFECHAREGISTRO': timezone.now()})
    for indice, (nombre, _) in enumerate(pasos(tipo, variante), 1):
        etapa, _ = m.ETAPA.objects.get_or_create(EP_NID=empresa, ET_CCODIGO=f'{codigo}_{indice}',
            defaults={'US_NID': usuario, 'ET_CNOMBRE': nombre,
                      'ET_CTIPO': 'SALIDA' if nombre == CONFIRMAR else 'OPERACION',
                      'ET_NCANTIDADMAXIMA': 1, 'ET_BHABILITADO': True})
        m.DETALLE_SECUENCIA.objects.get_or_create(EP_NID=empresa, SC_NID=secuencia, SE_NPASO=indice,
            defaults={'US_NID': usuario, 'ET_NID': etapa, 'SE_BHABILITADO': True, 'SE_BOBLIGATORIO': True})
    fecha = datos['fecha']
    dia = timezone.localtime(fecha).date()
    calendario = m.CALENDARIO.objects.filter(EP_NID=empresa, CA_NDIA=dia.day, CA_NMES=dia.month,
        CA_NANO=dia.year, CA_BHABILITADO=True).first()
    if calendario is None:
        calendario = m.CALENDARIO.objects.create(EP_NID=empresa, US_NID=usuario, CA_CNOMBRE=str(dia),
            CA_NDIA=dia.day, CA_NMES=dia.month, CA_NANO=dia.year, CA_NCANTIDADCUPOS=50,
            CA_FHORA_APERTURA=time(0), CA_FHORA_CIERRE=time(23, 59))
    if calendario.CA_BIS_FERIADO or calendario.TOTAL_CUPOS_DISPONIBLES <= 0:
        raise ValueError('El calendario no tiene cupo disponible para la fecha seleccionada.')
    plan = m.PLANIFICACION.objects.create(EP_NID=empresa, US_NID=usuario, CAL_NID=calendario,
        PL_CTIPOCUPO=tipo, PL_FFECHAREGISTRO=timezone.now(), PL_FFECHAINICIO=fecha,
        PL_FFECHAFIN=timezone.make_aware(datetime.combine(dia, time(23, 59))),
        PL_NCANTIDADCUPOS=1)
    citacion = m.CITACION.objects.create(EP_NID=empresa, US_NID=usuario, PL_NID=plan, SC_NID=secuencia,
        CI_CTIPO=tipo, CI_BMUESTREO_PATIO=(variante == 'RECEPCION_ESTANQUE_SBH_PATIO') if tipo == 'RECEPCION' else None, CI_CESTADO=CIT_CREADO, CI_NCUPO=1, CI_FFECHACITACION=fecha,
        CI_FFECHAREGISTRO=timezone.now(), CI_CCOMENTARIO=datos['observacion'])
    m.CITACION_DETALLE_OPERACIONAL.objects.create(CI_NID=citacion, EP_NID=empresa, US_NID=usuario,
        CDO_CORIGEN='sap_manual', CDO_CCODIGO_SAP=datos['codigo'], CDO_CINSUMO=datos['producto'],
        CDO_BREQUIERE_APERTURA_LOTE=(datos['apertura_lote'] == 'SI') if tipo == 'RECEPCION' else None,
        CDO_NCANTIDAD_CAMION=datos['cantidad'], CDO_CUNIDAD_INVENTARIO='KG', CDO_CALMACEN_DESTINO=datos['almacen'],
        CDO_CPROVEEDOR_CODIGO=datos.get('socio_codigo'), CDO_CPEDIDO_SAP=datos.get('documento_base'),
        CDO_CPRODUCTOR=datos['socio'] if tipo == 'RECEPCION' else '',
        CDO_CESTANQUE_DESTINO=datos['ubicacion'], CDO_COBSERVACION=datos['observacion'])
    item = m.ITEM.objects.filter(EP_NID=empresa, IT_CCODIGO=datos['codigo']).order_by('id').first()
    if item:
        m.CITACION_ITEM.objects.create(EP_NID=empresa, CI_NID=citacion, IT_NID=item)
    _guardar(citacion, usuario, 'MANUAL_SOCIO', datos['socio'], 'Proveedor / cliente')
    if tipo == 'DESPACHO':
        _guardar(citacion, usuario, 'MANUAL_DESTINO', datos['destino'], 'Destino despacho')
    m.SYSLOGGER.objects.create(EP_NID=empresa, US_NID=usuario, LOG_CMODULO='PLANIFICACION',
        LOG_COPERACION='SAP_MANUAL_PLAN', LOG_CDESCRIPCION=NOMBRES[tipo],
        LOG_CADD1=str(citacion.pk), LOG_CADD2=clave, LOG_FFECHAREGISTRO=timezone.now())
    _notificar(citacion, usuario, citacion.ETAPA_ACTUAL)
    return citacion


class PasoManualForm(forms.Form):
    etapa = forms.IntegerField(widget=forms.HiddenInput)
    accion = forms.CharField(widget=forms.HiddenInput, initial='completar', required=False)
    observacion = forms.CharField(label='Observación', required=False, max_length=1024,
                                  widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, citacion, **kwargs):
        super().__init__(*args, **kwargs)
        self.citacion = citacion
        self.paso, _ = paso_actual(citacion)
        self.recepcion = citacion.CI_CTIPO == 'RECEPCION'
        self.fields['etapa'].initial = citacion.ETAPA_ACTUAL.pk
        fecha_hora = lambda label: forms.DateTimeField(label=label,
            widget=forms.DateTimeInput(attrs={'type': 'datetime-local', 'step': '1'}, format='%Y-%m-%dT%H:%M:%S'))
        texto = lambda label, max_length=128: forms.CharField(label=label, max_length=max_length)
        archivo = lambda label: forms.FileField(label=label)
        check = lambda label: forms.BooleanField(label=label)
        if self.paso == LLEGADA:
            self.fields.update({
                'patente': texto('Patente'), 'conductor': texto('Conductor', 256),
                'rampla': forms.CharField(label='Patente rampla / acoplado', max_length=32, required=False),
                'ejes': forms.IntegerField(label='Cantidad de ejes', min_value=1, max_value=20, required=requiere_mop(citacion)),
                'rut_conductor': texto('RUT conductor'), 'telefono': texto('Teléfono conductor'),
                'transportista': texto('Transportista', 256), 'rut_transportista': texto('RUT transportista'),
                'modalidad': forms.ChoiceField(label='Transporte a cargo', choices=[('CLIENTE','Cliente'), ('TERRAMAR','Terramar')]),
            })
            if self.recepcion:
                if citacion.detalle_operacional.CDO_BREQUIERE_APERTURA_LOTE:
                    self.fields['sui'] = texto('SUI / reporte de recepcion', 30)
                self.fields.update({'folio': texto('Número guía de despacho'), 'guia': archivo('Guía de despacho')})
        elif self.paso == GUARDIA:
            self.fields['conforme'] = check('Identidad del camión y documentos revisados')
        elif self.paso == PORTERIA:
            self.fields['conforme'] = check('Autorizo ingreso físico a planta')
        elif self.paso in (ENTRADA, SALIDA):
            self.fields.update({'peso': forms.IntegerField(label='Peso del vehiculo (kg)', min_value=1, max_value=2147483647),
                'folio': texto('Folio de ticket'), 'patente': texto('Patente del ticket'),
                'fecha_ticket': fecha_hora('Fecha y hora del pesaje'),
                'ticket': archivo('Ticket COM_ENT' if self.paso == ENTRADA else 'Ticket COM_SAL')})
            if self.paso == SALIDA and requiere_mop(citacion):
                self.fields['mop'] = archivo('Ticket MOP / Ejes')
        elif self.paso in (CALIDAD, PATIO_RESULTADO):
            self.fields.update({'resultado': forms.ChoiceField(label='Resultado Calidad',
                choices=[('APROBADO', 'Aprobado'), ('RECHAZADO', 'Rechazado')]),
                'calidad': archivo('Informe de Calidad')})
        elif self.paso in (PATIO_INICIO, PATIO_FIN, PATIO_REVISION):
            self.fields['conforme'] = check({
                PATIO_INICIO:'Confirmo inicio de toma en patio', PATIO_FIN:'Confirmo termino de toma en patio',
                PATIO_REVISION:'Verifique resultado de Calidad aprobado en patio',
            }[self.paso])
        elif self.paso == INSPECCION:
            from apps.home.views import CRITERIOS_INICIO_CARGA
            for key, label, _ in CRITERIOS_INICIO_CARGA:
                self.fields[key] = forms.ChoiceField(label=label, choices=[('CUMPLE', 'Cumple'), ('NO_CUMPLE', 'No cumple')])
        elif self.paso == DESCARGA:
            iniciada = bool(valor(citacion, 'MANUAL_INICIO_CICLO'))
            self.fields['accion'].initial = 'fin' if iniciada else 'inicio'
            if iniciada:
                self.fields['fin_ciclo'] = fecha_hora('Fin carga / descarga')
                self.fields['conforme'] = check('Carga / descarga completa y conforme')
            else:
                self.fields['ubicacion'] = texto('Estanque / ubicacion efectiva')
                self.fields['lote'] = texto('Lotes de producto (separados por coma)', 256)
                self.fields['inicio_ciclo'] = fecha_hora('Inicio carga / descarga')
                self.fields['conforme'] = check('Confirmo inicio de carga / descarga')
        elif self.paso == SALIDA_BODEGA:
            self.fields['conforme'] = check('Autorizo salida temporal a bodega externa')
            if self.recepcion:
                self.fields['lote'] = texto('Lotes de producto (separados por coma)', 256)
        elif self.paso == REGRESO_BODEGA:
            self.fields['conforme'] = check('Confirmo retorno a planta y operacion externa completada')
        elif self.paso == CIERRE_CARGA:
            self.fields['sellos'] = texto('Sellos de seguridad', 256)
            self.fields['conforme'] = check('Verifiqué cierre de carga')
        elif self.paso == DOCUMENTOS:
            self.fields.update({'tipo_documento': forms.ChoiceField(label='Tipo de documento',
                choices=m.CAMION_PATIO.TIPOS_DOCUMENTO), 'folio': texto('Número guía / factura'),
                'guia': archivo('Guía o factura')})
            if variante_citacion(citacion) == 'BODEGA_EXTERNA_CLIENTE':
                self.fields['lote'] = texto('Lotes cargados en bodega externa (separados por coma)', 256)
        elif self.paso == SAP:
            self.fields['referencia'] = texto('Referencia del movimiento registrado en SAP', 128)
            etiqueta_lotes = ('Lotes definitivos (lote | kg | codigo Sernapesca | elaboracion AAAA-MM-DD | vencimiento AAAA-MM-DD)'
                              if self.recepcion and citacion.detalle_operacional.CDO_BREQUIERE_APERTURA_LOTE
                              else 'Lotes definitivos (una linea por lote: lote | kg)')
            self.fields['lotes_finales'] = forms.CharField(label=etiqueta_lotes,
                max_length=4096, widget=forms.Textarea(attrs={'rows': 3}))
            self.fields['conforme'] = check('Confirmo que el movimiento fue registrado en SAP')
        else:
            self.fields['conforme'] = check({
                MUESTRA: 'Muestra tomada', RESULTADO: 'Resultado de Calidad revisado',
                AUTORIZAR: 'Autorizo salida', CONFIRMAR: 'Confirmo salida física del camión',
            }.get(self.paso, 'Confirmar'))

        for campo in self.visible_fields():
            widget = campo.field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs['class'] = 'form-check-input'
            elif isinstance(widget, forms.FileInput):
                widget.attrs['class'] = 'form-control-file'
            else:
                widget.attrs['class'] = 'form-control'

    def clean(self):
        datos = super().clean()
        for nombre, archivo in self.files.items():
            if nombre not in self.fields or not isinstance(self.fields[nombre], forms.FileField):
                continue
            try:
                extension = Path(archivo.name).suffix.lower()
                if extension == '.pdf':
                    reader = PdfReader(archivo)
                    if not reader.pages:
                        raise ValueError('PDF sin paginas')
                    if nombre == 'ticket':
                        lineas = [linea.strip() for pagina in reader.pages
                                  for linea in (pagina.extract_text() or '').splitlines() if linea.strip()]
                        patente = extraer_patente(lineas)
                        folio = extraer_folio(lineas)
                        if patente and patente != normalizar_patente(datos.get('patente')):
                            self.add_error('patente', 'La patente ingresada no coincide con el PDF.')
                        if folio and folio != datos.get('folio'):
                            self.add_error('folio', 'El folio ingresado no coincide con el PDF.')
                elif extension in ('.jpg', '.jpeg', '.png'):
                    imagen = Image.open(archivo)
                    imagen.verify()
                else:
                    raise ValueError('Tipo de archivo')
            except Exception:
                self.add_error(nombre, 'Adjunte un PDF o imagen valida y legible.')
            finally:
                archivo.seek(0)
        return datos


def _adjuntar(citacion, usuario, tipo, archivo):
    from apps.home.views import guardar_archivo_expediente_citacion, registrar_documento_expediente
    ruta, nombre = guardar_archivo_expediente_citacion(citacion, tipo, archivo)
    doc = registrar_documento_expediente(citacion, tipo, ruta, nombre, usuario)
    doc.CD_CORIGEN = 'SAP_MANUAL'
    doc.CD_CETAPA = citacion.ETAPA_ACTUAL.ET_CNOMBRE
    doc.save(update_fields=['CD_CORIGEN', 'CD_CETAPA'])
    return doc


def _registrar_llegada(citacion, usuario, datos):
    patente = normalizar_patente(datos['patente'])
    if not patente or len(patente) > 8:
        raise ValueError('Patente inválida.')
    if m.CAMION_PATIO.objects.filter(EP_NID=citacion.EP_NID, CPA_CPATENTE=patente,
        CPA_CESTADO__in=m.CAMION_PATIO.ESTADOS_ACTIVOS).exists():
        raise ValueError('El camión ya tiene una operación de patio activa.')
    conductor = normalizar_rut_chileno(datos['rut_conductor'])
    transportista = normalizar_rut_chileno(datos['rut_transportista'])
    camion = m.CAMION_PATIO(EP_NID=citacion.EP_NID, CI_NID=citacion, US_GUARDIA_ID=usuario,
        US_ASOCIA_ID=usuario, CPA_FFECHAASOCIACION=timezone.now(), CPA_FFECHALLEGADA=timezone.now(), CPA_CPATENTE=patente,
        CPA_CNOMBRE_CONDUCTOR=datos['conductor'], CPA_CRUT_CONDUCTOR=conductor,
        CPA_CTELEFONO_CONDUCTOR=normalize_international_phone('+56', datos['telefono'])['full_number'],
        CPA_CPATENTE_RAMPLA=normalizar_patente(datos.get('rampla')),
        CPA_CCANTIDAD_EJES=str(datos['ejes']) if datos.get('ejes') else '',
        CPA_CSUI=datos.get('sui') or '',
        CPA_CTRANSPORTISTA_DECLARADO=datos['transportista'],
        CPA_CRUT_TRANSPORTISTA=transportista, transporte_a_cargo=datos['modalidad'],
        CPA_CPRODUCTO_DECLARADO=citacion.detalle_operacional.CDO_CINSUMO,
        CPA_CPROVEEDOR_DECLARADO=valor(citacion, 'MANUAL_SOCIO') if citacion.CI_CTIPO == 'RECEPCION' else '',
        CPA_CCLIENTE_DECLARADO=valor(citacion, 'MANUAL_SOCIO') if citacion.CI_CTIPO == 'DESPACHO' else '',
        CPA_CBODEGA=citacion.detalle_operacional.CDO_CALMACEN_DESTINO,
        CPA_CESTADO=m.CAMION_PATIO.ESTADO_ASOCIADO_CITACION, CPA_CTIPO_DOCUMENTO='GD',
        CPA_CNUMERO_GUIA=datos.get('folio') or '')
    exigir_camion_patio_valido(camion, citacion=citacion, validar_coherencia=True)
    camion.save()
    citacion.CI_BARRIBADO = True
    citacion.CI_FFECHAINICIO = timezone.now()
    citacion.CI_CESTADO = CIT_EN_PROCESO
    if datos.get('sui'):
        from apps.home.services.apertura_lote import validar_sui
        try:
            _guardar(citacion, usuario, 'MANUAL_SUI', validar_sui(datos['sui']), 'SUI recepcion')
        except ValidationError as exc:
            raise ValueError(exc.messages[0]) from exc
    if datos.get('guia'):
        _adjuntar(citacion, usuario, 'GUIA', datos['guia'])
        citacion.CI_CTIPODOCUMENTO = 'GD'
        citacion.CI_CNUMERODOCUMENTO = datos['folio']
    citacion.save(update_fields=['CI_BARRIBADO', 'CI_FFECHAINICIO', 'CI_CESTADO', 'CI_CTIPODOCUMENTO', 'CI_CNUMERODOCUMENTO'])
    for key, valor_dato in [('ING_PATENTE', patente), ('ING_CONDUCTOR', datos['conductor']),
            ('ING_RUT_CONDUCTOR', conductor), ('ING_RUT_TRANSPORTISTA', transportista),
            ('ING_TRANSPORTISTA', datos['transportista'])]:
        _guardar(citacion, usuario, key, valor_dato)


def _registrar_pesaje(citacion, usuario, paso, datos):
    m.EMPRESA.objects.select_for_update().get(pk=citacion.EP_NID_id)
    camion = citacion.camiones_patio.get(CPA_CESTADO=m.CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
    if normalizar_patente(datos['patente']) != camion.CPA_CPATENTE:
        raise ValueError('La patente del ticket debe coincidir con la llegada.')
    entrada = paso == ENTRADA
    sufijo = 'ENT' if entrada else 'SAL'
    fecha = datos['fecha_ticket']
    ahora = timezone.now()
    if fecha > ahora or fecha < ahora - timedelta(hours=8):
        raise ValueError('El ticket debe corresponder a las ultimas ocho horas.')
    if fecha < camion.CPA_FFECHALLEGADA.replace(second=0, microsecond=0):
        raise ValueError('El pesaje debe ser posterior a la llegada.')
    if not entrada:
        fecha_entrada = datetime.fromisoformat(valor(citacion, 'MANUAL_FECHA_ENT'))
        if fecha <= fecha_entrada:
            raise ValueError('El ticket de salida debe ser posterior al de entrada.')
        fin_ciclo = valor(citacion, 'MANUAL_FIN_CICLO')
        if fin_ciclo and fecha < datetime.fromisoformat(fin_ciclo):
            raise ValueError('El pesaje de salida debe ser posterior al cierre de carga o descarga.')

        peso_entrada = Decimal(valor(citacion, 'MANUAL_PESO_ENT'))
        neto = peso_entrada - datos['peso'] if citacion.CI_CTIPO == 'RECEPCION' else datos['peso'] - peso_entrada
        if neto <= 0:
            raise ValueError('Los pesos no corresponden al sentido de la operación.')
        _guardar(citacion, usuario, 'MANUAL_PESO_NETO', neto, 'Peso neto (kg)')
    _guardar(citacion, usuario, f'MANUAL_PESO_{sufijo}', datos['peso'], f'Peso {sufijo} (kg)')
    _guardar(citacion, usuario, f'MANUAL_FOLIO_{sufijo}', datos['folio'], f'Folio {sufijo}')
    _guardar(citacion, usuario, f'MANUAL_FECHA_{sufijo}', fecha.isoformat(), f'Fecha {sufijo}')
    huella = sha256()
    for chunk in datos['ticket'].chunks():
        huella.update(chunk)
    datos['ticket'].seek(0)
    huella = huella.hexdigest()
    if m.DATO_OPERACION.objects.filter(EP_NID=citacion.EP_NID, DO_CVALOR=huella,
        CAMP_NID__CA_CCODIGO__in=('MANUAL_HUELLA_ENT', 'MANUAL_HUELLA_SAL')).exists():
        raise ValueError('Este archivo de pesaje ya fue utilizado.')
    _guardar(citacion, usuario, f'MANUAL_HUELLA_{sufijo}', huella, f'Identificador del ticket {sufijo}')
    _adjuntar(citacion, usuario, f'TICKET_{sufijo}_MANUAL', datos['ticket'])
    if datos.get('mop'):
        _adjuntar(citacion, usuario, 'TICKET_MOP_MANUAL', datos['mop'])


def _validar_cierre(citacion):
    if valor(citacion, RECHAZO):
        return
    campos = ['MANUAL_PESO_ENT', 'MANUAL_PESO_SAL', 'MANUAL_PESO_NETO', 'MANUAL_REFERENCIA_SAP', 'MANUAL_LOTES_FINALES']
    documentos = ['GUIA', 'TICKET_ENT_MANUAL', 'TICKET_SAL_MANUAL']
    if requiere_mop(citacion):
        documentos.append('TICKET_MOP_MANUAL')
    if citacion.CI_CTIPO == 'RECEPCION':
        documentos.append('CALIDAD_MANUAL')
    existentes = {doc.CD_CTIPO for doc in citacion.documentos_expediente.filter(CD_BACTIVO=True)
        if Path(doc.CD_CRUTA_ARCHIVO).is_file()}
    if any(not valor(citacion, campo) for campo in campos) or not set(documentos).issubset(existentes):
        raise ValueError('Falta evidencia documental, pesos o referencia SAP para cerrar.')
    entrada, salida, neto = (Decimal(valor(citacion, campo)) for campo in campos[:3])
    diferencia = entrada - salida if citacion.CI_CTIPO == 'RECEPCION' else salida - entrada
    if min(entrada, salida, neto) <= 0 or diferencia != neto:
        raise ValueError('Los pesos del cierre no son coherentes.')
    if not citacion.CI_CNUMERODOCUMENTO:
        raise ValueError('Falta el número de guía o factura.')


def guardar_lotes_ciclo(citacion, usuario, texto):
    lotes = [lote.strip() for lote in texto.split(',')]
    if not all(lotes) or len(set(lotes)) != len(lotes):
        raise ValueError('Ingrese identificadores de lote distintos, separados por coma.')
    _guardar(citacion, usuario, 'MANUAL_LOTE', ', '.join(lotes), 'Lotes de producto')


@transaction.atomic
def completar(citacion, usuario, post, files):
    citacion = m.CITACION.objects.select_for_update().get(pk=citacion.pk)
    if not es_manual(citacion) or not citacion.CI_BHABILITADO or citacion.CI_BARCHIVADO or citacion.PL_NID.PL_BARCHIVADO:
        raise ValueError('Citación manual no disponible.')
    paso, responsables = paso_actual(citacion)
    if not paso or not puede_operar_etapa(usuario, paso, responsables):
        raise PermissionDenied
    etapa = citacion.ETAPA_ACTUAL
    if str(etapa.pk) != str(post.get('etapa')):
        raise ValueError('La etapa ya fue procesada. Actualice la página.')
    form = PasoManualForm(post, files, citacion=citacion)
    if not form.is_valid():
        return form
    datos = form.cleaned_data
    observacion = datos['observacion']
    rechazo = False
    if paso == LLEGADA:
        # Serializa la llegada para evitar dos camiones activos de la misma patente.
        m.EMPRESA.objects.select_for_update().get(pk=citacion.EP_NID_id)
        _registrar_llegada(citacion, usuario, datos)
    elif paso in (PATIO_INICIO, PATIO_FIN, PATIO_RESULTADO, PATIO_REVISION):
        from apps.home.services.muestreo_patio import toma_actual, patente_actual
        from apps.home.services.sbh_ruta_calidad import muestra_aprobada
        camion = citacion.camiones_patio.get(CPA_CESTADO=m.CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        toma = toma_actual(citacion, camion)
        ahora = timezone.now()
        if paso == PATIO_INICIO:
            if toma:
                raise ValueError('Ya existe una toma para el camion vigente.')
            m.MUESTREO_PATIO.objects.create(EP_NID=citacion.EP_NID,CI_NID=citacion,CPA_NID=camion,
                patente=patente_actual(camion),inicio=ahora,usuario_inicio=usuario)
        elif paso == PATIO_FIN:
            if not toma or not toma.inicio or toma.termino or not observacion:
                raise ValueError('La toma debe estar iniciada y requiere comentario de termino.')
            toma.termino, toma.usuario_termino, toma.comentario = ahora, usuario, observacion
            toma.save(update_fields=['termino','usuario_termino','comentario'])
        elif paso == PATIO_RESULTADO:
            if not toma or not toma.termino or toma.resultado or not observacion:
                raise ValueError('Finalice la toma e ingrese la observacion antes de registrar el resultado.')
            toma.resultado, toma.fecha_resultado, toma.usuario_resultado = datos['resultado'], ahora, usuario
            toma.observacion_resultado = observacion
            toma.save(update_fields=['resultado','fecha_resultado','usuario_resultado','observacion_resultado'])
            _adjuntar(citacion, usuario, 'CALIDAD_MANUAL', datos['calidad'])
            rechazo = toma.resultado == 'RECHAZADO'
        elif not muestra_aprobada(toma):
            raise ValueError('Falta resultado aprobado para la muestra vigente de patio.')
    elif paso == PORTERIA:
        if variante_citacion(citacion) == 'RECEPCION_ESTANQUE_SBH_PATIO':
            from apps.home.services.muestreo_patio import toma_actual
            from apps.home.services.sbh_ruta_calidad import muestra_aprobada
            if not muestra_aprobada(toma_actual(citacion)):
                raise ValueError('Falta aprobacion de Calidad para el camion vigente en patio.')
        _auditar(citacion, usuario, 'AUTORIZA_INGRESO_PLANTA', 'Ingreso autorizado en SAP manual')
        m.OPERACION_PLANTA_LOG.objects.create(US_NID=usuario, EP_NID=citacion.EP_NID,
            PL_NID=citacion.PL_NID, CI_NID=citacion, OPL_CPASO='Habilitar Operacion Planta',
            OPL_CPERFIL_RESPONSABLE='GUARDIA PORTERIA')
    elif paso in (ENTRADA, SALIDA):
        _registrar_pesaje(citacion, usuario, paso, datos)
        if paso == SALIDA:
            from apps.home.views import liberar_reservas_estanque_citacion
            liberar_reservas_estanque_citacion(citacion, usuario, 'Pesaje Salida SAP manual')
    elif paso == MUESTRA:
        m.RESULTADO_CALIDAD_OPERACION.objects.get_or_create(CI_NID=citacion, defaults={
            'EP_NID': citacion.EP_NID, 'PL_NID': citacion.PL_NID,
            'RCO_CNUMERO_GUIA': citacion.CI_CNUMERODOCUMENTO, 'RCO_FINICIO': timezone.now(),
            'RCO_CORIGEN': m.RESULTADO_CALIDAD_OPERACION.Origen.MANUAL_CALIDAD,
        })
    elif paso == CALIDAD:
        from apps.home.views import _registrar_resultado_calidad
        rechazo = datos['resultado'] == 'RECHAZADO'
        _adjuntar(citacion, usuario, 'CALIDAD_MANUAL', datos['calidad'])
        _registrar_resultado_calidad(citacion, usuario, datos['resultado'], observacion)
        ahora = timezone.now()
        proceso = m.RESULTADO_CALIDAD_OPERACION.objects.get(CI_NID=citacion)
        m.RESULTADO_CALIDAD_OPERACION.objects.update_or_create(CI_NID=citacion, defaults={
            'EP_NID': citacion.EP_NID, 'PL_NID': citacion.PL_NID, 'ET_NID': etapa,
            'RCO_CNUMERO_GUIA': citacion.CI_CNUMERODOCUMENTO, 'RCO_CESTADO': datos['resultado'],
            'RCO_CORIGEN': m.RESULTADO_CALIDAD_OPERACION.Origen.MANUAL_CALIDAD,
            'RCO_FINICIO': proceso.RCO_FINICIO, 'RCO_FACTUALIZACION': ahora, 'RCO_FRESOLUCION_FINAL': ahora,
            'RCO_NDURACION_SEGUNDOS': max(0, int((ahora-proceso.RCO_FINICIO).total_seconds())),
            'RCO_FCIERRE': ahora, 'RCO_COBSERVACION': observacion, 'US_NID': usuario,
        })
    elif paso == INSPECCION:
        from apps.home.views import CRITERIOS_INICIO_CARGA
        controles = {key: datos[key] for key, _, _ in CRITERIOS_INICIO_CARGA}
        rechazo = 'NO_CUMPLE' in controles.values()
        _guardar(citacion, usuario, 'MANUAL_INSPECCION', json.dumps(controles), 'Inspección inicio carga')
    elif paso == DESCARGA:
        inicio = valor(citacion, 'MANUAL_INICIO_CICLO')
        if not inicio:
            if datos.get('accion') != 'inicio':
                raise ValueError('Confirme el inicio del ciclo.')
            if not (datetime.fromisoformat(valor(citacion, 'MANUAL_FECHA_ENT')) <= datos['inicio_ciclo'] <= timezone.now()):
                raise ValueError('El inicio del ciclo debe ser posterior al pesaje de entrada.')
            detalle = citacion.detalle_operacional
            if datos['ubicacion'] != detalle.CDO_CESTANQUE_DESTINO:
                raise ValueError('La ubicacion efectiva debe coincidir con el destino planificado.')
            if citacion.CI_CTIPO == 'RECEPCION':
                from apps.home.views import reservar_estanque_citacion
                _, ocupada = reservar_estanque_citacion(citacion, detalle.CDO_CALMACEN_DESTINO,
                    detalle.CDO_CESTANQUE_DESTINO, usuario, citacion.camiones_patio.get().CPA_CPATENTE)
                if ocupada:
                    raise ValueError('El destino esta ocupado por otra citacion.')
            guardar_lotes_ciclo(citacion, usuario, datos['lote'])
            _guardar(citacion, usuario, 'MANUAL_UBICACION', datos['ubicacion'], 'Ubicacion efectiva')
            _guardar(citacion, usuario, 'MANUAL_INICIO_CICLO', datos['inicio_ciclo'].isoformat(), 'Inicio ciclo')
            _auditar(citacion, usuario, 'SAP_MANUAL_INICIO_CICLO', paso)
            m.OPERACION_PLANTA_LOG.objects.create(US_NID=usuario, EP_NID=citacion.EP_NID,
                CI_NID=citacion, PL_NID=citacion.PL_NID, OPL_CPASO=paso,
                OPL_CPERFIL_RESPONSABLE=' / '.join(responsables),
                OPL_CESTADO=m.OPERACION_PLANTA_LOG.ESTADO_PENDIENTE, OPL_COBSERVACION=observacion)
            return None
        if datos.get('accion') != 'fin':
            raise ValueError('El ciclo ya fue iniciado. Registre su finalizacion.')
        if not datetime.fromisoformat(inicio) < datos['fin_ciclo'] <= timezone.now():
            raise ValueError('El fin del ciclo debe ser posterior al inicio.')
        _guardar(citacion, usuario, 'MANUAL_FIN_CICLO', datos['fin_ciclo'].isoformat(), 'Fin ciclo')
    elif paso == SALIDA_BODEGA:
        camion = citacion.camiones_patio.get(CPA_CESTADO=m.CAMION_PATIO.ESTADO_ASOCIADO_CITACION)
        camion.CPA_CESTADO = m.CAMION_PATIO.ESTADO_FUERA_TEMPORAL
        camion.save(update_fields=['CPA_CESTADO'])
        if citacion.CI_CTIPO == 'RECEPCION':
            guardar_lotes_ciclo(citacion, usuario, datos['lote'])
        _guardar(citacion, usuario, 'MANUAL_INICIO_CICLO', timezone.now().isoformat(), 'Salida a bodega externa')
    elif paso == REGRESO_BODEGA:
        camion = citacion.camiones_patio.get(CPA_CESTADO=m.CAMION_PATIO.ESTADO_FUERA_TEMPORAL)
        camion.CPA_CESTADO = m.CAMION_PATIO.ESTADO_ASOCIADO_CITACION
        camion.save(update_fields=['CPA_CESTADO'])
        _guardar(citacion, usuario, 'MANUAL_FIN_CICLO', timezone.now().isoformat(), 'Retorno de bodega externa')
    elif paso == CIERRE_CARGA:
        _guardar(citacion, usuario, 'MANUAL_SELLOS', datos['sellos'], 'Sellos')
    elif paso == DOCUMENTOS:
        if variante_citacion(citacion) == 'BODEGA_EXTERNA_CLIENTE':
            guardar_lotes_ciclo(citacion, usuario, datos['lote'])
        _adjuntar(citacion, usuario, 'GUIA', datos['guia'])
        citacion.CI_CTIPODOCUMENTO = datos['tipo_documento']
        citacion.CI_CNUMERODOCUMENTO = datos['folio']
        citacion.save(update_fields=['CI_CTIPODOCUMENTO', 'CI_CNUMERODOCUMENTO'])
        citacion.camiones_patio.update(CPA_CTIPO_DOCUMENTO=datos['tipo_documento'], CPA_CNUMERO_GUIA=datos['folio'])
    elif paso == SAP:
        lotes = {}
        grupos = []
        apertura = citacion.CI_CTIPO == 'RECEPCION' and citacion.detalle_operacional.CDO_BREQUIERE_APERTURA_LOTE
        try:
            for linea in datos['lotes_finales'].splitlines():
                partes = [parte.strip() for parte in linea.split('|')]
                if len(partes) != (5 if apertura else 2):
                    raise ValueError
                lote, cantidad = partes[:2]
                peso = forms.DecimalField(min_value=Decimal('0.001'), max_digits=15, decimal_places=3).clean(cantidad)
                if not lote or lote in lotes:
                    raise ValueError
                lotes[lote] = peso
                if apertura:
                    grupos.append({'id': str(uuid4()), 'referencia': lote, 'filas': [{
                        'id': str(uuid4()), 'sui_reporte': valor(citacion, 'MANUAL_SUI'),
                        'sernapesca': partes[2], 'cantidad': str(peso), 'elaboracion': partes[3],
                        'vencimiento': partes[4],
                    }]})
        except (ValueError, InvalidOperation, ValidationError):
            raise ValueError('Indique un lote unico, peso positivo y los campos de trazabilidad solicitados por linea.')
        if set(lotes) != {lote.strip() for lote in valor(citacion, 'MANUAL_LOTE').split(',')}:
            raise ValueError('Los lotes definitivos deben corresponder a los lotes del ciclo.')
        if sum(lotes.values()) != Decimal(valor(citacion, 'MANUAL_PESO_NETO')):
            raise ValueError('La suma de pesos de lotes debe coincidir con el neto real.')
        if apertura:
            from apps.home.services.apertura_lote import validar
            try:
                detalle = validar({'numero_guia': citacion.CI_CNUMERODOCUMENTO, 'grupos': grupos})
            except ValidationError as exc:
                raise ValueError(exc.messages[0]) from exc
            _guardar(citacion, usuario, 'MANUAL_LOTES_TRAZABILIDAD', json.dumps(detalle, ensure_ascii=False), 'Trazabilidad de lotes')
        _guardar(citacion, usuario, 'MANUAL_LOTES_FINALES', datos['lotes_finales'], 'Lotes definitivos (kg)')
        _guardar(citacion, usuario, 'MANUAL_REFERENCIA_SAP', datos['referencia'], 'Referencia SAP manual')
    elif paso in (AUTORIZAR, CONFIRMAR):
        _validar_cierre(citacion)
        if paso == CONFIRMAR and not m.OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO=AUTORIZAR).exists():
            raise ValueError('Falta autorizacion de salida.')
    if rechazo:
        _guardar(citacion, usuario, RECHAZO, observacion or paso, 'Motivo de rechazo')
    if datos.get('conforme'):
        _guardar(citacion, usuario, f'MANUAL_CHECK_{etapa.pk}', 'SI', etapa.ET_CNOMBRE)
    ahora = timezone.now()
    actual, _ = m.ETAPA_LOG.objects.get_or_create(CI_NID=citacion, EP_NID=citacion.EP_NID,
        SC_NID=citacion.SC_NID, ET_NID=etapa, EL_FFECHAFIN=None,
        defaults={'EL_FFECHAINICIO': citacion.CI_FFECHAREGISTRO})
    actual.EL_FFECHAFIN = ahora
    actual.US_FIN_ID = usuario
    actual.EL_CACCION = 'RECHAZADO' if rechazo else 'SAP_MANUAL'
    actual.EL_COBSERVACION = observacion
    actual.save(update_fields=['EL_FFECHAFIN', 'US_FIN_ID', 'EL_CACCION', 'EL_COBSERVACION'])
    m.OPERACION_PLANTA_LOG.objects.create(US_NID=usuario, EP_NID=citacion.EP_NID, PL_NID=citacion.PL_NID,
        CI_NID=citacion, OPL_CPASO=paso, OPL_CPERFIL_RESPONSABLE=' / '.join(responsables),
        OPL_COBSERVACION=observacion, OPL_FFECHAREGISTRO=ahora)
    _auditar(citacion, usuario, 'SAP_MANUAL_ETAPA', paso)
    m.NOTIFICACION.objects.filter(EP_NID=citacion.EP_NID, NOT_CURL=_url(citacion, etapa), NOT_BREAD=False).update(
        NOT_BREAD=True, NOT_FFECHALEIDO=ahora)
    if paso == CONFIRMAR:
        from apps.home.views import _cerrar_ciclo_camion_patio
        _cerrar_ciclo_camion_patio(citacion, ahora)
        citacion.CI_CESTADO = CIT_RECHAZADO if valor(citacion, RECHAZO) else CIT_TERMINADO
        citacion.CI_BCONFORME = not bool(valor(citacion, RECHAZO))
        citacion.CI_FFECHATERMINO = ahora
        citacion.save(update_fields=['CI_CESTADO', 'CI_BCONFORME', 'CI_FFECHATERMINO'])
        return None
    detalles = m.DETALLE_SECUENCIA.objects.filter(SC_NID=citacion.SC_NID, SE_BHABILITADO=True)
    if rechazo:
        siguiente = detalles.get(ET_NID__ET_CNOMBRE=AUTORIZAR)
    else:
        siguiente = detalles.get(SE_NPASO=detalles.get(ET_NID=etapa).SE_NPASO + 1)
    m.ETAPA_LOG.objects.create(CI_NID=citacion, EP_NID=citacion.EP_NID, SC_NID=citacion.SC_NID,
        ET_NID=siguiente.ET_NID, EL_FFECHAINICIO=ahora, US_INICIO_ID=usuario)
    _notificar(citacion, usuario, siguiente.ET_NID)
    return None
