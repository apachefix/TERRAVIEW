"""Guía HANA read-only y documentos SAP del flujo Transferencia SBH V2.

Solicitud y traslado comparten builder y sender. Se reutilizan las validaciones
HANA de New Jersey/PROSESA sin modificar su contrato ni sus envíos.
"""
from apps.integrations.sap_b1.sap_config import sap_destination
from apps.integrations.sap_b1.document_destination import citation_destination

import json
import logging
import re
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from requests import HTTPError
from apps.integrations.sap_b1.features import qa_feature_enabled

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


def pesos_qa_habilitados(citacion):
    from . import views
    return (flujo.es_nuevo(citacion) and qa_feature_enabled(2, 'QA_PESAJE')
            and views._qa_sbh_tickets_sin_ventana(citacion))


def _originales_pesos(citacion, salida):
    from . import views
    originales = {}
    for clave, paso in (('entrada', 'Pesaje Entrada'), ('salida', 'Pesaje Salida')):
        dato = views._dato_ticket_pesaje(citacion, paso)
        metadata = views._leer_metadata_ticket_dato(dato) or {}
        peso = salida if clave == 'salida' else metadata.get('peso_neto') or getattr(dato, 'DO_NPESO', None)
        originales[clave] = {
            'dato_id': getattr(dato, 'pk', None), 'peso_kg': str(peso) if peso is not None else '',
            'archivo': metadata.get('nombre_archivo_pdf', ''),
            'folio': metadata.get('folio', ''), 'fecha': metadata.get('fecha_hora_ticket', ''),
        }
    return originales


def puede_editar_pesos_qa(citacion, usuario):
    from . import views
    if not (pesos_qa_habilitados(citacion) and usuario.is_active
            and views._usuario_tiene_acceso_empresa(usuario, 2)
            and views.usuario_es_asistente_recepcion(usuario)
            and citacion.CI_BHABILITADO and not citacion.CI_BARCHIVADO
            and citacion.CI_CESTADO != 'TERMINADO'):
        return False
    final = estado(citacion, 'final')
    return (final['estado'] in {'NO_CREADO', 'RECHAZADO'} and not final.get('docentry')
            and views.obtener_paso_activo_operacion(citacion)[0] == 'Autorizar Salida')


