"""Consultas HANA de solo lectura, exclusivas de la carga DESPACHO SBH.

Vencimiento: OBTN.ExpDate (SAP DATE, sin zona horaria), ISO YYYY-MM-DD.
Stock: OBTQ.Quantity por ItemCode + SysNumber + WhsCode. No se usa InDate
como vencimiento. El maestro OBTN se enlaza por ItemCode + SysNumber.
"""
import re
from decimal import Decimal

from apps.integrations.sap_b1.sap_config import get_sap_company_db
from .sap_di_api import _rows, SapDiApiError


MENSAJE_STOCK_BLOQUEADO = 'Stock bloqueado en SAP. Solicita la liberación del lote para continuar con este acuerdo'
MENSAJE_STOCK_CONSULTA = 'No fue posible consultar la disponibilidad de lotes en SAP. Intente nuevamente.'
MENSAJE_STOCK_INSUFICIENTE = 'Stock liberado disponible insuficiente en SAP para la cantidad solicitada.'


def _schema():
    schema = get_sap_company_db(2, for_write=False)
    if not re.fullmatch(r'[A-Za-z0-9_]+', schema):
        raise ValueError('CompanyDB SBH inválida.')
    return schema


def consultar_productos_acuerdo(abs_id):
    schema = _schema()
    return _rows(f'''
        SELECT A."AbsID" AS "sap_abs_id", A."Number" AS "numero_acuerdo",
               A."BpCode" AS "cliente_codigo", A."BpName" AS "cliente_nombre",
               A."NumAtCard" AS "oc_cliente", L."AgrLineNum" AS "linea_acuerdo",
               L."ItemCode" AS "item_code", L."ItemName" AS "item_name",
               L."InvntryUom" AS "unidad_medida",
               L."UomEntry" AS "uom_entry", L."UomCode" AS "uom_code",
               U."UomCode" AS "uom_codigo_catalogo",
               I."IUoMEntry" AS "unidad_inventario_id",
               L."NumPerMsr" AS "cantidad_por_unidad",
               COALESCE(L."PlanQty", 0) - COALESCE(L."CumQty", 0) AS "saldo"
        FROM "{schema}"."OOAT" A
        JOIN "{schema}"."OAT1" L ON L."AgrNo" = A."AbsID"
        JOIN "{schema}"."OITM" I ON I."ItemCode" = L."ItemCode"
        LEFT JOIN "{schema}"."OUOM" U ON U."AbsEntry" = L."UomEntry"
        WHERE A."AbsID" = ? AND A."BpType" = 'C'
          AND A."Status" = 'A' AND L."LineStatus" = 'O'
        ORDER BY L."AgrLineNum"
    ''', [int(abs_id)], empresa_id=2)


def consultar_serie_documento(series, indicator):
    schema = _schema()
    return _rows(f'''
        SELECT N."Series" AS "serie", N."ObjectCode" AS "tipo_objeto",
               N."Locked" AS "bloqueada", N."DocSubType" AS "subtipo",
               D."Code" AS "indicador"
        FROM "{schema}"."NNM1" N
        LEFT JOIN "{schema}"."OIDC" D ON D."Code" = ?
        WHERE N."Series" = ?
    ''', [indicator, int(series)], empresa_id=2)


def consultar_stock_producto(item_code):
    try:
        schema = _schema()
        filas = _rows(f'''
        SELECT Q."WhsCode" AS "warehouse_code", B."ItemCode" AS "item_code",
               B."DistNumber" AS "batch_number", Q."Quantity" AS "stock",
               B."Status" AS "estado_sap", COALESCE(Q."CommitQty", 0) AS "comprometido_sap",
               W."WhsName" AS "whs_name", I."InvntryUom" AS "unit",
               TO_CHAR(B."ExpDate", 'yyyy-mm-dd') AS "fecha_vencimiento"
        FROM "{schema}"."OBTQ" Q
        JOIN "{schema}"."OBTN" B
          ON B."ItemCode" = Q."ItemCode" AND B."SysNumber" = Q."SysNumber"
        JOIN "{schema}"."OWHS" W ON W."WhsCode" = Q."WhsCode"
        JOIN "{schema}"."OITM" I ON I."ItemCode" = Q."ItemCode"
        WHERE Q."ItemCode" = ? AND Q."Quantity" > 0
          AND W."Inactive" = 'N'
        ORDER BY B."ExpDate" ASC NULLS LAST, B."DistNumber", Q."WhsCode"
        ''', [item_code], empresa_id=2)
        estados = {'0': 'LIBERADO', '1': 'NO_ACCESIBLE', '2': 'BLOQUEADO'}
        for fila in filas:
            fila['estado_lote'] = estados[str(fila['estado_sap']).strip()]
            fisico = Decimal(str(fila['stock']))
            comprometido = Decimal(str(fila['comprometido_sap']))
            if not fisico.is_finite() or not comprometido.is_finite() or min(fisico, comprometido) < 0:
                raise ValueError('Cantidad de lote inválida')
            fila['saldo_sap'] = str(max(Decimal(0), fisico - comprometido))
        return filas
    except Exception as exc:
        raise SapDiApiError(MENSAJE_STOCK_CONSULTA) from exc
