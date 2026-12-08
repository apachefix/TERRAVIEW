"""Reglas autoritativas para la modalidad de transporte de CAMION_PATIO."""

from dataclasses import dataclass
import re
import unicodedata

from django.core.exceptions import ObjectDoesNotExist
from django.db import connection

from apps.home.models import CAMION_PATIO, SOCIONEGOCIO


MODALIDAD_TERRAMAR = 'TERRAMAR'
MODALIDAD_CLIENTE = 'CLIENTE'
MODALIDADES_VALIDAS = frozenset({MODALIDAD_TERRAMAR, MODALIDAD_CLIENTE})


@dataclass(frozen=True)
class ResultadoValidacionModalidad:
    valido: bool
    codigo: str
    mensaje: str
    modalidad: str = ''
    transportista_id: int | None = None


class ModalidadTransporteInvalida(ValueError):
    def __init__(self, resultado):
        self.resultado = resultado
        self.codigo = resultado.codigo
        super().__init__(resultado.mensaje)


def normalizar_modalidad(valor):
    return str(valor or '').strip().upper()


def _normalizar_texto(valor):
    texto = unicodedata.normalize('NFKD', str(valor or ''))
    texto = ''.join(caracter for caracter in texto if not unicodedata.combining(caracter))
    return re.sub(r'\s+', ' ', texto).strip().upper()


def _nombre_transportista(valor):
    # Las pantallas legacy pueden conservar "Razón social (RUT)".
    return str(valor or '').split('(')[0].strip()


def _error(codigo, mensaje, modalidad=''):
    return ResultadoValidacionModalidad(False, codigo, mensaje, modalidad)


def validar_modalidad_transporte(
    *, modalidad, transportista_declarado, empresa_id, citacion=None,
    validar_coherencia=False, permitir_transportista_manual=False,
):
    """Valida valores antes de crear, editar o cambiar de estado un camión."""
    modalidad_normalizada = normalizar_modalidad(modalidad)
    if modalidad_normalizada not in MODALIDADES_VALIDAS:
        return _error(
            'MODALIDAD_TRANSPORTE_INVALIDA',
            'Debe seleccionar quién está a cargo del transporte: TERRAMAR o CLIENTE.',
            modalidad_normalizada,
        )

    if modalidad_normalizada == MODALIDAD_CLIENTE:
        return ResultadoValidacionModalidad(
            True, 'MODALIDAD_TRANSPORTE_VALIDA', '', modalidad_normalizada,
        )

    transportista = _nombre_transportista(transportista_declarado)
    if not transportista or _normalizar_texto(transportista) == MODALIDAD_CLIENTE:
        return _error(
            'TRANSPORTISTA_TERRAMAR_REQUERIDO',
            'Para transporte a cargo de TERRAMAR debe seleccionar una empresa de transporte.',
            modalidad_normalizada,
        )
    if not empresa_id:
        return _error(
            'EMPRESA_TRANSPORTE_INVALIDA',
            'No fue posible validar la empresa activa del transporte.',
            modalidad_normalizada,
        )

    # Excepción explícita para Servicio Despacho: el nombre declarado es el
    # dato operacional y deliberadamente no pertenece a SOCIONEGOCIO.
    if permitir_transportista_manual:
        return ResultadoValidacionModalidad(
            True,
            'TRANSPORTISTA_MANUAL_DESPACHO_SERVICIO_VALIDO',
            '',
            modalidad_normalizada,
        )

    normalizado = _normalizar_texto(transportista)
    transportista_maestro = next((
        socio for socio in SOCIONEGOCIO.objects.filter(
            EP_NID_id=empresa_id,
            SN_BHABILITADO=True,
            SN_CTIPO='S',
        ).only('id', 'SN_CRAZONSOCIAL')
        if _normalizar_texto(socio.SN_CRAZONSOCIAL) == normalizado
    ), None)
    if transportista_maestro is None:
        return _error(
            'TRANSPORTISTA_TERRAMAR_INVALIDO',
            'La empresa de transporte no pertenece al maestro habilitado de la empresa activa.',
            modalidad_normalizada,
        )

    if validar_coherencia and citacion is not None:
        tarifa = getattr(citacion, 'TAR_NID', None)
        tarifa_id = getattr(citacion, 'TAR_NID_id', None)
        if tarifa_id and tarifa is not None:
            socio_tarifa_id = getattr(tarifa, 'SN_NID_id', None)
            ruta_tarifa_id = getattr(tarifa, 'RUT_NID_id', None)
            ruta_citacion_id = getattr(citacion, 'RUT_NID_id', None)
            proveedor_citacion_id = getattr(citacion, 'PRO_NID_id', None)
            if (
                str(empresa_id) == '1'
                and proveedor_citacion_id
                and proveedor_citacion_id != transportista_maestro.id
            ):
                return _error(
                    'TRANSPORTISTA_NO_COINCIDE_PROVEEDOR',
                    'El transportista declarado no coincide con el proveedor estructurado de la citación.',
                    modalidad_normalizada,
                )
            if str(empresa_id) == '2' and str(getattr(citacion, 'CI_CTIPO', '') or '').upper() == 'RECEPCION':
                from apps.home.views import validar_tarifa_transportista_revision, rut_transportista_es_ficticio

                rut = str(transportista_maestro.SN_CRUT or '').strip()
                if socio_tarifa_id != transportista_maestro.id and (not rut or rut_transportista_es_ficticio(rut)):
                    return _error(
                        'TRANSPORTISTA_NO_COINCIDE_TARIFA',
                        'La equivalencia del transportista de la tarifa requiere un RUT real registrado.',
                        modalidad_normalizada,
                    )
                tarifa_valida, error_tarifa = validar_tarifa_transportista_revision(
                    citacion, tarifa_id, ruta_citacion_id or '', transportista=transportista_maestro,
                )
                if str(citacion.EP_NID_id) != str(empresa_id) or not ruta_citacion_id or not tarifa_valida:
                    return _error(
                        'TARIFA_NO_APLICABLE',
                        error_tarifa or 'La tarifa no corresponde a la empresa o ruta de la citación.',
                        modalidad_normalizada,
                    )
            elif socio_tarifa_id and socio_tarifa_id != transportista_maestro.id:
                return _error(
                    'TRANSPORTISTA_NO_COINCIDE_TARIFA',
                    'El transportista declarado no coincide con el transportista de la tarifa de la citación.',
                    modalidad_normalizada,
                )
            if ruta_tarifa_id and ruta_citacion_id and ruta_tarifa_id != ruta_citacion_id:
                return _error(
                    'RUTA_NO_COINCIDE_TARIFA',
                    'La ruta de la citación no coincide con la ruta de la tarifa seleccionada.',
                    modalidad_normalizada,
                )

    return ResultadoValidacionModalidad(
        True,
        'MODALIDAD_TRANSPORTE_VALIDA',
        '',
        modalidad_normalizada,
        transportista_maestro.id,
    )


