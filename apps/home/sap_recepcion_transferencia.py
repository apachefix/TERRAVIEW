"""Borrador de traslado de stock para RECEPCION_TRANSFERENCIA_SBH.

El builder solo lee TerraView. No es una recepción contra PurchaseOrders.
Contrato: SAP Service Layer, POST StockTransferDrafts, StockTransfer/67.
https://help.sap.com/doc/056f69366b5345a386bb8149f1700c19/10.0/en-US/Service%20Layer%20API%20Reference.html
"""
from apps.integrations.sap_b1.document_destination import citation_destination

import json
import logging
import unicodedata
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from requests import HTTPError

from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerClient, load_config
from .models import CITACION, CITACION_TRANSFERENCIA_DETALLE, DATO_OPERACION, OPERACION_PLANTA_LOG
from .recepcion_sbh_destinos import ALMACENES_DESTINO_RECEPCION_SBH, validar_destino_recepcion_sbh

LOG = logging.getLogger(__name__)
SECUENCIA = 'RECEPCION_TRANSFERENCIA_SBH'
PASO_ENVIO = 'STOCK_TRANSFER_DRAFT_SBH'
ENDPOINT = '/StockTransferDrafts'
CAMPO_PESO = 'SAP_PESO_INFORMADO_GUIA'
CAMPO_PESOS_MOVIMIENTOS = 'TRANSFERENCIA_PESOS_GUIA_CONFIRMADOS'


def es_transferencia_sbh(citacion):
    return bool(
        getattr(citacion, 'EP_NID_id', None) == 2
        and str(getattr(citacion, 'CI_CTIPO', '') or '').upper() == 'RECEPCION'
        and str(getattr(getattr(citacion, 'SC_NID', None), 'SE_CCODIGO', '') or '').upper() == SECUENCIA
    )


def _decimal(valor):
    try:
        numero = Decimal(str(valor).replace(',', '.'))
        return numero if numero.is_finite() and numero > 0 else None
    except (ValueError, InvalidOperation):
        return None


def _unidad(valor):
    texto = unicodedata.normalize('NFKD', str(valor or '').strip().lower())
    return ''.join(c for c in texto if not unicodedata.combining(c))


def _pesos_confirmados(citacion):
    raw = DATO_OPERACION.objects.filter(
        CI_NID=citacion, CAMP_NID__CA_CCODIGO=CAMPO_PESOS_MOVIMIENTOS,
    ).order_by('-id').values_list('DO_CVALOR', flat=True).first()
    try:
        datos = json.loads(raw or '[]')
        return datos if isinstance(datos, list) else []
    except (ValueError, TypeError):
        return []


def movimientos_revision(citacion):
    if not es_transferencia_sbh(citacion):
        return []
    confirmados = {str(p.get('movimiento_id')): p for p in _pesos_confirmados(citacion) if isinstance(p, dict)}
    return [{
        'id': m.pk, 'item_code': m.CTD_CCODIGO_SAP, 'insumo': m.CTD_CINSUMO,
        'origen': m.CTD_CESTANQUE_ORIGEN,
        'peso_kg': confirmados.get(str(m.pk), {}).get('peso_kg', ''),
    } for m in CITACION_TRANSFERENCIA_DETALLE.objects.filter(CI_NID=citacion, EP_NID_id=2).order_by('CTD_NORDEN', 'id')]


def validar_pesos_movimientos(citacion, raw, peso_total):
    movimientos = movimientos_revision(citacion)
    if len(movimientos) <= 1:
        return []  # Una sola línea usa directamente el peso total confirmado por AR.
    try:
        datos = json.loads(raw or '[]')
        if not isinstance(datos, list) or not all(isinstance(d, dict) for d in datos):
            raise ValueError()
        pesos = {str(d.get('id')): _decimal(d.get('peso_kg')) for d in datos}
        if len(pesos) != len(datos) or set(pesos) != {str(m['id']) for m in movimientos} or not all(pesos.values()):
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError('Debe confirmar un peso de guía válido para cada movimiento de Transferencia SBH.')
    if sum(pesos.values()) != peso_total:
        raise ValueError('La suma de los pesos confirmados por movimiento no coincide con el peso total de guía.')
    return [{
        'movimiento_id': m['id'], 'item_code': m['item_code'], 'origen': m['origen'],
        'peso_kg': str(pesos[str(m['id'])]),
    } for m in movimientos]


