"""Apertura local de P1 y lotes que se reutilizan en P3.

Reutiliza nomenclatura y campos SBH por indicación explícita de Operaciones.
No reutiliza el ajuste ni las transiciones de Estanque SBH.
"""
import json
import sys
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.home.models import CAMPO, CITACION, DATO_OPERACION, DETALLE_SECUENCIA, EMPRESA, ETAPA_LOG, INGRESO_SAP_SBH
from apps.home.services import apertura_lote as comun

CAMPO_APERTURA = 'NJ_P1_APERTURA_LOTE'
CAMPO_ASIGNACIONES = 'NJ_P1_ASIGNACIONES_LOTES'

# La ventana y las validaciones de captura se comparten; el ciclo SAP no.
CodigosSernapescaInvalidos = comun.CodigosSernapescaInvalidos
CatalogoSernapescaNoDisponible = comun.CatalogoSernapescaNoDisponible
SUI_COMUN_MAX_SAP = comun.SUI_COMUN_MAX_SAP
unidad_captura = comun.unidad_captura


def aplica(citacion):
    from apps.home.sap_recepcion_new_jersey import es_recepcion_new_jersey_p1_sap
    return bool(
        es_recepcion_new_jersey_p1_sap(citacion)
        and getattr(citacion.SC_NID, 'EP_NID_id', None) == 2
        and citacion.SC_NID.SE_BHABILITADO
        and getattr(citacion, 'PL_NID_id', None) and citacion.PL_NID.EP_NID_id == 2
        and citacion.PL_NID.PL_CTIPOCUPO == 'RECEPCION'
        and not citacion.PL_NID.PL_BARCHIVADO
    )


def puede_leer(usuario, citacion):
    from apps.home import views
    return bool(aplica(citacion) and usuario.is_active
                and views._usuario_tiene_acceso_empresa(usuario, 2)
                and views.usuario_puede_leer_documento_operacion_planta(usuario, 2))


def puede_editar(usuario, citacion):
    from apps.home import views, sap_recepcion_new_jersey as nj
    if not (aplica(citacion) and usuario.is_active
            and views.usuario_es_asistente_recepcion(usuario)
            and views._usuario_tiene_acceso_empresa(usuario, 2)
            and citacion.CI_BHABILITADO and not citacion.CI_BARCHIVADO
            and citacion.CI_CESTADO != 'TERMINADO'):
        return False
    estado = nj.get_purchase_delivery_note_new_jersey_p1_status(citacion)
    codigo = nj.technical._clean_int(estado.get('status_code'))
    # Una apertura nueva ya capturada puede corregirse tras rechazo explícito
    # en la etapa compatible de CD; no habilita regularización de históricos.
    pasos = [2]
    if codigo and 400 <= codigo < 500 and cargar(citacion)['version']:
        pasos.append(3)
    return bool(
        not estado['sent'] and not estado.get('outcome_unknown')
        and DETALLE_SECUENCIA.objects.filter(
            EP_NID_id=2, SC_NID=citacion.SC_NID, ET_NID=citacion.ETAPA_ACTUAL,
            SE_NPASO__in=pasos, SE_BHABILITADO=True).exists()
        and ETAPA_LOG.objects.filter(
            EP_NID_id=2, CI_NID=citacion, SC_NID=citacion.SC_NID,
            ET_NID=citacion.ETAPA_ACTUAL, EL_FFECHAFIN=None).exists()
    )


def captura_en_mt(citacion):
    return aplica(citacion)


def sui_comun_aplica(citacion):
    return comun.sui_comun_aplica(citacion, servicio=sys.modules[__name__])


def sui_ingreso(citacion):
    return comun.sui_ingreso(citacion, servicio=sys.modules[__name__])


def estado_sui(citacion):
    return comun.estado_sui(citacion, servicio=sys.modules[__name__])


