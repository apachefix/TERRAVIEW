"""Fuente única del catálogo local de insumos de Recepción Terramar."""

from .models import ITEM


CODIGOS_INSUMOS_RECEPCION_TERRAMAR = (
    '200001', '200009', '400000', '400001', '400002', '400003', '400004',
    '400005', '400006', '500000', '500001', '500003', '500004', '500005',
    '500006', '500008', '500009', '500011', '500026', '500027', '500028',
    '500029', '500030', '500031', '800000', '800004',
)


def queryset_insumos_recepcion_terramar(empresa_id):
    return ITEM.objects.filter(
        EP_NID_id=empresa_id,
        IT_CCODIGO__in=CODIGOS_INSUMOS_RECEPCION_TERRAMAR,
    ).order_by('IT_CCODIGO')
