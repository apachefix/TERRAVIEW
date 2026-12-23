"""Maestro operacional de destinos para Planificacion - Recepcion SBH - Etapa 0."""

import unicodedata


DESTINO_PRELIMINAR_PROSESA_PISO_1 = 'PROSESA_PISO'
ETIQUETA_DESTINO_PRELIMINAR_PROSESA_PISO_1 = 'PROSESA A PISO'


def validar_destino_preliminar_prosesa_piso_1(almacen, ubicacion):
    if str(almacen or '').strip() != 'PROSESA' or str(ubicacion or '').strip() != DESTINO_PRELIMINAR_PROSESA_PISO_1:
        return False, 'Contenedor a Piso 1 debe usar el destino preliminar PROSESA A PISO.'
    return True, ''


ALMACENES_DESTINO_RECEPCION_SBH = {
    'CANOPY': [f'TK{numero:02d}' for numero in range(13, 19)],
    'CISTERNA': [f'CISTER{numero}' for numero in range(10, 62)] + [
        'CISTERSN',
    ] + [f'CISTER_{numero}' for numero in range(1, 10)],
    'PATIO DE CAMIONES': [
        'PATIO_PC',
    ],
    'PATIO SBH': [
        'B_TRANSI',
        'F_ESTANQ',
        'ISOTANK1',
        'ISOTANK2',
        'ISOTANK3',
        'ISOTANK4',
        'ISOTANK5',
        'PATIO_BO',
        'PATIO_CA',
        'PATIO_LF',
        'PATIO_NJ',
        'S_PRODUC',
    ],
    'PROSESA': [
        'PROCESA',
        'PROSEG10',
        'PROSE_G2',
        'PROSE_G4',
        'PROSE_G9',
        'PROSE_T3',
        'PROSE_T4',
        'PROSE_T5',
        'PROSE_T8',
    ],
    'PUERTO': [
        'PTO SBH',
        'Z_PRIMAR',
    ],
    'SBH': [f'TK{numero:02d}' for numero in range(1, 19)] + [
        f'TKMX{numero:02d}' for numero in range(1, 5)
    ],
}


ALMACENES_RECEPCION_SBH_ETAPA_0 = tuple(
    (codigo, codigo) for codigo in ALMACENES_DESTINO_RECEPCION_SBH
)

# Las planificaciones antiguas agruparon PATIO_LF bajo SBH.
ALMACENES_DESTINO_RECEPCION_OPERACIONAL = {
    **ALMACENES_DESTINO_RECEPCION_SBH,
    'SBH': [*ALMACENES_DESTINO_RECEPCION_SBH['SBH'], 'PATIO_LF'],
    'TRASVASIJE': ['Trasvasije'],
}


def normalizar_almacen_operacional(valor):
    texto = unicodedata.normalize('NFKD', str(valor or '').strip().upper())
    texto = ''.join(caracter for caracter in texto if not unicodedata.combining(caracter))
    almacen = ' '.join(texto.replace('_', ' ').replace('-', ' ').split())
    if almacen in ALMACENES_DESTINO_RECEPCION_OPERACIONAL:
        return almacen
    if 'TRASVASIJE' in almacen:
        return 'TRASVASIJE'
    if almacen.startswith('PROSE') or almacen.startswith('PROCESA'):
        return 'PROSESA'
    if almacen.startswith('SBH'):
        return 'SBH'
    return ''


def validar_destino_borrador_recepcion(almacen, ubicacion):
    almacen = normalizar_almacen_operacional(almacen)
    ubicacion = str(ubicacion or '').strip()
    return (almacen != 'TRASVASIJE'
            and ubicacion in ALMACENES_DESTINO_RECEPCION_OPERACIONAL.get(almacen, []))


def validar_destino_recepcion_sbh(almacen, ubicacion):
    almacen = str(almacen or '').strip()
    ubicacion = str(ubicacion or '').strip()
    if almacen not in ALMACENES_DESTINO_RECEPCION_SBH:
        return False, 'El almacén destino seleccionado no es válido.'
    if ubicacion not in ALMACENES_DESTINO_RECEPCION_SBH[almacen]:
        return False, 'La ubicación seleccionada no pertenece al almacén destino.'
    return True, ''
