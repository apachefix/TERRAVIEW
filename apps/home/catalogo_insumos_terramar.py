"""Catálogo de Recepción Terramar. Las consultas nunca importan ITEM."""

import json
from functools import wraps

from decouple import config
from django.conf import settings
from django.db import transaction
from django.db.models import Q

from apps.integrations.sap_b1.sap_config import company_value, get_sap_company_db
from .models import EMPRESA, ITEM
from .sap_di_api import _rows


CODIGOS_INSUMOS_RECEPCION_TERRAMAR = (
    '200001', '200009', '400000', '400001', '400002', '400003', '400004',
    '400005', '400006', '500000', '500001', '500003', '500004', '500005',
    '500006', '500008', '500009', '500011', '500026', '500027', '500028',
    '500029', '500030', '500031', '500034', '800000', '800004',
)


def queryset_insumos_recepcion_terramar(empresa_id):
    return ITEM.objects.filter(
        EP_NID_id=empresa_id,
        IT_CCODIGO__in=CODIGOS_INSUMOS_RECEPCION_TERRAMAR,
    ).order_by('IT_CCODIGO')


class CatalogoInsumosError(ValueError):
    pass


class CatalogoNoDisponible(CatalogoInsumosError):
    pass


def revertir_recepcion_fallida(vista):
    """Incluye respuestas de validación tardías en el rollback del alta RT."""
    @wraps(vista)
    def ejecutar(request, *args, **kwargs):
        respuesta = vista(request, *args, **kwargs)
        try:
            filas = json.loads(request.POST.get('citaciones_json', '[]'))
            recepcion = any(isinstance(x, dict) and x.get('recepcion_terramar') for x in filas)
            if recepcion and not json.loads(respuesta.content).get('success'):
                transaction.set_rollback(True)
        except (ValueError, TypeError, AttributeError):
            pass
        return respuesta
    return ejecutar


def grupos_aprobados():
    """Sin aprobación de negocio no se amplía la lista histórica.

    Configurar grupos equivale a aprobar grupo + compra Y + inventario Y
    como regla suficiente. No se infiere una regla del ejemplo de grupo 103.
    """
    valor = getattr(settings, 'TERRAMAR_RECEPCION_SAP_GRUPOS_APROBADOS', None)
    if valor is None:
        valor = config('TERRAMAR_RECEPCION_SAP_GRUPOS_APROBADOS', default='')
    if isinstance(valor, str):
        valor = [x.strip() for x in valor.split(',') if x.strip()]
    try:
        return tuple(int(x) for x in valor)
    except (ValueError, TypeError) as exc:
        raise CatalogoNoDisponible('La regla del catálogo requiere configuración válida.') from exc


def consultar_sap(empresa_id, *, busqueda='', codigo=None):
    if str(empresa_id) != '1':
        raise CatalogoInsumosError('El catálogo corresponde solo a Recepción Terramar, empresa 1.')
    try:
        # El conector compartido admite compatibilidad global para otros flujos.
        # Aquí exigimos TODOS los valores específicos: jamás usar ese respaldo.
        for sufijo in ('SERVER_ADDRESS', 'SERVER_PORT', 'DB_USERNAME', 'DB_PASSWORD'):
            if not company_value(1, 'HANA_' + sufijo):
                raise CatalogoNoDisponible('Falta configuración HANA específica de Terramar.')
        if get_sap_company_db(1) != 'SBOTERRACHILE':
            raise CatalogoNoDisponible('El catálogo exige SAP Terramar PROD.')
        grupos = grupos_aprobados()
        fijos = CODIGOS_INSUMOS_RECEPCION_TERRAMAR
        elegibilidad = '"ItemCode" IN (' + ','.join('?' for _ in fijos) + ')'
        parametros = list(fijos)
        if grupos:
            elegibilidad += (' OR ("ItmsGrpCod" IN (' + ','.join('?' for _ in grupos)
                             + ') AND "PrchseItem" = ? AND "InvntItem" = ?)')
            parametros.extend([*grupos, 'Y', 'Y'])
        if codigo is not None:
            filtro = '"ItemCode" = ?'
            parametros.append(codigo)
        else:
            # LIKE literal: ni % ni _ recibidos abren el maestro completo.
            termino = busqueda.upper().replace('!', '!!').replace('%', '!%').replace('_', '!_')
            filtro = '(UPPER("ItemCode") LIKE ? ESCAPE \'!\' OR UPPER("ItemName") LIKE ? ESCAPE \'!\')'
            parametros.extend(['%' + termino + '%'] * 2)
        return _rows(
            'SELECT TOP 30 "ItemCode", "ItemName", "ItmsGrpCod", "PrchseItem", "InvntItem" '
            'FROM "SBOTERRACHILE"."OITM" WHERE (' + elegibilidad + ') AND ' + filtro
            + ' ORDER BY "ItemCode"', parametros, empresa_id=1,
        )
    except CatalogoInsumosError:
        raise
    except Exception as exc:
        raise CatalogoNoDisponible('No se pudo consultar el catálogo SAP. Puede usar los insumos locales habilitados.') from exc


