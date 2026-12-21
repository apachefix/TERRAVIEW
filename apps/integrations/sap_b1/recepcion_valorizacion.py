"""Condiciones comerciales de una recepción parcial basada en pedido."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def numero(valor, campo):
    try:
        resultado = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f'Falta un valor SAP válido para {campo}.') from exc
    if not resultado.is_finite():
        raise ValueError(f'Valor SAP no finito para {campo}.')
    return resultado


def configuracion_moneda(moneda, empresa_id):
    from apps.home.sap_di_api import _rows
    try:
        filas = _rows('''
            SELECT A."MainCurncy" AS "moneda_local",
                   CASE WHEN C."Decimals" = -1 THEN A."SumDec" ELSE C."Decimals" END AS "decimales"
            FROM OADM A CROSS JOIN OCRN C WHERE C."CurrCode" = ?
        ''', [moneda], empresa_id=empresa_id)
    except Exception as exc:
        raise ValueError(f'No se pudo consultar la precisión SAP de la moneda {moneda}.') from exc
    if len(filas) != 1:
        raise ValueError(f'No se pudo verificar la precisión SAP de la moneda {moneda}.')
    return filas[0]


def condiciones(pedido, linea, cantidad, empresa_id=2):
    moneda = str(linea.get('Currency') or pedido.get('DocCurrency') or '').strip()
    documento = str(pedido.get('DocCurrency') or '').strip()
    if not moneda or not documento or moneda != documento:
        raise ValueError('Falta moneda del pedido o existe una conversión de moneda sin definir.')
    precio = numero(linea.get('UnitPrice'), 'UnitPrice del pedido')
    descuento = numero(linea.get('DiscountPercent', 0), 'DiscountPercent del pedido')
    cantidad = numero(cantidad, 'Quantity de recepción')
    factor = numero(linea.get('UnitsOfMeasurment'), 'UnitsOfMeasurment del pedido')
    unidad = str(linea.get('UoMCode') or '').strip()
    if precio < 0 or descuento > 100 or cantidad <= 0 or factor <= 0 or not unidad:
        raise ValueError('Precio, descuento, cantidad o unidad comercial del pedido inválidos.')
    config = configuracion_moneda(moneda, empresa_id)
    try:
        decimales = int(config.get('decimales'))
    except (TypeError, ValueError) as exc:
        raise ValueError(f'Falta la precisión SAP de la moneda {moneda}.') from exc
    if not 0 <= decimales <= 6 or not config.get('moneda_local'):
        raise ValueError(f'Precisión o moneda local SAP inválida para {moneda}.')
    quantum = Decimal(1).scaleb(-decimales)
    # UnitPrice ya corresponde a la unidad de la línea. Price puede contener
    # descuento aplicado y no se utiliza para volver a calcular el descuento.
    neto = (cantidad * precio * (1 - descuento / 100)).quantize(quantum, rounding=ROUND_HALF_UP)
    return {
        'cantidad': str(cantidad), 'precio': str(precio), 'descuento': str(descuento),
        'descuento_documento': str(numero(pedido.get('DiscountPercent', 0), 'descuento del documento')),
        'moneda': moneda, 'unidad': unidad, 'factor': str(factor),
        'uom_entry': linea.get('UoMEntry'), 'decimales': decimales, 'neto': str(neto),
        'campo_neto': 'LineTotal' if moneda == config['moneda_local'] else 'RowTotalFC',
    }


def campos_linea(esperado):
    campos = {
        'UnitPrice': float(esperado['precio']),
        'DiscountPercent': float(esperado['descuento']),
        'Currency': esperado['moneda'], 'UoMCode': esperado['unidad'],
        'UnitsOfMeasurment': float(esperado['factor']),
    }
    if esperado['uom_entry'] is not None:
        campos['UoMEntry'] = esperado['uom_entry']
    return campos


def diferencias(documento, esperado, *, neto=True, cantidad=True):
    lineas = documento.get('DocumentLines') or []
    if len(lineas) != 1:
        return ['Se esperaba una línea comercial de recepción.']
    linea = lineas[0]
    errores = []
    for campo, valor in esperado.get('referencias', {}).items():
        if linea.get(campo) != valor:
            errores.append(f'{campo}: esperado {valor}, recibido {linea.get(campo)}')
    comparaciones = [('UnitPrice', 'precio'), ('DiscountPercent', 'descuento'),
                     ('UnitsOfMeasurment', 'factor')]
    if cantidad:
        comparaciones.append(('Quantity', 'cantidad'))
    for campo, clave in comparaciones:
        try:
            coincide = numero(linea.get(campo), campo) == numero(esperado[clave], clave)
        except ValueError:
            coincide = False
        if not coincide:
            errores.append(f'{campo}: esperado {esperado[clave]}, recibido {linea.get(campo)}')
    for campo, recibido in (
        ('DocCurrency', documento.get('DocCurrency')),
        ('Currency', linea.get('Currency')),
    ):
        if recibido != esperado['moneda']:
            errores.append(f'{campo}: esperado {esperado["moneda"]}, recibido {recibido}')
    unidad = linea.get('UoMCode') or linea.get('MeasureUnit')
    if unidad != esperado['unidad'] or (esperado['uom_entry'] is not None and linea.get('UoMEntry') != esperado['uom_entry']):
        errores.append(f'Unidad: esperada {esperado["unidad"]}/{esperado["uom_entry"]}, recibida {unidad}/{linea.get("UoMEntry")}')
    if numero(documento.get('DiscountPercent', 0), 'descuento documento') != numero(esperado['descuento_documento'], 'descuento autorizado'):
        errores.append(f'Descuento documento: esperado {esperado["descuento_documento"]}, recibido {documento.get("DiscountPercent")}')
    if neto:
        campo = esperado['campo_neto']
        try:
            recibido = numero(linea.get(campo), campo).quantize(
                Decimal(1).scaleb(-esperado['decimales']), rounding=ROUND_HALF_UP)
        except ValueError:
            recibido = None
        if recibido != Decimal(esperado['neto']):
            errores.append(f'{campo} ({esperado["moneda"]}): esperado {esperado["neto"]}, recibido {linea.get(campo)}')
    return errores
