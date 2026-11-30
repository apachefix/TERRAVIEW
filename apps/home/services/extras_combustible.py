"""Regla de retiro de Extras de combustible del flujo productivo Terramar.

EXTRA no posee actualmente un código o categoría estructurada para distinguir
estos conceptos. Se normalizan los nombres funcionales confirmados hasta que el
catálogo disponga de una clasificación estable independiente del texto/ID.
"""

from datetime import date, datetime
import unicodedata

from django.utils import timezone


EMPRESA_TERRAMAR = 1
FECHA_CORTE_EXTRAS_COMBUSTIBLE = date(2026, 11, 12)
NOMBRES_EXTRAS_COMBUSTIBLE_LEGACY = frozenset({
    'AJUSTE POR VARIACION PRECIO PETROLEO',
    'ASIGNACION VARIACION COMBUSTIBLE',
})
MENSAJE_EXTRA_COMBUSTIBLE_NO_PERMITIDO = (
    'La variación de combustible debe aplicarse mediante Variaciones de tarifa; '
    'no puede registrarse como Extra para esta citación.'
)


def normalizar_nombre_extra(nombre):
    texto = unicodedata.normalize('NFKD', str(nombre or ''))
    texto = ''.join(caracter for caracter in texto if not unicodedata.combining(caracter))
    return ' '.join(texto.upper().split())


def es_extra_combustible_legacy(extra):
    return normalizar_nombre_extra(getattr(extra, 'EXT_CNOMBRE', '')) in (
        NOMBRES_EXTRAS_COMBUSTIBLE_LEGACY
    )


def fecha_local_citacion(citacion):
    valor = getattr(citacion, 'CI_FFECHACITACION', None)
    if isinstance(valor, datetime):
        if timezone.is_aware(valor):
            valor = timezone.localtime(valor)
        return valor.date()
    return valor if isinstance(valor, date) else None


def es_citacion_productiva_terramar(citacion):
    return bool(
        getattr(citacion, 'EP_NID_id', None) == EMPRESA_TERRAMAR
        and fecha_local_citacion(citacion) is not None
        and fecha_local_citacion(citacion) >= FECHA_CORTE_EXTRAS_COMBUSTIBLE
    )


def debe_bloquear_extra_combustible(citacion, extra):
    return bool(
        es_citacion_productiva_terramar(citacion)
        and es_extra_combustible_legacy(extra)
    )


def filtrar_extras_permitidos(citacion, extras):
    return [
        extra for extra in extras
        if not debe_bloquear_extra_combustible(citacion, extra)
    ]
