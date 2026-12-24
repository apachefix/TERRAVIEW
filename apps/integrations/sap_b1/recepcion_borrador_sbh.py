"""Cierre de Trasvasije y Patio LF mediante actualización del Draft existente."""
from decimal import Decimal

from requests import HTTPError

from apps.home.models import OPERACION_PLANTA_LOG
from apps.home.services.saldo_peso_guia import linea_guardada
from . import recepcion_valorizacion as comercial
from apps.home.services import sbh_transporte
from . import sap_recepcion as sap
from .document_destination import validate_citation_destination
from .sap_config import SapConfigError
from .service_layer_probe import SapServiceLayerProbeError


def sal_confirmado(citacion, *, opcional=False):
    metadata, dato = sap._ticket_salida_metadata(citacion)
    if opcional and not dato:
        return None
    peso = sap._as_decimal((metadata or {}).get('peso_neto'))
    if (not dato or not metadata or not metadata.get('folio') or peso is None or not peso.is_finite() or peso <= 0
            or str(metadata.get('citacion_id') or citacion.id) != str(citacion.id)
            or str(metadata.get('tipo_ticket') or 'SAL').upper() != 'SAL'
            or metadata.get('paso_operacion', sap.PASO_PESAJE_SALIDA) != sap.PASO_PESAJE_SALIDA
            or metadata.get('confirmado_por_operador', True) is not True
            or (dato.DO_NPESO and sap._as_decimal(dato.DO_NPESO) != peso)
            or not OPERACION_PLANTA_LOG.objects.filter(
                CI_NID=citacion, EP_NID_id=citacion.EP_NID_id,
                OPL_CPASO=sap.PASO_PESAJE_SALIDA,
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO).exists()):
        raise ValueError('Debe completar Pesaje Salida con un ticket SAL confirmado y positivo.')
    folio = sap.validar_folio_sal(metadata['folio'])
    return {'dato_id': dato.pk, 'folio': folio, 'peso_kg': format(peso.normalize(), 'f'),
            'archivo': str(metadata.get('nombre_archivo_pdf') or ''),
            'fecha_ticket': str(metadata.get('fecha_hora_ticket') or ''),
            'fecha_confirmacion': str(metadata.get('fecha_confirmacion') or '')}


def referencia(citacion, draft):
    detalle = sap._latest_detail(citacion)
    destino = sap._validar_destino_borrador_sbh(detalle)
    item = sap._clean_text(getattr(detalle, 'CDO_CCODIGO_SAP', ''))
    pedido = sap._resolve_doc_entry(citacion, detalle)
    docentry = sap._clean_int(draft.get('docentry'))
    lineas = (draft.get('request_json') or {}).get('DocumentLines') or []
    if not draft.get('sent') or not docentry or len(lineas) != 1 or not item or not pedido:
        raise ValueError('Falta el borrador confirmado o su referencia al pedido SAP.')
    origen = lineas[0]
    base_line = sap._clean_int(origen.get('BaseLine'))
    linea = linea_guardada(citacion, pedido, item)
    if (base_line is None or base_line < 0 or origen.get('ItemCode') != item
            or sap._clean_int(origen.get('BaseEntry')) != pedido
            or sap._clean_int(origen.get('BaseType')) != 22
            or (linea is not None and linea != base_line)
            or (origen.get('WarehouseCode') and origen['WarehouseCode'] != destino)):
        raise ValueError('El borrador registrado no coincide con el pedido, línea, artículo o destino de planificación.')
    return docentry, {'LineNum': 0, 'BaseType': 22, 'BaseEntry': pedido,
                      'BaseLine': base_line, 'ItemCode': item, 'WarehouseCode': destino}


class ConciliacionDestinoDescarga(ValueError):
    """La descarga requiere conciliar el destino con su borrador existente."""


