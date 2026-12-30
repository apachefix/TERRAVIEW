"""Saldo vigente de la línea de compra asociada a una recepción."""
import json
import logging
import unicodedata
from decimal import Decimal, InvalidOperation

from apps.home import sap_di_api
from apps.integrations.sap_b1 import sap_recepcion as sap

logger = logging.getLogger(__name__)
CAMPO_LINEA_PEDIDO = 'PLAN_LINEA_PEDIDO_SAP'


class SaldoGuiaError(ValueError):
    def __init__(self, mensaje, datos):
        super().__init__(mensaje)
        self.datos = datos


def factor_kg(unidad):
    unidad = unicodedata.normalize('NFKD', str(unidad or '').upper())
    unidad = ''.join(c for c in unidad if c.isascii() and c.isalpha())
    if unidad in {'MT', 'TM', 'TON', 'TONELADAS', 'TONELADA', 'TONELADASMETRICAS', 'TONELADAMETRICA'}:
        return Decimal(1000)
    if unidad in {'KG', 'KGM', 'KGS', 'KILOGRAMO', 'KILOGRAMOS'}:
        return Decimal(1)
    raise ValueError('No se conoce la unidad de peso de la línea SAP.')


def linea_guardada(citacion, docentry, item):
    """La referencia de planificación tiene prioridad; nunca usar cantidades para elegir línea."""
    from apps.home.services.contenedor_estanque import PENDIENTE, estado_actual
    estado = estado_actual(citacion)
    if estado == PENDIENTE:
        raise ValueError('Falta confirmar el contenedor de la guía y la línea del pedido SAP.')
    raw = sap._dato_valor(citacion, CAMPO_LINEA_PEDIDO)
    if estado and not raw:
        raise ValueError('Falta la referencia de la línea SAP confirmada.')
    if raw:
        data = json.loads(raw)
        if str(data['docentry']) != str(docentry) or str(data['item_code']) != item:
            raise ValueError('La línea SAP guardada no corresponde al pedido y producto actuales.')
        return int(data['line_num'])
    return None


def identidad(citacion):
    from apps.home import views
    detalle = sap._latest_detail(citacion)
    docentry = sap._resolve_doc_entry(citacion, detalle)
    item = str(getattr(detalle, 'CDO_CCODIGO_SAP', '') or '').strip()
    pedido = str(getattr(detalle, 'CDO_CPEDIDO_SAP', '') or '').strip()
    comentario = views.obtener_comentario_json_citacion(citacion) if getattr(citacion, 'CI_CCOMENTARIO', None) else {}
    comentario = comentario or {}
    operacion = None
    if views.es_recepcion_new_jersey_p1(citacion):
        from apps.home.sap_recepcion_new_jersey import _operacion
        operacion = _operacion(citacion)
        if operacion:
            docentry = docentry or sap._clean_int(operacion.ONJ_CBASE_ENTRY)
            item = item or str(operacion.ONJ_CITEM_CODE or '').strip()
            pedido = pedido or str(operacion.ONJ_CPURCHASE_ORDER or '').strip()
    if detalle is None:
        docentry = docentry or sap._clean_int(comentario.get('docentry') or comentario.get('sap_opor_id'))
        item = item or str(comentario.get('codigo') or '').strip()
        pedido = pedido or str(comentario.get('pedido') or '').strip()
    referencia_bruta = (getattr(detalle, 'CDO_CDOCENTRY', '') or getattr(detalle, 'CDO_CSAP_OPOR_ID', '')
                        or comentario.get('docentry') or comentario.get('sap_opor_id'))
    if not docentry and not pedido and not referencia_bruta:
        return None
    if not docentry or not item:
        raise ValueError('Falta identificar el pedido y producto SAP vinculados a la citación.')
    linea = linea_guardada(citacion, docentry, item)
    if (linea is None and str(comentario.get('docentry') or comentario.get('sap_opor_id')) == str(docentry)
            and str(comentario.get('codigo') or '') == item
            and comentario.get('line_num') not in (None, '')):
        linea = int(comentario['line_num'])
    if operacion:
        if ((operacion.ONJ_CBASE_ENTRY and str(operacion.ONJ_CBASE_ENTRY) != str(docentry))
                or (operacion.ONJ_CITEM_CODE and operacion.ONJ_CITEM_CODE != item)):
            raise ValueError('La línea New Jersey no coincide con el pedido vinculado.')
        if operacion.ONJ_CBASE_LINE not in (None, ''):
            base_line = int(operacion.ONJ_CBASE_LINE)
            if linea is not None and linea != base_line:
                raise ValueError('La línea New Jersey no coincide con la línea vinculada.')
            linea = base_line
    if linea is None and views.es_recepcion_prosesa_contenedor_piso_1(citacion):
        valor, _ = views.resolver_base_line_prosesa_piso_1(citacion)
        if valor not in (None, ''):
            linea = int(valor)
    # Un borrador ya confirmado acredita la línea original en históricos.
    estado = sap.get_goods_receipt_draft_guide_status(citacion)
    if estado.get('sent'):
        lineas = (estado.get('request_json') or {}).get('DocumentLines') or []
        if len(lineas) == 1:
            base = lineas[0]
            if base.get('BaseLine') is not None:
                if str(base.get('BaseEntry')) != str(docentry) or base.get('ItemCode') != item:
                    raise ValueError('El borrador confirmado corresponde a otro pedido o producto.')
                linea_borrador = int(base['BaseLine'])
                if linea is not None and linea != linea_borrador:
                    raise ValueError('El borrador confirmado corresponde a otra línea del pedido.')
                linea = linea_borrador
    return {'docentry': docentry, 'pedido': pedido, 'item_code': item, 'line_num': linea}


