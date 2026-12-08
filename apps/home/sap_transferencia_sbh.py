"""Guía HANA read-only y documentos SAP del flujo Transferencia SBH V2.

Solicitud y traslado comparten builder y sender. Se reutilizan las validaciones
HANA de New Jersey/PROSESA sin modificar su contrato ni sus envíos.
"""
from apps.integrations.sap_b1.sap_config import sap_destination
from apps.integrations.sap_b1.document_destination import citation_destination

import json
import logging
import re
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from requests import HTTPError

from apps.integrations.sap_b1.sap_recepcion import get_exit_weight_from_citation, obtener_fecha_sistema_sap
from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerClient, load_config
from . import transferencia_sbh as flujo
from .models import CITACION, DATO_OPERACION, OPERACION_PLANTA_LOG, RESULTADO_CALIDAD_OPERACION
from .sap_di_api import _rows
from .sap_solicitud_new_jersey_p2 import _articulo_y_bodegas

logger = logging.getLogger(__name__)
DOCUMENTOS = {
    'solicitud': ('/InventoryTransferRequests', 'TRANSFERENCIA_SBH_SOLICITUD_TRASLADO_SAP', 'OWTQ'),
    'final': ('/StockTransfers', 'TRANSFERENCIA_SBH_STOCK_TRANSFER_SAP', 'OWTR'),
}
CAMPO_PESO_QA_FINAL = 'TRANSFERENCIA_SBH_PESO_FINAL_QA'
BASE_TYPE_SOLICITUD = 1250000001
# StockTransferLine.BaseType es SAPB1.InvBaseDocTypeEnum en $metadata,
# no Edm.Int32. El código del objeto queda separado para la auditoría.
BASE_TYPE_SOLICITUD_SL = 'InventoryTransferRequest'
MENSAJE_SIN_SOLICITUD_BASE = 'No existe una Solicitud de Traslado SAP confirmada para utilizar como documento base.'

MENSAJE_INCIERTO = ('El resultado de la integración con SAP no pudo confirmarse. '
                    'No vuelva a enviar la solicitud. Contacte inmediatamente a TI para realizar la conciliación en SAP.')
MENSAJE_QA_DESHABILITADO = ('La integración SAP requiere intervención de TI. '
                           'La operación no puede continuar.')


def preview_habilitado():
    from .views import preview_recepcion_estanque_sbh_habilitado
    return preview_recepcion_estanque_sbh_habilitado()


def _transaccion_abierta():
    from django.db import connection
    return connection.in_atomic_block


def detalle_sap_seguro(value):
    """Solo mensaje funcional, nunca respuesta completa, URL o credenciales."""
    text = str(value or '').strip()
    if (not text or any(x in text.lower() for x in ('traceback', '<html'))
            or re.search(r'\b(?:SELECT\s+.+\s+FROM|UPDATE\s+\w+\s+SET|INSERT\s+INTO)\b', text, flags=re.I)):
        return ''
    if re.search(r'\b(password|passwd|pwd|token|cookie|session(?:id)?|b1session|routeid|api[_ -]?key|authorization)\b', text, flags=re.I):
        return 'Detalle reservado. Contacte a TI.'
    text = re.sub(r'https?://\S+', '[URL omitida]', text, flags=re.I)
    return ' '.join(text.split())[:500]


def _docentry_valido(value):
    return not isinstance(value, bool) and str(value or '').isdigit() and int(value) > 0


def resumen_peso_final(citacion):
    """Peso del ticket congelado y eventual ajuste QA, sin alterar el pesaje."""
    real = get_exit_weight_from_citation(citacion)
    raw = DATO_OPERACION.objects.filter(
        CI_NID=citacion, CAMP_NID__CA_CCODIGO=CAMPO_PESO_QA_FINAL,
    ).values_list('DO_CVALOR', flat=True).first()
    try:
        ajuste = json.loads(raw or '{}')
        if not isinstance(ajuste, dict):
            ajuste = {}
    except (ValueError, TypeError):
        ajuste = {}
    real_texto = str(real) if real is not None else ''
    qa = ajuste.get('peso_sap_qa_kg') if preview_habilitado() and ajuste.get('peso_real_kg') == real_texto else None
    usado = flujo.numero(qa, 'Peso SAP QA') if qa is not None else real
    solicitud = estado(citacion, 'solicitud')
    lineas = (solicitud.get('payload') or {}).get('StockTransferLines') or []
    solicitado = sum((Decimal(str(line.get('Quantity') or 0)) for line in lineas), Decimal(0))
    return {
        'peso_real_kg': real_texto,
        'peso_sap_qa_kg': str(qa) if qa is not None else '',
        'peso_utilizado_sap_kg': str(usado) if usado is not None else '',
        'cantidad_solicitada_mt': str(solicitado),
        'cantidad_transferida_mt': str(usado / 1000) if usado is not None else '',
        'excede_solicitud': bool(usado is not None and solicitado and usado / 1000 > solicitado),
        'peso_qa_modificado': qa is not None and usado != real,
        'usuario_modificacion': ajuste.get('usuario_modificacion') if qa is not None else None,
    }


def _mensaje_solicitud(status):
    if status['created']:
        return 'Solicitud SAP confirmada.'
    if status['blocked']:
        return MENSAJE_INCIERTO
    if status['estado'] == 'RECHAZADO':
        detalle = status.get('error_sap') or 'Sin detalle funcional disponible.'
        if not status.get('docentry'):
            return ('La solicitud SAP fue rechazada. Detalle: ' + detalle
                    + ' Puede corregir la causa y reenviar la solicitud en modo QA.')
        return ('No fue posible aprobar Calidad. SAP rechazó la creación de la Solicitud de Traslado. '
                'La operación no puede continuar mientras la integración SAP no sea confirmada. '
                'Contacte inmediatamente a TI. Detalle SAP: ' + detalle)
    return 'La solicitud SAP aún no está confirmada.'


