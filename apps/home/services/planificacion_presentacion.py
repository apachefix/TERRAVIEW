"""Etiquetas de presentación para planificaciones; no cambia su tipo técnico."""


def _subtipo_recepcion_sbh(codigo, nombre):
    codigo = str(codigo or '').strip().upper()
    if codigo.startswith('RECEPCION_NEW_JERSEY_'):
        return 'NEW JERSEY'
    etiquetas = {
        'RECEPCION_ESTANQUE_SBH': 'ESTANQUE SBH',
        'RECEPCION_PROSESA_PISO_1': 'PROSESA PISO 1',
        'RECEPCION_PROSESA_PISO_2': 'PROSESA PISO 2',
        'RECEPCION_TRANSFERENCIA_SBH': 'TRANSFERENCIA',
        'RECEPCION_SERVICIO': 'SERVICIO',
        'RECEPCION_BODEGA_EXTERNA': 'BODEGA EXTERNA',
        'RECEPCION_TRASVASIJE': 'TRASVASIJE',
        'RECEPCION_PATIO_LF_CON_CALIDAD': 'PATIO LF CON CALIDAD',
        'RECEPCION_PATIO_LF_SIN_CALIDAD': 'PATIO LF SIN CALIDAD',
    }
    if codigo in etiquetas:
        return etiquetas[codigo]
    # Para secuencias históricas con códigos compartidos (ACEITES, HARINAS),
    # el nombre del propio catálogo es más preciso que el código.
    return str(nombre or codigo).strip().upper()


def obtener_flujos_recepcion_sbh(citaciones):
    """Etiquetas informativas de los flujos presentes, sin limitar nuevas altas."""
    return sorted({
        _subtipo_recepcion_sbh(
            getattr(getattr(citacion, 'SC_NID', None), 'SE_CCODIGO', ''),
            getattr(getattr(citacion, 'SC_NID', None), 'SE_CNOMBRE', ''),
        )
        for citacion in citaciones
        if getattr(citacion, 'SC_NID', None)
    } - {''})


def obtener_nombre_tipo_planificacion(planificacion, citaciones=None):
    tipo = str(getattr(planificacion, 'PL_CTIPOCUPO', '') or '').strip().upper()
    if getattr(planificacion, 'EP_NID_id', None) != 2:
        return tipo
    if tipo == 'DESPACHO':
        from apps.home.services.sap_manual import es_manual, NOMBRES
        filas = citaciones if citaciones is not None else getattr(planificacion, '_citaciones_tipo_planificacion', None)
        if filas is not None and any(es_manual(citacion) for citacion in filas):
            return NOMBRES[tipo]
        return tipo
    if tipo != 'RECEPCION':
        return tipo

    if citaciones is None:
        citaciones = getattr(planificacion, '_citaciones_tipo_planificacion', None)
    if citaciones is None:
        citaciones = planificacion.citacion_set.select_related('SC_NID').all()

    subtipos = obtener_flujos_recepcion_sbh(citaciones)
    if not subtipos:
        return 'RECEPCIÓN - SIN FLUJO ASIGNADO'
    return 'RECEPCIÓN - ' + ' / '.join(subtipos)
