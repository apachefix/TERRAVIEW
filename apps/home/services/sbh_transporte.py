"""Identidad de transporte del viaje SBH, independiente de proveedor y conductor."""
import logging

from apps.home.conductor_utils import normalizar_rut_chileno
from apps.integrations.sap_b1.sap_config import (
    company_value, get_sap_company_db, normalize_sap_environment, sap_prefix,
)

logger = logging.getLogger(__name__)

CAMPOS_SAP = ('U_NXRutTransporte','U_NXNombreTransporte','U_NXRutChofer','U_NXNombreChofer',
              'U_NXTelefonoChofer','U_NXPatente','U_NXSemi')


def validar_rut(valor):
    if not str(valor or '').strip():
        raise ValueError('Falta RUT del transportista. Corríjalo en Ingreso de camión / Datos de transporte de la misma citación, sin reasociar el camión.')
    try:
        return normalizar_rut_chileno(valor)
    except ValueError:
        raise ValueError('RUT del transportista inválido. Corríjalo en Datos de transporte.')


def resolver_rut_ingreso(rut_informado, transportista=None):
    """El maestro seleccionado manda cuando tiene RUT; el faltante se captura por viaje."""
    rut_maestro = str(getattr(transportista, 'SN_CRUT', '') or '').strip()
    return validar_rut(rut_maestro or rut_informado)


def cabecera(citacion, *, parcial=False):
    from apps.home.models import CAMION_PATIO
    from apps.integrations.sap_b1.sap_recepcion import resolver_datos_transporte_recepcion, _dato_valor
    camion = CAMION_PATIO.objects.filter(CI_NID=citacion).order_by('-CPA_FFECHAACTUALIZACION','-id').first()
    datos = resolver_datos_transporte_recepcion(citacion)
    rut = getattr(camion, 'CPA_CRUT_TRANSPORTISTA', '') or _dato_valor(citacion, 'ING_RUT_TRANSPORTISTA')
    if rut or not parcial:
        rut = validar_rut(rut)
    campos = {'U_NXRutTransporte':rut, 'U_NXNombreTransporte':datos.get('nombre_transporte'),
              'U_NXRutChofer':datos.get('rut_conductor'), 'U_NXNombreChofer':datos.get('nombre_conductor'),
              'U_NXTelefonoChofer':datos.get('telefono_conductor'), 'U_NXPatente':datos.get('patente')}
    etiquetas = {'U_NXNombreTransporte':'Nombre del transportista','U_NXRutChofer':'RUT del conductor',
                 'U_NXNombreChofer':'Nombre del conductor','U_NXTelefonoChofer':'Teléfono del conductor','U_NXPatente':'Patente del camión'}
    for campo, etiqueta in etiquetas.items():
        if not parcial and not str(campos[campo] or '').strip():
            raise ValueError(f'Falta {etiqueta}. Corríjalo en Ingreso de camión / Datos de transporte.')
    if camion and camion.CPA_CPATENTE_RAMPLA:
        campos['U_NXSemi'] = camion.CPA_CPATENTE_RAMPLA.strip().upper()
    return {campo: valor for campo, valor in campos.items() if valor}


class VerificacionTransporteError(ValueError):
    def __init__(self, campos):
        self.campos = campos
        if 'U_NXNombreTransporte' in campos:
            mensaje = 'SAP no guardó el nombre del transportista en el borrador. Concilie antes de avanzar'
        else:
            mensaje = 'SAP no guardó correctamente los datos de transporte en el borrador. Concilie antes de avanzar: ' + ', '.join(campos)
        super().__init__(mensaje)


def diferencias(documento, payload):
    """Compara cada UDF enviado, incluido el semirremolque cuando aplica."""
    return [campo for campo in CAMPOS_SAP if campo in payload and documento.get(campo) != payload[campo]]


def verificar_borrador(documento, payload):
    campos = diferencias(documento, payload)
    if campos:
        raise VerificacionTransporteError(campos)


class LongitudTransporteError(ValueError):
    """Validación anterior al POST; se puede corregir sin conciliar un envío."""