def schema_sap():
    import re
    schema = load_config(2, for_write=False).company_db
    if not re.fullmatch(r'[A-Za-z0-9_]+', schema or ''):
        raise ValueError('CompanyDB SAP inválida para Transferencia SBH.')
    return schema


def consultar_guia(folio):
    """No abre sesión Service Layer ni crea documentos. Identidad por LineNum."""
    folio = str(folio or '').strip()
    if not folio.isdigit() or len(folio) > 18:
        raise ValueError('Ingrese un número de guía SAP válido.')
    schema, virtual = schema_sap(), flujo.bodega_virtual()
    rows = _rows(f'''
        SELECT H."DocEntry" AS "doc_entry", H."DocNum" AS "doc_num",
               H."FolioNum" AS "folio", H."FolioPref" AS "folio_prefix",
               H."DocDate" AS "doc_date", H."TaxDate" AS "tax_date",
               H."Filler" AS "from_warehouse", H."ToWhsCode" AS "to_warehouse",
               H."Comments" AS "comments", L."LineNum" AS "line_num",
               L."FromWhsCod" AS "line_from_warehouse", L."WhsCode" AS "line_to_warehouse",
               L."ItemCode" AS "item_code", L."Dscription" AS "description",
               L."Quantity" AS "quantity", I."InvntryUom" AS "unit",
               I."ManBtchNum" AS "managed_batches"
        FROM "{schema}"."OWTR" H
        JOIN "{schema}"."WTR1" L ON L."DocEntry" = H."DocEntry"
        JOIN "{schema}"."OITM" I ON I."ItemCode" = L."ItemCode"
        WHERE H."FolioNum" = ? AND H."CANCELED" = 'N'
        ORDER BY H."DocEntry", L."LineNum"
    ''', [int(folio)], empresa_id=2)
    if not rows:
        raise ValueError('No se encontró una guía SAP vigente con ese número.')
    if len({r['doc_entry'] for r in rows}) != 1:
        raise ValueError('El folio identifica varios documentos SAP. Contacte a TI para resolver la guía exacta.')
    head = rows[0]
    if head['to_warehouse'] != virtual or any(r['line_to_warehouse'] != virtual for r in rows):
        raise ValueError('La guía SAP no corresponde a la bodega virtual configurada para Transferencia SBH. '
                         f'Destino SAP de la guía: {head["to_warehouse"]}. Bodega virtual esperada: {virtual}.')
    batches = _rows(f'''
        SELECT B."BaseLinNum" AS "line_num", B."ItemCode" AS "item_code",
               B."BatchNum" AS "batch_number", SUM(B."Quantity") AS "quantity"
        FROM "{schema}"."IBT1" B
        JOIN "{schema}"."WTR1" L ON L."DocEntry" = B."BaseEntry"
          AND L."LineNum" = B."BaseLinNum" AND L."ItemCode" = B."ItemCode"
        WHERE B."BaseEntry" = ? AND B."BaseType" = 67
          AND B."WhsCode" = L."FromWhsCod" AND B."Direction" = 1
        GROUP BY B."BaseLinNum", B."ItemCode", B."BatchNum"
        ORDER BY B."BaseLinNum", B."BatchNum"
    ''', [head['doc_entry']], empresa_id=2)
    lines, warnings = [], []
    for row in rows:
        quantity = flujo.numero(row['quantity'])
        lots = [{'batch_number': b['batch_number'], 'quantity': str(flujo.numero(b['quantity']))}
                for b in batches if b['line_num'] == row['line_num'] and b['item_code'] == row['item_code']]
        total = sum((Decimal(b['quantity']) for b in lots), Decimal(0))
        if row['managed_batches'] == 'Y' and abs(total - quantity) > flujo.TOLERANCIA:
            warnings.append(f'Línea {row["line_num"]}: suma de lotes {total} no coincide con Quantity {quantity}.')
        lines.append({
            'line_num': row['line_num'], 'item_code': row['item_code'],
            'description': row['description'], 'quantity': str(quantity),
            'from_warehouse': row['line_from_warehouse'], 'to_warehouse': row['line_to_warehouse'],
            'unit': row['unit'], 'managed_batches': row['managed_batches'] == 'Y',
            'batches': lots, 'batch_quantity': str(total),
        })
    return {'version': 2, 'doc_entry': head['doc_entry'], 'doc_num': head['doc_num'],
            'folio': str(head['folio']), 'folio_prefix': head['folio_prefix'],
            'doc_date': str(head['doc_date']), 'tax_date': str(head['tax_date']),
            'from_warehouse': head['from_warehouse'], 'to_warehouse': head['to_warehouse'],
            'comments': head['comments'] or '', 'lines': lines, 'warnings': warnings,
            'consultado': timezone.now().isoformat()}


def estado(citacion, tipo):
    endpoint, codigo, _ = DOCUMENTOS[tipo]
    log = OPERACION_PLANTA_LOG.objects.filter(CI_NID=citacion, OPL_CPASO=codigo).order_by('-id').first()
    if not log:
        raw = DATO_OPERACION.objects.filter(CI_NID=citacion, CAMP_NID__CA_CCODIGO=codigo).order_by('-id').values_list('DO_CVALOR', flat=True).first()
        try:
            pendiente = json.loads(raw or '{}')
            if pendiente.get('estado') == 'PENDIENTE':
                return {'created': False, 'blocked': False, 'estado': 'PENDIENTE', 'endpoint': endpoint,
                        'message': pendiente.get('message', '')}
        except (ValueError, TypeError, AttributeError):
            pass
        return {'created': False, 'blocked': False, 'estado': 'NO_CREADO', 'endpoint': endpoint}
    try:
        audit = json.loads(log.OPL_COBSERVACION or '{}')
        response = audit.get('response') or {}
        value = audit.get('estado', 'INCIERTO')
        valid_entry = _docentry_valido(response.get('DocEntry'))
        created = value == 'CONFIRMADO' and log.OPL_CESTADO == OPERACION_PLANTA_LOG.ESTADO_COMPLETADO and valid_entry
        status = {'created': created, 'blocked': value not in {'RECHAZADO', 'PENDIENTE'},
                'estado': value, 'docentry': response.get('DocEntry'), 'docnum': response.get('DocNum'),
                'payload': audit.get('payload') or {}, 'source': audit.get('source') or {},
                'endpoint': endpoint}
        if tipo == 'solicitud':
            legacy_error = str(audit.get('error') or '').split('Detalle=', 1)
            status['error_sap'] = detalle_sap_seguro(audit.get('error_sap') or (legacy_error[1] if len(legacy_error) == 2 else ''))
            if value in {'RECHAZADO', 'INCIERTO', 'ENVIANDO', 'PENDIENTE_CONCILIACION'}:
                status['message'] = _mensaje_solicitud(status)
        return status
    except (ValueError, TypeError, AttributeError):
        return {'created': False, 'blocked': True, 'estado': 'INCIERTO', 'endpoint': endpoint}