def verificar_destino_descarga(citacion, destino):
    """Comprueba por lectura la bodega del Draft antes de preparar o iniciar descarga."""
    draft = sap.get_goods_receipt_draft_guide_status(citacion)
    docentry = sap._clean_int(draft.get('docentry'))
    if not draft.get('sent') or not docentry:
        raise ConciliacionDestinoDescarga('Debe conciliar el borrador SAP de recepción antes de avanzar a descarga.')
    client = None
    try:
        validate_citation_destination(citacion)
        lineas = (draft.get('request_json') or {}).get('DocumentLines') or []
        if len(lineas) == 1:
            bodega_registrada = sap._clean_text(lineas[0].get('WarehouseCode'))
            if bodega_registrada and bodega_registrada != destino:
                raise ValueError(f'El destino confirmado es {destino} y la bodega registrada es {bodega_registrada}.')
        docentry, identidad = referencia(citacion, draft)
        if identidad['WarehouseCode'] != destino:
            raise ValueError('El destino confirmado cambió durante la preparación de la descarga.')
        client = sap.SapServiceLayerClient(sap.load_config(citacion.EP_NID_id))
        client.login()
        documento = client.get_json(f'Drafts({docentry})', 'Verificación de bodega SAP antes de descarga')
        lineas = documento.get('DocumentLines') or []
        if (sap._clean_int(documento.get('DocEntry')) != docentry
                or documento.get('DocumentStatus') != 'bost_Open'
                or str(documento.get('DocObjectCode', '20')) not in {'20', 'oPurchaseDeliveryNotes'}
                or len(lineas) != 1):
            raise ValueError('SAP no devolvió el borrador de recepción abierto esperado.')
        linea = lineas[0]
        bodega_sap = sap._clean_text(linea.get('WarehouseCode'))
        if bodega_sap != destino:
            raise ValueError(f'El destino confirmado es {destino} y la bodega SAP es {bodega_sap or "sin informar"}.')
        if (any(sap._clean_int(linea.get(campo)) != identidad[campo]
                for campo in ('LineNum', 'BaseType', 'BaseEntry', 'BaseLine'))
                or sap._clean_text(linea.get('ItemCode')) != identidad['ItemCode']):
            raise ValueError('La línea del borrador SAP no corresponde al pedido y artículo de la citación.')
        return docentry
    except (ValueError, KeyError, TypeError, HTTPError, SapServiceLayerProbeError, SapConfigError) as exc:
        mensaje = sap._sap_error_short_message(_error(exc))
        raise ConciliacionDestinoDescarga(f'Concilie el borrador SAP #{docentry} antes de avanzar a descarga. {mensaje}') from exc
    finally:
        if client:
            client.logout()


def vigencia(citacion, draft, respuesta):
    try:
        docentry, identidad = referencia(citacion, draft)
        sal = sal_confirmado(citacion)
        lineas = (respuesta.get('documento') or {}).get('DocumentLines') or []
        return (respuesta.get('sal_confirmado') == sal
                and len(lineas) == 1 and lineas[0].get('U_NXTicket') == sal['folio']
                and respuesta.get('docentry_verificado') == docentry
                and respuesta.get('identidad_verificada') == identidad)
    except (ValueError, TypeError, KeyError):
        return False


def diferencias(documento, docentry, esperado, *, cantidad=True):
    if (sap._clean_int(documento.get('DocEntry')) != docentry
            or documento.get('DocumentStatus') != 'bost_Open'
            or str(documento.get('DocObjectCode', '20')) not in {'20', 'oPurchaseDeliveryNotes'}):
        return ['El documento SAP no corresponde al borrador de recepción abierto.']
    errores = comercial.diferencias(documento, esperado, cantidad=cantidad, neto=cantidad)
    if cantidad and 'lotes' in esperado and len(documento.get('DocumentLines') or []) == 1:
        lotes = documento['DocumentLines'][0].get('BatchNumbers') or []
        if lotes_por_codigo(lotes) != esperado['lotes']:
            errores.append('Los lotes del borrador no coinciden con las cantidades verificadas.')
    if cantidad and 'folio_sal' in esperado:
        lineas = documento.get('DocumentLines') or []
        if len(lineas) != 1 or lineas[0].get('U_NXTicket') != esperado['folio_sal']:
            errores.append('El ticket SAL del borrador no coincide.')
        errores.extend(sbh_transporte.diferencias(documento, esperado['transporte']))
    return errores


def lotes_por_codigo(lotes):
    cantidades = {}
    for lote in lotes:
        codigo = sap._clean_text(lote.get('BatchNumber'))
        cantidad = comercial.numero(lote.get('Quantity'), 'cantidad lote')
        if not codigo or cantidad <= 0 or codigo in cantidades:
            raise ValueError('El borrador contiene una asignación de lotes inválida.')
        cantidades[codigo] = cantidad
    return cantidades


