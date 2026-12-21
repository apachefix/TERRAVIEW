"""Apertura de lotes del ingreso real Prosesa Piso 1."""
import json
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from apps.home.models import CITACION, DATO_OPERACION, EMPRESA
from apps.home.services import apertura_lote as apertura

CAMPO_ASIGNACIONES = 'PROSESA_P1_ASIGNACIONES_LOTES'


def requisito(citacion, detalle):
    valor = getattr(detalle, 'CDO_BREQUIERE_APERTURA_LOTE', False)
    return apertura.requisito(citacion) if valor is None else valor


def peso_mt(citacion):
    from apps.integrations.sap_b1 import sap_recepcion as sap
    return sap.convertir_peso_salida_kg_a_cantidad_sap_mt(
        sap._as_decimal(sap._dato_valor(citacion, sap.CAMPO_PESO_INFORMADO_GUIA)))


def validar(citacion, cantidad):
    detalle = apertura.cargar(citacion)
    if not detalle.get('version'):
        raise ValidationError('Falta guardar Apertura de lotes. Solicite a Asistente Recepción completar la apertura.')
    if not apertura.unidad_captura(detalle.get('unidad')):
        raise ValidationError('La apertura tiene cantidades sin unidad confirmada. Solicite regularización.')
    detalle = apertura.detalle_para_captura(citacion, detalle)
    detalle = apertura.detalle_con_sui_comun(citacion, detalle, obligatorio=True)
    limpio = apertura.validar(detalle)
    filas = [fila for grupo in limpio['grupos'] for fila in grupo['filas']]
    cantidades = apertura.cantidades_en_unidad_sap(filas, detalle['unidad'], 'MT')
    total = sum(cantidades, Decimal('0'))
    if cantidad is None or total != cantidad:
        raise ValidationError(f'La apertura suma {total:f} MT y debe coincidir con el peso informado de guía ({cantidad or 0} MT). Solicite corregir la apertura o la guía.')
    if len(filas) > 99:
        raise ValidationError('La nomenclatura SBH permite hasta 99 lotes por línea.')
    return detalle, limpio, filas, cantidades


def asignaciones(citacion):
    registro = DATO_OPERACION.objects.filter(CI_NID=citacion, EP_NID_id=2,
        CAMP_NID__CA_CCODIGO=CAMPO_ASIGNACIONES).order_by('-pk').first()
    return json.loads(registro.DO_CVALOR) if registro else {}


def resumen(citacion, detalle_operacional):
    requerido = requisito(citacion, detalle_operacional)
    if requerido is False:
        return {'requerida': False, 'valida': True}
    salida = {'requerida': requerido, 'valida': False, 'filas': [], 'total': '', 'unidad': 'MT'}
    if requerido is not True:
        salida['error'] = 'No fue posible confirmar si el pedido requiere apertura de lote. Revise la planificación.'
        return salida
    try:
        detalle = apertura.cargar(citacion)
        if detalle.get('version'):
            presentado = apertura.detalle_para_captura(citacion, detalle)
            analisis = apertura.analizar_detalle(presentado)
            salida.update(total=analisis['total'], unidad=analisis['unidad'])
            previo = asignaciones(citacion)
            codigos = {a['fila_id']: a['batch_number'] for a in previo.get('asignaciones', [])} if previo.get('version') == detalle['version'] else {}
            from apps.integrations.sap_b1 import sap_recepcion
            estado = sap_recepcion.get_purchase_delivery_note_prosesa_piso_1_status(citacion)
            enviados = {b['BatchNumber'] for linea in estado.get('request_json', {}).get('DocumentLines', [])
                        for b in linea.get('BatchNumbers', [])} if estado.get('sent') else set()
            for grupo in presentado['grupos']:
                for fila in grupo['filas']:
                    codigo = codigos.get(fila['id'], '')
                    salida['filas'].append({**fila, 'grupo': grupo.get('referencia'), 'codigo_sap': codigo,
                                            'codigo_confirmado': codigo in enviados})
        validar(citacion, peso_mt(citacion))
        salida['valida'] = True
    except (ValidationError, ValueError, TypeError, KeyError, ArithmeticError) as exc:
        salida['error'] = ' '.join(exc.messages) if isinstance(exc, ValidationError) else 'La apertura contiene datos inválidos. Solicite a Asistente Recepción revisarla.'
    return salida


@transaction.atomic
def preparar(citacion, cantidad, docentry, item, baseline):
    """Reserva candidatos de todas las filas con la nomenclatura SBH vigente."""
    from apps.home import views
    from apps.home.services import apertura_lote_nomenclatura as nombres
    from apps.home.services.apertura_lote_sap import codigos_hana, codigos_terraview
    EMPRESA.objects.select_for_update().get(pk=2)
    citacion = CITACION.objects.select_for_update(of=('self',)).get(pk=citacion.pk)
    detalle, limpio, filas, cantidades = validar(citacion, cantidad)
    if item != citacion.detalle_operacional.CDO_CCODIGO_SAP:
        raise ValidationError('La línea SAP no corresponde al producto planificado.')
    identidad = {'docentry': docentry, 'item_code': item, 'line_num': baseline}
    pedido = detalle.get('pedido_sap') or {}
    if pedido and (str(pedido.get('docentry')) != str(docentry) or pedido.get('item_code') != item
                   or str(pedido.get('line_num')) != str(baseline)):
        raise ValidationError('La apertura pertenece a otra línea del pedido SAP. Solicite regularización.')
    apertura.validar_catalogo_sernapesca(limpio['grupos'])
    previo = asignaciones(citacion)
    reservas = codigos_hana(item)
    ocupados = reservas['OBTN'] | reservas['ODBN'] | codigos_terraview(item, citacion)
    if previo.get('version') == detalle['version'] and previo.get('identidad') == identidad:
        batches = previo.get('batches', [])
        if (len(batches) == len(filas) and not ocupados.intersection(b['BatchNumber'] for b in batches)
                and all(Decimal(str(b['Quantity'])) == q and b['U_SUI'] == f['sui_reporte']
                        and b['U_ItemSerna'] == f['sernapesca'] and b['ManufacturingDate'] == f['elaboracion']
                        and b['ExpiryDate'] == f['vencimiento'] for b, f, q in zip(batches, filas, cantidades))):
            return batches
    numero = nombres.correlativo(item)
    while True:
        codigos = [nombres.componer('PD', item, numero, 1, i + 1) for i in range(len(filas))]
        if not ocupados.intersection(codigos):
            break
        numero += 1
    batches = [dict(BatchNumber=codigo, Quantity=float(q), ManufacturingDate=f['elaboracion'],
                    ExpiryDate=f['vencimiento'], U_SUI=f['sui_reporte'], U_ItemSerna=f['sernapesca'],
                    BaseLineNumber=0) for codigo, f, q in zip(codigos, filas, cantidades)]
    registro = {'version': detalle['version'], 'identidad': identidad, 'batches': batches,
                'payload': {'DocumentLines': [{'ItemCode': item, 'BatchNumbers': batches}]},
                'asignaciones': [{'fila_id': f['id'], 'batch_number': b['BatchNumber']}
                                 for f, b in zip(filas, batches)]}
    views.guardar_dato_operacion_codigo(citacion, CAMPO_ASIGNACIONES, json.dumps(registro),
                                       citacion.US_NID, etiqueta='Asignaciones lotes Prosesa Piso 1')
    return batches
