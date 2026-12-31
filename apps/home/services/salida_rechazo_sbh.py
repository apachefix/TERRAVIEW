"""Salida física de recepciones SBH con decisión definitiva de rechazo de Calidad."""
import json
from textwrap import wrap

from django.utils import timezone

from apps.home.models import RESULTADO_CALIDAD_OPERACION

PESAJE = 'Pesaje Salida'
DOCUMENTACION = 'Documentación'
PORTERIA = 'Confirmar Salida'
AUTORIZACION = 'Autorizar Salida'
PERFIL_DOCUMENTACION = 'ASISTENTE RECEPCION'
PASOS = (
    (PESAJE, ['OPERADOR ROMANA']),
    (DOCUMENTACION, [PERFIL_DOCUMENTACION]),
    (AUTORIZACION, [PERFIL_DOCUMENTACION]),
    (PORTERIA, ['GUARDIA PORTERIA']),
)
ETAPAS_SALIDA = tuple(nombre for nombre, _ in PASOS)
PENDIENTE = 'Carga rechazada por Calidad. Pendiente de pesaje de salida'
AVISOS = {
    PESAJE: PENDIENTE,
    DOCUMENTACION: 'Carga rechazada por Calidad. Pendiente de timbrado del ticket SAL',
    AUTORIZACION: 'Carga rechazada por Calidad. Pendiente de autorización de salida',
    PORTERIA: 'Carga rechazada por Calidad. Pendiente de confirmación en Portería',
}


def secuencia(pasos):
    """Preserva el orden de la secuencia original y completa el circuito del SAL."""
    salida = dict(PASOS)
    originales = []
    for nombre, perfiles in pasos:
        if nombre not in salida:
            originales.append((nombre, perfiles))
        elif nombre != DOCUMENTACION:
            salida[nombre] = perfiles
    return originales + list(salida.items())


def activo(completados):
    return next((nombre for nombre in ETAPAS_SALIDA if nombre not in completados), PORTERIA)


def recepcion(citacion):
    # Incluye secuencias históricas. Solo se cambia la ruta ante una decisión final.
    return (getattr(citacion, 'EP_NID_id', None) == 2
            and getattr(citacion, 'CI_CTIPO', '') == 'RECEPCION')


def resultado(citacion):
    if not recepcion(citacion) or not getattr(citacion, 'pk', None):
        return None
    if hasattr(citacion, '_resultado_calidad_operacion_precargado'):
        calidad = citacion._resultado_calidad_operacion_precargado
    else:
        calidad = getattr(citacion, 'resultado_calidad_operacion', None)
    if (calidad and calidad.RCO_CESTADO == RESULTADO_CALIDAD_OPERACION.Estado.RECHAZADO
            and calidad.EP_NID_id == citacion.EP_NID_id and calidad.PL_NID_id == citacion.PL_NID_id):
        return calidad
    return None


def datos_autorizacion(valor):
    """Las autorizaciones anteriores guardaban únicamente el código del SAL."""
    try:
        registro = json.loads(valor or '')
    except ValueError:
        registro = None
    if not isinstance(registro, dict):
        return {'codigo_validacion': valor, 'observacion': ''}
    return registro


def datos(calidad):
    autor = calidad.US_NID
    fecha = calidad.RCO_FRESOLUCION_FINAL or calidad.RCO_FACTUALIZACION
    return {
        'motivo': (calidad.RCO_COBSERVACION or '').strip(),
        'responsable': ((autor.get_full_name().strip() or autor.username)
                        if autor else calidad.RCO_CRESPONSABLE_SISTEMA) or '',
        'fecha': timezone.localtime(fecha).strftime('%d/%m/%Y %H:%M'),
    }


def lineas_timbre(info):
    return [
        'Oficina de Operaciones', 'CARGA RECHAZADA',
        'Calidad: ' + info['fecha'],
        *wrap('Motivo: ' + info['motivo'], 45),
        *wrap('Responsable: ' + info['responsable'], 45),
    ]