def estado_borrador_transferencia(citacion):
    registro = OPERACION_PLANTA_LOG.objects.filter(
        CI_NID=citacion, OPL_CPASO=PASO_ENVIO,
    ).select_related('US_NID').order_by('-id').first()
    if not registro:
        anterior = OPERACION_PLANTA_LOG.objects.filter(
            CI_NID=citacion, OPL_CPASO__in=[
                'BORRADOR_SAP_RECEPCION_ENVIO', 'BORRADOR_SAP_GUIA_ENVIO', 'BORRADOR_SAP_ENVIADO',
            ], OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_COMPLETADO,
        ).exists()
        return {
            'sent': False, 'outcome_unknown': anterior, 'endpoint': ENDPOINT,
            'local_status': 'Revisar envío SAP histórico antes de crear otro borrador.' if anterior else 'Pendiente de generar',
        }
    try:
        datos = json.loads(registro.OPL_COBSERVACION or '{}')
        if not isinstance(datos, dict):
            raise ValueError()
    except (ValueError, TypeError):
        return {'sent': False, 'outcome_unknown': True, 'endpoint': ENDPOINT, 'local_status': 'Revisar trazabilidad SAP inválida.'}
    response = datos.get('response') or {}
    creado = datos.get('estado') == 'CREADO'
    return {
        'sent': creado, 'outcome_unknown': datos.get('estado') in {'ENVIANDO', 'INCIERTO'},
        'endpoint': ENDPOINT, 'estado': datos.get('estado'),
        'docentry': response.get('DocEntry'), 'docnum': response.get('DocNum'),
        'local_status': 'Borrador de traslado creado' if creado else datos.get('estado', 'Pendiente'),
        'label': 'Borrador de traslado creado' if creado else datos.get('estado', 'Pendiente'),
        'sap_status': 'Borrador creado' if creado else 'No confirmado',
        'request_json': datos.get('payload') or {}, 'response_json': response,
        'company_db': datos.get('company_db'), 'status_code': datos.get('status_code'),
        'quantity': datos.get('peso_informado_guia_kg'),
        'usuario': registro.US_NID.username if registro.US_NID else '',
        'fecha_hora': timezone.localtime(registro.OPL_FFECHAREGISTRO).strftime('%d/%m/%Y %H:%M'),
    }