def _calidad_aprobada(citacion):
    return RESULTADO_CALIDAD_OPERACION.objects.filter(
        CI_NID=citacion, RCO_CESTADO=RESULTADO_CALIDAD_OPERACION.Estado.APROBADO,
    ).exists()


def validar_continuacion(citacion, final=False):
    if not flujo.es_nuevo(citacion):
        return
    if not _calidad_aprobada(citacion):
        raise ValueError('Calidad debe estar APROBADA para continuar la Transferencia SBH.')
    solicitud = estado(citacion, 'solicitud')
    if not solicitud['created']:
        raise ValueError('Debe confirmar la solicitud de traslado SAP antes de continuar.')
    destino = str(citacion.detalle_operacional.CDO_CESTANQUE_DESTINO or '').strip()
    origen = flujo.bodega_virtual()
    items = {line['item_code'] for line in flujo.guia_citacion(citacion)['lines']}
    def coincide(payload):
        lines = payload.get('StockTransferLines') or []
        return bool(payload.get('FromWarehouse') == origen and payload.get('ToWarehouse') == destino
                    and {line.get('ItemCode') for line in lines} == items
                    and all(line.get('FromWarehouseCode') == origen and line.get('WarehouseCode') == destino for line in lines))
    if not coincide(solicitud.get('payload') or {}):
        raise ValueError('TK, ItemCode u origen difieren de la solicitud SAP confirmada.')
    if final:
        transferencia = estado(citacion, 'final')
        if not transferencia['created']:
            raise ValueError('Debe completar la transferencia SAP antes de autorizar o confirmar la salida.')
        if not coincide(transferencia.get('payload') or {}):
            raise ValueError('TK, ItemCode u origen difieren de la transferencia SAP final confirmada.')


def guardar_peso_qa_final(citacion, usuario, valor):
    """Ajuste aislado del payload final; nunca modifica ticket ni peso operacional."""
    from . import views
    if not preview_habilitado():
        raise PermissionError(MENSAJE_QA_DESHABILITADO)
    with transaction.atomic():
        locked = CITACION.objects.select_for_update().select_related('SC_NID').get(pk=citacion.pk)
        status_final = estado(locked, 'final')
        if (not flujo.es_nuevo(locked) or status_final['estado'] not in {'NO_CREADO', 'RECHAZADO'}
                or status_final.get('docentry')):
            raise ValueError('El peso QA solo puede ajustarse antes de crear la transferencia definitiva.')
        if views.obtener_paso_activo_operacion(locked)[0] != 'Autorizar Salida':
            raise ValueError('Autorizar Salida no es la etapa activa.')
        if not views._ticket_pesaje_obligatorio_guardado(locked, 'Pesaje Salida'):
            raise ValueError('Debe existir un ticket de Pesaje Salida válido y congelado.')
        real = flujo.numero(get_exit_weight_from_citation(locked), 'Peso real de salida')
        qa = flujo.numero(valor, 'Peso SAP QA') if str(valor or '').strip() else None
        if qa is not None and qa != qa.to_integral_value():
            raise ValueError('El peso SAP QA debe expresarse en kilogramos enteros.')
        solicitado = Decimal(resumen_peso_final(locked)['cantidad_solicitada_mt'])
        if not solicitado:
            raise ValueError('La Solicitud de Traslado SAP no tiene cantidad confirmada.')
        if qa is not None and qa / 1000 > solicitado:
            raise ValueError(
                'El peso final supera la cantidad autorizada en la Solicitud de Traslado SAP. '
                f'Solicitud: {solicitado} MT. Peso QA: {qa / 1000} MT.'
            )
        metadata = {
            'peso_real_kg': str(real), 'peso_sap_qa_kg': str(qa) if qa is not None else None,
            'usuario_modificacion': usuario.pk, 'fecha_modificacion': timezone.now().isoformat(),
        }
        flujo.guardar_dato(locked, usuario, CAMPO_PESO_QA_FINAL, metadata, 'Peso QA transferencia SBH')
        OPERACION_PLANTA_LOG.objects.create(
            CI_NID=locked, EP_NID=locked.EP_NID, PL_NID=locked.PL_NID, US_NID=usuario,
            OPL_CPASO=CAMPO_PESO_QA_FINAL, OPL_CPERFIL_RESPONSABLE='ASISTENTE RECEPCION',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
            OPL_COBSERVACION=json.dumps(metadata, ensure_ascii=False),
        )
    return resumen_peso_final(locked)


def buscar_existente(schema, citacion, tipo):
    table = DOCUMENTOS[tipo][2]
    rows = _rows(f'''SELECT "DocEntry" AS "DocEntry", "DocNum" AS "DocNum"
        FROM "{schema}"."{table}" WHERE "Ref1" = ? AND "Ref2" = ? AND "CANCELED" = 'N'
        ORDER BY "DocEntry" DESC''', ['TERRAVIEW', str(citacion.pk)], empresa_id=2)
    if len(rows) > 1:
        raise ValueError('Existen documentos SAP duplicados; requiere conciliación por TI.')
    return rows[0] if rows else None


