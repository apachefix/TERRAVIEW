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


# Solo Estanque SBH. Las otras recepciones y transferencias conservan su catálogo.
# Las tres adiciones provienen del maestro productivo confirmado por Operaciones.
DESTINOS_ESTANQUE_SBH = {
    **ALMACENES_DESTINO_RECEPCION_SBH,
    'CISTERNA': [*ALMACENES_DESTINO_RECEPCION_SBH['CISTERNA'], 'CISTER63'],
    'NIDAL': ['NIDAL_E2', 'NIDAL_E3'],
}


class CatalogoDestinoNoDisponible(Exception):
    pass


def destinos_activos_estanque_sbh(almacen, patente=''):
    from .sap_di_api import consultar_destinos_activos_sbh

    codigos = DESTINOS_ESTANQUE_SBH.get(almacen, ())
    if not codigos:
        return {}
    try:
        filas = consultar_destinos_activos_sbh(codigos)
    except Exception as exc:
        raise CatalogoDestinoNoDisponible(
            'No se pudo verificar el destino en SAP. Vuelva a consultar el almacén.'
        ) from exc

    opciones = {}
    for fila in filas:
        codigo = fila['WhsCode']
        if codigo not in codigos or fila['Inactive'] != 'N':
            continue
        nombre = str(fila.get('WhsName') or '').strip()
        if almacen == 'CISTERNA' and patente:
            # La pertenencia al grupo procede siempre del código autorizado.
            # En C/D la patente se coteja con el identificador completo de la cisterna.
            if ''.join(nombre.upper().split()) != 'CISTERNA' + ''.join(patente.upper().split()):
                continue
        opciones[codigo] = f'{codigo} · {nombre}' if nombre else codigo
    return opciones


def validar_destino_estanque_sbh(almacen, codigo, patente=''):
    if codigo not in DESTINOS_ESTANQUE_SBH.get(almacen, ()):
        return False, 'El estanque seleccionado no pertenece al almacén destino.'
    if codigo not in destinos_activos_estanque_sbh(almacen, patente):
        return False, 'El destino ya no está disponible en SAP para este almacén. Seleccione uno vigente.'
    return True, ''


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
    if almacen == 'NIDAL' or almacen in ALMACENES_DESTINO_RECEPCION_OPERACIONAL:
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