def preparar(citacion, client):
    draft = sap.get_goods_receipt_draft_guide_status(citacion)
    sal = sal_confirmado(citacion)
    docentry, identidad = referencia(citacion, draft)
    documento = client.get_json(f'Drafts({docentry})', 'Lectura del borrador de recepción')
    pedido = client.get_json(f'PurchaseOrders({identidad["BaseEntry"]})', 'Línea del pedido de recepción')
    if pedido.get('DocEntry') is not None and sap._clean_int(pedido['DocEntry']) != identidad['BaseEntry']:
        raise ValueError('SAP devolvió otro pedido de compra.')
    linea, motivo = sap.find_matching_purchase_order_line(pedido, {
        'line_num': identidad['BaseLine'], 'item_code': identidad['ItemCode'],
    })
    if linea is None:
        raise ValueError(motivo)
    unidad = linea.get('UoMCode') or linea.get('MeasureUnit')
    unidad_original = draft['request_json']['DocumentLines'][0].get('UoMCode')
    if unidad_original and unidad_original != unidad:
        raise ValueError('La unidad del pedido SAP cambió respecto del borrador registrado.')
    cantidad, factor = sap.convertir_peso_guia_kg_a_unidad_linea_sap(sal['peso_kg'], unidad)
    saldo = sap._line_open_quantity(linea)
    if cantidad is None or saldo is None or not saldo.is_finite() or saldo < 0:
        raise ValueError('No se pudo verificar la unidad o el saldo de la línea del pedido SAP.')
    esperado = comercial.condiciones(pedido, linea, cantidad, citacion.EP_NID_id)
    esperado['referencias'] = identidad
    errores = diferencias(documento, docentry, esperado, cantidad=False)
    if errores:
        raise ValueError('El borrador SAP cambió: ' + '. '.join(errores))
    # Conserva la asignación de lotes existente. Si SAP ya tiene lotes manuales,
    # deben corresponder al peso real antes de dar por verificado el borrador.
    lotes = documento['DocumentLines'][0].get('BatchNumbers') or []
    cantidades_lotes = lotes_por_codigo(lotes)
    numero_exceso = max(Decimal(0), cantidad - saldo)
    aviso = (f'El peso de romana excede el saldo abierto del pedido en {numero_exceso / factor:f} kg '
             f'({numero_exceso:f} {unidad}). SAP decidirá si acepta la actualización.' if numero_exceso else '')
    payload = {'DocumentLines': [{**identidad, **comercial.campos_linea(esperado),
                                  'Quantity': sap._json_safe(cantidad)}]}
    sap.incluir_ticket_sal(payload['DocumentLines'][0], sal['folio'])
    esperado['folio_sal'] = sal['folio']
    recorte = sbh_transporte.completar_cabecera(citacion, payload)
    sbh_transporte.verificar_compatibilidad(documento, payload)
    esperado['transporte'] = {k: payload[k] for k in sbh_transporte.CAMPOS_SAP if k in payload}
    modo_lote = sap.MODO_LOTE_MANUAL_SAP
    lote_automatico = ''
    if sap._enviar_lote_en_update_draft_recepcion(citacion):
        from apps.home.services import apertura_lote
        if not apertura_lote.aplica(citacion) or apertura_lote.requisito(citacion) is not True:
            modo_lote = sap.MODO_LOTE_AUTOMATICO_TERRAVIEW
            lote_guardado = sap.obtener_lote_recepcion_sap(citacion)
            if not lotes or (lote_guardado and list(cantidades_lotes) == [lote_guardado]):
                lote_automatico = (lote_guardado or sap.generar_lote_recepcion_sap(
                    identidad['ItemCode'], empresa_id=citacion.EP_NID_id))
                if not lote_automatico:
                    raise ValueError('No se pudo obtener el lote SAP para el borrador.')
                if not lotes or cantidades_lotes[lote_automatico] != cantidad:
                    payload['DocumentLines'][0]['BatchNumbers'] = [
                        {**(lotes[0] if lotes else {}), 'BatchNumber': lote_automatico, 'Quantity': sap._json_safe(cantidad),
                         'BaseLineNumber': 0, 'ItemCode': identidad['ItemCode']}]
                cantidades_lotes = {lote_automatico: cantidad}
    if cantidades_lotes and sum(cantidades_lotes.values()) != cantidad:
        raise ValueError('Los lotes asignados en SAP no suman el peso de romana. Revise el mismo borrador en SAP.')
    esperado['lotes'] = cantidades_lotes
    if recorte:
        aviso = ' '.join(filter(None, (aviso, sbh_transporte.aviso_recorte({'borrador_recorte_transporte': recorte}))))
    fuente = {'draft_docentry': docentry, 'draft_docnum': draft.get('docnum'), 'item_code': identidad['ItemCode'],
              'warehouse_code': identidad['WarehouseCode'], 'peso_salida_kg': sap._json_safe(Decimal(sal['peso_kg'])),
              'cantidad_sap': sap._json_safe(cantidad), 'unidad_sap': unidad, 'endpoint': f'/Drafts({docentry})',
              'modo_lote': modo_lote, 'lote': lote_automatico, 'lote_enviado': bool(lote_automatico), 'aviso_saldo': aviso,
              'remaining_open_quantity': sap._json_safe(saldo)}
    return {'payload': payload, 'source_data': fuente, 'warnings': [aviso] if aviso else [], 'errors': [],
            'draft_status': draft, 'sal': sal, 'esperado': esperado, 'documento': documento}