def consultar_lineas_solicitud_base(schema, docentry):
    """OWTQ/WTQ1 en solo lectura; nunca usa el DocEntry de la guía OWTR."""
    if not _docentry_valido(docentry):
        raise ValueError(MENSAJE_SIN_SOLICITUD_BASE)
    return _rows(f'''
        SELECT H."DocEntry" AS "docentry", H."DocNum" AS "docnum",
               L."LineNum" AS "line_num", L."ItemCode" AS "item_code",
               L."Quantity" AS "quantity", L."OpenQty" AS "open_quantity",
               L."LineStatus" AS "line_status",
               L."FromWhsCod" AS "from_warehouse", L."WhsCode" AS "warehouse"
        FROM "{schema}"."OWTQ" H
        JOIN "{schema}"."WTQ1" L ON L."DocEntry" = H."DocEntry"
        WHERE H."DocEntry" = ? AND H."CANCELED" = 'N'
        ORDER BY L."LineNum"
    ''', [int(docentry)], empresa_id=2)


def resolver_lineas_base_solicitud(lineas_guia, lineas_confirmadas, lineas_sap, docentry):
    """Relaciona la guía y el payload confirmado con LineNum reales de WTQ1."""
    if not _docentry_valido(docentry):
        raise ValueError(MENSAJE_SIN_SOLICITUD_BASE)
    error = 'No fue posible resolver una línea única de la Solicitud de Traslado SAP. Contacte a TI.'
    if not lineas_sap or len(lineas_sap) != len(lineas_confirmadas) or len(lineas_guia) != len(lineas_confirmadas):
        raise ValueError(error)
    numeros = set()
    for row in lineas_sap:
        valor = row.get('line_num')
        if isinstance(valor, bool) or not str(valor).isdigit() or int(valor) in numeros:
            raise ValueError(error)
        if not _docentry_valido(row.get('docentry')) or int(row['docentry']) != int(docentry):
            raise ValueError(error)
        numeros.add(int(valor))
    usadas, resueltas = set(), []
    for indice, (guia, enviada) in enumerate(zip(lineas_guia, lineas_confirmadas)):
        candidatas = [row for row in lineas_sap
            if row['item_code'] == enviada.get('ItemCode') == guia['item_code']
            and row['from_warehouse'] == enviada.get('FromWarehouseCode')
            and row['warehouse'] == enviada.get('WarehouseCode')
            and abs(flujo.numero(row['quantity']) - flujo.numero(enviada.get('Quantity'))) <= flujo.TOLERANCIA]
        if len(candidatas) > 1:
            # El alta genera las líneas en el orden del snapshot. Solo ese índice
            # puede distinguir filas idénticas; nunca se elige la primera por ItemCode.
            candidatas = [row for row in candidatas if int(row['line_num']) == indice]
        if len(candidatas) != 1 or int(candidatas[0]['line_num']) in usadas:
            raise ValueError(error)
        row = candidatas[0]
        usadas.add(int(row['line_num']))
        resueltas.append({**row, 'base_line': int(row['line_num']), 'linea_guia': guia.get('line_num')})
    return resueltas