def consultar(citacion):
    from apps.home import views
    tipo = str(getattr(citacion, 'CI_CTIPO', '') or
               getattr(getattr(citacion, 'PL_NID', None), 'PL_CTIPOCUPO', '')).strip().upper()
    # Transferencias y etapas de retiro no utilizan PurchaseOrders.
    if (tipo != 'RECEPCION' or views.es_flujo_recepcion_transferencia_sbh(citacion)
            or views.es_recepcion_prosesa_piso_2(citacion)
            or views.codigo_secuencia_citacion(citacion) in {
                views.SECUENCIA_RECEPCION_NEW_JERSEY_P2, views.SECUENCIA_RECEPCION_NEW_JERSEY_P3,
            }):
        return {'aplica': False}
    # Solo las recepciones contra pedido de la empresa 2 delegan la sobreentrega a SAP.
    exceso_informativo = (
        views.es_flujo_recepcion_estanque_sbh(citacion)
        or sap.es_recepcion_borrador_sbh(citacion)
        or views.es_recepcion_prosesa_contenedor_piso_1(citacion)
        or views.es_recepcion_new_jersey_p1(citacion)
        or views.es_recepcion_prosesa_descarga_camion(citacion)
    )
    datos = {'aplica': True, 'verificado': False, 'exceso_informativo': exceso_informativo}
    try:
        referencia = identidad(citacion)
        if referencia is None:
            return {'aplica': False}
        datos.update(referencia)
        linea = sap_di_api.consultar_saldo_linea_pedido_sap(
            referencia['docentry'], referencia['item_code'], referencia['line_num'],
            empresa_id=citacion.EP_NID_id,
        )
        if (str(linea['DocEntry']) != str(referencia['docentry']) or linea['ItemCode'] != referencia['item_code']
                or (referencia['line_num'] is not None and int(linea['LineNum']) != referencia['line_num'])):
            raise ValueError('SAP devolvió otra línea de pedido.')
        unidad = str(linea.get('unitMsr') or '').strip()
        factor = factor_kg(unidad)
        saldo = Decimal(str(linea['OpenQty']))
        if not saldo.is_finite() or saldo < 0:
            raise ValueError('SAP devolvió un saldo abierto inválido.')
        if (str(linea.get('DocStatus') or '').upper() != 'O'
                or str(linea.get('LineStatus') or '').upper() != 'O'):
            datos['pedido_cerrado'] = True
            saldo = Decimal(0)
        datos.update(verificado=True, line_num=int(linea['LineNum']),
                     saldo=format(saldo, 'f'), unidad=unidad, saldo_kg=format(saldo * factor, 'f'))
    except (ValueError, KeyError, TypeError, InvalidOperation) as exc:
        datos['mensaje'] = f'No se pudo verificar el saldo del pedido SAP. {exc}'
    except Exception:
        logger.exception('Consulta de saldo de guía SAP fallida, citacion=%s', citacion.pk)
        datos['mensaje'] = 'No se pudo verificar el saldo del pedido SAP. Intente nuevamente.'
    return datos


def formato(valor, minimo=2):
    entero, _, decimales = format(valor, 'f').partition('.')
    decimales = decimales.rstrip('0').ljust(minimo, '0')
    return entero + (',' + decimales if decimales else '')


def evaluar(datos, peso, unidad):
    if not datos.get('aplica'):
        return ''
    if not datos.get('verificado'):
        return datos['mensaje']
    try:
        peso_kg = Decimal(str(peso).replace(',', '.')) * factor_kg(unidad)
        if not peso_kg.is_finite() or peso_kg <= 0:
            raise ValueError
    except (InvalidOperation, ValueError, TypeError):
        return 'Ingrese un peso informado de guía válido y mayor a cero.'
    if datos.get('pedido_cerrado'):
        return 'El pedido o su línea SAP se encuentra cerrado.'
    saldo_kg = Decimal(datos['saldo_kg'])
    if peso_kg <= saldo_kg:
        return ''
    diferencia = peso_kg - saldo_kg
    mensaje = (f'El peso informado de guía ({formato(peso_kg / 1000)} MT) supera el saldo disponible '
               f'del pedido SAP ({formato(saldo_kg / 1000)} MT) en '
               f'{formato(diferencia / 1000)} MT ({formato(diferencia, 0)} kg)')
    if datos.get('exceso_informativo'):
        datos['aviso_saldo'] = mensaje + '. SAP decide si acepta el ingreso.'
        return ''
    return mensaje


def guardar_identidad(citacion, usuario, docentry, item, linea):
    from apps.home import views
    valor = json.dumps({'docentry': str(docentry), 'item_code': item, 'line_num': int(linea)})
    if sap._dato_valor(citacion, CAMPO_LINEA_PEDIDO) == valor:
        return
    views.guardar_dato_operacion_codigo(
        citacion, CAMPO_LINEA_PEDIDO,
        valor,
        usuario, etiqueta='Línea de pedido SAP vinculada',
    )


def validar(citacion, usuario, peso, unidad, *, guardar_linea=True):
    from apps.home import views
    datos = consultar(citacion)
    mensaje = evaluar(datos, peso, unidad)
    if mensaje:
        views.registrar_log_camion_no_planificado(
            usuario, citacion.EP_NID, 'BLOQUEO_SALDO_GUIA',
            json.dumps({**datos, 'citacion': citacion.pk, 'peso_informado': str(peso),
                        'unidad_peso': unidad, 'motivo': mensaje}, ensure_ascii=False),
            citacion.pk, datos.get('docentry', ''),
        )
    elif datos.get('aplica') and guardar_linea:
        guardar_identidad(citacion, usuario, datos['docentry'], datos['item_code'], datos['line_num'])
    return datos, mensaje
