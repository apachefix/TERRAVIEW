"""Preparación de borradores de prueba SBH, exclusivamente en QA."""
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection
from django.utils import timezone
from requests import HTTPError

from apps.home import sap_di_api
from apps.home.models import DATO_OPERACION
from apps.home.services import apertura_lote as local
from apps.home.services import apertura_lote_nomenclatura as nomenclatura
from apps.home.services import trazabilidad_sernapesca as traza
from apps.integrations.sap_b1 import sap_recepcion as technical
from apps.integrations.sap_b1.sap_config import normalize_sap_environment
from apps.integrations.sap_b1.features import qa_feature_enabled
from apps.integrations.sap_b1.service_layer_probe import SapServiceLayerClient, load_config

CAMPO = 'SBH_APERTURA_BORRADOR_QA'
AVISO = 'Datos Sernapesca guardados por lote. Ingreso pendiente de contabilización.'


def huella_payload(payload):
    contenido = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(contenido.encode('utf-8')).hexdigest()


def configuracion_qa():
    environment = normalize_sap_environment(empresa_id=2)
    if environment != 'QA' or not qa_feature_enabled(2, 'SAP_RECEPCION_PREVIEW_ENABLED'):
        raise ValidationError(f'Esta herramienta requiere SAP QA efectivo de SBH y SAP_RECEPCION_PREVIEW_ENABLED=True; ambiente actual: {environment}.')
    config = load_config(2, for_write=True)
    qa = sap_di_api._configured_hana_schema('SAP_DRAFT_QA_COMPANY_DB')
    hana = technical.load_hana_config(empresa_id=2).get('CompanyDB')
    if not qa or config.company_db != qa or hana != qa:
        raise ValidationError('Service Layer y HANA deben seleccionar la misma sociedad SBH QA.')
    return config


@contextmanager
def bloqueo(item_code):
    # Bloqueo de sesión: permite persistir la intención antes de cada llamada SAP.
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(hashtext(%s), hashtext(%s))', ['TV_APERTURA_QA', item_code])
        adquirido = cursor.fetchone()[0]
    if not adquirido:
        raise ValidationError('Ya existe una preparación en curso para este artículo.')
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(hashtext(%s), hashtext(%s))', ['TV_APERTURA_QA', item_code])


def estado(citacion):
    registro = DATO_OPERACION.objects.filter(CI_NID=citacion, EP_NID_id=2, CAMP_NID__CA_CCODIGO=CAMPO).first()
    return json.loads(registro.DO_CVALOR) if registro else {}


def persistir(citacion, usuario, datos):
    from apps.home.models import CAMPO as Campo
    campo, _ = Campo.objects.get_or_create(EP_NID_id=2, CA_CCODIGO=CAMPO, defaults={
        'US_NID': usuario, 'CA_CTIPO': 'TEXTO', 'CA_CETIQUETA': 'Preparación borrador SAP QA',
        'CA_BHABILITADO': True, 'CA_BOBLIGATORIO': False, 'CA_BASIGNARVALOR': False})
    DATO_OPERACION.objects.update_or_create(CI_NID=citacion, SC_NID=citacion.SC_NID, CAMP_NID=campo,
        defaults={'EP_NID_id': 2, 'ET_NID': citacion.ETAPA_ACTUAL, 'US_NID': usuario,
                  'DO_CVALOR': json.dumps(local.depurar(datos), ensure_ascii=False), 'DO_FFECHAREGISTRO': timezone.now()})


def conciliar_historial(citacion, intento_id, documento):
    registro = DATO_OPERACION.objects.filter(CI_NID=citacion, EP_NID_id=2,
                                            CAMP_NID__CA_CCODIGO=local.CAMPO_RESULTADO).first()
    if not registro:
        return
    historial = json.loads(registro.DO_CVALOR)
    for intento in historial:
        if intento['id'] == intento_id and intento['estado'] == 'no_confirmado':
            intento['respuesta_inicial'] = intento['respuesta']
            intento.update(estado='preparado', docentry=documento['DocEntry'],
                           respuesta={'DocEntry': documento['DocEntry'], 'lectura_posterior': documento, 'aviso': AVISO},
                           conciliado=timezone.now().isoformat())
    registro.DO_CVALOR = json.dumps(local.depurar(historial), ensure_ascii=False)
    registro.save(update_fields=['DO_CVALOR'])


def borradores(client):
    ruta = "Drafts?$select=DocEntry,DocumentLines&$filter=DocObjectCode eq 'oPurchaseDeliveryNotes'"
    while ruta:
        pagina = client.get_json(ruta, 'Revisión de lotes asignados a borradores QA')
        yield from pagina.get('value', [])
        ruta = pagina.get('odata.nextLink') or pagina.get('@odata.nextLink')
        if ruta and not ruta.startswith('Drafts?'):
            raise ValidationError('La paginación SAP debe permanecer en la colección Drafts.')


