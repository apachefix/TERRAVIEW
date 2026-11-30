from django import template

from apps.home.services.planificacion_presentacion import obtener_nombre_tipo_planificacion


register = template.Library()


@register.filter
def tipo_planificacion_visible(planificacion):
    return obtener_nombre_tipo_planificacion(planificacion)