def confirmar_sui(citacion, usuario, valor):
    return comun.confirmar_sui(citacion, usuario, valor, servicio=sys.modules[__name__])


def detalle_para_captura(citacion, detalle):
    return comun.detalle_para_captura(citacion, detalle, servicio=sys.modules[__name__])


def requisito(citacion, *args, **kwargs):
    return True if aplica(citacion) else None


def cargar(citacion):
    registro = DATO_OPERACION.objects.filter(
        EP_NID_id=2, CI_NID=citacion, CAMP_NID__CA_CCODIGO=CAMPO_APERTURA,
    ).order_by('-pk').first()
    if not registro:
        return {'version': 0, 'numero_guia': '', 'unidad': '', 'grupos': []}
    try:
        detalle = json.loads(registro.DO_CVALOR)
        if (not isinstance(detalle, dict) or not isinstance(detalle.get('grupos'), list)
                or type(detalle.get('version')) is not int or detalle['version'] < 1
                or not isinstance(detalle.get('numero_guia'), str)):
            raise ValueError
        comun.validar(detalle)
        if any(not isinstance(g.get('referencia'), str) for g in detalle['grupos']):
            raise ValueError
        return detalle
    except (TypeError, ValueError, ValidationError):
        # Permite visualizar el registro sin interpretar datos dañados como una apertura nueva.
        return {'version': 0, 'numero_guia': '', 'unidad': '', 'grupos': [],
                'error_apertura': 'La apertura guardada es ilegible. Solicite regularización a soporte.'}


def detalle_con_sui_comun(citacion, detalle, **kwargs):
    return comun.detalle_con_sui_comun(citacion, detalle, servicio=sys.modules[__name__], **kwargs)


def identidad(citacion):
    from apps.home import sap_recepcion_new_jersey as nj
    operacion = nj._operacion(citacion)
    detalle = nj.technical._latest_detail(citacion)
    base_entry = nj.technical._clean_int(
        getattr(operacion, 'ONJ_CBASE_ENTRY', '') or nj.technical._resolve_doc_entry(citacion, detalle))
    base_line = str(getattr(operacion, 'ONJ_CBASE_LINE', '') or '').strip()
    if not base_entry:
        raise ValidationError('Falta el pedido SAP del ingreso New Jersey. Regularice la planificación antes de guardar.')
    return {'citacion': citacion.pk, 'empresa': 2,
            'secuencia': citacion.SC_NID_id,
            'item_code': nj.resolver_item_code_new_jersey_p1(citacion),
            'base_entry': base_entry, 'base_line': base_line}