def codigos_ocupados(client, item, docentry=None):
    codigos = set()
    for draft in borradores(client):
        if draft['DocEntry'] == docentry:
            continue
        lineas = draft.get('DocumentLines') or []
        if lineas and not any(linea.get('ItemCode') == item for linea in lineas):
            continue
        # La colección no devuelve siempre BatchNumbers; comprobar el documento.
        documento = client.get_json(f"Drafts({int(draft['DocEntry'])})", 'Asignaciones existentes en borrador QA')
        codigos.update(batch.get('BatchNumber') for linea in documento.get('DocumentLines', [])
                       if linea.get('ItemCode') == item for batch in linea.get('BatchNumbers', []))
    return codigos


def codigos_hana(item):
    """Reservas de borradores (ODBN) y lotes ya materializados (OBTN) en SBH QA."""
    return {tabla: {fila['DistNumber'] for fila in sap_di_api._rows(
        f'SELECT "DistNumber" FROM "{tabla}" WHERE "ItemCode" = ?', [item], empresa_id=2)
        if fila.get('DistNumber')}
        for tabla in ('ODBN', 'OBTN')}


def codigos_terraview(item, citacion):
    """Asignaciones de otras citaciones SBH activas, incluso si su PATCH es incierto."""
    registros = DATO_OPERACION.objects.filter(
        EP_NID_id=2, CAMP_NID__CA_CCODIGO__in=[CAMPO, 'NJ_P1_ASIGNACIONES_LOTES', 'PROSESA_P1_ASIGNACIONES_LOTES'],
        CI_NID__CI_BARCHIVADO=False, CI_NID__CI_BHABILITADO=True,
    ).exclude(CI_NID=citacion)
    ocupados = set()
    for registro in registros:
        try:
            datos = json.loads(registro.DO_CVALOR)
        except (TypeError, ValueError) as exc:
            raise ValidationError('No se pudo verificar una asignación vigente de TerraView.') from exc
        lineas = (datos.get('payload') or {}).get('DocumentLines') or []
        if any(linea.get('ItemCode') == item for linea in lineas):
            ocupados.update(a['batch_number'] for a in datos.get('asignaciones') or []
                            if a.get('batch_number'))
    return ocupados


def codigos_reintento(datos, detalle, docentry):
    """Mantiene la relación fila-código de la misma versión y el mismo borrador."""
    if (not docentry or str(datos.get('docentry')) != str(docentry)
            or datos.get('version') != detalle.get('version')
            or datos.get('esquema') != nomenclatura.VERSION
            or not datos.get('asignaciones')):
        return None
    filas = [fila for grupo in detalle['grupos'] for fila in grupo['filas']]
    asignaciones = datos['asignaciones']
    por_fila = {a.get('fila_id'): a.get('batch_number') for a in asignaciones}
    codigos = [por_fila.get(fila['id']) for fila in filas]
    if (len(asignaciones) != len(filas) or not all(codigos)
            or len(set(codigos)) != len(codigos)
            or not isinstance((datos.get('nomenclatura') or {}).get('correlativo'), int)):
        raise ValidationError('Las asignaciones previas del borrador no coinciden con las filas guardadas.')
    return codigos


def datos_pedido(client, citacion, detalle):
    operacional = technical._latest_detail(citacion)
    docentry = technical._resolve_doc_entry(citacion, operacional)
    item = str(getattr(operacional, 'CDO_CCODIGO_SAP', '') or '').strip()
    pedido = client.get_json(f'PurchaseOrders({int(docentry)})', 'Pedido para apertura QA')
    lineas = [linea for linea in pedido.get('DocumentLines', []) if linea.get('ItemCode') == item]
    identidad = detalle.get('pedido_sap') or {}
    if str(identidad.get('docentry')) == str(docentry) and identidad.get('item_code') == item and identidad.get('line_num') is not None:
        lineas = [linea for linea in lineas if linea.get('LineNum') == identidad['line_num']]
    if len(lineas) != 1:
        raise ValidationError('SAP debe identificar una única línea del pedido guardado.')
    linea = lineas[0]
    if linea.get('UoMCode') != detalle['unidad'] or Decimal(str(linea.get('UnitsOfMeasurment'))) != 1:
        raise ValidationError('Confirme la unidad del pedido y un factor de inventario igual a uno.')
    articulo = client.get_json("Items('" + item.replace("'", "''") + "')", 'Gestión de lotes QA')
    if str(articulo.get('ManageBatchNumbers')).lower() != 'tyes':
        raise ValidationError('El artículo SAP debe estar gestionado por lotes.')
    return pedido, linea


