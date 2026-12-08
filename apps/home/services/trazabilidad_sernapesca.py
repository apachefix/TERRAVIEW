"""Configuración de trazabilidad SBH por SKU del maestro ITEM."""
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.home.models import ITEM, PERMISO, USERS_EMPRESA


def condicion(sku, empresa_id=2):
    codigo = str(sku or '').strip()
    if not codigo or empresa_id != 2:
        return None
    valores = set(ITEM.objects.filter(EP_NID_id=empresa_id, IT_CCODIGO=codigo)
                  .values_list('IT_BTRAZABILIDAD_SERNAPESCA', flat=True)) - {None}
    return valores.pop() if len(valores) == 1 else None


def etiqueta(condicion_sku):
    return ('Requiere trazabilidad Sernapesca' if condicion_sku is True else
            'No requiere trazabilidad Sernapesca' if condicion_sku is False else
            'Trazabilidad sin configurar')


def puede_mantener(usuario):
    return bool(getattr(usuario, 'is_authenticated', False)
                and getattr(usuario, 'is_active', False)
                and USERS_EMPRESA.objects.filter(US_NID=usuario, EP_NID_id=2).exists()
                and PERMISO.objects.filter(PR_NID__perfil_usuario__US_NID=usuario,
                    PR_NID__perfil_usuario__PE_BHABILITADO=True,
                    PR_NID__PR_BHABILITADO=True, VI_NID__VI_CCODIGO='CONTROL_SERNAPESCA',
                    VI_NID__VI_BHABILITADO=True, PE_BHABILITADO=True).exists())


@transaction.atomic
def configurar(usuario, sku, nombre, requiere):
    if not puede_mantener(usuario):
        raise ValidationError('No tiene permiso para mantener Control Sernapesca.')
    codigo = str(sku or '').strip()
    descripcion = str(nombre or '').strip()
    if not codigo or len(codigo) > 128 or len(descripcion) > 128:
        raise ValidationError('Indique un SKU válido y un nombre de hasta 128 caracteres.')
    if requiere not in (True, False, None):
        raise ValidationError('Seleccione requiere, no requiere o sin configurar.')
    items = ITEM.objects.select_for_update().filter(EP_NID_id=2, IT_CCODIGO=codigo)
    if items.exists():
        items.update(IT_BTRAZABILIDAD_SERNAPESCA=requiere)
    else:
        ITEM.objects.create(EP_NID_id=2, IT_CCODIGO=codigo,
                            IT_CNOMBRE=descripcion or codigo,
                            IT_BTRAZABILIDAD_SERNAPESCA=requiere)
    return etiqueta(requiere)