@transaction.atomic
def guardar(citacion, usuario, datos, unidad=None, *, pedido_sap=None):
    citacion = CITACION.objects.select_for_update(of=('self',)).select_related(
        'PL_NID', 'SC_NID').get(pk=citacion.pk)
    if not puede_editar(usuario, citacion):
        raise ValidationError('Solo Asistente de Recepción puede guardar en Ingreso de camión New Jersey, antes del envío SAP. Reabra el ingreso o solicite regularización si ya avanzó.')
    anterior = cargar(citacion)
    if anterior.get('error_apertura'):
        raise ValidationError(anterior['error_apertura'])
    if not isinstance(datos, dict) or datos.get('version') != anterior['version']:
        raise ValidationError('La apertura cambió en otra ventana. Recargue antes de guardar.')
    if not estado_sui(citacion)['sui_confirmado']:
        raise ValidationError(comun.SUI_SIN_CONFIRMAR)
    if any(str(valor or '').strip() and unidad_captura(valor) != 'MT'
           for valor in (unidad, datos.get('unidad'))):
        raise ValidationError('Recepción New Jersey captura las cantidades de Apertura de lotes solo en MT.')
    if anterior['version'] and not unidad_captura(anterior.get('unidad')):
        raise ValidationError('Las cantidades historicas no tienen unidad confirmada. Verifique su unidad de origen antes de guardar.')
    anterior = detalle_para_captura(citacion, anterior)
    unidad = 'MT'
    datos = detalle_con_sui_comun(citacion, datos, obligatorio=True)
    limpio = comun.validar(datos)
    previos = {g['id']: g for g in anterior['grupos']}
    siguiente = anterior.get('siguiente_referencia', len(previos) + 1)
    for grupo in limpio['grupos']:
        previo = previos.get(grupo['id'])
        grupo['referencia'] = previo['referencia'] if previo else comun.referencia(siguiente)
        grupo['lotes_sap'] = []
        if not previo:
            siguiente += 1
    productos = comun.validar_catalogo_sernapesca(limpio['grupos'])
    limpio.update(version=anterior['version'] + 1, unidad=unidad, sui_comun=datos['sui_comun'],
                  productos_sernapesca=productos, identidad=identidad(citacion),
                  siguiente_referencia=siguiente, actualizado=timezone.now().isoformat(),
                  usuario_id=usuario.pk)
    campo, _ = CAMPO.objects.get_or_create(
        EP_NID_id=2, CA_CCODIGO=CAMPO_APERTURA,
        defaults={'US_NID': usuario, 'CA_CTIPO': 'TEXTO', 'CA_CETIQUETA': 'Apertura de lote New Jersey P1',
                  'CA_BHABILITADO': True, 'CA_BOBLIGATORIO': False, 'CA_BASIGNARVALOR': False})
    DATO_OPERACION.objects.update_or_create(
        CI_NID=citacion, CAMP_NID=campo,
        defaults={'SC_NID': citacion.SC_NID, 'EP_NID_id': 2, 'ET_NID': citacion.ETAPA_ACTUAL,
                  'US_NID': usuario, 'DO_CVALOR': json.dumps(limpio, ensure_ascii=False),
                  'DO_FFECHAREGISTRO': timezone.now()})
    return limpio


def resumen(citacion):
    detalle = cargar(citacion)
    total_mt, error_total = None, detalle.get('error_apertura', '')
    if detalle['version'] and not error_total:
        try:
            filas = [fila for grupo in detalle['grupos'] for fila in grupo['filas']]
            cantidades = comun.cantidades_en_unidad_sap(filas, detalle['unidad'], 'MT')
            total_mt = format(sum(cantidades, Decimal('0')), 'f')
        except (ValueError, ValidationError) as exc:
            error_total = str(exc)
    return {'estado': detalle.get('error_apertura') or ('Apertura guardada en TerraView'
            if detalle['version'] else 'Sin apertura; regularización pendiente si ya está en curso'),
            'grupos': len(detalle['grupos']), 'version': detalle['version'],
            'total_mt': total_mt, 'error_total': error_total}


def validar_total_revision(citacion, peso_guia_kg):
    """Exige la apertura guardada y compara en MT, sin reservar lotes ni consultar SAP."""
    datos = resumen(citacion)
    if datos['error_total']:
        raise ValidationError(datos['error_total'])
    if not datos['version']:
        raise ValidationError('Guarda la apertura de lotes New Jersey antes de enviar a Asistente_C_D.')
    if datos['version']:
        guia_mt = Decimal(str(peso_guia_kg)) / Decimal('1000')
        if Decimal(datos['total_mt']) != guia_mt:
            raise ValidationError(
                f"La apertura suma {datos['total_mt']} MT y la guía informa {guia_mt:f} MT. "
                'Corrige la apertura o el peso informado antes de enviar a Asistente_C_D.')