def generar_patch(client, citacion, detalle, documento=None, datos_estado=None):
    raise ValidationError('La apertura de lotes SBH solo registra datos en TerraView.')
    sku = technical._latest_detail(citacion).CDO_CCODIGO_SAP
    requiere_serna = traza.condicion(sku, citacion.EP_NID_id)
    local.validar(detalle, para_sap=True, requiere_serna=requiere_serna is True)
    if not documento:
        raise ValidationError('Falta un borrador SAP asociado. La preparación solo actualiza un borrador existente.')
    pedido, pedido_linea = datos_pedido(client, citacion, detalle)
    longitudes = nomenclatura.campos_sernapesca(client)
    contexto = nomenclatura.contexto_documento(documento)
    item = pedido_linea['ItemCode']
    docentry = documento.get('DocEntry') if documento else None
    if documento:
        referencia = documento.get('NumAtCard') or ''
        if referencia.startswith('TVQA-AP-') and referencia != f'TVQA-AP-{citacion.pk}':
            raise ValidationError('El borrador QA pertenece a otra citación.')
        lineas = documento.get('DocumentLines') or []
        if (len(lineas) != 1 or lineas[0].get('ItemCode') != item
                or lineas[0].get('BaseEntry') != pedido['DocEntry']):
            raise ValidationError('El borrador de prueba debe tener una sola línea del artículo planificado.')
        linea_draft = lineas[0]
        if linea_draft.get('BaseLine') != pedido_linea['LineNum']:
            raise ValidationError('La línea del borrador difiere de la línea del pedido.')
    else:
        linea_draft = {'LineNum': 0}
    if any(batch.get('U_FolioSerna') for batch in linea_draft.get('BatchNumbers', [])):
        raise ValidationError('SAP ya tiene un folio manual en un lote. Complete el ajuste antes del folio; TerraView no modifica U_FolioSerna.')
    reservas_hana = codigos_hana(item)
    ocupados_otros = codigos_ocupados(client, item, docentry) | codigos_terraview(item, citacion)
    peso_real_kg = local.peso_real_confirmado_kg(citacion)
    ajuste = local.ajuste_pesaje(detalle, peso_real_kg)
    candidatos, asignaciones = [], []
    filas_detalle = [(grupo, fila) for grupo in detalle['grupos'] for fila in grupo['filas']]
    datos_estado = datos_estado if datos_estado is not None else estado(citacion)
    codigos = codigos_reintento(datos_estado, detalle, docentry)
    if codigos is not None:
        actuales = {batch.get('BatchNumber') for linea in documento.get('DocumentLines', [])
                   for batch in linea.get('BatchNumbers', []) if linea.get('ItemCode') == item}
        if (set(codigos) & (ocupados_otros | reservas_hana['OBTN'])
                or any(codigo in reservas_hana['ODBN'] and codigo not in actuales for codigo in codigos)):
            raise ValidationError('Un código del reintento quedó asignado fuera de este borrador SAP.')
        numero = datos_estado['nomenclatura']['correlativo']
    else:
        ocupados = ocupados_otros | reservas_hana['ODBN'] | reservas_hana['OBTN']
        numero_inicial = nomenclatura.correlativo(item)
        for numero in range(numero_inicial, numero_inicial + 100):
            codigos = [nomenclatura.componer(contexto['origen'], item, numero,
                       contexto['posicion_documento'], ordinal)
                       for ordinal in range(1, len(filas_detalle) + 1)]
            if len(set(codigos)) != len(codigos):
                raise ValidationError('La nomenclatura de dos sufijos admite hasta 99 lotes por línea SAP.')
            if any(codigo in ocupados for codigo in codigos):
                continue
            break
        else:
            raise ValidationError('No se encontró un correlativo SAP libre para los lotes de este artículo.')
    ordinal = 0
    for grupo in detalle['grupos']:
        for fila in grupo['filas']:
            ordinal += 1
            candidato = codigos[ordinal - 1]
            if len(fila['sernapesca']) > longitudes['U_ItemSerna']:
                raise ValidationError('Producto Sernapesca excede el largo admitido por SAP.')
            if len(fila.get('sui_reporte', '')) > longitudes['U_SUI']:
                raise ValidationError('N.º SUI/reporte excede el largo admitido por SAP por lote.')
            cantidad_ajustada = ajuste['cantidades'][fila['id']]
            lote = {'BatchNumber': candidato, 'Quantity': technical._json_safe(Decimal(cantidad_ajustada)),
                               'ManufacturingDate': fila['elaboracion'], 'ExpiryDate': fila['vencimiento'],
                               'BaseLineNumber': linea_draft['LineNum']}
            if fila['sernapesca']:
                lote['U_ItemSerna'] = fila['sernapesca']
            if fila.get('sui_reporte'):
                lote['U_SUI'] = fila['sui_reporte']
            candidatos.append(lote)
            asignaciones.append({'grupo_id': grupo['id'], 'fila_id': fila['id'], 'batch_number': candidato,
                                 'cantidad': cantidad_ajustada, 'cantidad_original': fila['cantidad'],
                                 'U_ItemSerna': fila['sernapesca'], 'U_SUI': fila.get('sui_reporte', ''),
                                 'posicion_lote': ordinal})
    total = Decimal(ajuste['total_real'] or ajuste['total_declarado'])
    local.validar_asignaciones(detalle, asignaciones, total, ajuste['cantidades'])
    payload = {'DocumentLines': [{'LineNum': linea_draft['LineNum'], 'ItemCode': item,
                                 'Quantity': technical._json_safe(total), 'BatchNumbers': candidatos}]}
    return {'method': 'PATCH', 'endpoint': f'/Drafts({docentry})' if docentry else '/Drafts(pendiente)',
            'payload': payload, 'huella_payload': huella_payload(payload),
            'asignaciones': asignaciones, 'ready_for_post': False,
            'ready_for_preparation': True, 'titulo': 'Previsualización de borrador QA · ingreso pendiente',
            'pendientes': [AVISO] + (['Ajuste de pesaje pendiente'] if ajuste['pendiente'] else []),
            'analisis': {**local.analizar_detalle(detalle), 'ajuste_pesaje': ajuste},
            'detalle_provisorio': detalle['grupos'], 'version_detalle': detalle['version'],
            'peso_real_kg': str(peso_real_kg) if peso_real_kg is not None else None,
            'nomenclatura': {**contexto, 'correlativo': numero, 'version': nomenclatura.VERSION}}


