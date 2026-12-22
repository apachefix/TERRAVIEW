"""Identidad de transporte del viaje SBH, independiente de proveedor y conductor."""
from apps.home.conductor_utils import normalizar_rut_chileno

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


def cabecera(citacion):
    from apps.home.models import CAMION_PATIO
    from apps.integrations.sap_b1.sap_recepcion import resolver_datos_transporte_recepcion, _dato_valor
    camion = CAMION_PATIO.objects.filter(CI_NID=citacion).order_by('-CPA_FFECHAACTUALIZACION','-id').first()
    datos = resolver_datos_transporte_recepcion(citacion)
    rut = validar_rut(getattr(camion, 'CPA_CRUT_TRANSPORTISTA', '') or _dato_valor(citacion, 'ING_RUT_TRANSPORTISTA'))
    campos = {'U_NXRutTransporte':rut, 'U_NXNombreTransporte':datos.get('nombre_transporte'),
              'U_NXRutChofer':datos.get('rut_conductor'), 'U_NXNombreChofer':datos.get('nombre_conductor'),
              'U_NXTelefonoChofer':datos.get('telefono_conductor'), 'U_NXPatente':datos.get('patente')}
    etiquetas = {'U_NXNombreTransporte':'Nombre del transportista','U_NXRutChofer':'RUT del conductor',
                 'U_NXNombreChofer':'Nombre del conductor','U_NXTelefonoChofer':'Teléfono del conductor','U_NXPatente':'Patente del camión'}
    for campo, etiqueta in etiquetas.items():
        if not str(campos[campo] or '').strip():
            raise ValueError(f'Falta {etiqueta}. Corríjalo en Ingreso de camión / Datos de transporte.')
    if camion and camion.CPA_CPATENTE_RAMPLA:
        campos['U_NXSemi'] = camion.CPA_CPATENTE_RAMPLA.strip().upper()
    return campos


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