def exigir_modalidad_transporte(**kwargs):
    resultado = validar_modalidad_transporte(**kwargs)
    if not resultado.valido:
        raise ModalidadTransporteInvalida(resultado)
    return resultado


def _citacion_usa_transportista_manual_despacho_servicio(citacion):
    if citacion is None:
        return False
    try:
        detalle = citacion.detalle_despacho_servicio
    except (AttributeError, ObjectDoesNotExist):
        return False
    return detalle.DSD_CTIPO_TRANSPORTISTA == detalle.TipoTransportista.MANUAL


def exigir_camion_patio_valido(camion, *, citacion=None, validar_coherencia=False):
    citacion = citacion or getattr(camion, 'CI_NID', None)
    resultado = exigir_modalidad_transporte(
        modalidad=getattr(camion, 'transporte_a_cargo', None),
        transportista_declarado=getattr(camion, 'CPA_CTRANSPORTISTA_DECLARADO', None),
        empresa_id=getattr(camion, 'EP_NID_id', None),
        citacion=citacion,
        validar_coherencia=validar_coherencia,
        permitir_transportista_manual=_citacion_usa_transportista_manual_despacho_servicio(citacion),
    )
    # Toda persistencia nueva/editada queda canónica; no corrige históricos por lectura.
    camion.transporte_a_cargo = resultado.modalidad
    return resultado


def exigir_citacion_camiones_validos(citacion, *, bloquear=False):
    queryset = CAMION_PATIO.objects.filter(CI_NID=citacion).exclude(
        CPA_CESTADO__in=(CAMION_PATIO.ESTADO_RECHAZADO, CAMION_PATIO.ESTADO_CANCELADO)
    ).order_by('id')
    if bloquear and connection.in_atomic_block:
        queryset = queryset.select_for_update()
    for camion in queryset:
        modalidad_original = getattr(camion, 'transporte_a_cargo', None)
        exigir_camion_patio_valido(
            camion, citacion=citacion, validar_coherencia=True,
        )
        if modalidad_original != camion.transporte_a_cargo:
            camion.save(update_fields=['transporte_a_cargo', 'CPA_FFECHAACTUALIZACION'])
    return True
