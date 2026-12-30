"""Ruta operacional de Estanque SBH según la variante guardada y el muestreo en patio."""

ESTANQUE_SBH = 'RECEPCION_ESTANQUE_SBH'
IMPORTACION_CALIDAD_OPCIONAL = 'RECEPCION_ESTANQUE_SBH_IMPORTACION_CALIDAD_OPCIONAL'

# CardCode de ACEITES SBH SPA verificado en OCRD de SAP QA SBH.
CLIENTE_CALIDAD_OPCIONAL = 'C76957638'


def _es_importacion_estanque(empresa_id, tipo, secuencia, origen):
    return (empresa_id == 2 and tipo == 'RECEPCION' and secuencia is not None
            and secuencia.EP_NID_id == 2 and secuencia.SE_CTIPO == 'RECEPCION'
            and secuencia.SE_CCODIGO == ESTANQUE_SBH and origen == 'IMPORTACION')


def variante_nueva(empresa_id, tipo, secuencia, origen, cliente_seleccionado):
    if (cliente_seleccionado == CLIENTE_CALIDAD_OPCIONAL
            and _es_importacion_estanque(empresa_id, tipo, secuencia, origen)):
        return IMPORTACION_CALIDAD_OPCIONAL
    return None


def calidad_opcional(citacion):
    # Las ediciones conservan la ruta original de las citaciones anteriores.
    if getattr(citacion, 'CI_CVARIANTE_SECUENCIA', None) != IMPORTACION_CALIDAD_OPCIONAL:
        return False
    detalle = getattr(citacion, 'detalle_operacional', None)
    return bool(detalle and detalle.EP_NID_id == 2 and _es_importacion_estanque(
        citacion.EP_NID_id, citacion.CI_CTIPO, citacion.SC_NID, detalle.CDO_CTIPO_RECEPCION,
    ))


PASOS_CALIDAD_PLANTA = {'Toma de muestra', 'Analisis y calidad', 'Resultado Calidad'}


def muestra_aprobada(toma):
    return bool(toma and toma.inicio and toma.termino and toma.resultado == 'APROBADO'
                and toma.usuario_resultado_id and toma.fecha_resultado)


def estado(citacion):
    from apps.home.views import es_flujo_recepcion_estanque_sbh
    if (not es_flujo_recepcion_estanque_sbh(citacion)
            or getattr(citacion, 'CI_BMUESTREO_PATIO', None) is not True
            or calidad_opcional(citacion)):
        return {'aplica': False, 'aprobada': False}
    from apps.home.services import muestreo_patio as mp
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