def _error(exc):
    if isinstance(exc, HTTPError):
        datos = sap._extract_sap_error(exc)
        datos['error'] = sap._sap_error_message(datos) or str(exc)
        return datos
    return {'error': str(exc)}


def preview(citacion):
    client = None
    try:
        client = sap.SapServiceLayerClient(sap.load_config(citacion.EP_NID_id))
        client.login()
        resultado = preparar(citacion, client)
        return {k: v for k, v in resultado.items() if k not in {'documento', 'esperado', 'sal'}} | {
            'status': sap.get_goods_receipt_draft_update_status(citacion)}
    except (ValueError, HTTPError, SapServiceLayerProbeError, KeyError, TypeError) as exc:
        return {'payload': {}, 'source_data': {}, 'warnings': [], 'errors': [sap._sap_error_short_message(_error(exc))]}
    finally:
        if client:
            client.logout()


def actualizar(citacion, user):
    """Siempre lee el mismo documento antes de un PATCH, incluso tras una respuesta perdida."""
    client = None
    preparacion = {}
    documento = {}
    status_code = None
    error = {}
    try:
        client = sap.SapServiceLayerClient(sap.load_config(citacion.EP_NID_id, for_write=True))
        client.login()
        preparacion = preparar(citacion, client)
        fuente = preparacion['source_data']
        docentry = fuente['draft_docentry']
        esperado = preparacion['esperado']
        documento = preparacion['documento']
        if fuente['lote_enviado']:
            sap._guardar_lote_recepcion(citacion, user, fuente['lote'])
        if diferencias(documento, docentry, esperado):
            try:
                respuesta = client.patch_draft(docentry, preparacion['payload'], replace_collections=False)
                status_code = respuesta.get('status_code')
            except HTTPError as exc:
                datos = _error(exc)
                if 400 <= (datos.get('status_code') or 0) < 500:
                    raise
                error = datos
            except SapServiceLayerProbeError as exc:
                error = _error(exc)
            # Una lectura confirma igualmente un PATCH con respuesta perdida.
            documento = client.get_json(f'Drafts({docentry})', 'Verificación del peso SAL en el borrador')
            errores = diferencias(documento, docentry, esperado)
            if errores:
                raise ValueError('No se pudo verificar la actualización SAP. ' + '. '.join(errores))
        if sal_confirmado(citacion) != preparacion['sal']:
            raise ValueError('El ticket SAL cambió durante la actualización. Debe actualizar el borrador otra vez.')
        verificacion = {'sal_confirmado': preparacion['sal'], 'docentry_verificado': docentry,
                        'identidad_verificada': esperado['referencias'], 'documento': documento,
                        'aviso_saldo': fuente['aviso_saldo']}
        if error:
            verificacion['respuesta_conciliada'] = error
        error = {}
    except (ValueError, HTTPError, SapServiceLayerProbeError, KeyError, TypeError) as exc:
        error = {**error, **_error(exc)}
        verificacion = {}
    finally:
        if client:
            client.logout()

    fuente = preparacion.get('source_data', {})
    draft = preparacion.get('draft_status') or sap.get_goods_receipt_draft_guide_status(citacion)
    aviso = fuente.get('aviso_saldo', '')
    if error and aviso:
        error['aviso_saldo'] = aviso
    sap._registrar_log_update_sap_recepcion(
        citacion, user, success=not error, payload=preparacion.get('payload', {}),
        response=verificacion, status_code=status_code or error.get('status_code'), sap_error=error,
        docentry=draft.get('docentry'), docnum=draft.get('docnum'), item_code=draft.get('item_code', ''),
        peso_salida_kg=fuente.get('peso_salida_kg'), cantidad_sap=fuente.get('cantidad_sap'),
        unidad_sap=fuente.get('unidad_sap', ''), modo_lote=fuente.get('modo_lote', sap.MODO_LOTE_MANUAL_SAP),
        lote=fuente.get('lote', ''), lote_enviado=fuente.get('lote_enviado', False))
    mensaje = sap._sap_error_short_message(error) if error else 'Borrador SAP abierto, actualizado y verificado con el último SAL.'
    return {'success': not error, 'message': ' '.join(filter(None, [mensaje, aviso])), 'aviso_saldo': aviso,
            'sap_error': error, 'status': sap.get_goods_receipt_draft_update_status(citacion),
            'request_json': preparacion.get('payload', {}), 'response': verificacion}