@citation_destination
def build_documento(citacion, tipo):
    """Construye sin escrituras; la solicitud se puede revisar antes de Calidad."""
    endpoint, _, _ = DOCUMENTOS[tipo]
    result = {'endpoint': endpoint, 'ready_for_post': False, 'payload': {}, 'errors': [],
              'source_data': {}, 'status': estado(citacion, tipo)}
    try:
        if not flujo.es_nuevo(citacion):
            raise ValueError('La citación pertenece al flujo histórico o no tiene guía SAP de Transferencia.')
        from . import views
        if not views.citacion_habilitada_operacion(citacion):
            raise ValueError('Guardia Portería debe autorizar el ingreso a planta.')
        if tipo == 'final' and not _calidad_aprobada(citacion):
            raise ValueError('Calidad debe estar APROBADA para crear el documento SAP.')
        snapshot = flujo.guia_citacion(citacion)
        # Releer la guía en HANA: nunca confiar en datos críticos recibidos del JS.
        vigente = consultar_guia(snapshot['folio'])
        structural = lambda g: (g['doc_entry'], g['to_warehouse'], g['lines'])
        if structural(vigente) != structural(snapshot):
            raise ValueError('La guía SAP cambió desde el ingreso. Requiere revisión y conciliación por TI.')
        virtual = flujo.bodega_virtual()
        detalle = citacion.detalle_operacional
        destino = str(detalle.CDO_CESTANQUE_DESTINO or '').strip()
        from .new_jersey_p2 import estanques_validos_p2
        if destino not in estanques_validos_p2():
            raise ValueError('Debe existir un TK destino válido confirmado por ASISTENTE_C_D.')
        if snapshot['to_warehouse'] != virtual or virtual == destino:
            raise ValueError('Bodega virtual o destino incompatibles con la guía original.')
        lineas = snapshot['lines']
        planned = set(citacion.detalles_transferencia.values_list('CTD_CCODIGO_SAP', flat=True))
        if planned != {l['item_code'] for l in lineas}:
            raise ValueError('Los productos de la guía SAP no coinciden con la planificación.')
        quantity_final = None
        peso_info = {}
        solicitud_base, lineas_base = {}, []
        if tipo == 'final':
            solicitud_base = estado(citacion, 'solicitud')
            if (solicitud_base.get('estado') != 'CONFIRMADO' or not solicitud_base.get('created')
                    or not _docentry_valido(solicitud_base.get('docentry'))):
                raise ValueError(MENSAJE_SIN_SOLICITUD_BASE)
            validar_continuacion(citacion)
            if views.obtener_paso_activo_operacion(citacion)[0] != 'Autorizar Salida':
                raise ValueError('La transferencia final solo puede completarse en Autorizar Salida.')
            if not views._ticket_pesaje_obligatorio_guardado(citacion, 'Pesaje Salida'):
                raise ValueError('Debe existir un ticket de Pesaje Salida válido y congelado.')
            peso_info = resumen_peso_final(citacion)
            quantity_final = flujo.numero(peso_info['peso_utilizado_sap_kg'], 'Peso final') / 1000
            request = solicitud_base['payload']
            expected = [{'ItemCode': l['item_code'], 'Quantity': float(flujo.numero(l['quantity'])),
                         'FromWarehouseCode': virtual, 'WarehouseCode': destino} for l in lineas]
            if request.get('ToWarehouse') != destino or request.get('FromWarehouse') != virtual or request.get('StockTransferLines') != expected:
                raise ValueError('TK, ItemCode, origen o cantidades difieren de la solicitud SAP confirmada.')
            solicitado = Decimal(peso_info['cantidad_solicitada_mt'])
            if quantity_final > solicitado:
                raise ValueError(
                    'El peso final supera la cantidad autorizada en la Solicitud de Traslado SAP. '
                    f'Solicitud: {solicitado} MT. Peso final: {quantity_final} MT. '
                    'No es posible completar la transferencia. Contacte a TI / Operaciones para revisar la diferencia.'
                )
            if len(lineas) > 1 and abs(sum(flujo.numero(l['quantity']) for l in lineas) - quantity_final) > flujo.TOLERANCIA:
                raise ValueError('La cantidad final difiere de la guía con múltiples líneas. Falta una distribución operacional validada; contacte a TI.')
        schema = schema_sap()
        if tipo == 'final':
            lineas_base = resolver_lineas_base_solicitud(
                lineas, request['StockTransferLines'],
                consultar_lineas_solicitud_base(schema, solicitud_base['docentry']),
                solicitud_base['docentry'],
            )
        result['source_data'] = {'guia': snapshot, 'origen': virtual, 'destino': destino,
                                 'cantidad_fuente': 'PESAJE_SALIDA_KG/1000' if tipo == 'final' else 'WTR1.Quantity',
                                 'peso_informado_guia_kg': views.obtener_peso_informado_guia(citacion),
                                 'cantidad_guia_sap_mt': str(sum(flujo.numero(l['quantity']) for l in lineas)),
                                 'peso_final_kg': str(quantity_final * 1000) if quantity_final is not None else None,
                                 'cantidad_final_mt': str(quantity_final) if quantity_final is not None else None,
                                 **peso_info}
        if tipo == 'final':
            result['source_data'].update(
                base_type=BASE_TYPE_SOLICITUD, base_entry=int(solicitud_base['docentry']),
                base_type_service_layer=BASE_TYPE_SOLICITUD_SL,
                base_line=lineas_base[0]['base_line'] if len(lineas_base) == 1 else None,
                solicitud_docentry=int(solicitud_base['docentry']), solicitud_docnum=solicitud_base.get('docnum'),
                lineas_base=[], tratamiento_lotes='NO_ENVIADOS_DOCUMENTO_BASE',
            )
        lines, consumos = [], {}
        for indice, line in enumerate(lineas):
            _articulo_y_bodegas(schema, line['item_code'], virtual, destino)
            original = flujo.numero(line['quantity'])
            quantity = quantity_final if quantity_final is not None and len(lineas) == 1 else original
            if quantity > original + flujo.TOLERANCIA:
                raise ValueError('La cantidad final supera la cantidad de la guía SAP.')
            built = {'ItemCode': line['item_code'], 'Quantity': float(quantity),
                     'FromWarehouseCode': virtual, 'WarehouseCode': destino}
            if tipo == 'final':
                base = lineas_base[indice]
                disponible = Decimal(str(base['open_quantity']))
                if base['line_status'] != 'O' or not disponible.is_finite() or disponible < quantity:
                    raise ValueError(
                        f'La línea {base["base_line"]} de la Solicitud de Traslado SAP no dispone de cantidad abierta suficiente. '
                        f'Requerido: {quantity} MT. Abierto: {disponible} MT. Contacte a TI / Operaciones.'
                    )
                built.update(BaseType=BASE_TYPE_SOLICITUD_SL, BaseEntry=int(solicitud_base['docentry']),
                             BaseLine=base['base_line'])
                result['source_data']['lineas_base'].append({
                    'base_type': BASE_TYPE_SOLICITUD, 'base_entry': int(solicitud_base['docentry']),
                    'base_line': base['base_line'], 'linea_guia': base['linea_guia'],
                    'item_code': line['item_code'], 'cantidad_solicitada_mt': str(flujo.numero(base['quantity'])),
                    'cantidad_transferida_mt': str(quantity),
                })
            if tipo == 'final' and not line['managed_batches']:
                key = (line['item_code'], None)
                consumos[key] = consumos.get(key, Decimal(0)) + quantity
                stock = _rows(f'''SELECT "OnHand" AS "stock", "IsCommited" AS "committed"
                    FROM "{schema}"."OITW" WHERE "ItemCode" = ? AND "WhsCode" = ?''', [line['item_code'], virtual], empresa_id=2)
                if not stock or Decimal(str(stock[0]['stock'] or 0)) - Decimal(str(stock[0]['committed'] or 0)) < consumos[key]:
                    raise ValueError('Stock disponible del artículo insuficiente en bodega virtual.')
            lines.append(built)
        solicitud = solicitud_base.get('docentry')
        result['payload'] = {'DocDate': obtener_fecha_sistema_sap(schema, empresa_id=2),
                             'FromWarehouse': virtual, 'ToWarehouse': destino,
                             'Reference1': 'TERRAVIEW', 'Reference2': str(citacion.pk),
                             'Comments': f'Transferencia SBH #{citacion.pk}; Guía {snapshot["folio"]}; OWTR {snapshot["doc_entry"]}; Solicitud {solicitud or "pendiente"}'[:254],
                             'StockTransferLines': lines}
        result['ready_for_post'] = not result['status']['blocked']
        if result['status']['blocked']:
            result['errors'].append('Documento ya confirmado o pendiente de conciliación.')
    except (ValueError, AttributeError) as exc:
        result['errors'].append(str(exc))
    except Exception:
        logger.exception('Error de preview Transferencia SBH citacion=%s tipo=%s', citacion.pk, tipo)
        result['errors'].append('No fue posible validar datos SAP. Contacte a TI.')
    return result