@citation_destination
def build_stock_transfer_draft_preview(citacion):
    preview = {
        'endpoint': ENDPOINT, 'document_type': 'StockTransferDrafts',
        'flow': SECUENCIA, 'ready_for_post': False, 'payload': {},
        'source_data': {'citacion': citacion.pk, 'empresa': citacion.EP_NID_id,
                        'pedido_sap_aplica': False, 'doc_entry': None, 'base_line': None},
        'errors': [], 'diagnostics': [], 'warnings': [], 'validations': [],
    }
    source = preview['source_data']
    from .transferencia_sbh import es_nuevo
    if es_nuevo(citacion):
        preview['errors'].append('La nueva Transferencia SBH no utiliza StockTransferDrafts.')
        return preview

    def error(campo, fuente, valor, mensaje):
        preview['errors'].append(mensaje)
        preview['diagnostics'].append({'field': campo, 'source': fuente, 'value': valor, 'message': mensaje})

    if not es_transferencia_sbh(citacion):
        error('secuencia', 'CITACION.SC_NID', None, 'El borrador solo corresponde a Recepción Transferencia de Empresa 2.')
        return preview
    detalle = getattr(citacion, 'detalle_operacional', None)
    destino = str(getattr(detalle, 'CDO_CESTANQUE_DESTINO', '') or '').strip()
    almacen = str(getattr(detalle, 'CDO_CALMACEN_DESTINO', '') or '').strip()
    source.update({'estanque_destino': destino, 'almacen': almacen, 'proveedor': 'No aplica (traslado de stock)'})
    valido, mensaje = validar_destino_recepcion_sbh(almacen, destino)
    if not valido:
        error('WarehouseCode', 'CITACION_DETALLE_OPERACIONAL.CDO_CESTANQUE_DESTINO', destino, mensaje)
    peso_raw = DATO_OPERACION.objects.filter(
        CI_NID=citacion, CAMP_NID__CA_CCODIGO=CAMPO_PESO,
    ).order_by('-id').values_list('DO_CVALOR', flat=True).first()
    peso = _decimal(peso_raw)
    source.update({'origen_cantidad': 'peso_guia', 'peso_informado_guia': float(peso) if peso else None})
    if not peso or peso > Decimal('1000000'):
        error('Quantity', f'DATO_OPERACION.{CAMPO_PESO}', peso_raw,
              'Falta un peso informado de guía válido y persistido por Asistente Recepción.')
    movimientos = list(CITACION_TRANSFERENCIA_DETALLE.objects.filter(
        CI_NID=citacion, EP_NID_id=2,
    ).order_by('CTD_NORDEN', 'id'))
    source['movimientos'] = [{
        'id': m.pk, 'item_code': m.CTD_CCODIGO_SAP, 'insumo': m.CTD_CINSUMO,
        'origen': m.CTD_CESTANQUE_ORIGEN, 'unidad': m.CTD_CUNIDAD_INVENTARIO,
        'cantidad_planificada': str(m.CTD_NCANTIDAD_A_MOVER),
        'propietario': m.CTD_CPROPIEDAD_PRODUCTO,
    } for m in movimientos]
    if not movimientos:
        error('StockTransferLines.Quantity', 'CITACION_TRANSFERENCIA_DETALLE', len(movimientos),
              'No existen movimientos persistidos para construir el traslado.')
    pesos_confirmados = {str(p.get('movimiento_id')): p for p in _pesos_confirmados(citacion) if isinstance(p, dict)}
    pesos_lineas = {}
    if len(movimientos) > 1:
        for m in movimientos:
            confirmado = pesos_confirmados.get(str(m.pk), {})
            peso_linea = _decimal(confirmado.get('peso_kg'))
            if (not peso_linea or confirmado.get('item_code') != m.CTD_CCODIGO_SAP
                    or confirmado.get('origen') != m.CTD_CESTANQUE_ORIGEN):
                error('StockTransferLines.Quantity', f'DATO_OPERACION.{CAMPO_PESOS_MOVIMIENTOS}', confirmado,
                      f'Falta peso de guía confirmado para movimiento #{m.pk} ({m.CTD_CCODIGO_SAP}, {m.CTD_CESTANQUE_ORIGEN}).')
            else:
                pesos_lineas[m.pk] = peso_linea
        if peso and sum(pesos_lineas.values()) != peso:
            error('Quantity', f'DATO_OPERACION.{CAMPO_PESOS_MOVIMIENTOS}', str(sum(pesos_lineas.values())),
                  'Los pesos por movimiento deben sumar el peso total confirmado por Asistente Recepción.')
    lineas = []
    for movimiento in movimientos:
        origen = movimiento.CTD_CESTANQUE_ORIGEN.strip()
        item = movimiento.CTD_CCODIGO_SAP.strip()
        unidad = _unidad(movimiento.CTD_CUNIDAD_INVENTARIO)
        factor = Decimal('1000') if unidad in {'mt', 'tm', 'toneladas metricas', 'tonelada metrica'} else (
            Decimal('1') if unidad in {'kg', 'kilogramos', 'kilogramo'} else None
        )
        if origen not in ALMACENES_DESTINO_RECEPCION_SBH['PROSESA'] or origen == destino:
            error('FromWarehouseCode', 'CITACION_TRANSFERENCIA_DETALLE.CTD_CESTANQUE_ORIGEN', origen,
                  'Estanque origen inválido o igual al destino.')
        if not item:
            error('ItemCode', 'CITACION_TRANSFERENCIA_DETALLE.CTD_CCODIGO_SAP', item, 'Falta ItemCode del movimiento.')
        if not factor:
            error('Quantity', 'CITACION_TRANSFERENCIA_DETALLE.CTD_CUNIDAD_INVENTARIO',
                  movimiento.CTD_CUNIDAD_INVENTARIO, 'No existe conversión segura de kg para la unidad de inventario persistida.')
        peso_linea = peso if len(movimientos) == 1 else pesos_lineas.get(movimiento.pk)
        if peso_linea and factor:
            cantidad = peso_linea / factor
            lineas.append({'ItemCode': item, 'Quantity': float(cantidad),
                           'FromWarehouseCode': origen, 'WarehouseCode': destino})
            if len(movimientos) == 1:
                source.update({'item_code': item, 'insumo': movimiento.CTD_CINSUMO,
                           'origen': origen, 'quantity': float(cantidad),
                           'unidad_inventario': movimiento.CTD_CUNIDAD_INVENTARIO})
    if preview['errors']:
        return preview
    preview['payload'] = {
        'DocObjectCode': '67', 'DocDate': timezone.localdate().isoformat(),
        'ToWarehouse': destino,
        'Reference1': 'TERRAVIEW', 'Reference2': str(citacion.pk),
        'Comments': f'Recepción Transferencia SBH #{citacion.pk}; guía {citacion.CI_CNUMERODOCUMENTO or ""}',
        'StockTransferLines': lineas,
    }
    if len({l['FromWarehouseCode'] for l in lineas}) == 1:
        preview['payload']['FromWarehouse'] = lineas[0]['FromWarehouseCode']
    preview['validations'] = [
        'Traslado de stock sin pedido SAP: no requiere DocEntry, BaseEntry ni BaseLine.',
        f'Cantidades SAP calculadas desde {peso} kg persistidos y pesos confirmados por movimiento cuando corresponde.',
    ]
    preview['warnings'].append('Borrador: no mueve stock. No se seleccionan lotes ni ubicaciones internas automáticamente.')
    preview['ready_for_post'] = True
    return preview