def resumen_peso_final(citacion):
    """El SAL de Recepción ya aporta neto: nunca se vuelve a restar el ENT."""
    final = estado(citacion, 'final')
    # Una intención reservada conserva exactamente los pesos que la respaldan,
    # incluso si posteriormente cambia la bandera QA o un ticket local.
    fuente_intento = final.get('source') or {}
    if final.get('blocked') and fuente_intento.get('peso_utilizado_sap_kg'):
        return {k: v for k, v in fuente_intento.items() if k in {
            'peso_real_kg', 'peso_sap_qa_kg', 'peso_utilizado_sap_kg', 'cantidad_solicitada_mt',
            'cantidad_transferida_mt', 'peso_qa_modificado', 'usuario_modificacion',
            'fecha_modificacion', 'pesajes', 'base_calculo', 'peso_original_sap_mt',
        }}
    real = get_exit_weight_from_citation(citacion)
    originales = _originales_pesos(citacion, real)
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
    vigente = pesos_qa_habilitados(citacion) and ajuste.get('originales') == originales
    ajustes = ajuste.get('ajustes_kg', {}) if vigente else {}
    qa = ajustes.get('salida')
    usado = flujo.numero(qa, 'Peso SAP QA') if qa is not None else real
    solicitud = estado(citacion, 'solicitud')
    lineas = (solicitud.get('payload') or {}).get('StockTransferLines') or []
    solicitado = sum((Decimal(str(line.get('Quantity') or 0)) for line in lineas), Decimal(0))
    pesajes = []
    for clave, nombre in (('entrada', 'Peso Entrada'), ('salida', 'Peso Salida (neto del SAL)')):
        original = originales[clave]['peso_kg']
        valor_qa = ajustes.get(clave)
        efectivo = valor_qa if valor_qa is not None else original
        mt = lambda v: format(Decimal(str(v)) / 1000, 'f') if v not in (None, '') else ''
        pesajes.append({'clave': clave, 'nombre': nombre, 'peso_original_mt': mt(original),
                        'peso_qa_mt': mt(valor_qa), 'peso_efectivo_mt': mt(efectivo)})
    return {
        'peso_real_kg': real_texto,
        'peso_sap_qa_kg': str(qa) if qa is not None else '',
        'peso_utilizado_sap_kg': str(usado) if usado is not None else '',
        'cantidad_solicitada_mt': str(solicitado),
        'cantidad_transferida_mt': str(usado / 1000) if usado is not None else '',
        'excede_solicitud': bool(usado is not None and solicitado and usado / 1000 > solicitado),
        'peso_qa_modificado': any(ajustes.get(k) is not None for k in ('entrada', 'salida')),
        'usuario_modificacion': ajuste.get('usuario_modificacion') if vigente else None,
        'fecha_modificacion': ajuste.get('fecha_modificacion') if vigente else None,
        'pesajes': pesajes, 'base_calculo': 'NETO_SAL',
        'peso_original_sap_mt': str(real / 1000) if real is not None else '',
        'ajuste_desactualizado': bool(ajuste and pesos_qa_habilitados(citacion) and not vigente),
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


def _mensaje_final(status):
    if status['created']:
        return 'Transferencia SAP confirmada.'
    if status['estado'] == 'RECHAZADO':
        return 'SAP rechazó la transferencia. Detalle: ' + (status.get('error_sap') or 'Detalle SAP no registrado.')
    if status['blocked']:
        return MENSAJE_INCIERTO
    return 'La transferencia SAP aún no está confirmada.'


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
        status['status_code'] = audit.get('status_code')
        status['sap_error_code'] = audit.get('sap_error_code')
        legacy_error = str(audit.get('error') or '').split('Detalle=', 1)
        status['error_sap'] = detalle_sap_seguro(audit.get('error_sap') or (legacy_error[1] if len(legacy_error) == 2 else ''))
        if tipo == 'solicitud':
            if value in {'RECHAZADO', 'INCIERTO', 'ENVIANDO', 'PENDIENTE_CONCILIACION'}:
                status['message'] = _mensaje_solicitud(status)
        else:
            status['message'] = _mensaje_final(status)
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


def guardar_peso_qa_final(citacion, usuario, valor, peso_entrada_qa_kg=''):
    """Ajustes en kg, separados de Romana. Guardar no envía ni autoriza salida."""
    from . import views
    if not (pesos_qa_habilitados(citacion) and usuario.is_active
            and views._usuario_tiene_acceso_empresa(usuario, 2)
            and views.usuario_es_asistente_recepcion(usuario)):
        raise PermissionError(MENSAJE_QA_DESHABILITADO)
    with transaction.atomic():
        locked = CITACION.objects.select_for_update().select_related('SC_NID').get(pk=citacion.pk)
        status_final = estado(locked, 'final')
        if (not puede_editar_pesos_qa(locked, usuario) or status_final['estado'] not in {'NO_CREADO', 'RECHAZADO'}
                or status_final.get('docentry')):
            raise ValueError('El peso QA solo puede ajustarse antes de crear la transferencia definitiva.')
        if views.obtener_paso_activo_operacion(locked)[0] != 'Autorizar Salida':
            raise ValueError('Autorizar Salida no es la etapa activa.')
        if not all(views._ticket_pesaje_obligatorio_guardado(locked, paso)
                   for paso in ('Pesaje Entrada', 'Pesaje Salida')):
            raise ValueError('Deben existir tickets de entrada y salida válidos y congelados.')
        validar_continuacion(locked)
        real = flujo.numero(get_exit_weight_from_citation(locked), 'Peso real de salida')
        qa = flujo.numero(valor, 'Peso SAP QA') if str(valor if valor is not None else '').strip() else None
        entrada = flujo.numero(peso_entrada_qa_kg, 'Peso Entrada QA') if str(peso_entrada_qa_kg if peso_entrada_qa_kg is not None else '').strip() else None
        if any(p is not None and (p != p.to_integral_value() or p > 1000000) for p in (entrada, qa)):
            raise ValueError('Los pesos QA deben ser kilogramos enteros positivos, hasta 1000000 kg.')
        solicitado = Decimal(resumen_peso_final(locked)['cantidad_solicitada_mt'])
        if not solicitado:
            raise ValueError('La Solicitud de Traslado SAP no tiene cantidad confirmada.')
        usado = qa if qa is not None else real
        if (qa is not None or entrada is not None) and usado / 1000 > solicitado:
            raise ValueError(
                'El peso final supera la cantidad autorizada en la Solicitud de Traslado SAP. '
                f'Solicitud: {solicitado} MT. Peso efectivo: {usado / 1000} MT.'
            )
        metadata = {
            'version': 2, 'base_calculo': 'NETO_SAL',
            'originales': _originales_pesos(locked, real),
            'ajustes_kg': {'entrada': str(entrada) if entrada is not None else None,
                           'salida': str(qa) if qa is not None else None},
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


def consultar_stock_lote_transferencia(schema, item_code, origen, lote):
    """Saldo del lote exacto en origen; ninguna búsqueda de lotes alternativos."""
    try:
        rows = _rows(f'''SELECT SUM(Q."Quantity") AS "stock", SUM(Q."CommitQty") AS "committed"
            FROM "{schema}"."OBTQ" Q JOIN "{schema}"."OBTN" B
              ON B."ItemCode" = Q."ItemCode" AND B."SysNumber" = Q."SysNumber"
            WHERE Q."ItemCode" = ? AND Q."WhsCode" = ? AND B."DistNumber" = ?
            GROUP BY B."DistNumber"''', [item_code, origen, lote], empresa_id=2)
    except Exception as exc:
        logger.exception('No fue posible verificar lote Transferencia SBH item=%s lote=%s origen=%s',
                         item_code, lote, origen)
        raise ValueError(f'No fue posible verificar el lote {lote} del artículo {item_code} en {origen}. No se enviará la transferencia.') from exc
    if len(rows) != 1:
        raise ValueError(f'El lote {lote} del artículo {item_code} no tiene un registro verificable en {origen}. No se enviará la transferencia.')
    try:
        stock, committed = (Decimal(str(rows[0][k])) for k in ('stock', 'committed'))
        if not stock.is_finite() or not committed.is_finite():
            raise ValueError()
    except (KeyError, InvalidOperation, ValueError):
        raise ValueError(f'El saldo del lote {lote} en {origen} no es válido.')
    return {'stock': stock, 'committed': committed, 'available': stock - committed}


def _lotes_para_transferir(schema, linea, cantidad, origen, consumos, indice):
    """Reparte solo dentro de los lotes verificados de la guía, en su orden."""
    from .sap_despacho import distribuir_cantidad_secuencial
    lotes = linea.get('batches') or []
    codigos = [str(b.get('batch_number') or '').strip() for b in lotes]
    if not lotes or not all(codigos) or len(set(codigos)) != len(codigos):
        raise ValueError(f'Línea {indice}: faltan lotes únicos verificables de la guía SAP.')
    cantidades = [flujo.numero(b.get('quantity'), 'Cantidad de lote de la guía') for b in lotes]
    if sum(cantidades, Decimal(0)) != flujo.numero(linea['quantity']):
        raise ValueError(f'Línea {indice}: la suma de lotes de la guía no coincide exactamente con su cantidad.')
    reparto = distribuir_cantidad_secuencial(cantidades, cantidad)
    batches, saldos = [], []
    for codigo, asignado in zip(codigos, reparto):
        if asignado <= 0:
            continue
        saldo = consultar_stock_lote_transferencia(schema, linea['item_code'], origen, codigo)
        key = (linea['item_code'], codigo)
        consumos[key] = consumos.get(key, Decimal(0)) + asignado
        requerido = consumos[key]
        if saldo['available'] < requerido:
            raise ValueError(f'Lote {codigo} en {origen}: saldo insuficiente. '
                             f'Disponible: {saldo["available"]} MT; requerido acumulado: {requerido} MT. '
                             'No se enviará la transferencia ni se asignarán otros lotes.')
        batches.append({'BatchNumber': codigo, 'Quantity': float(asignado)})
        saldos.append({'linea': indice, 'item_code': linea['item_code'], 'lote': codigo,
                      'stock_mt': str(saldo['stock']), 'comprometido_mt': str(saldo['committed']),
                      'disponible_mt': str(saldo['available']), 'cantidad_mt': str(asignado)})
    if sum((Decimal(str(b['Quantity'])) for b in batches), Decimal(0)) != cantidad:
        raise ValueError(f'Línea {indice}: las cantidades de lote no suman exactamente la cantidad a transferir.')
    return batches, saldos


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
        if tipo == 'solicitud':
            # FolioNumber es Edm.Int32. No usar el DocEntry ni el número interno del traslado.
            folio = str(snapshot.get('folio') or '').strip()
            if not re.fullmatch(r'[0-9]{1,18}', folio) or not 0 < int(folio) <= 2_147_483_647:
                raise ValueError('El folio de la guía de origen no es válido para la solicitud de traslado.')
        # Releer la guía en HANA: nunca confiar en datos críticos recibidos del JS.
        vigente = consultar_guia(snapshot['folio'])
        if tipo == 'solicitud' and str(vigente.get('folio')) != str(int(folio)):
            raise ValueError('El folio de la guía SAP difiere del registrado en la citación.')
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
            if peso_info.get('ajuste_desactualizado'):
                raise ValueError('Los tickets cambiaron desde el ajuste QA. Revise y guarde nuevamente los pesos.')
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
                                 'cantidad_fuente': 'NETO_SAL_EFECTIVO_KG/1000' if tipo == 'final' else 'WTR1.Quantity',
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
                lineas_base=[], tratamiento_lotes='LOTES_GUIA_VERIFICADOS_EN_ORIGEN', stock_lotes=[],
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
                if line['managed_batches']:
                    built['BatchNumbers'], saldos = _lotes_para_transferir(
                        schema, line, quantity, virtual, consumos, indice)
                    result['source_data']['stock_lotes'].extend(saldos)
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
        if tipo == 'solicitud':
            result['payload']['FolioNumber'] = int(folio)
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
        http_response = getattr(exc, 'response', None)
        status = getattr(http_response, 'status_code', None)
        rejected = isinstance(exc, HTTPError) and status and 400 <= status < 500
        audit.update(estado='RECHAZADO' if rejected else 'INCIERTO', error=str(exc), status_code=status)
        if rejected:
            try:
                error = http_response.json().get('error') or {}
                mensaje = error.get('message')
                detalle = detalle_sap_seguro(mensaje.get('value') if isinstance(mensaje, dict) else mensaje)
                codigo_sap = str(error.get('code', ''))
                audit['sap_error_code'] = codigo_sap if re.fullmatch(r'-?\d+', codigo_sap) else None
            except (ValueError, TypeError, AttributeError):
                detalle = ''
            audit['error_sap'] = detalle or detalle_sap_seguro(str(exc).split('Detalle=', 1)[-1])
            audit['response'] = {'error': {'code': audit.get('sap_error_code'), 'message': audit['error_sap']}}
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
    actual = estado(citacion, tipo)
    return {'success': success, 'status': actual, 'message': _mensaje_final(actual)}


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
