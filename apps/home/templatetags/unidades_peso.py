"""Presentación de pesos; nunca modifica el valor persistido del ticket."""
from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def kg_a_mt(valor):
    if valor in (None, ''):
        return ''
    try:
        peso = Decimal(str(valor).replace(',', '.'))
        if not peso.is_finite():
            return ''
        texto = format(peso / Decimal('1000'), 'f')
        return (texto.rstrip('0').rstrip('.') if '.' in texto else texto).replace('.', ',')
    except (InvalidOperation, ValueError, TypeError):
        return ''