@citation_destination
def enviar_documento(citacion, usuario, tipo, *, origen_envio=None):
    """Reserva durable antes del POST. ENVIANDO/INCIERTO exigen conciliación."""
    if tipo == 'solicitud':
        if origen_envio not in {'AUTO_CALIDAD', 'REINTENTO_MANUAL'}:
            return {'success': False, 'message': 'La solicitud debe iniciarse desde Aprobar Calidad o el reenvío manual autorizado.'}
        return enviar_solicitud(citacion, usuario, origen_envio)
    if _transaccion_abierta():
        return {'success': False, 'message': 'El envío requiere una transacción independiente; contacte a TI.'}
    actual = estado(citacion, tipo)
    if actual['created']:
        return {'success': True, 'reused': True, 'status': actual}
    if actual['blocked']:
        return {'success': False, 'message': 'Envío pendiente de conciliación. Contacte a TI.', 'status': actual}
    preview = build_documento(citacion, tipo)
    if not preview['ready_for_post']:
        return {'success': False, 'message': preview['errors'][0], 'preview': preview}
    endpoint, codigo, _ = DOCUMENTOS[tipo]
    try:
        config = load_config(2, for_write=True)
        if config.company_db != schema_sap():
            raise ValueError('Sociedades SAP de lectura y escritura distintas.')
        with transaction.atomic():
            citacion = CITACION.objects.select_for_update().get(pk=citacion.pk, EP_NID_id=2, CI_BHABILITADO=True, CI_BARCHIVADO=False)
            actual = estado(citacion, tipo)
            if actual['blocked'] or actual['created']:
                return {'success': actual['created'], 'reused': actual['created'], 'status': actual}
            # Revalidar guía, peso, estado y stock después de adquirir el lock.
            preview = build_documento(citacion, tipo)
            if not preview['ready_for_post']:
                return {'success': False, 'message': preview['errors'][0], 'preview': preview}
            if not _calidad_aprobada(citacion) or citacion.detalle_operacional.CDO_CESTANQUE_DESTINO != preview['payload']['ToWarehouse']:
                raise ValueError('Calidad o TK cambió; vuelva a previsualizar.')
            audit = {'destino_sap': sap_destination(citacion.EP_NID_id), 'estado': 'ENVIANDO', 'endpoint': endpoint, 'payload': preview['payload'],
                     'source': preview['source_data'], 'response': {}, 'usuario': usuario.pk,
                     'fecha_intento': timezone.now().isoformat(), 'empresa': 2,
                     'origen_envio': 'MANUAL',
                     **{key: preview['source_data'].get(key) for key in (
                         'peso_real_kg', 'peso_utilizado_sap_kg', 'cantidad_solicitada_mt',
                         'cantidad_transferida_mt', 'peso_qa_modificado', 'usuario_modificacion',
                         'base_type', 'base_type_service_layer', 'base_entry', 'base_line',
                         'solicitud_docentry', 'solicitud_docnum', 'lineas_base',
                     )}}
            log = OPERACION_PLANTA_LOG.objects.create(
                CI_NID=citacion, EP_NID=citacion.EP_NID, PL_NID=citacion.PL_NID, US_NID=usuario,
                OPL_CPASO=codigo, OPL_CPERFIL_RESPONSABLE='CALIDAD' if tipo == 'solicitud' else 'ASISTENTE RECEPCION',
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_PENDIENTE,
                OPL_COBSERVACION=json.dumps(audit, ensure_ascii=False, default=str),
            )
    except Exception:
        logger.exception('No se pudo reservar envío Transferencia SBH %s %s', citacion.pk, tipo)
        return {'success': False, 'message': 'No fue posible validar el envío. Contacte a TI para conciliación.'}
    client = None
    try:
        existente = buscar_existente(config.company_db, citacion, tipo)
        if existente:
            # Reference1/Reference2 no bastan para adoptar: TI debe cotejar líneas.
            audit.update(estado='PENDIENTE_CONCILIACION', response={
                'DocEntry': existente.get('DocEntry'), 'DocNum': existente.get('DocNum'),
            }, error='Existe un StockTransfer en OWTR; requiere conciliación por TI.')
        else:
            client = SapServiceLayerClient(config)
            client.login()
            response = client.post_stock_transfer(preview['payload'])
            data = response.get('data') or {}
            if not _docentry_valido(data.get('DocEntry')) or not 200 <= (response.get('status_code') or 0) < 300:
                raise ValueError('Respuesta SAP sin DocEntry; resultado incierto.')
            audit.update(estado='CONFIRMADO', response=data, status_code=response.get('status_code'))
    except Exception as exc:
        status = getattr(getattr(exc, 'response', None), 'status_code', None)
        rejected = isinstance(exc, HTTPError) and status and 400 <= status < 500
        audit.update(estado='RECHAZADO' if rejected else 'INCIERTO', error=str(exc), status_code=status)
        logger.exception('Error SAP Transferencia SBH citacion=%s log=%s', citacion.pk, log.pk)
    finally:
        # Persistir resultado antes de cerrar sesión; un fallo de Logout no borra evidencia.
        audit['fecha_resultado'] = timezone.now().isoformat()
        with transaction.atomic():
            log.OPL_COBSERVACION = json.dumps(audit, ensure_ascii=False, default=str)
            log.OPL_CESTADO = OPERACION_PLANTA_LOG.ESTADO_COMPLETADO if audit['estado'] == 'CONFIRMADO' else OPERACION_PLANTA_LOG.ESTADO_PENDIENTE
            log.save(update_fields=['OPL_COBSERVACION', 'OPL_CESTADO'])
            flujo.guardar_dato(citacion, usuario, codigo, audit)
        if client is not None:
            try:
                client.logout()
            except Exception:
                logger.exception('Logout SAP falló; resultado conservado citacion=%s', citacion.pk)
    success = audit['estado'] == 'CONFIRMADO'
    return {'success': success, 'status': estado(citacion, tipo),
            'message': 'Documento SAP confirmado.' if success else 'No se confirmó el documento SAP. Contacte a TI; no reintente un resultado incierto.'}