def diferencias_lectura(documento, payload, anterior=None):
    esperado = payload['DocumentLines'][0]
    lineas = documento.get('DocumentLines') or []
    if len(lineas) != 1 or lineas[0].get('ItemCode') != esperado['ItemCode']:
        return ['DocumentLines: falta la línea del artículo ' + esperado['ItemCode']]
    linea = lineas[0]
    diferencias = []
    if str(linea.get('Quantity')) != str(esperado['Quantity']):
        try:
            if Decimal(str(linea.get('Quantity'))) != Decimal(str(esperado['Quantity'])):
                diferencias.append('DocumentLines.Quantity')
        except Exception:
            diferencias.append('DocumentLines.Quantity')
    actuales = linea.get('BatchNumbers') or []
    if len(actuales) != len(esperado['BatchNumbers']):
        diferencias.append(f'BatchNumbers: se esperaban {len(esperado["BatchNumbers"])} lotes y SAP devolvió {len(actuales)}')
    por_codigo = {batch.get('BatchNumber'): batch for batch in actuales}
    for batch in esperado['BatchNumbers']:
        codigo = batch['BatchNumber']
        actual = por_codigo.get(codigo)
        if actual is None:
            diferencias.append(f'{codigo}: BatchNumber')
            continue
        try:
            if Decimal(str(actual.get('Quantity'))) != Decimal(str(batch['Quantity'])):
                diferencias.append(f'{codigo}: Quantity')
        except Exception:
            diferencias.append(f'{codigo}: Quantity')
        for campo in ('ManufacturingDate', 'ExpiryDate'):
            if str(actual.get(campo) or '')[:10] != str(batch[campo])[:10]:
                diferencias.append(f'{codigo}: {campo}')
        if actual.get('U_ItemSerna') != batch.get('U_ItemSerna'):
            diferencias.append(f'{codigo}: U_ItemSerna')
        if (actual.get('U_SUI') or '') != batch.get('U_SUI', ''):
            diferencias.append(f'{codigo}: U_SUI')
        # El folio lo ingresa SAP. Si ya existía, el reemplazo de la colección
        # debe conservar exactamente el valor leído antes del PATCH.
        previo = next((b for l in (anterior or {}).get('DocumentLines', [])
                       for b in l.get('BatchNumbers', []) if b.get('BatchNumber') == codigo), {})
        folio_previo = previo.get('U_FolioSerna') or batch.get('U_FolioSerna')
        if folio_previo and actual.get('U_FolioSerna') != folio_previo:
            diferencias.append(f'{codigo}: U_FolioSerna (folio manual no conservado)')
    return diferencias


