"""Regla SBH de la búsqueda formateada 287. Independiente de New Jersey."""
from decimal import Decimal
import xml.etree.ElementTree as ET

from django.core.exceptions import ValidationError
from apps.home import sap_di_api

VERSION = 'sbh_fms287_serna_v1'


def campos_sernapesca(client):
    response = client._request('GET', '$metadata', diagnostic_context='Campos Sernapesca de lotes QA')
    response.raise_for_status()
    root = ET.fromstring(response.text)
    tipo = next((node for node in root.iter() if node.tag.endswith('ComplexType') and node.get('Name') == 'BatchNumber'), None)
    propiedades = {p.get('Name'): p.get('Type') for p in tipo} if tipo is not None else {}
    nombres = ('U_ItemSerna', 'U_FolioSerna', 'U_SUI')
    if any(propiedades.get(nombre) != 'Edm.String' for nombre in nombres):
        raise ValidationError('SAP debe exponer U_ItemSerna y U_FolioSerna como texto en BatchNumber.')
    campos = sap_di_api._rows('SELECT "AliasID", "SizeID", "TypeID" FROM CUFD WHERE "TableID" = ? AND "AliasID" IN (?, ?, ?)',
                             ['OBTN', 'ItemSerna', 'FolioSerna', 'SUI'], empresa_id=2)
    longitudes = {'U_' + campo['AliasID']: int(campo['SizeID']) for campo in campos if campo['TypeID'] == 'A'}
    if any(longitudes.get(nombre, 0) <= 0 for nombre in nombres):
        raise ValidationError('CUFD debe confirmar el tipo y largo de los campos Sernapesca del lote.')
    return longitudes


def contexto_documento(documento):
    if not documento or documento.get('DocObjectCode') not in ('oPurchaseDeliveryNotes', '20', 20):
        raise ValidationError('Falta confirmar el documento origen equivalente a $[$35.2.0].')
    # Formulario 41: matriz 35 = filas de documentos; PD = entrada por pedido.
    # Este flujo admite una línea de documento, cuya posición visible es uno.
    lineas = documento.get('DocumentLines') or []
    if len(lineas) != 1:
        raise ValidationError('Falta resolver la posición de origen $[$35.0.0] para varias líneas SAP.')
    linea = lineas[0].get('LineNum')
    if not isinstance(linea, int) or linea < 0:
        raise ValidationError('Falta el número de fila del documento para resolver $[$35.0.0].')
    return {'origen': 'PD', 'posicion_documento': linea + 1,
            'line_num_sap': linea,
            'fuente': 'DocObjectCode=oPurchaseDeliveryNotes; matriz 35 filas de documento (formulario 41)'}


def correlativo(item_code):
    rows = sap_di_api._rows('SELECT "CUENTA" FROM "Add conteo de entradas para lote" WHERE "ItemCode" = ?', [item_code], empresa_id=2)
    if len(rows) > 1:
        raise ValidationError('El contador SAP debe devolver una sola fila por artículo.')
    cuenta = Decimal(str(rows[0]['CUENTA'] or 0)) if rows else Decimal('0')
    if not cuenta.is_finite() or cuenta < 0 or cuenta != cuenta.to_integral_value():
        raise ValidationError('El contador SAP no es un entero válido.')
    return int(cuenta) + 1


def componer(origen, item_code, numero, posicion_documento, posicion_lote):
    if not str(origen or '').strip():
        raise ValidationError('Falta el valor de origen; el tipo de lote requiere un dato confirmado.')
    valores = (numero, posicion_documento, posicion_lote)
    if any(not isinstance(valor, int) or valor <= 0 for valor in valores):
        raise ValidationError('Correlativo y posiciones deben ser enteros positivos.')
    tipo = 'MP' if origen[:2] in {'PD', 'EP', 'TT'} else 'PT'
    # RIGHT(CONCAT('00', valor), 2) aplicado a cada columna por separado.
    sufijo_documento = ('00' + str(posicion_documento))[-2:]
    sufijo_lote = ('00' + str(posicion_lote))[-2:]
    return f'LOTE-{tipo}-{item_code}-{numero}-{sufijo_documento}-{sufijo_lote}'