def solicitud_post_calidad(citacion_id, usuario_id):
    """Compatibilidad con callbacks antiguos: nunca enviar después de aprobar."""
    return {'success': False, 'message': 'La solicitud debe confirmarse antes de aprobar Calidad.'}


def _validar_intento_solicitud(citacion, usuario, origen):
    from . import views
    if not flujo.es_nuevo(citacion) or not citacion.CI_BHABILITADO or citacion.CI_BARCHIVADO or citacion.CI_CESTADO == 'TERMINADO':
        raise ValueError('Transferencia nueva no disponible.')
    perfiles = ['CALIDAD'] if origen == 'AUTO_CALIDAD' else ['CALIDAD', 'ASISTENTE RECEPCION']
    if not usuario.is_active or not views._usuario_tiene_acceso_empresa(usuario, 2) or not views.usuario_puede_paso_operacion(usuario, perfiles):
        raise PermissionError('Perfil o empresa no autorizados.')
    actual = estado(citacion, 'solicitud')
    if origen == 'REINTENTO_MANUAL':
        if actual['estado'] != 'RECHAZADO' or actual['blocked'] or actual['docentry']:
            raise ValueError(MENSAJE_INCIERTO if actual['blocked'] else 'Solo puede reenviar una solicitud SAP RECHAZADA sin DocEntry.')
    elif origen == 'AUTO_CALIDAD':
        if actual['created']:
            return actual
        if actual['blocked'] or actual['estado'] == 'RECHAZADO':
            raise ValueError(_mensaje_solicitud(actual))
        if views.obtener_paso_activo_operacion(citacion)[0] != views.PASO_ANALISIS_CALIDAD:
            raise ValueError('Solo puede aprobar durante Analisis y calidad.')
        from .services.calidad_service import TRANSICIONES_PERMITIDAS
        calidad = RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=citacion).first()
        if calidad and 'APROBADO' not in TRANSICIONES_PERMITIDAS.get(calidad.RCO_CESTADO, set()):
            raise ValueError('Calidad no se encuentra en un estado válido para aprobar.')
    else:
        raise PermissionError('Origen de envío no autorizado.')
    return actual


@citation_destination
def enviar_solicitud(citacion, usuario, origen):
    """Saga V2: reserva durable → SAP sin transacción PG → resultado durable.

    Solo el cierre posterior de Calidad puede cambiar RCO_CESTADO. ENVIANDO
    protege tanto un doble clic como la caída del proceso después del POST.
    """
    if _transaccion_abierta():
        return {'success': False, 'message': 'El envío requiere una transacción independiente; contacte a TI.'}
    try:
        actual = _validar_intento_solicitud(citacion, usuario, origen)
        if actual['created']:
            return {'success': True, 'reused': True, 'status': actual}
        preview = build_documento(citacion, 'solicitud')
        if not preview['ready_for_post']:
            return {'success': False, 'message': preview['errors'][0], 'preview': preview}
        config = load_config(2, for_write=True)
        if config.company_db != schema_sap():
            raise ValueError('Sociedades SAP de lectura y escritura distintas.')
        snapshot = flujo.guia_citacion(citacion)
        with transaction.atomic():
            locked = CITACION.objects.select_for_update(of=('self',)).select_related('SC_NID', 'detalle_operacional').get(pk=citacion.pk)
            actual = _validar_intento_solicitud(locked, usuario, origen)
            if actual['created']:
                return {'success': True, 'reused': True, 'status': actual}
            if (locked.detalle_operacional.CDO_CESTANQUE_DESTINO != preview['payload']['ToWarehouse']
                    or flujo.guia_citacion(locked) != snapshot):
                raise ValueError('Los datos de la recepción cambiaron; vuelva a previsualizar.')
            audit = {'destino_sap': sap_destination(citacion.EP_NID_id), 'estado': 'ENVIANDO', 'endpoint': DOCUMENTOS['solicitud'][0],
                     'payload': preview['payload'], 'source': preview['source_data'],
                     'response': {}, 'error': '', 'error_sap': '', 'status_code': None,
                     'usuario': usuario.pk, 'fecha_intento': timezone.now().isoformat(),
                     'fecha_resultado': None, 'empresa': 2, 'origen_envio': origen}
            log = OPERACION_PLANTA_LOG.objects.create(
                CI_NID=locked, EP_NID=locked.EP_NID, PL_NID=locked.PL_NID, US_NID=usuario,
                OPL_CPASO=DOCUMENTOS['solicitud'][1], OPL_CPERFIL_RESPONSABLE='CALIDAD',
                OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_PENDIENTE,
                OPL_COBSERVACION=json.dumps(audit, ensure_ascii=False, default=str))
    except PermissionError as exc:
        return {'success': False, 'message': str(exc), 'http_status': 403}
    except ValueError as exc:
        return {'success': False, 'message': str(exc)}
    except Exception as exc:
        logger.error('Validación solicitud SAP fallida citacion=%s origen=%s error=%s', citacion.pk, origen, type(exc).__name__)
        return {'success': False, 'message': 'No fue posible validar la solicitud SAP. Contacte inmediatamente a TI.'}

    client, http_status = None, None
    try:
        # La reserva ya está comprometida. No se mantiene un lock PG durante HANA/SL.
        existente = buscar_existente(config.company_db, citacion, 'solicitud')
        if existente:
            audit.update(estado='PENDIENTE_CONCILIACION', response={
                'DocEntry': existente.get('DocEntry'), 'DocNum': existente.get('DocNum')},
                error='Existe un documento en OWTQ; requiere cotejar líneas y adopción por TI.')
        else:
            client = SapServiceLayerClient(config)
            client.login()
            response = client.post_inventory_transfer_request(preview['payload'])
            http_status = response.get('status_code')
            data = response.get('data') or {}
            if not _docentry_valido(data.get('DocEntry')) or not 200 <= (response.get('status_code') or 0) < 300:
                raise ValueError('Respuesta sin DocEntry válido.')
            audit.update(estado='CONFIRMADO', response={
                'DocEntry': int(data['DocEntry']), 'DocNum': data.get('DocNum')},
                status_code=response.get('status_code'))
    except Exception as exc:
        response = getattr(exc, 'response', None)
        status_code = getattr(response, 'status_code', None) or http_status
        rechazado = isinstance(exc, HTTPError) and status_code is not None and 400 <= status_code < 500
        detalle = ''
        if rechazado:
            try:
                message = response.json().get('error', {}).get('message', '')
                detalle = detalle_sap_seguro(message.get('value', '') if isinstance(message, dict) else message)
            except (ValueError, TypeError, AttributeError):
                pass
        audit.update(estado='RECHAZADO' if rechazado else 'INCIERTO', status_code=status_code,
                     error=type(exc).__name__, error_sap=detalle,
                     response={'error': {'message': detalle}} if rechazado else {})
        logger.warning('Solicitud SAP citacion=%s log=%s resultado=%s status=%s', citacion.pk, log.pk, audit['estado'], status_code)
    finally:
        audit['fecha_resultado'] = timezone.now().isoformat()
        try:
            with transaction.atomic():
                log.OPL_COBSERVACION = json.dumps(audit, ensure_ascii=False, default=str)
                log.OPL_CESTADO = OPERACION_PLANTA_LOG.ESTADO_COMPLETADO if audit['estado'] == 'CONFIRMADO' else OPERACION_PLANTA_LOG.ESTADO_PENDIENTE
                log.save(update_fields=['OPL_COBSERVACION', 'OPL_CESTADO'])
                flujo.guardar_dato(citacion, usuario, DOCUMENTOS['solicitud'][1], audit)
        finally:
            if client is not None:
                try:
                    client.logout()
                except Exception:
                    logger.warning('Logout fallido; evidencia SAP conservada citacion=%s', citacion.pk)
    actual = estado(citacion, 'solicitud')
    message = _mensaje_solicitud(actual)
    if actual['created'] and not _calidad_aprobada(citacion):
        message += ' Vuelva a aprobar Calidad para completar la etapa.'
    return {'success': actual['created'], 'status': actual, 'message': message}


