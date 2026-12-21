"""Ruta operacional de Estanque SBH a partir de la decisión vigente en patio."""
from apps.home.services import muestreo_patio as mp

PASOS_CALIDAD_PLANTA = {'Toma de muestra', 'Analisis y calidad', 'Resultado Calidad'}


def muestra_aprobada(toma):
    return bool(toma and toma.inicio and toma.termino and toma.resultado == 'APROBADO'
                and toma.usuario_resultado_id and toma.fecha_resultado)


def estado(citacion):
    from apps.home.views import es_flujo_recepcion_estanque_sbh
    if not es_flujo_recepcion_estanque_sbh(citacion) or getattr(citacion, 'CI_BMUESTREO_PATIO', None) is not True:
        return {'aplica': False, 'aprobada': False}
    toma = mp.toma_actual(citacion)
    aprobada = muestra_aprobada(toma)
    motivo = ''
    if not aprobada:
        if toma and toma.resultado == 'RECHAZADO':
            motivo = 'Calidad rechazó la muestra vigente en patio. No se puede avanzar a descarga.'
        elif toma and toma.termino and not toma.resultado:
            motivo = 'La toma de patio está finalizada, pero falta el resultado de Calidad. No se puede avanzar a descarga.'
        else:
            motivo = 'Falta una aprobación de Calidad en patio válida para la muestra y el camión vigentes.'
    return {'aplica': True, 'aprobada': aprobada, 'motivo': motivo,
            'muestra_id': toma.pk if toma else None, 'resultado': toma.resultado if toma else '',
            'responsable': toma.usuario_resultado.get_full_name() or toma.usuario_resultado.username if toma and toma.usuario_resultado_id else '',
            'fecha': toma.fecha_resultado if toma else None}


def pasos(citacion, configuracion):
    if not estado(citacion)['aprobada']:
        return configuracion
    return [(nombre, perfiles) for nombre, perfiles in configuracion if nombre not in PASOS_CALIDAD_PLANTA]