def lectura_correcta(documento, payload):
    return not diferencias_lectura(documento, payload)


def construir_creacion_qa(citacion, detalle, pedido):
    """JSON único del POST inicial QA, usado por preview y por preparación."""
    total = Decimal(local.analizar_detalle(detalle)['total'])
    preview = technical.build_goods_receipt_draft_preview(citacion, cantidad_apertura_qa=total)
    if preview.get('errors'):
        raise ValidationError(preview['errors'])
    payload = deepcopy(preview['payload'])
    payload['NumAtCard'] = f'TVQA-AP-{citacion.pk}'
    payload['Comments'] = 'Prueba QA Apertura de lotes TerraView. Ingreso pendiente.'
    if pedido.get('DocCurrency') and Decimal(str(pedido.get('DocRate') or 0)) > 0:
        payload['DocCurrency'] = pedido['DocCurrency']
        payload['DocRate'] = pedido['DocRate']
    monedas = sap_di_api._rows('SELECT "MainCurncy", "SysCurrncy" FROM OADM', empresa_id=2)[0]
    fecha_documento = str(payload['DocDate'])[:10]
    tasas_documento = {}
    for moneda in {pedido.get('DocCurrency'), monedas['SysCurrncy']} - {monedas['MainCurncy'], None}:
        tasas = sap_di_api._rows('SELECT "Rate" FROM ORTT WHERE "Currency" = ? AND "RateDate" = ? AND "Rate" > 0',
                                [moneda, fecha_documento], empresa_id=2)
        if not tasas:
            raise ValidationError(f'Falta tasa QA de {moneda} para {fecha_documento}. El borrador conserva esa fecha.')
        tasa = technical._json_safe(Decimal(str(tasas[0]['Rate'])))
        tasas_documento[moneda] = tasa
        if moneda == pedido.get('DocCurrency'):
            payload['DocRate'] = tasa
    if len(payload.get('DocumentLines', [])) != 1:
        raise ValidationError('La prueba requiere un borrador de una sola línea.')
    payload['DocumentLines'][0].pop('BatchNumbers', None)
    payload['DocumentLines'][0].pop('LineTotal', None)
    return payload, {'fecha': fecha_documento, 'fuente': 'ORTT QA', 'tasas': tasas_documento}


def construir_actualizacion_pesaje(citacion, payload):
    raise ValidationError('La apertura de lotes SBH ya no actualiza borradores SAP.')
    """Integra el pesaje de salida al PATCH posterior sin recalcular sobre ajustes previos."""
    detalle = local.cargar(citacion)
    datos = estado(citacion)
    if not detalle.get('version') or datos.get('fase') != 'preparado' or datos.get('version') != detalle['version']:
        raise ValidationError('Prepare primero los lotes del detalle vigente en el borrador SAP.')
    peso_real_kg = local.peso_real_confirmado_kg(citacion)
    if peso_real_kg is None:
        raise ValidationError('Ajuste de pesaje pendiente: falta el peso neto real confirmado en Pesaje Salida.')
    ajuste = local.ajuste_pesaje(detalle, peso_real_kg)
    lotes_guardados = {b['BatchNumber']: b for l in datos['payload']['DocumentLines']
                      for b in l.get('BatchNumbers', [])}
    asignaciones = datos.get('asignaciones') or []
    filas = [fila for grupo in detalle['grupos'] for fila in grupo['filas']]
    if len(asignaciones) != len(filas) or len(lotes_guardados) != len(filas):
        raise ValidationError('El borrador no conserva un código SAP por cada lote guardado.')
    por_fila = {a['fila_id']: a for a in asignaciones}
    lotes = []
    for fila in filas:
        asignacion = por_fila.get(fila['id'])
        if not asignacion or asignacion['batch_number'] not in lotes_guardados:
            raise ValidationError('Falta la asignación SAP de un lote guardado.')
        lote = deepcopy(lotes_guardados[asignacion['batch_number']])
        lote['Quantity'] = technical._json_safe(Decimal(ajuste['cantidades'][fila['id']]))
        lote.pop('U_FolioSerna', None)
        lotes.append(lote)
    actualizado = deepcopy(payload)
    linea = actualizado['DocumentLines'][0]
    linea['Quantity'] = technical._json_safe(Decimal(ajuste['total_real']))
    linea['BatchNumbers'] = lotes
    return actualizado, ajuste