def aprobar_calidad(citacion, usuario, comentario):
    """No aprobar antes de SAP y no perder su confirmación si falla el cierre local."""
    from . import views
    from .services.calidad_service import procesar_resultado_calidad, serializar_resultado_calidad
    try:
        result = enviar_documento(citacion, usuario, 'solicitud', origen_envio='AUTO_CALIDAD')
    except Exception:
        logger.error('Resultado durable de solicitud no confirmado citacion=%s', citacion.pk)
        return {'success': False, 'message': MENSAJE_INCIERTO}
    if not result.get('success'):
        return result
    try:
        with transaction.atomic():
            locked = CITACION.objects.select_for_update(of=('self',)).select_related('SC_NID', 'detalle_operacional').get(pk=citacion.pk)
            if (not locked.CI_BHABILITADO or locked.CI_BARCHIVADO or locked.CI_CESTADO == 'TERMINADO'
                    or not views._usuario_tiene_acceso_empresa(usuario, 2)
                    or not views.usuario_puede_paso_operacion(usuario, ['CALIDAD'])):
                raise ValueError('La recepción o los permisos cambiaron durante la integración.')
            previo = RESULTADO_CALIDAD_OPERACION.objects.filter(CI_NID=locked).first()
            if not previo or previo.RCO_CESTADO != 'APROBADO':
                if views.obtener_paso_activo_operacion(locked)[0] != views.PASO_ANALISIS_CALIDAD:
                    raise ValueError('Analisis y calidad ya no es la etapa activa.')
            # Verifica también TK/origen/productos contra el documento confirmado.
            actual = estado(locked, 'solicitud')
            if (not actual['created']
                    or actual['payload'].get('ToWarehouse') != locked.detalle_operacional.CDO_CESTANQUE_DESTINO
                    or actual['payload'].get('FromWarehouse') != flujo.bodega_virtual()
                    or actual['source'].get('guia') != flujo.guia_citacion(locked)):
                raise ValueError('Debe conciliar los datos de la solicitud SAP confirmada.')
            registro, cambiado = procesar_resultado_calidad(
                locked, 'APROBADO', RESULTADO_CALIDAD_OPERACION.Origen.MANUAL_CALIDAD,
                observacion=comentario, usuario=usuario, responsable_sistema='MANUAL_CALIDAD', enviar_draft_post_commit=False)
            return {'success': True, 'message': 'Calidad aprobada correctamente.',
                    'resultado_calidad': serializar_resultado_calidad(registro), 'cambiado': cambiado,
                    'paso': views.PASO_ANALISIS_CALIDAD, 'status': actual}
    except Exception:
        logger.error('Solicitud confirmada; cierre local pendiente citacion=%s', citacion.pk)
        return {'success': False, 'message': 'SAP confirmó la solicitud, pero no fue posible completar Calidad. '
                'No reenvíe a SAP. Contacte a TI y vuelva a aprobar Calidad para completar la etapa.',
                'status': estado(citacion, 'solicitud')}