def _elegible(fila):
    return str(fila.get('ItemCode', '')).strip() in CODIGOS_INSUMOS_RECEPCION_TERRAMAR or (
        str(fila.get('ItmsGrpCod')) in {str(x) for x in grupos_aprobados()}
        and fila.get('PrchseItem') == 'Y' and fila.get('InvntItem') == 'Y'
    )


def buscar_insumos(empresa_id, busqueda):
    if str(empresa_id) != '1':
        raise CatalogoInsumosError('El catálogo corresponde solo a Recepción Terramar, empresa 1.')
    termino = str(busqueda or '').strip()[:128]
    locales = queryset_insumos_recepcion_terramar(empresa_id)
    if termino:
        locales = locales.filter(Q(IT_CCODIGO__icontains=termino) | Q(IT_CNOMBRE__icontains=termino))
    resultados = {x.IT_CCODIGO: {'id': str(x.pk), 'codigo': x.IT_CCODIGO,
                               'nombre': x.IT_CNOMBRE} for x in locales[:30]}
    aviso = ''
    if len(termino) >= 2:
        try:
            for fila in consultar_sap(empresa_id, busqueda=termino):
                if _elegible(fila):
                    codigo = str(fila['ItemCode']).strip()
                    resultados[codigo] = {'id': 'sap:' + codigo, 'codigo': codigo,
                                          'nombre': str(fila['ItemName']).strip()}
        except CatalogoNoDisponible:
            aviso = 'No se pudo consultar el catálogo SAP. Puede usar los insumos locales habilitados.'
    if not grupos_aprobados():
        aviso = aviso or 'La habilitación de nuevos insumos está pendiente de confirmar la regla de negocio.'
    return {'results': [dict(x, text=x['codigo'] + ' — ' + x['nombre'])
                        for x in sorted(resultados.values(), key=lambda x: x['codigo'])][:30],
            'aviso': aviso}


def validar_insumo(empresa_id, seleccion, codigo=''):
    """Devuelve identidad validada sin escribir; nunca acepta el nombre del POST."""
    if str(empresa_id) != '1':
        raise CatalogoInsumosError('Empresa no válida para Recepción Terramar.')
    seleccion, codigo = str(seleccion or '').strip(), str(codigo or '').strip()
    local = None
    if seleccion.isdigit():
        local = ITEM.objects.filter(pk=seleccion, EP_NID_id=empresa_id).first()
        if not local or (codigo and codigo != local.IT_CCODIGO):
            raise CatalogoInsumosError('El insumo no corresponde a la empresa activa.')
        codigo = local.IT_CCODIGO
    elif seleccion.startswith('sap:'):
        seleccionado = seleccion[4:]
        if codigo and codigo != seleccionado:
            raise CatalogoInsumosError('El código del insumo no coincide con la selección.')
        codigo = seleccionado
    else:
        raise CatalogoInsumosError('Debe seleccionar un insumo válido del catálogo Terramar.')
    if not codigo or len(codigo) > 128:
        raise CatalogoInsumosError('Código de insumo inválido.')
    # La lista previa sigue disponible sin SAP, también al seleccionar un resultado SAP.
    if codigo in CODIGOS_INSUMOS_RECEPCION_TERRAMAR:
        local = local or queryset_insumos_recepcion_terramar(empresa_id).filter(IT_CCODIGO=codigo).first()
        if local:
            return {'codigo': codigo, 'nombre': local.IT_CNOMBRE}
    filas = consultar_sap(empresa_id, codigo=codigo)
    fila = next((x for x in filas if str(x.get('ItemCode', '')).strip() == codigo and _elegible(x)), None)
    if not fila:
        raise CatalogoInsumosError('El insumo no está habilitado para Recepción Terramar.')
    nombre = str(fila.get('ItemName') or '').strip()
    if not nombre or len(nombre) > 128:
        raise CatalogoInsumosError('El nombre SAP no es válido para el maestro local.')
    return {'codigo': codigo, 'nombre': nombre}


def materializar_insumo(empresa_id, validado):
    """Debe participar de la misma transacción que CITACION y CITACION_ITEM."""
    if str(empresa_id) != '1' or not transaction.get_connection().in_atomic_block:
        raise CatalogoInsumosError('La importación requiere una transacción de Recepción Terramar.')
    # ITEM no posee unicidad por empresa/código. Serializar importadores de este
    # servicio con una fila estable evita duplicados incluso en el primer uso.
    EMPRESA.objects.select_for_update().get(pk=empresa_id)
    item = ITEM.objects.filter(EP_NID_id=empresa_id, IT_CCODIGO=validado['codigo']).order_by('pk').first()
    if item:
        return item
    return ITEM.objects.create(EP_NID_id=empresa_id, IT_CCODIGO=validado['codigo'], IT_CNOMBRE=validado['nombre'])