def validar_para_contabilizar(citacion, cantidad_mt):
    """Conserva originales y exige igualdad exacta. No ajusta ninguna fila."""
    if not aplica(citacion):
        raise ValidationError('La apertura solo aplica a Recepción New Jersey P1 de SBH.')
    detalle = cargar(citacion)
    if detalle.get('error_apertura'):
        raise ValidationError(detalle['error_apertura'])
    if not detalle['version']:
        raise ValidationError('Falta apertura de lotes New Jersey. Asistente de Recepción debe guardarla en Ingreso de camión. Si el camión ya avanzó, solicite a Operaciones regularizar el caso; el tratamiento de registros en curso está pendiente. No se contabilizó.')
    if detalle.get('identidad') != identidad(citacion):
        raise ValidationError('La apertura no corresponde al artículo, pedido o ingreso vigente. Solicite regularización; no se contabilizó.')
    detalle = detalle_para_captura(citacion, detalle)
    detalle = detalle_con_sui_comun(citacion, detalle, obligatorio=True)
    limpio = comun.validar(detalle)
    # validar() depura las referencias del cliente; aquí provienen del registro persistido.
    for grupo, guardado in zip(limpio['grupos'], detalle['grupos']):
        grupo['referencia'] = guardado['referencia']
    comun.validar_catalogo_sernapesca(limpio['grupos'])
    filas = [f for g in limpio['grupos'] for f in g['filas']]
    try:
        cantidades = comun.cantidades_en_unidad_sap(filas, detalle.get('unidad'), 'MT')
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    if sum(cantidades, Decimal('0')) != Decimal(str(cantidad_mt)):
        raise ValidationError('La suma de lotes no coincide con la cantidad de guía a contabilizar en MT. Corrija la apertura con Asistente de Recepción o solicite regularización. La regla de ajuste New Jersey está pendiente; no se ajustó ningún lote ni se contabilizó.')
    if len(filas) > 99:
        raise ValidationError('La nomenclatura SBH permite hasta 99 lotes por línea.')
    return detalle, filas, cantidades