def preservar_folios_actualizacion(payload, documento):
    """Bloquea reemplazos que pudieran alterar un folio manual de SAP."""
    actualizado = deepcopy(payload)
    lineas = documento.get('DocumentLines') or []
    if len(lineas) != 1 or lineas[0].get('ItemCode') != actualizado['DocumentLines'][0]['ItemCode']:
        raise ValidationError('La línea del borrador cambió antes del ajuste de pesaje.')
    existentes = {b.get('BatchNumber'): b for b in lineas[0].get('BatchNumbers', [])}
    nuevos = {b['BatchNumber'] for b in actualizado['DocumentLines'][0]['BatchNumbers']}
    if set(existentes) != nuevos:
        raise ValidationError('Los lotes del borrador cambiaron antes del ajuste de pesaje; concilie SAP.')
    if any(batch.get('U_FolioSerna') for batch in existentes.values()):
        raise ValidationError('SAP ya tiene un folio manual. Complete el ajuste antes del folio; TerraView no modifica U_FolioSerna.')
    return actualizado


def previsualizar(citacion):
    raise ValidationError('La apertura de lotes SBH ya no previsualiza borradores SAP.')
    config = configuracion_qa()
    client = SapServiceLayerClient(config)
    try:
        client.login()
        datos = estado(citacion)
        if not datos.get('docentry'):
            operativo = technical.get_goods_receipt_draft_guide_status(citacion)
            if operativo.get('sent') and operativo.get('docentry'):
                datos.update(docentry=operativo['docentry'], origen='borrador_existente')
        documento = client.get_json(f"Drafts({int(datos['docentry'])})", 'Borrador QA') if datos.get('docentry') else None
        detalle = local.cargar(citacion)
        if documento is None:
            marcador = f'TVQA-AP-{citacion.pk}'
            encontrados = client.get_json("Drafts?$filter=NumAtCard eq '" + marcador + "'",
                                         'Borrador QA por citación').get('value', [])
            if len(encontrados) > 1:
                raise ValidationError('Hay varios borradores con la referencia de esta citación.')
            if encontrados:
                documento = client.get_json(f"Drafts({int(encontrados[0]['DocEntry'])})", 'Borrador QA asociado')
            else:
                pedido, pedido_linea = datos_pedido(client, citacion, detalle)
                payload_creacion, _ = construir_creacion_qa(citacion, detalle, pedido)
                virtual = {'DocEntry': None, '': 'oPurchaseDeliveryNotes',
                           'NumAtCard': marcador, 'DocumentLines': [{
                               'LineNum': 0, 'ItemCode': pedido_linea['ItemCode'],
                               'BaseEntry': pedido['DocEntry'], 'BaseLine': pedido_linea['LineNum'],
                               'BatchNumbers': []}]}
                patch = generar_patch(client, citacion, detalle, virtual, datos)
                patch.update(method='POST + PATCH', endpoint='/Drafts → /Drafts(DocEntry por crear)',
                             payload_creacion=payload_creacion,
                             huella_creacion=huella_payload(payload_creacion),
                             titulo='Vista previa de creación y preparación de borrador QA')
                return patch
        peso_real_kg = local.peso_real_confirmado_kg(citacion)
        if (documento and datos.get('esquema') == nomenclatura.VERSION and datos.get('version') == detalle['version'] and datos.get('payload')
                and datos.get('peso_real_kg') == (str(peso_real_kg) if peso_real_kg is not None else None)
                and lectura_correcta(documento, datos['payload'])):
            item = documento['DocumentLines'][0]['ItemCode']
            actuales = {batch['BatchNumber'] for linea in documento['DocumentLines'] for batch in linea.get('BatchNumbers', [])}
            if not actuales.intersection(
                    codigos_ocupados(client, item, documento['DocEntry'])
                    | codigos_terraview(item, citacion) | codigos_hana(item)['OBTN']):
                return {'method': 'PATCH', 'endpoint': f"/Drafts({documento['DocEntry']})", 'payload': datos['payload'],
                        'huella_payload': huella_payload(datos['payload']),
                        'ready_for_post': False, 'ready_for_preparation': True,
                        'titulo': 'Borrador QA preparado · ingreso pendiente', 'pendientes': [AVISO],
                        'analisis': {**local.analizar_detalle(detalle),
                                    'ajuste_pesaje': local.ajuste_pesaje(detalle, peso_real_kg)},
                        'detalle_provisorio': detalle['grupos'],
                        'version_detalle': detalle['version']}
        return generar_patch(client, citacion, detalle, documento, datos)
    finally:
        client.logout()


