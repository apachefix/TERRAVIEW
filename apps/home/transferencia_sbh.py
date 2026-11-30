"""Identidad, snapshot documental y frontera del nuevo flujo Transferencia SBH.

Solo una asociación desde el nuevo ingreso SAP activa V2. Las citaciones ya
asociadas y todos los logs/Drafts anteriores conservan su recorrido histórico.
"""
import json
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.utils import timezone
from decouple import config

from .models import (
    CAMPO, CAMION_PATIO_TRANSFERENCIA_SBH, CITACION_TRANSFERENCIA_DETALLE,
    DATO_OPERACION, OPERACION_PLANTA_LOG,
)

SECUENCIA = 'RECEPCION_TRANSFERENCIA_SBH'
CAMPO_GUIA = 'TRANSFERENCIA_SBH_GUIA_SAP_V2'
TOLERANCIA = Decimal('0.00001')


def es_transferencia(citacion):
    return bool(citacion and getattr(citacion, 'EP_NID_id', None) == 2
                and getattr(citacion, 'CI_CTIPO', '') == 'RECEPCION'
                and getattr(getattr(citacion, 'SC_NID', None), 'SE_CCODIGO', '') == SECUENCIA)


def guia_citacion(citacion):
    if not es_transferencia(citacion):
        return {}
    raw = DATO_OPERACION.objects.filter(
        CI_NID=citacion, CAMP_NID__CA_CCODIGO=CAMPO_GUIA,
    ).order_by('-id').values_list('DO_CVALOR', flat=True).first()
    try:
        value = json.loads(raw or '{}')
        return value if isinstance(value, dict) and value.get('version') == 2 else {}
    except (ValueError, TypeError):
        return {}


def es_nuevo(citacion):
    return bool(guia_citacion(citacion))


def bodega_virtual():
    value = getattr(settings, 'BODEGA_VIRTUAL_PROSESA', None)
    value = config('BODEGA_VIRTUAL_PROSESA', default='') if value is None else value
    value = str(value or '').strip()
    if not value:
        raise ValueError('Debe configurar BODEGA_VIRTUAL_PROSESA para Transferencia SBH.')
    return value


def numero(valor, etiqueta='Cantidad'):
    try:
        value = Decimal(str(valor))
        if value.is_finite() and value > 0:
            return value
    except (InvalidOperation, TypeError, ValueError):
        pass
    raise ValueError(f'{etiqueta} debe ser positiva y válida.')


def guia_camion(camion):
    # Consultar únicamente para Empresa 2; la tabla nueva no se usa en Terramar.
    if (getattr(camion, 'EP_NID_id', None) != 2
            or str(getattr(camion, 'CPA_CTIPO_RECEPCION', '') or '') != 'TRANSFERENCIA'):
        return {}
    return CAMION_PATIO_TRANSFERENCIA_SBH.objects.filter(CPA_NID=camion).values_list(
        'CTS_JSNAPSHOT', flat=True,
    ).first() or {}


def validar_compatibilidad(camion, citacion, snapshot=None):
    snapshot = guia_camion(camion) if snapshot is None else snapshot
    if not snapshot:
        if es_transferencia(citacion):
            raise ValueError('Esta citación requiere un ingreso de Transferencia con guía SAP.')
        return
    if not es_transferencia(citacion) or camion.EP_NID_id != citacion.EP_NID_id:
        raise ValueError('La guía requiere una citación disponible de Transferencia SBH de Empresa 2.')
    if str(camion.CPA_CNUMERO_GUIA or '').strip() != str(snapshot['folio']):
        raise ValueError('La guía del camión no coincide con el snapshot SAP original.')
    planned = list(CITACION_TRANSFERENCIA_DETALLE.objects.filter(
        CI_NID=citacion, EP_NID_id=2,
    ).values_list('CTD_CCODIGO_SAP', flat=True))
    sap = [str(line['item_code']).strip() for line in snapshot['lines']]
    if set(planned) != set(sap):
        raise ValueError(f'Producto incompatible. SAP: {", ".join(sap)}. Planificación: {", ".join(planned)}.')
    if OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion).exists():
        raise ValueError('La citación ya tiene trazabilidad operacional/SAP. Conserve su flujo histórico.')


def guardar_dato(citacion, usuario, codigo, valor, etiqueta=None):
    campo, _ = CAMPO.objects.get_or_create(
        EP_NID=citacion.EP_NID, CA_CCODIGO=codigo,
        defaults={'US_NID': usuario, 'CA_CTIPO': 'TEXTO',
                  'CA_CETIQUETA': etiqueta or codigo, 'CA_BHABILITADO': True},
    )
    return DATO_OPERACION.objects.update_or_create(
        CI_NID=citacion, CAMP_NID=campo,
        defaults={'US_NID': usuario, 'EP_NID': citacion.EP_NID,
                  'SC_NID': citacion.SC_NID, 'ET_NID': citacion.ETAPA_ACTUAL,
                  'DO_CVALOR': json.dumps(valor, ensure_ascii=False, default=str),
                  'DO_FFECHAREGISTRO': timezone.now()},
    )[0]


def asociar_snapshot(camion, citacion, usuario):
    snapshot = guia_camion(camion)
    if snapshot:
        validar_compatibilidad(camion, citacion, snapshot)
        guardar_dato(citacion, usuario, CAMPO_GUIA, {
            **snapshot, 'version': 2, 'camion_patio_id': camion.pk,
            'asociado_por': usuario.pk, 'fecha_asociacion': timezone.now().isoformat(),
        })
