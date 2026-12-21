from django import template

from apps.home.services.planificacion_presentacion import obtener_nombre_tipo_planificacion


register = template.Library()


@register.filter
def tipo_planificacion_visible(planificacion):
    return obtener_nombre_tipo_planificacion(planificacion)


@register.filter
def citaciones_planificacion_visible(planificacion):
    citaciones = getattr(planificacion, '_citaciones_tipo_planificacion', None)
    if citaciones is None:
        citaciones = planificacion.citacion_set.filter(
            EP_NID_id=planificacion.EP_NID_id, CI_BHABILITADO=True, CI_BARCHIVADO=False,
        ).order_by('CI_NCUPO', 'pk')
    return ', '.join(str(citacion.pk) for citacion in citaciones)