@transaction.atomic
def preparar_lotes(citacion, usuario, cantidad_mt):
    """Reserva candidatos locales estables. No crea documentos ni lotes en SAP."""
    from apps.home.services import apertura_lote_nomenclatura as nombres
    from apps.home.services.apertura_lote_sap import codigos_hana, codigos_terraview
    from apps.home.sap_recepcion_new_jersey import get_purchase_delivery_note_new_jersey_p1_status
    # El cierre de Estanque SBH usa este mismo bloqueo para reservar códigos.
    EMPRESA.objects.select_for_update().get(pk=2)
    citacion = CITACION.objects.select_for_update(of=('self',)).select_related('SC_NID', 'PL_NID').get(pk=citacion.pk)
    estado = get_purchase_delivery_note_new_jersey_p1_status(citacion)
    if estado['sent']:
        return lotes_confirmados_p1(citacion, estado)
    if estado.get('outcome_unknown'):
        raise ValidationError('El ingreso SAP está en envío o pendiente de conciliación. No se reasignarán los lotes.')
    detalle, filas, cantidades = validar_para_contabilizar(citacion, cantidad_mt)
    item = detalle['identidad']['item_code']
    campo, _ = CAMPO.objects.get_or_create(
        EP_NID_id=2, CA_CCODIGO=CAMPO_ASIGNACIONES,
        defaults={'US_NID': usuario, 'CA_CTIPO': 'TEXTO', 'CA_CETIQUETA': 'Asignaciones lotes New Jersey P1',
                  'CA_BHABILITADO': True, 'CA_BOBLIGATORIO': False, 'CA_BASIGNARVALOR': False})
    # Serializa las reservas New Jersey, incluso entre citaciones diferentes.
    CAMPO.objects.select_for_update().get(pk=campo.pk)
    registro = DATO_OPERACION.objects.filter(CI_NID=citacion, CAMP_NID=campo).first()
    previo = json.loads(registro.DO_CVALOR) if registro else {}
    reservas = codigos_hana(item)
    ocupados = reservas['OBTN'] | reservas['ODBN'] | codigos_terraview(item, citacion)
    for ingreso in INGRESO_SAP_SBH.objects.exclude(CI_NID=citacion):
        for linea in ingreso.payload.get('DocumentLines', []):
            if linea.get('ItemCode') == item:
                ocupados.update(b['BatchNumber'] for b in linea.get('BatchNumbers', []))
        cierre = ingreso.preparacion.get('lotes_cierre') or {}
        # Los candidatos de cierre también se reservan antes del POST definitivo.
        ocupados.update(b['BatchNumber'] for b in cierre.get('batch_numbers', []))
    for dato in DATO_OPERACION.objects.filter(EP_NID_id=2, CAMP_NID=campo).exclude(CI_NID=citacion):
        otro = json.loads(dato.DO_CVALOR)
        if otro.get('item_code') == item:
            ocupados.update(b['BatchNumber'] for b in otro.get('batches', []))
    if previo.get('version') == detalle['version'] and previo.get('identidad') == detalle['identidad']:
        batches = previo.get('batches') or []
        atributos_vigentes = len(batches) == len(filas) and all(
            Decimal(str(batch.get('Quantity'))) == cantidad
            and batch.get('ManufacturingDate') == fila['elaboracion']
            and batch.get('ExpiryDate') == fila['vencimiento']
            and batch.get('U_SUI') == fila['sui_reporte']
            and batch.get('U_ItemSerna') == fila['sernapesca']
            for batch, fila, cantidad in zip(batches, filas, cantidades))
        if atributos_vigentes and not ocupados.intersection(b['BatchNumber'] for b in batches):
            return batches
    numero = nombres.correlativo(item)
    while True:
        codigos = [nombres.componer('PD', item, numero, 1, i + 1) for i in range(len(filas))]
        if not ocupados.intersection(codigos):
            break
        numero += 1
    batches = [dict(BatchNumber=codigo, Quantity=float(cantidad),
                    ManufacturingDate=fila['elaboracion'], ExpiryDate=fila['vencimiento'],
                    U_SUI=fila['sui_reporte'], U_ItemSerna=fila['sernapesca'], BaseLineNumber=0)
               for codigo, fila, cantidad in zip(codigos, filas, cantidades)]
    DATO_OPERACION.objects.update_or_create(
        CI_NID=citacion, CAMP_NID=campo,
        defaults={'EP_NID_id': 2, 'SC_NID': citacion.SC_NID, 'ET_NID': citacion.ETAPA_ACTUAL,
                  'US_NID': usuario, 'DO_FFECHAREGISTRO': timezone.now(),
                  'DO_CVALOR': json.dumps({'version': detalle['version'], 'identidad': detalle['identidad'],
                      'item_code': item, 'batches': batches,
                      'payload': {'DocumentLines': [{'ItemCode': item, 'BatchNumbers': batches}]},
                      'asignaciones': [{'batch_number': b['BatchNumber']} for b in batches]}, ensure_ascii=False)})
    return batches


def lotes_confirmados_p1(citacion, status):
    """Fuente de P3: solicitud del documento definitivo confirmado, nunca la apertura editable."""
    if not status.get('sent'):
        raise ValidationError('P1 no tiene un ingreso definitivo SAP confirmado.')
    lineas = (status.get('request_json') or {}).get('DocumentLines') or []
    if len(lineas) != 1 or not lineas[0].get('BatchNumbers'):
        raise ValidationError('El ingreso histórico P1 no conserva el detalle de lotes. Solicite conciliación del documento SAP; no se inventarán lotes.')
    batches = lineas[0]['BatchNumbers']
    cantidades = [Decimal(str(b['Quantity'])) for b in batches]
    codigos = [b['BatchNumber'] for b in batches]
    if (len(set(codigos)) != len(codigos) or any(not c.is_finite() or c <= 0 for c in cantidades)
            or sum(cantidades, Decimal('0')) != Decimal(str(lineas[0]['Quantity']))):
        raise ValidationError('El detalle de lotes confirmado de P1 es inconsistente. Solicite conciliación SAP.')
    return batches