@citation_destination
def send_stock_transfer_draft_to_sap(citacion, usuario):
    """Solo la acción explícita de crear envía; preview nunca llama a esta función."""
    if not es_transferencia_sbh(citacion):
        return {'success': False, 'message': 'Secuencia no autorizada para borrador de traslado.'}
    with transaction.atomic():
        citacion = CITACION.objects.select_for_update(of=('self',)).select_related(
            'SC_NID', 'EP_NID', 'PL_NID', 'detalle_operacional',
        ).get(pk=citacion.pk, EP_NID_id=2)
        estado = estado_borrador_transferencia(citacion)
        if estado.get('sent') or estado.get('outcome_unknown'):
            return {'success': False, 'message': 'Existe un envío previo. No se creará otro borrador sin conciliación.', 'status': estado}
        preview = build_stock_transfer_draft_preview(citacion)
        if not preview['ready_for_post']:
            return {'success': False, 'message': preview['errors'][0], 'preview': preview}
        try:
            config = load_config(2, for_write=True)
        except Exception:
            LOG.exception('Configuración SAP de traslado inválida, citacion=%s', citacion.pk)
            return {'success': False, 'message': 'La configuración SAP no permite crear el borrador. Contacte a TI.', 'preview': preview}
        audit = {'estado': 'ENVIANDO', 'endpoint': ENDPOINT, 'payload': preview['payload'],
                 'peso_informado_guia_kg': preview['source_data']['peso_informado_guia'],
                 'company_db': config.company_db, 'response': {}}
        registro = OPERACION_PLANTA_LOG.objects.create(
            CI_NID=citacion, EP_NID=citacion.EP_NID, PL_NID=citacion.PL_NID, US_NID=usuario,
            OPL_CPASO=PASO_ENVIO, OPL_CPERFIL_RESPONSABLE='ASISTENTE C D',
            OPL_CESTADO=OPERACION_PLANTA_LOG.ESTADO_PENDIENTE,
            OPL_COBSERVACION=json.dumps(audit),
        )
    client = SapServiceLayerClient(config)
    post_iniciado = False
    try:
        client.login()
        post_iniciado = True
        resultado = client.post_json('StockTransferDrafts', preview['payload'], diagnostic_context='POST StockTransferDrafts')
        response = resultado.get('data') or {}
        if not response.get('DocEntry'):
            raise ValueError('SAP respondió sin DocEntry del borrador; resultado incierto.')
        audit.update(estado='CREADO', response=response, status_code=resultado.get('status_code'))
    except Exception as exc:
        status_code = getattr(getattr(exc, 'response', None), 'status_code', None)
        rechazado = not post_iniciado or isinstance(exc, HTTPError) and status_code and 400 <= status_code < 500
        audit.update(estado='RECHAZADO' if rechazado else 'INCIERTO', error=str(exc), status_code=status_code)
        LOG.exception('Fallo borrador de traslado SBH citacion=%s log=%s', citacion.pk, registro.pk)
    finally:
        registro.OPL_COBSERVACION = json.dumps(audit, ensure_ascii=False, default=str)
        registro.OPL_CESTADO = (OPERACION_PLANTA_LOG.ESTADO_COMPLETADO
                               if audit['estado'] == 'CREADO' else OPERACION_PLANTA_LOG.ESTADO_PENDIENTE)
        registro.save(update_fields=['OPL_COBSERVACION', 'OPL_CESTADO'])
        client.logout()
    creado = audit['estado'] == 'CREADO'
    return {
        'success': creado, 'endpoint': ENDPOINT, 'preview': preview,
        'request_json': preview['payload'], 'response': audit.get('response') or {},
        'status': estado_borrador_transferencia(citacion),
        'message': 'Borrador de traslado creado correctamente.' if creado else (
            'No fue posible crear el borrador.' if audit['estado'] == 'RECHAZADO'
            else 'Resultado SAP incierto. Contacte a TI antes de reintentar.'
        ),
    }