def limite_nombre_transporte(empresa_id):
    from apps.home import sap_di_api

    sociedad = get_sap_company_db(empresa_id, for_write=True)
    ambiente = normalize_sap_environment(empresa_id=empresa_id)
    campo = 'U_NXNombreTransporte'
    tablas = {'ODRF', 'OPDN'}
    sufijo = f'{ambiente}_NOMBRE_TRANSPORTE_MAX_LENGTH'
    variable = f'{sap_prefix(empresa_id)}_{sufijo}'
    try:
        filas = sap_di_api._rows(
            '''SELECT "TABLE_NAME", "DATA_TYPE_NAME", "LENGTH"
               FROM "SYS"."TABLE_COLUMNS"
               WHERE "SCHEMA_NAME" = ? AND "TABLE_NAME" IN ('ODRF', 'OPDN')
                 AND "COLUMN_NAME" = ?''',
            [sociedad, campo], empresa_id=empresa_id,
        )
    except (sap_di_api.SapDiApiError, sap_di_api.dbapi.Error, OSError):
        filas = []

    limites = {}
    for fila in filas:
        tabla = fila.get('TABLE_NAME')
        try:
            longitud = int(fila['LENGTH'])
            if (tabla not in tablas or tabla in limites or fila['DATA_TYPE_NAME'] != 'NVARCHAR'
                    or longitud <= 0 or longitud != fila['LENGTH']):
                raise ValueError
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            raise LongitudTransporteError(
                f'Definición de {campo} incompatible o inválida en {sociedad}.{tabla}. '
                'Verifique el tipo NVARCHAR y su longitud en SAP antes de continuar.'
            ) from exc
        limites[tabla] = longitud

    if limites.keys() == tablas:
        return min(limites.values()), sociedad, 'metadatos SAP'

    configurado = company_value(empresa_id, sufijo)
    try:
        longitud_configurada = int(configurado)
        if longitud_configurada <= 0:
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise LongitudTransporteError(
            f'No se pudo verificar el límite de {campo} en ODRF y OPDN de {sociedad}. '
            f'Habilite la lectura de metadatos SAP o configure {variable} '
            'con el máximo entero positivo verificado para ambas tablas de esa sociedad.'
        ) from exc
    logger.warning('Metadatos de %s incompletos en %s. Se usa %s=%s como límite configurado.',
                   campo, sociedad, variable, longitud_configurada)
    return min([longitud_configurada, *limites.values()]), sociedad, f'configuración {variable}, metadatos incompletos'


def preparar_nombre_sap(payload, empresa_id):
    campo = 'U_NXNombreTransporte'
    if campo not in payload:
        return payload, None
    limite, _, _ = limite_nombre_transporte(empresa_id)
    nombre = payload[campo]
    if len(nombre) <= limite:
        return payload, None
    recorte = {'longitud': len(nombre), 'limite': limite}
    return {**payload, campo: nombre[:limite]}, recorte


def completar_cabecera(citacion, payload):
    # Los históricos de patio pueden tener solo parte de la cabecera o estar vacíos.
    datos, recorte = preparar_nombre_sap(cabecera(citacion, parcial=True), citacion.EP_NID_id)
    for campo, valor in datos.items():
        if payload.get(campo) and payload[campo] != valor:
            raise ValueError(f'El campo {campo} cambió respecto del borrador. Concilie antes de continuar.')
        payload[campo] = valor
    return recorte


def verificar_compatibilidad(documento, payload):
    # Un Draft histórico puede estar incompleto. Nunca sobrescribir un dato distinto.
    verificar_borrador(documento, {k: v for k, v in payload.items() if documento.get(k)})


def aviso_recorte(preparacion):
    recorte = preparacion.get('borrador_recorte_transporte')
    if not recorte:
        return ''
    return (f"Para SAP se recortó el nombre del transportista de {recorte['longitud']} "
            f"a {recorte['limite']} caracteres. Portería conserva la razón social completa.")


def aplicar_recorte_borrador(payload, preparacion):
    # El cierre debe usar el mismo límite que el POST, incluso si cambió el esquema SAP.
    recorte = preparacion.get('borrador_recorte_transporte')
    if recorte and preparacion.get('payload'):
        campo = 'U_NXNombreTransporte'
        nombre = payload.get(campo) or ''
        if nombre != preparacion['payload'].get(campo):
            raise ValueError('Cambió el nombre del transportista. Concilie el borrador SAP antes de cerrar.')
        payload[campo] = nombre[:recorte['limite']]