def preparar(citacion, usuario, version, *, huella_previsualizada=None, huella_creacion=None):
    raise ValidationError('La apertura de lotes SBH ya no prepara borradores SAP.')
    config = configuracion_qa()
    if not local.puede_editar(usuario, citacion) or local.requisito(citacion) is not True:
        raise ValidationError('La preparación requiere permisos, etapa y apertura requerida vigentes.')
    item = technical._latest_detail(citacion).CDO_CCODIGO_SAP
    if not item:
        raise ValidationError('Falta el artículo SAP de planificación.')
    with bloqueo(item):
        detalle = local.cargar(citacion)
        if version != detalle['version']:
            raise ValidationError('Guarde el detalle vigente antes de preparar SAP.')
        requiere_serna = traza.condicion(item, citacion.EP_NID_id)
        local.validar(detalle, para_sap=True, requiere_serna=requiere_serna is True)
        peso_real_kg = local.peso_real_confirmado_kg(citacion)
        datos = estado(citacion)
        if not datos.get('docentry'):
            operativo = technical.get_goods_receipt_draft_guide_status(citacion)
            if operativo.get('sent') and operativo.get('docentry'):
                datos.update(docentry=operativo['docentry'], origen='borrador_existente')
        client = SapServiceLayerClient(config)
        fase = 'conexion_autenticacion'
        intento = str(uuid.uuid4())
        payload = {}
        try:
            client.login()
            fase = 'lectura_borrador'
            if datos.get('docentry'):
                if huella_creacion:
                    raise ValidationError('Ya existe un borrador desde la vista previa. Vuelva a previsualizar SAP.')
                documento = client.get_json(f"Drafts({int(datos['docentry'])})", 'Lectura previa del borrador QA')
            else:
                marcador = f'TVQA-AP-{citacion.pk}'
                encontrados = client.get_json("Drafts?$filter=NumAtCard eq '" + marcador + "'", 'Conciliación del borrador de prueba QA').get('value', [])
                if len(encontrados) > 1:
                    raise ValidationError('Hay varios borradores con la referencia de prueba. Concilie SAP.')
                if encontrados:
                    if huella_creacion:
                        raise ValidationError('Ya existe un borrador desde la vista previa. Vuelva a previsualizar SAP.')
                    documento = encontrados[0]
                else:
                    if datos.get('fase') == 'creacion_pendiente':
                        raise ValidationError('La creación anterior quedó sin confirmar. Concilie el marcador QA antes de repetir.')
                    fase = 'preparacion_borrador'
                    pedido, _ = datos_pedido(client, citacion, detalle)
                    payload, datos['tasas_qa'] = construir_creacion_qa(citacion, detalle, pedido)
                    if huella_creacion and huella_payload(payload) != huella_creacion:
                        raise ValidationError('El JSON de creación cambió desde la vista previa. Vuelva a previsualizar SAP.')
                    if huella_previsualizada:
                        _, pedido_linea = datos_pedido(client, citacion, detalle)
                        virtual = {'DocEntry': None, 'DocObjectCode': 'oPurchaseDeliveryNotes',
                                   'NumAtCard': marcador, 'DocumentLines': [{
                                       'LineNum': 0, 'ItemCode': pedido_linea['ItemCode'],
                                       'BaseEntry': pedido['DocEntry'], 'BaseLine': pedido_linea['LineNum'],
                                       'BatchNumbers': []}]}
                        if generar_patch(client, citacion, detalle, virtual, datos)['huella_payload'] != huella_previsualizada:
                            raise ValidationError('El JSON de lotes cambió desde la vista previa. Vuelva a previsualizar SAP.')
                    datos.update(fase='creacion_pendiente', payload_creacion=payload, intento_id=intento)
                    persistir(citacion, usuario, datos)
                    fase = 'post_borrador'
                    respuesta = client.post_draft(payload)
                    if not (respuesta.get('data') or {}).get('DocEntry'):
                        raise ValidationError('SAP no confirmó DocEntry del borrador. Concilie antes de repetir.')
                    datos['docentry'] = respuesta['data']['DocEntry']
                    datos['respuesta_creacion'] = respuesta
                    persistir(citacion, usuario, datos)
                    documento = client.get_json(f"Drafts({int(respuesta['data']['DocEntry'])})", 'Confirmación del borrador QA')
                datos.update(docentry=documento['DocEntry'], fase='borrador_creado')
                persistir(citacion, usuario, datos)
            if (datos.get('esquema') == nomenclatura.VERSION
                    and datos.get('fase') in {'patch_pendiente', 'patch_no_confirmado', 'preparado'} and datos.get('payload')):
                if not diferencias_lectura(documento, datos['payload']):
                    conciliar_historial(citacion, datos.get('intento_id'), documento)
                    if (datos.get('version') == version
                            and datos.get('peso_real_kg') == (str(peso_real_kg) if peso_real_kg is not None else None)):
                        asignados = (codigos_ocupados(client, item, documento['DocEntry'])
                                     | codigos_terraview(item, citacion) | codigos_hana(item)['OBTN'])
                        actuales = {batch['BatchNumber'] for linea in documento['DocumentLines'] for batch in linea.get('BatchNumbers', [])}
                        if not actuales.intersection(asignados):
                            conciliar_historial(citacion, datos.get('intento_id'), documento)
                            datos.update(fase='preparado', lectura_posterior=documento)
                            persistir(citacion, usuario, datos)
                            return {'success': True, 'reused': True, 'docentry': documento['DocEntry'], 'lectura_posterior': documento,
                                    'message': f'Lotes preparados en borrador SAP · DocEntry {documento["DocEntry"]}. ' + AVISO}
                elif datos['fase'] != 'preparado':
                    raise ValidationError('El intento previo tiene resultado incierto. Revise la lectura antes de reenviar.')
            fase = 'generacion_lotes'
            preview = generar_patch(client, citacion, detalle, documento, datos)
            payload = preview['payload']
            if huella_previsualizada and preview['huella_payload'] != huella_previsualizada:
                raise ValidationError('El JSON de lotes cambió desde la vista previa. Vuelva a previsualizar SAP.')
            if local.cargar(citacion)['version'] != version or not local.puede_editar(usuario, citacion):
                raise ValidationError('El detalle o la etapa cambiaron durante la preparación. Vuelva a previsualizar.')
            datos.update(fase='patch_pendiente', version=version, payload=payload, asignaciones=preview['asignaciones'],
                         intento_id=intento, esquema=nomenclatura.VERSION, nomenclatura=preview['nomenclatura'],
                         peso_real_kg=preview['peso_real_kg'])
            persistir(citacion, usuario, datos)
            fase = 'patch_borrador'
            respuesta = client.patch_draft(int(documento['DocEntry']), payload, replace_collections=True)
            fase = 'lectura_posterior'
            lectura = client.get_json(f"Drafts({int(documento['DocEntry'])})", 'Verificación de lotes guardados en borrador QA')
            diferencias = diferencias_lectura(lectura, payload, documento)
            correcto = not diferencias
            datos.update(fase='preparado' if correcto else 'patch_no_confirmado', respuesta=respuesta,
                         lectura_posterior=lectura, diferencias=diferencias)
            persistir(citacion, usuario, datos)
            local.registrar_resultado(citacion, usuario, intento_id=intento, estado='preparado' if correcto else 'no_confirmado',
                payload=payload, respuesta={'DocEntry': documento['DocEntry'], 'patch': respuesta,
                'lectura_posterior': lectura, 'diferencias': diferencias, 'aviso': AVISO, 'asignaciones_en_borrador': preview['asignaciones'],
                'tasas_qa': datos.get('tasas_qa'), 'nomenclatura': preview['nomenclatura']}, tipo_documento='Drafts')
            return {'success': correcto,
                    'message': (f'Lotes preparados en borrador SAP · DocEntry {documento["DocEntry"]}. ' + AVISO
                                if correcto else 'SAP no guardó todos los campos: ' + '; '.join(diferencias)),
                    'docentry': documento['DocEntry'], 'lectura_posterior': lectura, 'payload': payload,
                    'respuesta_sap': respuesta,
                    'diferencias': diferencias}
        except Exception as exc:
            http_response = exc.response if isinstance(exc, HTTPError) else None
            status_code = http_response.status_code if http_response is not None else None
            rechazado = status_code is not None and 400 <= status_code < 500 and status_code != 408
            if fase in {'post_borrador', 'patch_borrador', 'lectura_posterior'}:
                estado_error = ('creacion_rechazada' if rechazado else 'creacion_pendiente') if fase == 'post_borrador' else ('patch_rechazado' if rechazado else 'patch_no_confirmado')
                datos.update(fase=estado_error, error=str(exc), status_code=status_code)
                persistir(citacion, usuario, datos)
            respuesta = {'DocEntry': datos.get('docentry'), 'fase': fase, 'error': str(exc), 'aviso': AVISO, 'status_code': status_code}
            if http_response is not None:
                try:
                    respuesta['respuesta_sap'] = http_response.json()
                except ValueError:
                    respuesta['respuesta_sap'] = http_response.text
            local.registrar_resultado(citacion, usuario, intento_id=intento, estado='no_confirmado' if not rechazado and fase in {'post_borrador', 'patch_borrador', 'lectura_posterior'} else 'rechazado',
                                     payload=payload, respuesta=respuesta, tipo_documento='Drafts')
            return {'success': False, 'message': f'Preparación detenida en {fase}. ' + str(exc), 'docentry': datos.get('docentry')}
        finally:
            client.logout()
