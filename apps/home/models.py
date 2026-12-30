# -*- encoding: utf-8 -*-
"""
Copyright (c) 2019 - present AppSeed.us
"""

from django.db import models
from django.core.exceptions import ValidationError
from django.contrib.auth.models import User
from django import template
from django.utils import timezone
from datetime import date
import uuid

from datetime import timedelta, datetime

from apps.home.general_postgres import *

register = template.Library()
# Create your models here.

###################################################################################################
################################## MODELO DE ETAPA 1 ##############################################
###################################################################################################
class SAP_OPOR_PROGRAMACION(models.Model):

    EP_NID = models.ForeignKey(
        'EMPRESA',
        verbose_name='Empresa',
        on_delete=models.PROTECT
    )

    # SAP
    SOP_DOCENTRY = models.CharField(max_length=50)

    # N PEDIDO
    SOP_DOCNUM = models.CharField(max_length=50)

    # ESTADO DOCUMENTO
    SOP_DOCSTATUS = models.CharField(max_length=10, blank=True, null=True)

    # CODIGO PROVEEDOR
    SOP_CARDCODE = models.CharField(max_length=50, blank=True, null=True)

    # NOMBRE PROVEEDOR
    SOP_CARDNAME = models.CharField(max_length=255, blank=True, null=True)

    # FECHAS SAP
    SOP_DOCDATE = models.DateTimeField(blank=True, null=True)
    SOP_TAXDATE = models.DateTimeField(blank=True, null=True)
    SOP_DOCDUEDATE = models.DateTimeField(blank=True, null=True)
    SOP_CREATEDATE = models.DateTimeField(blank=True, null=True)

    # CODIGO PRODUCTO
    SOP_ITEMCODE = models.CharField(max_length=50, blank=True, null=True)

    # DESCRIPCION PRODUCTO
    SOP_DSCRIPTIONS = models.CharField(max_length=255, blank=True, null=True)

    # CANTIDAD DISPONIBLE
    SOP_OPENQTY = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        default=0
    )

    # BL / CONTENEDOR
    SOP_CONTENEDOR = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    # PRODUCTOR
    SOP_PRODUCTOR = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    SOP_BHABILITADO = models.BooleanField(default=True)

    SOP_FFECHAREGISTRO = models.DateTimeField(auto_now_add=True)
    SOP_FFECHAACTUALIZACION = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'SAP_OPOR_PROGRAMACION'

        constraints = [
            models.UniqueConstraint(
                fields=['EP_NID', 'SOP_DOCENTRY', 'SOP_ITEMCODE'],
                name='unique_sap_opor_empresa_docentry_item'
            )
        ]

    def __str__(self):
        return f'{self.SOP_DOCNUM} - {self.SOP_ITEMCODE}'
class EMPRESA(models.Model):
    EP_CRAZONSOCIAL = models.CharField(("Razón social"), max_length=128, null=False)
    EP_CRUT = models.CharField(("Rut"), max_length=128, null=False)
    EP_CEMAIL = models.CharField(("Email"), max_length=128, null=True, blank=True)
    EP_CTELEFONO = models.CharField(("Teléfono"), max_length=128, null=True, blank=True)
    EP_CDIRECCION = models.CharField(("Dirección"), max_length=256, null=True, blank=True)
    EP_CBASEDATOS = models.CharField(("Nombre base de datos"), max_length=128, null=False)
    EP_CUSUARIOSBD = models.CharField(("Usuario base de datos"), max_length=128, null=False)
    EP_CPASSWORDBD = models.CharField(("Contraseña base de datos"), max_length=128, null=True)
    EP_CPORT = models.CharField(("Puerto base de datos"), max_length=128, null=False)
    EP_CHOST = models.CharField(("Host base de datos"), max_length=128, null=True)
    EP_CSERVER = models.CharField(("Server SAP"), max_length=128, null=True)
    EP_CLISENCESERVER = models.CharField(("Server SAP"), max_length=128, null=True)
    EP_CDB_SERVER_TYPE = models.CharField(("Tipo de base de datos"), max_length=128, null=True)
    EP_CUSER_SAP = models.CharField(("Usuario SAP"), max_length=128, null=True)
    EP_CPASSWORD_SAP = models.CharField(("Contraseña SAP"), max_length=128, null=True)

    class Meta:
        db_table = "EMPRESA"
    
    def __str__(self):
        return self.EP_CRAZONSOCIAL
    def get_pk(self):
        return self.pk

class SYSLOGGER(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='id usuario', on_delete=models.PROTECT)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    LOG_FFECHAREGISTRO = models.DateTimeField(("Fecha Registro"),null=True,blank=True)
    LOG_CMODULO = models.CharField(("Modulo Origen"),max_length=128,null=True,blank=True)
    LOG_CDESCRIPCION = models.CharField(("Descripcion"),max_length=1024,null=True,blank=True)
    LOG_COPERACION =  models.CharField(("Operación"),max_length=24,null=True,blank=True)
    LOG_CADD1 = models.CharField(("Info Add 1"),max_length=128,null=True,blank=True)
    LOG_CADD2 = models.CharField(("Info Add 2"),max_length=128,null=True,blank=True)
    
    class Meta:
        db_table = 'SYSLOGGER'

    def __str__(self):
        return self.pk

class USERS_EXTENSION(models.Model):
    US_NID = models.OneToOneField(User, related_name='userv', on_delete=models.CASCADE)
    UX_IS_ADMINISTRADOR_SECUENCIA = models.BooleanField(("Es administrador de secuencias"), default=False)
    UX_IS_ADMINISTRADOR_ETAPA = models.BooleanField(("Es administrador de etapas"), default=False)
    UX_IS_PLANIFICADOR = models.BooleanField(("Es planificador"), default=False)
    UX_IS_RECEPCIONISTA = models.BooleanField(("Es recepcionista"), default=False)
    UX_IS_CLIENTE = models.BooleanField(("Es cliente"), default=False)
    UX_IS_PROVEEDOR = models.BooleanField(("Es proveedor"), default=False)
    UX_IS_CONDUCTOR = models.BooleanField(("Es conductor"), default=False)
    UX_IS_OPERADOR = models.BooleanField(("Es operador"), default=False)
    UX_IS_REPORTES = models.BooleanField(("Es reportes"), default=False)
    UX_IS_PROFORMA = models.BooleanField(("Es proforma"), default=False)
    UX_IS_TERRAMAR = models.BooleanField(("Es de Terramar Chile"), default=False)
    UX_IS_ACEITES = models.BooleanField(("Es de Aceites SBH"), default=False)
    UX_IS_ADMINISTRADOR_CONDUCTOR = models.BooleanField(("Es administrador de conductor"), default=False)
    class Meta:
        db_table = 'USERS_EXTENSION'

class USERS_EMPRESA(models.Model):
    US_NID = models.ForeignKey(
        User,
        related_name='empresas_asignadas',
        on_delete=models.CASCADE
    )
    EP_NID = models.ForeignKey(
    'EMPRESA',
        verbose_name='Id empresa',
        on_delete=models.PROTECT
    )

    class Meta:
        db_table = 'USERS_EMPRESA'
        constraints = [
            models.UniqueConstraint(
                fields=['US_NID', 'EP_NID'],
                name='unique_usuario_empresa'
            )
        ]

class REGION(models.Model):
    RG_CNOMBRE = models.CharField(("Nombre region"), max_length=128, null=False)
    RG_CCODIGO = models.CharField(("Codigo region"), max_length=128, null=False)

    class Meta:
        db_table = "REGION"

    def __str__(self):
        return self.RG_CNOMBRE
    def get_pk(self):
        return self.pk

class PROVINCIA(models.Model):
    RG_NID = models.ForeignKey(REGION, verbose_name='region_id', on_delete=models.PROTECT)
    PV_CNOMBRE = models.CharField(("Nombre provincia"), max_length=128, null=False)
    PV_CCODIGO = models.CharField(("Codigo provincia"), max_length=128, null=False)

    class Meta:
        db_table = 'PROVINCIA'

    def __str__(self):
        return self.PV_CNOMBRE
    def get_pk(self):
        return self.pk

class COMUNA(models.Model):
    PV_NID = models.ForeignKey(PROVINCIA, verbose_name="provincia_id", on_delete=models.PROTECT)
    COM_CNOMBRE = models.CharField(("Nombre comuna"), max_length=128, null=False)
    COM_CCODIGO = models.CharField(("Codigo comuna"), max_length=128, null=False)

    class Meta:
        db_table = "COMUNA"
    def __str__(self):
        return self.COM_CNOMBRE

class PARAMETRO(models.Model):
    PM_CGRUPO = models.CharField(("Grupo Parametro"),max_length=128,null=False)
    PM_CCODIGO = models.CharField(("Codigo Parametro"),max_length=128,null=False)
    PM_CDESCRIPCION = models.CharField(("Descripcion"),max_length=2048)
    PM_CVALOR1 = models.CharField(("Valor Texto 1"),max_length=2048)
    PM_CVALOR2 = models.CharField(("Valor Texto 2"),max_length=2048, blank=True,null=True)
    PM_CVALOR3 = models.CharField(("Valor Texto 3"),max_length=2048, blank=True,null=True)
    PM_NVALOR1 = models.DecimalField(("Valor Numerico 1"),max_digits=18,decimal_places=5,blank=True,null=True)
    PM_NVALOR2 = models.DecimalField(("Valor Numerico 2"),max_digits=18,decimal_places=5,blank=True,null=True)
    PM_NVALOR3 = models.DecimalField(("Valor Numerico 3"),max_digits=18,decimal_places=5,blank=True,null=True)

    class Meta:
        db_table = 'PARAMETRO'
        unique_together = (('PM_CGRUPO', 'PM_CCODIGO'),)

    def __str__(self):
        return self.PM_CCODIGO

class ZONA(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    ZON_CNOMBRE = models.CharField(("Nombre"), max_length=128, null=True, blank=True)
    ZON_CLATITUD1 = models.CharField(("Latitud 1"), max_length=128, null=True, blank=True)
    ZON_CLONGITUD1 = models.CharField(("Longitud 1"), max_length=128, null=True, blank=True)
    ZON_CLATITUD2 = models.CharField(("Latitud 2"), max_length=128, null=True, blank=True)
    ZON_CLONGITUD2 = models.CharField(("Longitud 2"), max_length=128, null=True, blank=True)
    ZON_CLATITUD3 = models.CharField(("Latitud 3"), max_length=128, null=True, blank=True)
    ZON_CLONGITUD3 = models.CharField(("Longitud 3"), max_length=128, null=True, blank=True)
    ZON_CLATITUD4 = models.CharField(("Latitud 4"), max_length=128, null=True, blank=True)
    ZON_CLONGITUD4 = models.CharField(("Longitud 4"), max_length=128, null=True, blank=True)
    ZON_CDESCRIPCION = models.TextField(("Descripcion"), null=True, blank=True)
    ZON_BHABILITADO = models.BooleanField(("Habilitado"), default=True)
    ZON_CCOLOR = models.CharField(("Color"), max_length=128, null=True, blank=True)
    ZON_NCANTIDADCUPOS = models.IntegerField(("Cantidad de cupos"), null=True)

    class Meta:
        db_table = "ZONA"

    def __str__(self):
        return self.ZON_CNOMBRE
    

class CALENDARIO(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT, null=True)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT, null=True)
    CA_CNOMBRE = models.CharField(("Nombre calendario"), max_length=128, null=True, blank=True)
    CA_FHORA_APERTURA = models.TimeField(("Hora de apertura"), null=True, default='08:00')
    CA_FHORA_CIERRE = models.TimeField(("Hora de cierre"), null=True, default='15:00')
    CA_NDIA = models.IntegerField(("Dia"), null=False)
    CA_NMES = models.IntegerField(("Mes"), null=False)
    CA_NANO = models.IntegerField(("Año"), null=False)
    CA_NCANTIDADCUPOS = models.IntegerField(("Cantidad de cupos"), null=False)
    CA_BIS_FERIADO = models.BooleanField(("Es feriado"), default=False)
    CA_BHABILITADO = models.BooleanField(("Habilitado"), default=True)

    class Meta:
        db_table = 'CALENDARIO'

    @property
    def TOTAL_CUPOS_DISPONIBLES(self):
        planificaciones = PLANIFICACION.objects.filter(CAL_NID = self.pk)

        cupos_xplanificacion = 0
        for row in planificaciones:
            cupos_xplanificacion += row.PL_NCANTIDADCUPOS

        cupos_disponibles = self.CA_NCANTIDADCUPOS - cupos_xplanificacion
        if cupos_disponibles < 0:
            return 0
        return cupos_disponibles

class PLANIFICACION(models.Model):
    TIPO_CHOICES = [
        ('RECEPCION', 'Recepción'),
        ('DESPACHO', 'Despacho')
    ]
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT, null=True, blank=True)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT, null=True)
    CAL_NID = models.ForeignKey(CALENDARIO, verbose_name='Id calendario', on_delete=models.PROTECT)
    US_ARCHIVADOR_ID = models.ForeignKey(User, verbose_name='Usuario archivador', related_name="Usuario_archivador_id", on_delete=models.PROTECT, null=True)
    PL_CTIPOCUPO = models.CharField(("Tipo de cupo"), choices=TIPO_CHOICES, max_length=128, null=False)
    PL_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    PL_FFECHAINICIO = models.DateTimeField(("Fecha y hora de inicio"), null=True)
    PL_FFECHAFIN = models.DateTimeField(("Fecha y hora de termino"), null=True, blank=True)
    PL_FFECHAARCHIVADO = models.DateField(("Fecha de archivado"), null=True, blank=True)
    PL_NCANTIDADCUPOS = models.IntegerField(("Cantidad de cupos"), null=True, blank=True)
    PL_NSOBRECUPO = models.BooleanField(("Es sobre cupo"), default=False)
    PL_NCANTIDADSOBRECUPO = models.IntegerField(("Cantidad de sobrecupos"), default=0)
    PL_BARCHIVADO = models.BooleanField(("Archivado"), default=False)



    class Meta:
        db_table = 'PLANIFICACION'

    @property
    def TOTAL_CUPOS_DISPONIBLES(self):
        total_citaciones = self.TOTAL_CITACIONES
        diferencia = self.PL_NCANTIDADCUPOS - total_citaciones
        if diferencia < 0:
            return 0
        return self.PL_NCANTIDADCUPOS - total_citaciones

    @property
    def TOTAL_CITACIONES(self):
        return CITACION.objects.filter(
            PL_NID_id=self.pk, CI_BHABILITADO=True, CI_BARCHIVADO=False,
        ).exclude(
            EP_NID_id=2,
            SC_NID__SE_CCODIGO='RECEPCION_NEW_JERSEY_P2_OPERACION_INTERNA',
        ).count()

    @property
    def TOTAL_SOBRECUPO(self):
        total_citaciones = self.TOTAL_CITACIONES
        if self.PL_NCANTIDADCUPOS < total_citaciones:
            return total_citaciones - self.PL_NCANTIDADCUPOS
        
        planificaciones = PLANIFICACION.objects.filter(CAL_NID = self.CAL_NID)
        total_cupos_planificaciones = 0 
        for planificacion in planificaciones:
            total_cupos_planificaciones += planificacion.PL_NCANTIDADCUPOS
        if self.CAL_NID.CA_NCANTIDADCUPOS < total_cupos_planificaciones:
            return total_cupos_planificaciones - self.CAL_NID.CA_NCANTIDADCUPOS

        return 0

    @property
    def TOTAL_SOBRECUPOS_USADOS(self):
        return CITACION.objects.filter(
            PL_NID_id=self.pk,
            CI_BHABILITADO=True,
            CI_BSOBRECUPO=True
        ).count()

    @property
    def TOTAL_SOBRECUPOS_CONFIGURADOS(self):
        return (self.PL_NCANTIDADSOBRECUPO or 0) + self.TOTAL_SOBRECUPOS_USADOS

    @property
    def TOTAL_SOBRECUPOS_DISPONIBLES(self):
        return max(self.PL_NCANTIDADSOBRECUPO or 0, 0)

    @property
    def TIENE_SOBRECUPOS(self):
        return self.PL_NSOBRECUPO or self.TOTAL_SOBRECUPOS_CONFIGURADOS > 0

###################################################################################################
################################## MODELO DE ETAPA 2 ##############################################
###################################################################################################

class SOCIONEGOCIO(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name="Id empresa", on_delete=models.PROTECT)
    SN_CCODIGO_SAP = models.CharField(("Codigo SAP"), max_length=128, null=True)
    SN_CRAZONSOCIAL = models.CharField(("Razon social"), max_length=128, null=False)
    SN_CRUT = models.CharField(("Rut"), max_length=128, null=False)
    SN_CDIRECCION = models.CharField(("Direccion"), max_length=256, null=True, blank=True)
    SN_CCONTACTO = models.CharField(("Nombre contacto"), max_length=128, null=True, blank=True)
    SN_CTELEFONO = models.CharField(("Telefono"), max_length=128, null=True, blank=True)
    SN_CEMAIL = models.CharField(("Email"), max_length=128, null=True, blank=True)
    SN_BHABILITADO = models.BooleanField(("Habilitado"), default=True)
    SN_CTIPO = models.CharField(("Cliente/Proveedor"), max_length=128, null=False)
    SN_BGENERICO = models.BooleanField(("Es generico"), default=False)

    class Meta:
        db_table = 'SOCIONEGOCIO'

    def __str__(self):
        return self.SN_CRUT+' - ' + self.SN_CRAZONSOCIAL
    def get_nombre(self):
        return self.SN_CRAZONSOCIAL

    @property
    def LISTA_DOCUMENTOS(self):
        if self.SN_CTIPO == 'S':
            tipos_documentos = list(LISTADO_DOCUMENTO.objects.filter(LIS_CGRUPO = 'Proveedor', LIS_BOBLIGATORIO = True, LIS_BHABILITADO = True).values_list("LIS_CNOMBREDOCUMENTO", flat=True))
        elif self.SN_CTIPO == 'C':
            tipos_documentos = list(LISTADO_DOCUMENTO.objects.filter(LIS_CGRUPO = 'Cliente', LIS_BOBLIGATORIO = True, LIS_BHABILITADO = True).values_list("LIS_CNOMBREDOCUMENTO", flat=True))
        alerta = []
        lista_documentos_guardados = list(DOCUMENTO_SOCIONEGOCIO.objects.filter(SN_NID = self.pk, DSN_BHABILITADO = True).values_list("DSN_CTIPO", flat=True))
        if len(lista_documentos_guardados) > 0:
            alerta = [i for i in tipos_documentos if i not in lista_documentos_guardados]
        else:
            alerta = tipos_documentos
        return alerta
    
    @property
    def ESTADO_DOCUMENTOS(self):
        if self.SN_CTIPO == 'S':
            tipos_documentos = list(LISTADO_DOCUMENTO.objects.filter(LIS_CGRUPO = 'Proveedor', LIS_BOBLIGATORIO = True, LIS_BHABILITADO = True).values_list("LIS_CNOMBREDOCUMENTO", flat=True))
        elif self.SN_CTIPO == 'C':
            tipos_documentos = list(LISTADO_DOCUMENTO.objects.filter(LIS_CGRUPO = 'Cliente', LIS_BOBLIGATORIO = True, LIS_BHABILITADO = True).values_list("LIS_CNOMBREDOCUMENTO", flat=True))
        
        alerta = []
        documentos_en_lista = []
        lista_documentos_guardados = list(DOCUMENTO_SOCIONEGOCIO.objects.filter(SN_NID = self.pk, DSN_BHABILITADO = True).values_list("DSN_CTIPO", flat=True))
        documentos = DOCUMENTO_SOCIONEGOCIO.objects.filter(SN_NID = self.pk, DSN_BHABILITADO = True)

        if len(lista_documentos_guardados) > 1:
            documentos_en_lista = [i for i in tipos_documentos if i in lista_documentos_guardados]
            for i in documentos:
                if i.DSN_CTIPO in documentos_en_lista:
                    if i.DSN_FFECHAVENCIMIENTO and i.DIAS_VENCIMIENTO > 1:
                        alerta.append([i.DSN_CTIPO, i.DIAS_VENCIMIENTO])
            # Ordenar la lista por días de vencimiento (los más críticos primero)
            alerta.sort(key=lambda x: x[1])
        return alerta

class USUARIO_SOCIONEGOCIO(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name="Id empresa", on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario',on_delete=models.PROTECT)
    SN_NID = models.ForeignKey(SOCIONEGOCIO, verbose_name='Id socionegocio', on_delete=models.PROTECT)
    USC_CTIPO = models.CharField(("Tipo S(Proveedor)/C(Cliente)"), max_length=128, null=False)

    class Meta:
        db_table = 'USUARIO_SOCIONEGOCIO'

class RUTA(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    RG_NID_INICIO = models.ForeignKey(REGION, verbose_name='Id region inicio', on_delete=models.PROTECT, related_name='ruta_inicio_region')
    PV_NID_INICIO = models.ForeignKey(PROVINCIA, verbose_name='Id provincia inicio', on_delete=models.PROTECT, related_name='ruta_inicio_provincia')
    COM_NID_INICIO = models.ForeignKey(COMUNA, verbose_name='Id comuna inicio', on_delete=models.PROTECT, related_name='ruta_inicio_comuna')
    RG_NID_TERMINO = models.ForeignKey(REGION, verbose_name='Id region termino', on_delete=models.PROTECT, related_name='ruta_termino_region')
    PV_NID_TERMINO = models.ForeignKey(PROVINCIA, verbose_name='Id provincia termino', on_delete=models.PROTECT, related_name='ruta_termino_provincia')
    COM_NID_TERMINO = models.ForeignKey(COMUNA, verbose_name='Id comuna termino', on_delete=models.PROTECT, related_name='ruta_termino_comuna')
    RUT_NTIEMPOMAXIMOENTREGA = models.DecimalField(("Tiempo maximo de entrega"), decimal_places=5, max_digits=18, null=False)
    RUT_NTIEMPOESTADIAPLANTA = models.DecimalField(("Tiempo estadia planta"), decimal_places=5, max_digits=18, null=False)
    RUT_CNOMBRE = models.CharField(("Nombre ruta"), max_length=256, null=False)
    RUT_CCODIGO = models.CharField(("Codigo ruta"), max_length=128, null=False)
    RUT_CCOMENTARIO = models.TextField(("Comentario"), null=True, blank=True)
    RUT_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    RUT_BHABILITADO = models.BooleanField(("Habilitado"), default=True)

    class Meta:
        db_table = 'RUTA'
    
    def __str__(self):
        return self.RUT_CNOMBRE


class CAMION(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name="Id empresa", on_delete=models.PROTECT)
    SN_NID = models.ForeignKey(SOCIONEGOCIO, verbose_name="Id socio negocio", on_delete=models.PROTECT, null=True)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario creador', on_delete=models.PROTECT, null=True, blank=True)
    CAM_CPATENTE = models.CharField(("Patente"), max_length=128, null=False)
    CAM_CMARCA = models.CharField(("Marca"), max_length=128, null=True,blank=True)
    CAM_CCOLOR = models.CharField(("Color"), max_length=128, null=True, blank=True)
    CAM_CMODELO  = models.CharField(("Modelo"), max_length=128, null=True, blank=True)
    CAM_CCARGA = models.CharField(("Carga"), max_length=128, null=True, blank=True)
    CAM_NMETROS3 = models.DecimalField(("Metros cubicos"), decimal_places=5, max_digits=18, null=True, blank=True)
    CAM_NANO = models.IntegerField(("Año"), null=True, blank=True)
    CAM_NKILOMETRAJE = models.DecimalField(("Kilometraje"), decimal_places=5, max_digits=18, null=True, blank=True)
    CAM_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    CAM_BHABILITADO = models.BooleanField(("Habilitado"), default=True)

    class Meta:
        db_table = 'CAMION'

    @property
    def LISTA_DOCUMENTOS(self):
        tipos_documentos = list(LISTADO_DOCUMENTO.objects.filter(LIS_CGRUPO = 'Camion', LIS_BOBLIGATORIO = True, LIS_BHABILITADO = True).values_list("LIS_CNOMBREDOCUMENTO", flat=True))
        
        alerta = []
        lista_documentos_guardados = list(DOCUMENTO_CAMION.objects.filter(CA_NID = self.pk, DCA_BHABILITADO = True).values_list("DCA_CTIPO", flat=True))
        if len(lista_documentos_guardados) > 0:
            alerta = [i for i in tipos_documentos if i not in lista_documentos_guardados]
        else:
            alerta = tipos_documentos
        return alerta
    
    @property
    def ESTADO_DOCUMENTOS(self):
        tipos_documentos = list(LISTADO_DOCUMENTO.objects.filter(LIS_CGRUPO = 'Camion', LIS_BOBLIGATORIO = True, LIS_BHABILITADO = True).values_list("LIS_CNOMBREDOCUMENTO", flat=True))
        
        alerta = []
        documentos_en_lista = []
        lista_documentos_guardados = list(DOCUMENTO_CAMION.objects.filter(CA_NID = self.pk, DCA_BHABILITADO = True).values_list("DCA_CTIPO", flat=True))
        documentos = DOCUMENTO_CAMION.objects.filter(CA_NID = self.pk, DCA_BHABILITADO = True)

        if len(lista_documentos_guardados) > 1:
            documentos_en_lista = [i for i in tipos_documentos if i in lista_documentos_guardados]
            for i in documentos:
                if i.DCA_CTIPO in documentos_en_lista:
                    if i.DCA_FFECHAVENCIMIENTO and i.DIAS_VENCIMIENTO > 1:
                        alerta.append([i.DCA_CTIPO, i.DIAS_VENCIMIENTO])
        return alerta

    # @property
    # def DOCUMENTOS_REQUERIDOS(self):
    #     """Retorna la cantidad de documentos requeridos"""
    #     return LISTADO_DOCUMENTO.objects.filter(
    #         LIS_CGRUPO='Camion', 
    #         LIS_BOBLIGATORIO=True, 
    #         LIS_BHABILITADO=True
    #     ).count()

class CONDUCTOR(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name="Id empresa", on_delete=models.PROTECT)
    SN_NID = models.ForeignKey(SOCIONEGOCIO, verbose_name="Id socio negocio", on_delete=models.PROTECT, null=True)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario creador', on_delete=models.PROTECT, null=True, blank=True)
    CON_CNOMBRE = models.CharField(("Nombre conductor"), max_length=128, null=False)
    CON_CAPELLIDO = models.CharField(("Apellido"), max_length=128, null=False)
    CON_CRUT = models.CharField(("Rut"), max_length=128, null=False)
    CON_CEMAIL = models.CharField(("Email"), max_length=128, null=True, blank=True)
    CON_CTELEFONO = models.CharField(("Telefono"), max_length=128, null=True, blank=True)
    CON_CCODIGO_PAIS_TELEFONO = models.CharField("Codigo pais telefono", max_length=5, null=True, blank=True)
    CON_CDIRECCION = models.CharField(("Direccion"), max_length=256, null=True, blank=True)
    CON_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    CON_BHABILITADO = models.BooleanField(("Habilitado"), default=True)
    CON_NPERIODO_EXTRA = models.IntegerField(("Periodo extra"), default = 10)

    class Meta:
        db_table = 'CONDUCTOR'
    
    @property
    def LISTA_DOCUMENTOS(self):
        tipos_documentos = list(LISTADO_DOCUMENTO.objects.filter(LIS_CGRUPO = 'Conductor', LIS_BOBLIGATORIO = True, LIS_BHABILITADO = True).values_list("LIS_CNOMBREDOCUMENTO", flat=True))
        alerta = []
        documentos = DOCUMENTO_CONDUCTOR.objects.filter(CON_NID = self.pk, DCON_BHABILITADO = True)

        # Verificar documentos faltantes
        documentos_existentes = list(documentos.values_list('DCON_CTIPO', flat=True))
        documentos_faltantes = [doc for doc in tipos_documentos if doc not in documentos_existentes]
        
        if documentos_faltantes:
            # Si faltan documentos, retornamos una lista con el primer documento faltante y -999 para indicar que falta
            return [[documentos_faltantes[0], -999]]
            
        # Si no faltan documentos, verificamos vencimientos
        for doc in documentos:
            if doc.DCON_CTIPO in tipos_documentos and doc.DCON_FFECHAVENCIMIENTO:
                dias = doc.DIAS_VENCIMIENTO
                if dias <= 30:  # Si está vencido o próximo a vencer (30 días o menos)
                    alerta.append([doc.DCON_CTIPO, dias])
        
        # Ordenar la lista por días de vencimiento (los más críticos primero)
        if alerta:
            alerta.sort(key=lambda x: x[1])
        return alerta
    
    @property
    def ESTADO_DOCUMENTOS(self):
        tipos_documentos = list(LISTADO_DOCUMENTO.objects.filter(LIS_CGRUPO = 'Conductor', LIS_BOBLIGATORIO = True, LIS_BHABILITADO = True).values_list("LIS_CNOMBREDOCUMENTO", flat=True))
        documentos = DOCUMENTO_CONDUCTOR.objects.filter(CON_NID = self.pk, DCON_BHABILITADO = True)
        
        # Verificar documentos faltantes
        documentos_existentes = list(documentos.values_list('DCON_CTIPO', flat=True))
        documentos_faltantes = [doc for doc in tipos_documentos if doc not in documentos_existentes]
        
        if documentos_faltantes:
            # Si faltan documentos, retornamos una lista con el primer documento faltante y -999 para indicar que falta
            return [[documentos_faltantes[0], -999]]
            
        # Si no faltan documentos, verificamos vencimientos
        alerta = []
        for doc in documentos:
            if doc.DCON_CTIPO in tipos_documentos and doc.DCON_FFECHAVENCIMIENTO:
                dias = doc.DIAS_VENCIMIENTO
                if dias <= 30:  # Si está vencido o próximo a vencer (30 días o menos)
                    alerta.append([doc.DCON_CTIPO, dias])
        
        # Ordenar la lista por días de vencimiento (los más críticos primero)
        if alerta:
            alerta.sort(key=lambda x: x[1])
        return alerta


class CONDUCTOR_EMPRESA(models.Model):
    """Pertenencia operacional de un conductor a una empresa.

    ``CONDUCTOR.EP_NID`` se mantiene como propietario histórico del registro;
    esta tabla permite que el mismo conductor opere en más de una empresa.
    """
    CON_NID = models.ForeignKey(
        CONDUCTOR, verbose_name='Id conductor', on_delete=models.PROTECT,
        related_name='empresas_operacionales',
    )
    EP_NID = models.ForeignKey(
        EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT,
        related_name='conductores_operacionales',
    )
    US_NID = models.ForeignKey(
        User, verbose_name='Usuario registro', on_delete=models.PROTECT,
        null=True, blank=True,
    )
    CEM_BHABILITADO = models.BooleanField(('Habilitado'), default=True)
    CEM_FFECHAREGISTRO = models.DateTimeField(('Fecha registro'), auto_now_add=True)

    class Meta:
        db_table = 'CONDUCTOR_EMPRESA'
        constraints = [
            models.UniqueConstraint(
                fields=['CON_NID', 'EP_NID'], name='unique_conductor_empresa',
            )
        ]

    def __str__(self):
        return f'{self.CON_NID_id} / {self.EP_NID_id}'

class LISTADO_DOCUMENTO(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT, null=True, blank=True)
    LIS_CNOMBREDOCUMENTO = models.CharField(("Nombre documento"), max_length=128, null=False)
    LIS_CGRUPO = models.CharField(("Grupo"), max_length=128, null=False)
    LIS_CCODIGO = models.CharField(("Codigo"), max_length=128, null=False)
    LIS_CDESCRIPCION = models.CharField(("Descripcion"), max_length=128, null=True, blank=True)
    LIS_CFORMATO = models.CharField(("Formato"), max_length=128, null=False)
    LIS_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    LIS_BOBLIGATORIO = models.BooleanField(("Obligatorio"), default=False)
    LIS_BHABILITADO = models.BooleanField(("Habilitado"), default=True)

    class Meta:
        db_table = 'LISTADO_DOCUMENTO'

class DOCUMENTO_SOCIONEGOCIO(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    SN_NID = models.ForeignKey(SOCIONEGOCIO, verbose_name='Id socionegocio', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario creador', on_delete=models.PROTECT)
    DSN_CTIPO = models.CharField(("Tipo documento"), max_length=128, null=False)
    DSN_CESTADO = models.CharField(("Estado"), max_length=128, null=False)
    DSN_CRUTADOC = models.CharField(("Ruta documento"), max_length=128, null=False)
    DSN_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    DSN_FFECHAEMISION = models.DateField(("Fecha emisión"), null=True, blank=True)
    DSN_FFECHAVENCIMIENTO = models.DateField(("Fecha vencimiento"), null=True, blank=True)
    DSN_BHABILITADO = models.BooleanField(("Habilitado"), default=True)
    DSN_BOBLIGATORIO = models.BooleanField(("Obligatorio"), default=False)

    class Meta:
        db_table = 'DOCUMENTO_SOCIONEGOCIO'
    
    @property
    def DIAS_VENCIMIENTO(self):
        if self.DSN_FFECHAVENCIMIENTO:
            dias = 0
            today = date.today()
            fecha_vencimiento = self.DSN_FFECHAVENCIMIENTO
            dias_vencimiento_str = fecha_vencimiento - today
            dias_vencimiento = (str(dias_vencimiento_str).split(',')[0]).split(' ')[0]
            if dias_vencimiento == 0 or dias_vencimiento == '0:00:00':
                dias = 0
            else:
                dias = int(dias_vencimiento)
        else:
            dias = 9999
        return dias

class DOCUMENTO_CAMION(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    CA_NID = models.ForeignKey(CAMION, verbose_name='Id camion', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario creador', on_delete=models.PROTECT, null=True, blank=True)
    DCA_CTIPO = models.CharField(("Tipo documento"), max_length=128, null=False)
    DCA_CESTADO = models.CharField(("Estado"), max_length=128, null=False)
    DCA_CRUTADOC = models.CharField(("Ruta documento"), max_length=256, null=False)
    DCA_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    DCA_FFECHAEMISION = models.DateField(("Fecha emisión"), null=False)
    DCA_FFECHAVENCIMIENTO = models.DateField(("Fecha vencimiento"), null=False)
    DCA_BHABILITADO = models.BooleanField(("Hablitado"), default=True)

    class Meta:
        db_table = 'DOCUMENTO_CAMION'

    @property
    def DIAS_VENCIMIENTO(self):
        if self.DCA_FFECHAVENCIMIENTO:
            dias = 0
            today = date.today()
            fecha_vencimiento = self.DCA_FFECHAVENCIMIENTO
            dias_vencimiento_str = fecha_vencimiento - today
            dias_vencimiento = (str(dias_vencimiento_str).split(',')[0]).split(' ')[0]
            if dias_vencimiento == 0 or dias_vencimiento == '0:00:00':
                dias = 0
            else:
                dias = int(dias_vencimiento)
        else:
            dias = 9999
        return dias

class DOCUMENTO_CONDUCTOR(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    CON_NID = models.ForeignKey(CONDUCTOR, verbose_name='Id conductor', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario creador', on_delete=models.PROTECT)
    DCON_CTIPO = models.CharField(("Tipo documento"), max_length=128, null=False)
    DCON_CESTADO = models.CharField(("Estado"), max_length=128, null=False)
    DCON_CRUTADOC = models.CharField(("Ruta documento"), max_length=256, null=False)
    DCON_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    DCON_FFECHAEMISION = models.DateField(("Fecha emisión"), null=False)
    DCON_FFECHAVENCIMIENTO = models.DateField(("Fecha vencimiento"), null=False)
    DCON_BHABILITADO = models.BooleanField(("Hablitado"), default=True)

    class Meta:
        db_table = 'DOCUMENTO_CONDUCTOR'
    @property
    def DIAS_VENCIMIENTO(self):
        if self.DCON_FFECHAVENCIMIENTO:
            dias = 0
            today = date.today()
            fecha_vencimiento = self.DCON_FFECHAVENCIMIENTO
            dias_vencimiento_str = fecha_vencimiento - today
            dias_vencimiento = (str(dias_vencimiento_str).split(',')[0]).split(' ')[0]
            if dias_vencimiento == 0 or dias_vencimiento == '0:00:00':
                dias = 0
            else:
                dias = int(dias_vencimiento)
            return dias
        else:
            return 9999

class TARIFA_GLOBAL(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    RUT_NID = models.ForeignKey(RUTA, verbose_name="Id ruta", on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', null=True, blank=True, on_delete=models.PROTECT)
    MODIFICADO_POR = models.ForeignKey(User, verbose_name="Id usuario modificador", related_name="id_usuario_modifcador", null=True, on_delete=models.PROTECT)
    SN_NID = models.ForeignKey(SOCIONEGOCIO, verbose_name='Id socio negocio', on_delete=models.PROTECT)
    TAR_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    TAR_FFECHAULTIMAMODIFICACION = models.DateTimeField(("Fecha ultima modificacion"), null=True, blank=True)
    TAR_NVALOR = models.DecimalField(("Valor tarifa"), decimal_places=5, max_digits=18, null=False)
    TAR_NVALORPREVIO = models.DecimalField(("Valor tarifa previo"), decimal_places=5, max_digits=18, null=True, blank=True)
    TAR_CNOMBRETARIFA = models.CharField(("Nombre tarifa"), max_length=128, null=False)
    TAR_CTIPOTARIFA  = models.CharField(("Tipo tarifa"), max_length=128, null=False)
    TAR_CDIVISA = models.CharField(("Moneda"), max_length=128, null=False)
    TAR_BHABILITADO = models.BooleanField(("Hablitado"), default=True)

    class Meta:
        db_table = 'TARIFA_GLOBAL'

class TARIFA_LOG(models.Model):
    TAR_NID = models.ForeignKey(TARIFA_GLOBAL, verbose_name='Id tarifa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)
    TL_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    TL_NVALOR = models.DecimalField(("Valor tarifa"), decimal_places=5, max_digits=18, null=False)

    class Meta:
        db_table = 'TARIFA_LOG'

class CONCEPTO_VARIACION_TARIFA(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Usuario creador', on_delete=models.PROTECT)
    CVT_CNOMBRE = models.CharField(('Nombre variacion'), max_length=128, null=False)
    CVT_CDESCRIPCION = models.TextField(('Descripcion variacion'), null=True, blank=True)
    CVT_NPORCENTAJEDEFAULT = models.DecimalField(('Porcentaje sugerido'), decimal_places=4, max_digits=9, null=True, blank=True)
    CVT_FFECHAINICIODEFAULT = models.DateField(('Fecha inicio sugerida'), null=True, blank=True)
    CVT_FFECHAVENCIMIENTODEFAULT = models.DateField(('Fecha vencimiento sugerida'), null=True, blank=True)
    CVT_BHABILITADO = models.BooleanField(('Habilitado'), default=True)
    CVT_FFECHAREGISTRO = models.DateTimeField(('Fecha registro'), auto_now_add=True)

    class Meta:
        db_table = 'CONCEPTO_VARIACION_TARIFA'
        ordering = ['CVT_CNOMBRE', 'id']

    def __str__(self):
        return self.CVT_CNOMBRE


class AJUSTE_TARIFA(models.Model):
    TIPO_ICT = 'ICT'
    TIPO_ICT_ACUMULADO_6_MESES = 'ICT_ACUMULADO_6_MESES'
    TIPO_VARIACION_MANUAL = 'VARIACION_MANUAL'
    TIPOS = (
        (TIPO_ICT, 'ICT legacy'),
        (TIPO_ICT_ACUMULADO_6_MESES, 'ICT acumulado 6 meses'),
        (TIPO_VARIACION_MANUAL, 'Variacion manual'),
    )
    ESTADO_APLICADO = 'APLICADO'
    ESTADO_VENCIDO = 'VENCIDO'
    ESTADO_REVERSADO = 'REVERSADO'
    ESTADOS = (
        (ESTADO_APLICADO, 'Aplicado'),
        (ESTADO_VENCIDO, 'Vencido'),
        (ESTADO_REVERSADO, 'Reversado'),
    )
    ORIGEN_PORCENTAJE_ICT = 'ICT'
    ORIGEN_PORCENTAJE_MANUAL = 'MANUAL'
    ORIGENES_PORCENTAJE = (
        (ORIGEN_PORCENTAJE_ICT, 'ICT calculado'),
        (ORIGEN_PORCENTAJE_MANUAL, 'Ajuste manual'),
    )
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    CVT_NID = models.ForeignKey(
        CONCEPTO_VARIACION_TARIFA, verbose_name='Concepto', null=True, blank=True,
        on_delete=models.PROTECT, related_name='ajustes'
    )
    US_NID = models.ForeignKey(
        User, verbose_name='Usuario aplicador', on_delete=models.PROTECT,
        related_name='ajustes_tarifa_aplicados'
    )
    REVERSADO_POR = models.ForeignKey(
        User, verbose_name='Usuario reversa', null=True, blank=True,
        on_delete=models.PROTECT, related_name='ajustes_tarifa_reversados'
    )
    AJT_CTIPO = models.CharField(('Tipo ajuste'), max_length=32, choices=TIPOS)
    AJT_NPORCENTAJE = models.DecimalField(('Porcentaje aplicado'), decimal_places=4, max_digits=9)
    AJT_NPORCENTAJECALCULADO = models.DecimalField(
        ('ICT acumulado calculado'), decimal_places=4, max_digits=9,
        null=True, blank=True,
    )
    AJT_NPORCENTAJEMANUAL = models.DecimalField(
        ('Ajuste manual'), decimal_places=4, max_digits=9,
        null=True, blank=True,
    )
    AJT_CORIGENPORCENTAJE = models.CharField(
        ('Origen porcentaje aplicado'), max_length=16,
        choices=ORIGENES_PORCENTAJE, null=True, blank=True,
    )
    AJT_CMOTIVOMANUAL = models.TextField(
        ('Motivo ajuste manual'), null=True, blank=True,
    )
    AJT_FPERIODOICTINICIO = models.DateField(
        ('Inicio periodo ICT'), null=True, blank=True
    )
    AJT_FPERIODOICTFIN = models.DateField(
        ('Fin periodo ICT'), null=True, blank=True
    )
    AJT_CCOMPONENTESICT = models.TextField(
        ('Componentes mensuales ICT'), null=True, blank=True
    )
    AJT_FFECHAINICIO = models.DateField(('Fecha inicio'))
    AJT_FFECHAVENCIMIENTO = models.DateField(('Fecha vencimiento'))
    AJT_FFECHAAPLICACION = models.DateTimeField(('Fecha aplicacion'), auto_now_add=True)
    AJT_CESTADO = models.CharField(('Estado'), max_length=16, choices=ESTADOS, default=ESTADO_APLICADO)
    AJT_CFUENTE = models.CharField(('Fuente'), max_length=256, null=True, blank=True)
    AJT_CURLFUENTE = models.URLField(('URL fuente'), max_length=512, null=True, blank=True)
    AJT_CPERIODOICT = models.CharField(('Periodo ICT'), max_length=64, null=True, blank=True)
    AJT_COBSERVACION = models.TextField(('Observacion'), null=True, blank=True)
    AJT_FFECHAREVERSA = models.DateTimeField(('Fecha reversa'), null=True, blank=True)
    AJT_CMOTIVOREVERSA = models.TextField(('Motivo reversa'), null=True, blank=True)

    class Meta:
        db_table = 'AJUSTE_TARIFA'
        ordering = ['-AJT_FFECHAAPLICACION', '-id']


class AJUSTE_TARIFA_DETALLE(models.Model):
    AJT_NID = models.ForeignKey(
        AJUSTE_TARIFA, verbose_name='Ajuste tarifa', on_delete=models.PROTECT,
        related_name='detalles'
    )
    TAR_NID = models.ForeignKey(TARIFA_GLOBAL, verbose_name='Tarifa', on_delete=models.PROTECT)
    AJTD_NVALORANTERIOR = models.DecimalField(('Valor anterior'), decimal_places=5, max_digits=18)
    AJTD_NVALORNUEVO = models.DecimalField(('Valor nuevo'), decimal_places=5, max_digits=18)
    AJTD_NPORCENTAJE = models.DecimalField(('Porcentaje'), decimal_places=4, max_digits=9)
    AJTD_FFECHAREGISTRO = models.DateTimeField(('Fecha registro'), auto_now_add=True)

    class Meta:
        db_table = 'AJUSTE_TARIFA_DETALLE'
        constraints = [
            models.UniqueConstraint(fields=['AJT_NID', 'TAR_NID'], name='uq_ajuste_tarifa_detalle'),
        ]


class AJUSTE_TARIFA_CITACION_DETALLE(models.Model):
    AJT_NID = models.ForeignKey(
        AJUSTE_TARIFA, verbose_name='Ajuste tarifa', on_delete=models.PROTECT,
        related_name='detalles_citaciones'
    )
    CI_NID = models.ForeignKey('CITACION', verbose_name='Citacion', on_delete=models.PROTECT)
    TAR_NID = models.ForeignKey(TARIFA_GLOBAL, verbose_name='Tarifa', on_delete=models.PROTECT)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Usuario aplicador', on_delete=models.PROTECT)
    AJTC_NVALORANTERIOR = models.DecimalField(('Valor citacion anterior'), decimal_places=5, max_digits=18)
    AJTC_NVALORNUEVO = models.DecimalField(('Valor citacion nuevo'), decimal_places=5, max_digits=18)
    AJTC_FFECHAREGISTRO = models.DateTimeField(('Fecha registro'), auto_now_add=True)

    class Meta:
        db_table = 'AJUSTE_TARIFA_CITACION_DETALLE'
        constraints = [
            models.UniqueConstraint(
                fields=['AJT_NID', 'CI_NID'],
                name='uq_ajuste_tarifa_citacion_detalle',
            ),
        ]


###################################################################################################
################################## MODELO DE ETAPA 3 ##############################################
###################################################################################################

class CITACION(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT, null=True, blank=True)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    RUT_NID = models.ForeignKey(RUTA, verbose_name='Id ruta', on_delete=models.PROTECT, null=True, blank=True)
    TAR_NID = models.ForeignKey(TARIFA_GLOBAL, verbose_name='Id tarifa', on_delete=models.PROTECT, null=True, blank=True)
    PL_NID = models.ForeignKey(PLANIFICACION, verbose_name='Id planificacion', on_delete=models.PROTECT)
    SN_NID = models.ForeignKey(SOCIONEGOCIO, verbose_name='Id socio negocio', on_delete=models.PROTECT, null=True, blank=True, related_name='citaciones_as_negocio')
    CON_NID = models.ForeignKey(CONDUCTOR, verbose_name='id conductor', on_delete=models.PROTECT, null=True, blank=True)
    CA_NID = models.ForeignKey(CAMION, verbose_name='Id camion', on_delete=models.PROTECT, null=True, blank=True)
    SC_NID = models.ForeignKey("SECUENCIA", verbose_name='Id secuencia', on_delete=models.PROTECT)
    PRO_NID = models.ForeignKey(SOCIONEGOCIO, verbose_name='Id proveedor', on_delete=models.PROTECT, null=True, blank=True, related_name='citaciones_as_proveedor')
    CI_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    CI_FFECHAINICIO = models.DateTimeField(("Fecha inicio"), null=True, blank=True)
    CI_FFECHATERMINO = models.DateTimeField(("Fecha termino"), null=True, blank=True)
    CI_FFECHACITACION = models.DateTimeField(("Fecha citacion"), null=False)
    CI_BAVISADO = models.BooleanField(("Avisado"), default=False)
    CI_BCONFIRMADO = models.BooleanField(("Confirmado"), default=False)
    CI_BARRIBADO = models.BooleanField(("Arribado"), default=False)
    CI_BHABILITADO = models.BooleanField(("Habilitado"), default=True)
    CI_BARCHIVADO = models.BooleanField(("Archivado"), default=False)
    CI_BSOBRECUPO = models.BooleanField(("Sobre cupo"), default=False)
    CI_NCUPO = models.IntegerField(("Numero cupo"), null=False)
    CI_CTIPO = models.CharField(("Tipo citacion"), max_length=128, null=True, blank=True)
    CI_CESTADO = models.CharField(("Estado"), max_length=128, null=False)
    CI_CTIPODOCUMENTO = models.CharField(("Tipo documento"), max_length=128, null=True, blank=True)
    CI_CNUMERODOCUMENTO = models.CharField(("Numero documento"), max_length=128, null=True, blank=True, db_index=True)
    CI_NVALORTARIFA = models.DecimalField(("Valor tarifa"), decimal_places=5, max_digits=18, null=True, blank=True)
    CI_NDIFERENCIATARIFA = models.DecimalField(("Diferencia tarifa"), decimal_places=5, max_digits=18, null=True, blank=True)
    CI_CCOMENTARIO = models.TextField(("Comentario"), null=True, blank=True)
    CI_CFECHAVENCIMIENTOPRODUCTO = models.CharField(("Fecha vencimiento producto DDMMAAAA"), max_length=8, null=True, blank=True)
    CI_NID_REF = models.IntegerField(("Id citacion original"), null=True, blank=True)
    CI_CTIPO_FLETE = models.CharField(("Tipo flete"), max_length=128, null=True, blank=True)
    CI_BCONFORME = models.BooleanField(("Entrega conforme"), default=False)
    CI_CVARIANTE_SECUENCIA = models.CharField(
        'Variante de secuencia', max_length=64, null=True, editable=False,
    )
    CI_BMUESTREO_PATIO = models.BooleanField('Muestreo en patio de camiones', null=True, blank=True, default=None)
    
    class Meta:
        db_table = 'CITACION'

    @property
    def ETAPA_ACTUAL(self):
        secuencia = self.SC_NID
        ultimo_etapa_log = ETAPA_LOG.objects.filter(CI_NID = self.pk, SC_NID = secuencia, EL_FFECHAFIN = None).first()
        if ultimo_etapa_log:
            return ETAPA.objects.get(pk = ultimo_etapa_log.ET_NID.pk)
        else:
            ultimo_etapa_log = ETAPA_LOG.objects.filter(CI_NID = self.pk, SC_NID = secuencia).order_by("-EL_FFECHAFIN").first()
            if ultimo_etapa_log:
                return ETAPA.objects.get(pk = ultimo_etapa_log.ET_NID.pk)
            else:
                return DETALLE_SECUENCIA.objects.filter(SC_NID = secuencia, SE_BHABILITADO = True, SE_NPASO = 1).first().ET_NID
    
    @property
    def ETAPA_SIGUIENTE(self):
        secuencia = self.SC_NID
        etapa_actual = self.ETAPA_ACTUAL
        detalle_secuencia = DETALLE_SECUENCIA.objects.get(SC_NID = secuencia, ET_NID = etapa_actual, SE_BHABILITADO = True)
        id_detalle_secuencia = get_siguiente_etapa(secuencia.pk, detalle_secuencia.SE_NPASO)

        if id_detalle_secuencia:
            return DETALLE_SECUENCIA.objects.get(pk = id_detalle_secuencia[0])
        else:
            return None


    @property
    def ETAPA_SALIDA(self):
        secuencia = self.SC_NID
        id_etapa_salida, etapa_salida = getEtapaSalida(self.EP_NID.pk, self.SC_NID.pk)
        etapa = ETAPA.objects.get(pk = id_etapa_salida)
        return etapa
    
    @property
    def hora_ingreso_etapa(self):        
        try:
            dato_operacion = ETAPA_LOG.objects.filter(CI_NID=self.pk, ET_NID=self.ETAPA_ACTUAL.pk).first()
            if dato_operacion :
                return dato_operacion.EL_FFECHAINICIO
            elif self.CI_FFECHAINICIO:
                return self.CI_FFECHAINICIO
            else:
                return None
        except Exception as e:
            # Manejar la excepción o registrarla en el log
            print(f"Error en hora_ingreso_etapa: {str(e)}")
            return None

    @property
    def tiempo_total_secuencia(self):
        try:
            if self.CI_FFECHATERMINO and self.CI_FFECHAINICIO:
                tiempo_total = self.CI_FFECHATERMINO - self.CI_FFECHAINICIO
                # tiempo_total = str(temp_tiempo_total).split(".")[0]                
                return tiempo_total
            else:
                tiempo_total = timezone.now() - self.CI_FFECHAINICIO
                # tiempo_total = str(temp_tiempo_total).split(".")[0]        
                return tiempo_total
        except Exception as e:
            # Manejar la excepción o registrarla en el log
            print(f"Error en tiempo_total_secuencia: {str(e)}")
            return None

    @property
    def tiempo_en_etapa_actual(self):
        try:
            dato_operacion = ETAPA_LOG.objects.filter(CI_NID=self.pk, ET_NID=self.ETAPA_ACTUAL.pk).first()
            if dato_operacion:
                tiempo_etapa = timezone.now() - dato_operacion.EL_FFECHAINICIO
                return tiempo_etapa
            else:
                ultimo_registro = ETAPA_LOG.objects.filter(CI_NID=self.pk).order_by("-EL_FFECHAINICIO").first()
                if ultimo_registro:
                    tiempo_etapa = timezone.now() - ultimo_registro.EL_FFECHAINICIO
                    return tiempo_etapa
                elif self.CI_FFECHATERMINO and self.CI_FFECHAREGISTRO:
                    tiempo_etapa = self.CI_FFECHATERMINO - self.CI_FFECHAREGISTRO
                    return tiempo_etapa
                else:
                    return None
        except Exception as e:
            # Manejar la excepción o registrarla en el log
            print(f"Error en tiempo_en_etapa_actual: {str(e)}")
            return None

    def GET_STATUS_PROFORMA(self):
        citacion_proforma = CITACION_PROFORMA.objects.filter(CI_NID = self).first()
        if citacion_proforma:
            if citacion_proforma.PRO_NID.PRO_CESTADO == 'AUTORIZADO':
                return False
            return True
        return True


class CITACION_ARCHIVO(models.Model):
    """Evento administrativo de archivo; no sustituye logs operacionales."""

    CI_NID = models.ForeignKey(CITACION, on_delete=models.PROTECT, related_name='archivos_forzados')
    EP_NID = models.ForeignKey(EMPRESA, on_delete=models.PROTECT)
    PL_NID = models.ForeignKey(PLANIFICACION, on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, on_delete=models.PROTECT)
    CAF_FFECHA = models.DateTimeField(default=timezone.now)
    CAF_CMOTIVO = models.TextField()
    CAF_CESTADO_PREVIO = models.CharField(max_length=128, blank=True)
    CAF_CETAPA_PREVIA = models.CharField(max_length=128, blank=True)
    CAF_CPASO_PREVIO = models.CharField(max_length=128, blank=True)
    CAF_CPATENTE = models.CharField(max_length=32, blank=True)
    CPA_NID = models.ForeignKey('CAMION_PATIO', on_delete=models.PROTECT, null=True, blank=True)
    CAF_CAMIONES_IDS = models.JSONField(default=list, blank=True)
    CAF_REFERENCIAS_SAP = models.JSONField(default=dict, blank=True)
    CAF_CONFLICTOS = models.JSONField(default=list, blank=True)
    CAF_CORIGEN = models.CharField(max_length=32, default='ARCHIVO_FORZADO')
    CAF_CRESULTADO = models.CharField(max_length=16, default='ARCHIVADA')
    CAF_FFECHA_REVERSION = models.DateTimeField(null=True, blank=True)
    US_REVIERTE_NID = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name='archivos_revertidos')
    CAF_CMOTIVO_REVERSION = models.TextField(blank=True)

    class Meta:
        db_table = 'CITACION_ARCHIVO'
        indexes = [models.Index(fields=['CI_NID', 'CAF_FFECHA'], name='CIT_ARCH_CI_FECHA_IDX')]


class CITACION_DETALLE_OPERACIONAL(models.Model):
    CI_NID = models.OneToOneField(CITACION, verbose_name='Id citacion', on_delete=models.CASCADE, related_name='detalle_operacional')
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Usuario creacion', on_delete=models.PROTECT, null=True, blank=True)
    CDO_CORIGEN = models.CharField('Origen', max_length=64, null=True, blank=True)
    CDO_CINF_24HRS = models.CharField('Inf 24 hrs', max_length=16, null=True, blank=True)
    CDO_CCODIGO_SAP = models.CharField('Codigo SAP', max_length=128, null=True, blank=True)
    CDO_BREQUIERE_APERTURA_LOTE = models.BooleanField('Requiere apertura de lote en Planificación', null=True, blank=True, default=None)
    CDO_CINSUMO = models.CharField('Insumo producto', max_length=256, null=True, blank=True)
    CDO_CPEDIDO_SAP = models.CharField('Pedido SAP', max_length=128, null=True, blank=True)
    CDO_CSAP_OPOR_ID = models.CharField('SAP OPOR id', max_length=128, null=True, blank=True)
    CDO_CPROVEEDOR_CODIGO = models.CharField('Codigo proveedor', max_length=128, null=True, blank=True)
    CDO_CBL_CONTENEDOR = models.CharField('Contenedor', max_length=128, null=True, blank=True)
    CDO_CBL = models.CharField('BL', max_length=128, null=True, blank=True)
    CDO_CGUIA = models.CharField('Guia', max_length=128, null=True, blank=True)
    CDO_CFECHA_PRODUCCION = models.CharField('Fecha produccion', max_length=128, null=True, blank=True)
    CDO_CFECHA_VENCIMIENTO = models.CharField('Fecha vencimiento', max_length=128, null=True, blank=True)
    CDO_CCDA = models.CharField('CDA', max_length=128, null=True, blank=True)
    CDO_CDI = models.CharField('DI', max_length=128, null=True, blank=True)
    CDO_CSUI = models.CharField('SUI', max_length=128, null=True, blank=True)
    CDO_CNAVE_NAVIERA = models.CharField('Nave naviera', max_length=256, null=True, blank=True)
    CDO_CBOOKING = models.CharField('Booking', max_length=128, null=True, blank=True)
    CDO_NCANTIDAD_DISPONIBLE = models.DecimalField('Cantidad disponible', max_digits=18, decimal_places=5, null=True, blank=True)
    CDO_CDOCENTRY = models.CharField('DocEntry', max_length=128, null=True, blank=True)
    CDO_CPRODUCTOR = models.CharField('Productor', max_length=256, null=True, blank=True)
    CDO_CTIPO_RECEPCION = models.CharField('Tipo recepcion', max_length=20, null=True, blank=True)
    CDO_CESTANQUE_ORIGEN = models.CharField('Estanque origen transferencia', max_length=128, null=True, blank=True)
    CDO_CCODIGO_PROPIETARIO = models.CharField('Codigo propietario transferencia', max_length=128, null=True, blank=True)
    CDO_CPROPIEDAD_PRODUCTO = models.CharField('Propiedad producto transferencia', max_length=128, null=True, blank=True)
    CDO_CUNIDAD_INVENTARIO = models.CharField('Unidad inventario transferencia', max_length=128, null=True, blank=True)
    CDO_NCANTIDAD_CAMION = models.DecimalField('Cantidad camion transferencia', max_digits=18, decimal_places=5, null=True, blank=True)
    CDO_NCANTIDAD_A_MOVER = models.DecimalField('Cantidad a mover transferencia', max_digits=18, decimal_places=5, null=True, blank=True)
    CDO_CALMACEN_DESTINO = models.CharField('Almacen destino', max_length=128, null=True, blank=True)
    CDO_CESTANQUE_DESTINO = models.CharField('Estanque destino', max_length=128, null=True, blank=True)
    CDO_COBSERVACION = models.TextField('Observacion', null=True, blank=True)
    CDO_FFECHACREACION = models.DateTimeField('Fecha creacion', auto_now_add=True)

    class Meta:
        db_table = 'CITACION_DETALLE_OPERACIONAL'
        indexes = [
            models.Index(fields=['EP_NID', 'CDO_CORIGEN'], name='CITACION_DE_EP_NID__cd1c92_idx'),
            models.Index(fields=['CDO_CCODIGO_SAP'], name='CITACION_DE_CDO_CCO_20d02e_idx'),
            models.Index(fields=['CDO_CPEDIDO_SAP'], name='CITACION_DE_CDO_CPE_bf9dd2_idx'),
            models.Index(fields=['CDO_CDOCENTRY'], name='CITACION_DE_CDO_CDO_14ae9a_idx'),
        ]


class CITACION_TRANSFERENCIA_DETALLE(models.Model):
    CI_NID = models.ForeignKey(
        CITACION,
        verbose_name='Id citacion',
        on_delete=models.CASCADE,
        related_name='detalles_transferencia',
    )
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Usuario creacion', on_delete=models.PROTECT, null=True, blank=True)
    CTD_CESTANQUE_ORIGEN = models.CharField('Estanque origen', max_length=128)
    CTD_CCODIGO_SAP = models.CharField('Codigo SAP', max_length=128)
    CTD_CINSUMO = models.CharField('Insumo', max_length=256)
    CTD_CCODIGO_PROPIETARIO = models.CharField('Codigo propietario', max_length=128, null=True, blank=True)
    CTD_CPROPIEDAD_PRODUCTO = models.CharField('Propiedad producto', max_length=256, null=True, blank=True)
    CTD_NSTOCK_DISPONIBLE = models.DecimalField('Stock disponible snapshot', max_digits=18, decimal_places=5)
    CTD_CUNIDAD_INVENTARIO = models.CharField('Unidad inventario snapshot', max_length=128)
    CTD_NCANTIDAD_A_MOVER = models.DecimalField('Cantidad a mover', max_digits=18, decimal_places=5)
    CTD_NORDEN = models.PositiveIntegerField('Orden')
    CTD_FFECHACREACION = models.DateTimeField('Fecha creacion', auto_now_add=True)

    class Meta:
        db_table = 'CITACION_TRANSFERENCIA_DETALLE'
        ordering = ['CTD_NORDEN', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['CI_NID', 'CTD_CESTANQUE_ORIGEN', 'CTD_CCODIGO_SAP'],
                name='CIT_TRANSF_UNQ_ESTANQUE_ITEM',
            ),
            models.UniqueConstraint(
                fields=['CI_NID', 'CTD_NORDEN'],
                name='CIT_TRANSF_UNQ_ORDEN',
            ),
        ]
        indexes = [
            models.Index(fields=['EP_NID', 'CTD_CESTANQUE_ORIGEN'], name='CIT_TRANSF_EP_EST_IDX'),
            models.Index(fields=['CTD_CCODIGO_SAP'], name='CIT_TRANSF_COD_IDX'),
        ]


class CITACION_PROSESA_RELACION(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    CI_NID_ORIGEN = models.OneToOneField(
        CITACION,
        verbose_name='Citacion Prosesa Piso 1',
        on_delete=models.PROTECT,
        related_name='relacion_prosesa_origen',
    )
    CI_NID_RETIRO = models.OneToOneField(
        CITACION,
        verbose_name='Citacion Prosesa Piso 2',
        on_delete=models.PROTECT,
        related_name='relacion_prosesa_retiro',
    )
    US_NID = models.ForeignKey(
        User,
        verbose_name='Usuario creacion',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    CPR_FFECHACREACION = models.DateTimeField('Fecha creacion', auto_now_add=True)

    class Meta:
        db_table = 'CITACION_PROSESA_RELACION'
        constraints = [
            models.CheckConstraint(
                check=~models.Q(CI_NID_ORIGEN=models.F('CI_NID_RETIRO')),
                name='CIT_PROSESA_ORIGEN_RETIRO_DISTINTOS',
            ),
        ]
        indexes = [
            models.Index(
                fields=['EP_NID', 'CPR_FFECHACREACION'],
                name='CIT_PROSESA_EP_FECHA_IDX',
            ),
        ]


class OPERACION_NEW_JERSEY(models.Model):
    class Modalidad(models.TextChoices):
        CON_CALIDAD = 'CON_CALIDAD', 'Contenedor a Piso con Calidad'
        SIN_CALIDAD = 'SIN_CALIDAD', 'Contenedor a Piso sin Calidad'

    class Estado(models.TextChoices):
        PENDIENTE_PROCESO_1 = 'PENDIENTE_PROCESO_1', 'Pendiente Proceso 1'
        CONTENEDOR_EN_NEW_JERSEY = 'CONTENEDOR_EN_NEW_JERSEY', 'Contenedor en New Jersey'
        PENDIENTE_PROCESO_2 = 'PENDIENTE_PROCESO_2', 'Pendiente Proceso 2'
        TRASLADO_PREPARADO = 'TRASLADO_PREPARADO', 'Traslado preparado'
        PENDIENTE_PROCESO_3 = 'PENDIENTE_PROCESO_3', 'Pendiente Proceso 3'
        PENDIENTE_PESO_FINAL = 'PENDIENTE_PESO_FINAL', 'Pendiente peso final'
        LISTA_TRANSFERENCIA_SAP = 'LISTA_TRANSFERENCIA_SAP', 'Lista transferencia SAP'
        COMPLETADA = 'COMPLETADA', 'Completada'
        CANCELADA = 'CANCELADA', 'Cancelada'

    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    PRO_NID = models.ForeignKey(
        SOCIONEGOCIO,
        verbose_name='Proveedor',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='operaciones_new_jersey',
    )
    US_NID = models.ForeignKey(User, verbose_name='Usuario creacion', on_delete=models.PROTECT)
    ONJ_CMODALIDAD = models.CharField('Modalidad', max_length=32, choices=Modalidad.choices)
    ONJ_CESTADO = models.CharField(
        'Estado',
        max_length=40,
        choices=Estado.choices,
        default=Estado.PENDIENTE_PROCESO_1,
    )
    ONJ_CITEM_CODE = models.CharField('ItemCode', max_length=128, null=True, blank=True)
    ONJ_CPRODUCTO = models.CharField('Producto', max_length=256, null=True, blank=True)
    ONJ_CPURCHASE_ORDER = models.CharField('Purchase Order', max_length=128, null=True, blank=True)
    ONJ_CBASE_ENTRY = models.CharField('BaseEntry', max_length=128, null=True, blank=True)
    ONJ_CBASE_LINE = models.CharField('BaseLine', max_length=128, null=True, blank=True)
    ONJ_CBODEGA_VIRTUAL = models.CharField('Bodega virtual', max_length=128)
    ONJ_CTK_DESTINO = models.CharField('TK destino', max_length=128, null=True, blank=True)
    ONJ_FFECHA_OPERACION = models.DateTimeField('Fecha operacion', null=True, blank=True)
    ONJ_FFECHACREACION = models.DateTimeField('Fecha creacion', auto_now_add=True)
    ONJ_FFECHAMODIFICACION = models.DateTimeField('Fecha modificacion', auto_now=True)
    ONJ_BHABILITADO = models.BooleanField('Habilitado', default=True)

    class Meta:
        db_table = 'OPERACION_NEW_JERSEY'
        indexes = [
            models.Index(fields=['EP_NID', 'ONJ_CESTADO'], name='NJ_OPER_EP_EST_IDX'),
            models.Index(fields=['ONJ_CITEM_CODE'], name='NJ_OPER_ITEM_IDX'),
        ]

    def __str__(self):
        return f'OPERACION NEW JERSEY #{self.pk or nueva} - {self.ONJ_CMODALIDAD} - {self.ONJ_CESTADO}'


class OPERACION_NEW_JERSEY_PROCESO(models.Model):
    class TipoProceso(models.TextChoices):
        PROCESO_1 = 'PROCESO_1', 'Proceso 1'
        PROCESO_2 = 'PROCESO_2', 'Proceso 2'
        PROCESO_3 = 'PROCESO_3', 'Proceso 3'

    class Estado(models.TextChoices):
        PENDIENTE = 'PENDIENTE', 'Pendiente'
        EN_PROCESO = 'EN_PROCESO', 'En proceso'
        COMPLETADO = 'COMPLETADO', 'Completado'
        CANCELADO = 'CANCELADO', 'Cancelado'

    ONJ_NID = models.ForeignKey(
        OPERACION_NEW_JERSEY,
        verbose_name='Operacion New Jersey',
        on_delete=models.PROTECT,
        related_name='procesos',
    )
    CI_NID = models.OneToOneField(
        CITACION,
        verbose_name='Citacion',
        on_delete=models.PROTECT,
        related_name='proceso_new_jersey',
    )
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Usuario creacion', on_delete=models.PROTECT)
    ONJP_CTIPO = models.CharField('Tipo proceso', max_length=20, choices=TipoProceso.choices)
    ONJP_CESTADO = models.CharField(
        'Estado',
        max_length=20,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
    )
    ONJP_FFECHACREACION = models.DateTimeField('Fecha creacion', auto_now_add=True)
    ONJP_FFECHAMODIFICACION = models.DateTimeField('Fecha modificacion', auto_now=True)

    class Meta:
        db_table = 'OPERACION_NEW_JERSEY_PROCESO'
        constraints = [
            models.UniqueConstraint(
                fields=['ONJ_NID', 'ONJP_CTIPO'],
                name='NJ_PROC_OPER_TIPO_UNQ',
            ),
        ]
        indexes = [
            models.Index(fields=['EP_NID', 'ONJP_CTIPO'], name='NJ_PROC_EP_TIPO_IDX'),
        ]

    def clean(self):
        super().clean()
        operacion_empresa_id = getattr(self.ONJ_NID, 'EP_NID_id', None)
        citacion_empresa_id = getattr(self.CI_NID, 'EP_NID_id', None)
        if self.EP_NID_id and operacion_empresa_id and self.EP_NID_id != operacion_empresa_id:
            raise ValidationError('La relacion New Jersey debe pertenecer a la empresa de la operacion.')
        if self.EP_NID_id and citacion_empresa_id and self.EP_NID_id != citacion_empresa_id:
            raise ValidationError('La relacion New Jersey debe pertenecer a la empresa de la citacion.')

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.ONJ_NID} - {self.ONJP_CTIPO} - Citacion #{self.CI_NID_id}'


class CITACION_DESPACHO_DETALLE(models.Model):
    CI_NID = models.OneToOneField(CITACION, verbose_name='Id citacion', on_delete=models.CASCADE, related_name='detalle_despacho')
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Usuario creacion', on_delete=models.PROTECT, null=True, blank=True)
    CDD_CDESTINO = models.CharField('Destino', max_length=256, null=True, blank=True)
    CDD_COC_CLIENTE = models.CharField('OC cliente', max_length=128, null=True, blank=True)
    CDD_NCANTIDAD_INTENTADA_DESPACHAR = models.DecimalField('Cantidad intentada a despachar', max_digits=18, decimal_places=5, null=True, blank=True)
    CDD_CCONDICION_ENTREGA = models.CharField('Condicion de entrega', max_length=128, null=True, blank=True)
    CDD_CSALIDA_DOCUMENTO = models.CharField('Salida de documento', max_length=128, null=True, blank=True)
    CDD_CGUIA = models.CharField('Guia despacho', max_length=128, null=True, blank=True)
    CDD_CEMPRESA_TRANSPORTE = models.CharField('Empresa transporte', max_length=256, null=True, blank=True)
    CDD_CCONDUCTOR = models.CharField('Conductor', max_length=256, null=True, blank=True)
    CDD_CTELEFONO_CONDUCTOR = models.CharField('Telefono conductor', max_length=64, null=True, blank=True)
    CDD_CPATENTE = models.CharField('Patente', max_length=32, null=True, blank=True)
    CDD_CORDEN_CARGA = models.CharField('Orden de carga', max_length=128, null=True, blank=True)
    CDD_FFECHA_DESPACHO = models.DateField('Fecha despacho', null=True, blank=True)
    CDD_FFECHA_LLEGADA_DESTINO = models.DateField('Fecha llegada a destino', null=True, blank=True)
    CDD_FHORA_LLEGADA_PLANTA = models.TimeField('Hora llegada a planta', null=True, blank=True)
    CDD_FHORA_LLEGADA_DESTINO = models.TimeField('Hora llegada a destino', null=True, blank=True)
    CDD_CVENTANA_HORARIA_DESPACHO = models.CharField('Ventana horaria despacho', max_length=128, null=True, blank=True)
    CDD_NPESO_INFORMADO = models.DecimalField('Peso informado', max_digits=18, decimal_places=5, null=True, blank=True)
    CDD_CBODEGA = models.CharField('Bodega', max_length=128, null=True, blank=True)
    CDD_CSECUENCIA_OPERACIONAL_CODIGO = models.CharField('Codigo secuencia operacional', max_length=128, null=True, blank=True)
    CDD_CSECUENCIA_OPERACIONAL_NOMBRE = models.CharField('Nombre secuencia operacional', max_length=256, null=True, blank=True)
    # Datos propios del modal de planificacion de Despacho Terramar. Son opcionales para preservar los registros SBH existentes.
    CDD_CCONTENEDOR_CRT = models.CharField('Contenedor / CRT despacho Terramar', max_length=128, null=True, blank=True)
    CDD_NPESO_1 = models.DecimalField('Peso 1 despacho Terramar', max_digits=18, decimal_places=5, null=True, blank=True)
    CDD_NMAXIS_1 = models.PositiveIntegerField('Numero Maxis 1 despacho Terramar', null=True, blank=True)
    CDD_CPATENTE_RAMPLA = models.CharField('Patente rampla despacho Terramar', max_length=32, null=True, blank=True)
    CDD_CCONTENEDOR_2_CRT = models.CharField('Contenedor 2 / CRT despacho Terramar', max_length=128, null=True, blank=True)
    CDD_NPESO_2 = models.DecimalField('Peso 2 despacho Terramar', max_digits=18, decimal_places=5, null=True, blank=True)
    CDD_NMAXIS_2 = models.PositiveIntegerField('Numero Maxis 2 despacho Terramar', null=True, blank=True)
    CDD_CTIPO_CAMION = models.CharField('Tipo camion despacho Terramar', max_length=32, null=True, blank=True)
    CDD_BPALLET = models.BooleanField('Carga con pallet despacho Terramar', null=True, blank=True)
    CDD_BRELLENO = models.BooleanField('Carga con relleno despacho Terramar', null=True, blank=True)
    CDD_CCODIGO_PAIS_TELEFONO = models.CharField('Codigo pais telefono despacho Terramar', max_length=5, null=True, blank=True)
    CDD_CHORA_CITACION = models.CharField('Hora citacion despacho Terramar', max_length=5, null=True, blank=True)
    CDD_CTRANSPORTE_A_CARGO = models.CharField('Transporte a cargo despacho Terramar', max_length=16, null=True, blank=True)
    CDD_CSAP_ABS_ID = models.CharField('SAP AbsID', max_length=128, null=True, blank=True)
    CDD_CSAP_NUMERO_ACUERDO = models.CharField('Numero acuerdo SAP', max_length=128, null=True, blank=True)
    CDD_CSAP_LINEA_ACUERDO = models.CharField('Linea acuerdo SAP', max_length=128, null=True, blank=True)
    CDD_CSAP_CLIENTE_CODIGO = models.CharField('Codigo cliente SAP', max_length=128, null=True, blank=True)
    CDD_CSAP_CLIENTE_NOMBRE = models.CharField('Nombre cliente SAP', max_length=256, null=True, blank=True)
    CDD_CSAP_OC_CLIENTE = models.CharField('OC cliente SAP', max_length=128, null=True, blank=True)
    CDD_CSAP_CODIGO_PRODUCTO = models.CharField('Codigo producto SAP', max_length=128, null=True, blank=True)
    CDD_CSAP_NOMBRE_PRODUCTO = models.CharField('Nombre producto SAP', max_length=256, null=True, blank=True)
    CDD_NSAP_CANTIDAD_PLANIFICADA = models.DecimalField('Cantidad planificada SAP', max_digits=18, decimal_places=5, null=True, blank=True)
    CDD_NSAP_CANTIDAD_CONSUMIDA = models.DecimalField('Cantidad consumida SAP', max_digits=18, decimal_places=5, null=True, blank=True)
    CDD_NSAP_SALDO_CONTRATO = models.DecimalField('Saldo contrato SAP', max_digits=18, decimal_places=5, null=True, blank=True)
    CDD_CSAP_UNIDAD_MEDIDA = models.CharField('Unidad medida SAP', max_length=64, null=True, blank=True)
    CDD_CSAP_DRAFT_DOCENTRY = models.CharField('DocEntry draft SAP despacho', max_length=128, null=True, blank=True)
    CDD_CSAP_DRAFT_DOCNUM = models.CharField('DocNum draft SAP despacho', max_length=128, null=True, blank=True)
    CDD_CJSON_DRAFT_REQUEST = models.TextField('JSON request draft SAP despacho', null=True, blank=True)
    CDD_CJSON_DRAFT_RESPONSE = models.TextField('JSON response draft SAP despacho', null=True, blank=True)
    CDD_FFECHA_DRAFT_SAP = models.DateTimeField('Fecha draft SAP despacho', null=True, blank=True)
    CDD_USUARIO_DRAFT_SAP = models.ForeignKey(User, verbose_name='Usuario draft SAP despacho', on_delete=models.PROTECT, null=True, blank=True, related_name='despacho_drafts_sap')
    CDD_CESTADO_DRAFT_SAP = models.CharField('Estado draft SAP despacho', max_length=64, null=True, blank=True)
    CDD_CSAP_UPDATE_ESTADO = models.CharField('Estado update SAP despacho', max_length=64, null=True, blank=True)
    CDD_CSAP_UPDATE_DOCENTRY = models.CharField('DocEntry update SAP despacho', max_length=128, null=True, blank=True)
    CDD_CJSON_UPDATE_REQUEST = models.TextField('JSON request update SAP despacho', null=True, blank=True)
    CDD_CJSON_UPDATE_RESPONSE = models.TextField('JSON response update SAP despacho', null=True, blank=True)
    CDD_FFECHA_UPDATE_SAP = models.DateTimeField('Fecha update SAP despacho', null=True, blank=True)
    CDD_USUARIO_UPDATE_SAP = models.ForeignKey(User, verbose_name='Usuario update SAP despacho', on_delete=models.PROTECT, null=True, blank=True, related_name='despacho_updates_sap')
    CDD_NSAP_PESO_SALIDA = models.DecimalField('Peso salida SAP despacho', max_digits=18, decimal_places=5, null=True, blank=True)
    CDD_FFECHACREACION = models.DateTimeField('Fecha creacion', auto_now_add=True)
    CDD_FFECHAACTUALIZACION = models.DateTimeField('Fecha actualizacion', auto_now=True)

    class Meta:
        db_table = 'CITACION_DESPACHO_DETALLE'
        indexes = [
            models.Index(fields=['EP_NID', 'CDD_COC_CLIENTE'], name='CIT_DESP_EP_OC_IDX'),
            models.Index(fields=['CDD_CPATENTE'], name='CIT_DESP_PATENTE_IDX'),
            models.Index(fields=['CDD_CSAP_NUMERO_ACUERDO'], name='CIT_DESP_SAP_ACUERDO_IDX'),
        ]


class CITACION_DESPACHO_ASIGNACION_SAP(models.Model):
    ESTADO_PLANIFICADA = 'PLANIFICADA'
    ESTADO_ANULADA = 'ANULADA'
    ESTADO_CHOICES = [
        (ESTADO_PLANIFICADA, 'Planificada'),
        (ESTADO_ANULADA, 'Anulada'),
    ]

    CDD_NID = models.ForeignKey(
        CITACION_DESPACHO_DETALLE,
        verbose_name='Detalle despacho',
        on_delete=models.CASCADE,
        related_name='asignaciones_sap',
    )
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Usuario creacion', on_delete=models.PROTECT, null=True, blank=True)
    CDAS_CSAP_ABS_ID = models.CharField('SAP AbsID snapshot', max_length=128, null=True, blank=True)
    CDAS_CSAP_NUMERO_ACUERDO = models.CharField('Numero acuerdo SAP snapshot', max_length=128, null=True, blank=True)
    CDAS_CSAP_LINEA_ACUERDO = models.CharField('Linea acuerdo SAP snapshot', max_length=128, null=True, blank=True)
    CDAS_CSAP_CODIGO_PRODUCTO = models.CharField('Codigo producto SAP snapshot', max_length=128, null=True, blank=True)
    CDAS_CSAP_NOMBRE_PRODUCTO = models.CharField('Nombre producto SAP snapshot', max_length=256, null=True, blank=True)
    CDAS_CSAP_CLIENTE_CODIGO = models.CharField('Codigo cliente SAP snapshot', max_length=128, null=True, blank=True)
    CDAS_CSAP_CLIENTE_NOMBRE = models.CharField('Nombre cliente SAP snapshot', max_length=256, null=True, blank=True)
    CDAS_CSAP_OC_CLIENTE = models.CharField('OC cliente SAP snapshot', max_length=128, null=True, blank=True)
    CDAS_NSAP_CANTIDAD_CONTRATO = models.DecimalField('Cantidad contrato SAP snapshot', max_digits=18, decimal_places=5, null=True, blank=True)
    CDAS_NSAP_CANTIDAD_CONSUMIDA = models.DecimalField('Cantidad consumida SAP snapshot', max_digits=18, decimal_places=5, null=True, blank=True)
    CDAS_NSAP_SALDO = models.DecimalField('Saldo SAP snapshot', max_digits=18, decimal_places=5, null=True, blank=True)
    CDAS_CSAP_UNIDAD_MEDIDA = models.CharField('Unidad medida SAP snapshot', max_length=64, null=True, blank=True)
    CDAS_NCANTIDAD_INTENTADA_DESPACHAR = models.DecimalField('Cantidad intentada a despachar', max_digits=18, decimal_places=5)
    CDAS_NORDEN = models.PositiveIntegerField('Orden de asignacion')
    CDAS_CESTADO = models.CharField('Estado', max_length=16, choices=ESTADO_CHOICES, default=ESTADO_PLANIFICADA)
    CDAS_FFECHA_SNAPSHOT = models.DateTimeField('Fecha snapshot SAP', default=timezone.now)
    CDAS_FFECHACREACION = models.DateTimeField('Fecha creacion', auto_now_add=True)
    CDAS_FFECHAACTUALIZACION = models.DateTimeField('Fecha actualizacion', auto_now=True)

    class Meta:
        db_table = 'CITACION_DESPACHO_ASIGNACION_SAP'
        ordering = ['CDAS_NORDEN', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['CDD_NID', 'CDAS_CSAP_ABS_ID', 'CDAS_CSAP_LINEA_ACUERDO'],
                name='CIT_DESP_SAP_UNQ_LINEA',
            ),
            models.UniqueConstraint(
                fields=['CDD_NID', 'CDAS_NORDEN'],
                name='CIT_DESP_SAP_UNQ_ORDEN',
            ),
            models.CheckConstraint(
                check=models.Q(CDAS_NCANTIDAD_INTENTADA_DESPACHAR__gt=0),
                name='CIT_DESP_SAP_CANT_POSITIVA',
            ),
        ]
        indexes = [
            models.Index(fields=['EP_NID', 'CDAS_CSAP_ABS_ID'], name='CIT_DESP_SAP_ABS_IDX'),
            models.Index(fields=['CDAS_CSAP_NUMERO_ACUERDO'], name='CIT_DESP_SAP_NUM_IDX'),
        ]


class CITACION_DESPACHO_CARGA(models.Model):
    """Configuración operacional; conserva el snapshot de planificación."""
    CI_NID = models.OneToOneField(CITACION, on_delete=models.PROTECT, related_name='carga_despacho')
    US_NID = models.ForeignKey(User, on_delete=models.PROTECT)
    cantidad_total = models.DecimalField(max_digits=18, decimal_places=5)
    zona_carga = models.CharField(max_length=64)
    version = models.PositiveIntegerField(default=1)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'CITACION_DESPACHO_CARGA'
        constraints = [models.CheckConstraint(check=models.Q(cantidad_total__gt=0), name='DESP_CARGA_TOTAL_POS')]


class CITACION_DESPACHO_ACUERDO_OPERACIONAL(models.Model):
    carga = models.ForeignKey(CITACION_DESPACHO_CARGA, on_delete=models.CASCADE, related_name='acuerdos')
    sap_abs_id = models.PositiveIntegerField()
    numero_acuerdo = models.CharField(max_length=128)
    cliente_codigo = models.CharField(max_length=128)
    cliente_nombre = models.CharField(max_length=256)
    oc_cliente = models.CharField(max_length=128, blank=True)
    cantidad = models.DecimalField(max_digits=18, decimal_places=5)
    orden = models.PositiveIntegerField()

    class Meta:
        db_table = 'CITACION_DESPACHO_ACUERDO_OP'
        ordering = ['orden', 'id']
        constraints = [
            models.UniqueConstraint(fields=['carga', 'sap_abs_id'], name='DESP_OP_ACUERDO_UNQ'),
            models.CheckConstraint(check=models.Q(cantidad__gt=0), name='DESP_OP_ACUERDO_POS'),
        ]


class CITACION_DESPACHO_ACUERDO_ESTANQUE(models.Model):
    acuerdo = models.ForeignKey(CITACION_DESPACHO_ACUERDO_OPERACIONAL, on_delete=models.CASCADE, related_name='estanques')
    warehouse_code = models.CharField(max_length=64)
    item_code = models.CharField(max_length=128)
    item_name = models.CharField(max_length=256)
    linea_acuerdo = models.CharField(max_length=128)
    unidad_medida = models.CharField(max_length=64)
    cantidad = models.DecimalField(max_digits=18, decimal_places=5)
    orden = models.PositiveIntegerField()

    class Meta:
        db_table = 'CITACION_DESPACHO_ACUERDO_TK'
        ordering = ['orden', 'id']
        constraints = [
            models.UniqueConstraint(fields=['acuerdo', 'warehouse_code', 'item_code'], name='DESP_OP_TK_ITEM_UNQ'),
            models.CheckConstraint(check=models.Q(cantidad__gt=0), name='DESP_OP_TK_POS'),
        ]


class CITACION_DESPACHO_ACUERDO_LOTE(models.Model):
    estanque = models.ForeignKey(CITACION_DESPACHO_ACUERDO_ESTANQUE, on_delete=models.CASCADE, related_name='lotes')
    batch_number = models.CharField(max_length=128)
    fecha_vencimiento = models.DateField(null=True, blank=True)
    stock_snapshot = models.DecimalField(max_digits=18, decimal_places=5)
    cantidad = models.DecimalField(max_digits=18, decimal_places=5)

    class Meta:
        db_table = 'CITACION_DESPACHO_ACUERDO_LOTE'
        ordering = ['fecha_vencimiento', 'batch_number']
        constraints = [
            models.UniqueConstraint(fields=['estanque', 'batch_number'], name='DESP_OP_LOTE_UNQ'),
            models.CheckConstraint(check=models.Q(cantidad__gt=0, cantidad__lte=models.F('stock_snapshot')), name='DESP_OP_LOTE_STOCK'),
        ]


class CITACION_DESPACHO_DRAFT_SAP(models.Model):
    """Un envío por acuerdo. PREPARADO no significa documento creado en SAP."""
    acuerdo = models.OneToOneField(CITACION_DESPACHO_ACUERDO_OPERACIONAL, on_delete=models.PROTECT, related_name='draft')
    clave_idempotencia = models.CharField(max_length=128, unique=True)
    estado = models.CharField(max_length=20, default='PREPARADO', choices=[
        ('PREPARADO', 'Preparado'), ('ENVIANDO', 'Enviando'), ('CREADO', 'Creado'),
        ('ERROR', 'Error confirmado'), ('INCIERTO', 'Requiere conciliación'),
    ])
    docentry = models.CharField(max_length=64, blank=True)
    docnum = models.CharField(max_length=64, blank=True)
    payload = models.JSONField(default=dict)
    respuesta = models.JSONField(default=dict)
    error = models.TextField(blank=True)
    intentos = models.PositiveIntegerField(default=0)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'CITACION_DESPACHO_DRAFT_SAP'


class CITACION_RECEPCION_TERRAMAR_DETALLE(models.Model):
    """Datos operacionales propios de la recepción Etapa 0 de Terramar."""
    CI_NID = models.OneToOneField(CITACION, verbose_name='Id citacion', on_delete=models.CASCADE, related_name='detalle_recepcion_terramar')
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Usuario creacion', on_delete=models.PROTECT, null=True, blank=True)
    RTD_CCONTENEDOR_CRT = models.CharField('Contenedor / CRT', max_length=128, null=True, blank=True)
    RTD_CBODEGA = models.CharField('Bodega destino', max_length=128)
    RTD_CTRANSPORTE_A_CARGO = models.CharField('Transporte a cargo de', max_length=16)
    SN_NID_TRANSPORTISTA = models.ForeignKey(SOCIONEGOCIO, verbose_name='Transportista maestro', on_delete=models.PROTECT, null=True, blank=True)
    RTD_CEMPRESA_TRANSPORTE = models.CharField('Empresa transporte declarada', max_length=256, null=True, blank=True)
    CON_NID = models.ForeignKey(CONDUCTOR, verbose_name='Conductor maestro', on_delete=models.PROTECT, null=True, blank=True)
    RTD_CCONDUCTOR = models.CharField('Conductor declarado', max_length=256, null=True, blank=True)
    RTD_CCODIGO_PAIS_TELEFONO = models.CharField('Codigo pais telefono', max_length=5, null=True, blank=True)
    RTD_CTELEFONO_CONDUCTOR = models.CharField('Telefono conductor', max_length=64, null=True, blank=True)
    RTD_CPATENTE = models.CharField('Patente camion', max_length=32, null=True, blank=True)
    RTD_FFECHACREACION = models.DateTimeField('Fecha creacion', auto_now_add=True)

    class Meta:
        db_table = 'CITACION_RECEPCION_TERRAMAR_DETALLE'

    
class ITEM(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id emrpesa', on_delete=models.PROTECT)
    IT_CCODIGO = models.CharField(("Codigo"), max_length=128, null=False)
    IT_CNOMBRE = models.CharField(("Nombre"), max_length=128, null=False)
    IT_BTRAZABILIDAD_SERNAPESCA = models.BooleanField(
        'Requiere trazabilidad Sernapesca', null=True, blank=True, default=None)

    class Meta:
        db_table = 'ITEM'

class CITACION_ITEM(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    IT_NID = models.ForeignKey(ITEM, verbose_name='Id item', on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, verbose_name='Id citacion', on_delete=models.PROTECT)

    class Meta:
        db_table = 'CITACION_ITEM'

class EXTRA(models.Model):
    TIPO_CHOICES = [
        ('RECEPCION', 'Recepción'),
        ('DESPACHO', 'Despacho')
    ]
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT, null=True, blank=True)
    EXT_CNOMBRE = models.CharField(("Extra"), max_length=128, null=False)
    EXT_CDESCRIPCION = models.TextField(("Descripcion"), null=True, blank=True)
    EXT_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    EXT_BHABILITADO = models.BooleanField(("Habilitado"), default=True)
    EXT_BINGRESO = models.BooleanField(("Ingreso"), default=False)
    EXT_CTIPO_CITACION = models.CharField(("Tipo citacion"), choices=TIPO_CHOICES, max_length=128, null=True, blank=True)
    EXT_CARTICULOSAP = models.CharField(("Articulos SAP"), max_length=128, null=True, blank=True)
    EXT_CCUENTASAP = models.CharField(("Cuentas SAP"), max_length=128, null=True, blank=True)
    EXT_NVALORBASE = models.DecimalField(("Valor base"), decimal_places=5, max_digits=18, null=True, blank=True)
    EXT_BPERMITECANTIDAD = models.BooleanField(("Permite cantidad"), null=True, blank=True)
    EXT_BPERMITEEDITARVALOR = models.BooleanField(("Permite editar valor"), null=True, blank=True)

    class Meta:
        db_table = 'EXTRA'

class CITACION_EXTRA(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)
    EXT_NID = models.ForeignKey(EXTRA, verbose_name='Id extra', on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, verbose_name='Id citacion', on_delete=models.PROTECT)
    CIE_NVALOR = models.DecimalField(("Valor"), decimal_places=5, max_digits=18, null=False)
    CIE_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    CIE_BINGRESO = models.BooleanField(("Ingreso"), default=False)
    CIE_CCOMENTARIO = models.CharField(("Comentario"), max_length=128, null=True, blank=True)
    CIE_NCANTIDAD = models.PositiveIntegerField(("Cantidad"), null=True, blank=True)
    CIE_NVALORUNITARIO = models.DecimalField(("Valor unitario"), decimal_places=5, max_digits=18, null=True, blank=True)

    class Meta:
        db_table = 'CITACION_EXTRA'

class SECUENCIA(models.Model):
    TIPO_CHOICES = [
        ('RECEPCION', 'Recepción'),
        ('DESPACHO', 'Despacho')
    ]
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT,blank=True,null=True)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    SE_CTIPO = models.CharField(("Tipo"), choices=TIPO_CHOICES, max_length=128, null=False)
    SE_CCODIGO = models.CharField(("Codigo"), max_length=128, null=False)
    SE_CNOMBRE = models.CharField(("Nombre"), max_length=128, null=False)
    SE_BHABILITADO = models.BooleanField(("Habilitado"), default=False)
    SE_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)

    @property
    def tiempo_total_secuencia(self):
        detalles_secuencia = DETALLE_SECUENCIA.objects.filter(SC_NID=self.pk, SE_BHABILITADO=True).exclude(SE_NPASO = None)
        tiempo_maximo = 0
        for det in detalles_secuencia:
            tiempo_maximo += det.ET_NID.ET_TTIEMPOMAXIMO
        return tiempo_maximo
    class Meta:
        db_table = 'SECUENCIA'
    def __str__(self):
        return self.SE_CCODIGO + ' - ' + self.SE_CNOMBRE

class ETAPA(models.Model):
    TIPO_CHOICES = [
        ('OPERACION', 'Operación'),
        ('SALIDA', 'Salida'),
        ('SEGUIMIENTO', 'Seguimiento')
    ]
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT,blank=True,null=True)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    ZON_NID = models.ForeignKey("ZONA", verbose_name="Id zona", on_delete=models.PROTECT, null=True, blank=True)
    ET_CTIPO = models.CharField(("Tipo"), max_length=128,choices=TIPO_CHOICES, null=False)
    ET_CCODIGO = models.CharField(("Codigo estacion"), max_length=128, null=False)
    ET_CNOMBRE = models.CharField(("Nombre"), max_length=128, null=False)
    ET_CDESCRIPCION = models.TextField(("Descripcion"), null=True, blank=True)
    ET_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    ET_NCANTIDADMAXIMA = models.IntegerField(("Cantidad maxima"), null=False)
    ET_TTIEMPOMAXIMO = models.TimeField(("Tiempo maximo"), null=True, blank=True)
    ET_TTIEMPOMINIMO = models.TimeField(("Tiempo minimo"), null=True, blank=True)
    ET_BHABILITADO = models.BooleanField(("Habilitado"), default=False)
    ET_BINTEGRARSAP = models.BooleanField(("Integrar SAP"), default=False)
    ET_BISCABECERA = models.BooleanField(("Es cabecera"), default=False)
    ET_BISLINEA = models.BooleanField(("Es linea"), default=False)
    ET_BISADICIONAL = models.BooleanField(("Es adicional"), default=False)
    ET_CNUMEROOBJETOSAP = models.CharField(("Numero objeto SAP"), max_length=128, null=True, blank=True)
    ET_CNOMBREOBJETOSAP = models.CharField(("Nombre objeto SAP"), max_length=128, null=True, blank=True)
    ET_CENDPOINT = models.CharField(("End point"), max_length=128, null=True, blank=True)
    ET_NID_REF = models.IntegerField(("Id etapa referencia"), null=True, blank=True)
    ET_NID_REF_ADICIONALES = models.IntegerField(("Id etapa referencia adicionales"), null=True, blank=True)

    class Meta:
        db_table = 'ETAPA'
    def __str__(self):
        return self.ET_CCODIGO + ' - ' + self.ET_CNOMBRE

class ETAPA_LOG(models.Model):
    CI_NID = models.ForeignKey(CITACION, verbose_name='Id citación', on_delete=models.PROTECT)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    SC_NID = models.ForeignKey(SECUENCIA, verbose_name='Id secuencia', on_delete=models.PROTECT)
    ET_NID = models.ForeignKey(ETAPA, verbose_name='Id etapa', on_delete=models.PROTECT)
    US_INICIO_ID = models.ForeignKey(User, verbose_name='Usuario inicio etapa', on_delete=models.PROTECT, null=True, blank=True, related_name='etapas_log_inicio')
    US_FIN_ID = models.ForeignKey(User, verbose_name='Usuario fin etapa', on_delete=models.PROTECT, null=True, blank=True, related_name='etapas_log_fin')
    EL_FFECHAINICIO = models.DateTimeField(("Fecha de inicio"), null=True, blank=True)
    EL_FFECHAFIN = models.DateTimeField(("Fecha de fin"), null=True, blank=True)
    EL_CACCION = models.CharField(("Accion"), max_length=128, null=True, blank=True)
    EL_COBSERVACION = models.TextField(("Observacion"), null=True, blank=True)

    @property
    def TIEMPO_TRANSCURRIDO(self):
        try:
            if self.EL_FFECHAFIN:
                fecha_fin = timezone.localtime(self.EL_FFECHAFIN).replace(tzinfo=None)
                fecha_inicio = timezone.localtime(self.EL_FFECHAINICIO).replace(tzinfo=None)
                diferencia = fecha_fin - fecha_inicio
            else:
                fecha_inicio = timezone.localtime(self.EL_FFECHAINICIO).replace(tzinfo=None)
                diferencia = datetime.now() - fecha_inicio

            # Convertir total de días en horas y sumarlas a las horas actuales
            horas_totales = diferencia.days * 24 + diferencia.seconds // 3600
            minutos = (diferencia.seconds // 60) % 60
            segundos = diferencia.seconds % 60

            if horas_totales < 10:
                horas_totales = f"0{horas_totales}"
            if minutos < 10:
                minutos = f"0{minutos}"
            if segundos < 10:
                segundos = f"0{segundos}"

            return f"{horas_totales}:{minutos}:{segundos}"
        except Exception as e:
            print(e)
            return None
    class Meta:
        db_table = 'ETAPA_LOG'
    def __str__(self):
        return self.pk

class CAMPO(models.Model):
    TIPO_CHOICES = [
        ('TEXTO', 'Texto'),
        ('MULTILINEA', 'Multilínea'),
        ('NUMERO', 'Número'),
        ('DECIMAL', 'Decimal'),
        ('FECHA', 'Fecha'),
        ('FECHA/HORA', 'Fecha/Hora'),
        ('CHECK', 'Check'),
        ('LISTA', 'Lista'),
        ('ARCHIVO', 'Archivo'),
    ]

    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT, null=True, blank=True)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    CA_CTIPO = models.CharField(("Tipo"), max_length=128, choices=TIPO_CHOICES, null=False)
    CA_CCODIGO = models.CharField(("Codigo"), max_length=128, null=True, blank=True)
    CA_CETIQUETA = models.CharField(("Etiqueta"), max_length=128, null=False)
    CA_CVALORDEFAULT = models.CharField(("Valor por defecto"), max_length=2048, null=True, blank=True)
    CA_CPLACEMARK = models.CharField(("Place Mark"), max_length=2048, null=True, blank=True)
    CA_CQUERY = models.TextField(("Query"), null=True, blank=True)
    CA_NLARGO = models.IntegerField(("Largo"), null=True, blank=True)
    CA_BOBLIGATORIO= models.BooleanField(("Obligatorio"), default=False)
    CA_BHABILITADO = models.BooleanField(("Habilitado"), default=False)
    CA_BVALIDARSAP = models.BooleanField(("Validar contra SAP"), default=False)
    CA_BASIGNARVALOR = models.BooleanField(("Asignar valor en bd"), default=False)

    class Meta:
        db_table = 'CAMPO'
        
    def __str__(self):
        return self.CA_CETIQUETA

class DETALLE_SECUENCIA(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)
    USERS_RESPONSABLE_ID = models.TextField(("Usuarios responsables"), null=True, blank=True)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    SC_NID = models.ForeignKey(SECUENCIA, verbose_name='Id secuencia', on_delete=models.PROTECT)
    ET_NID = models.ForeignKey(ETAPA, verbose_name='Id etapa', on_delete=models.PROTECT)
    SE_NPASO = models.IntegerField(("Numero paso"), null=False)
    SE_BHABILITADO = models.BooleanField(("Habilitado"), default=False)
    SE_BOBLIGATORIO = models.BooleanField(("Obligatorio"), default=False)
    SE_FFECHAELIMICACION = models.DateTimeField(("Fecha de Eliminacion"), null=True)

    class Meta:
        db_table = 'DETALLE_SECUENCIA'

class DETALLE_ETAPA(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT,blank=True,null=True)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    ET_NID = models.ForeignKey(ETAPA, verbose_name='Id etapa', on_delete=models.PROTECT)
    CAMP_NID = models.ForeignKey(CAMPO, verbose_name='Id campo', on_delete=models.PROTECT)
    DET_NPASO = models.IntegerField(("Numero paso"), null=True,blank=True)
    DET_BOBLIGATORIO = models.BooleanField(("Obligatorio"), default=False)
    DET_CETIQUETAETAPA = models.CharField(("Etiqueta etapa"), max_length=128, null=True, blank=True)
    DET_BHABILITADO = models.BooleanField(("Habilitado"), default=False)

    class Meta:
        db_table = "DETALLE_ETAPA"

class CAMPO_OPCION(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT,blank=True,null=True)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    CAMP_NID = models.ForeignKey(CAMPO, verbose_name='Id campo', on_delete=models.PROTECT)
    CA_CTABLA = models.CharField(("Tabla"), max_length=128,null=True, blank=True)
    CA_CNOMBRECAMPO = models.CharField(("Nombre campo"), max_length=128, null=True, blank=True)
    CA_BHABILITADO = models.BooleanField(("Habilitado"), default=False)

    class Meta:
        db_table = 'CAMPO_OPCION'

class ETAPA_ACCION(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    SC_NID = models.ForeignKey(SECUENCIA, verbose_name='Id secuencia', on_delete=models.PROTECT)
    ET_NID = models.ForeignKey(ETAPA, verbose_name='Id etapa', on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, verbose_name='Id citacion', on_delete=models.PROTECT)
    EA_CENDPOINT = models.CharField(("End point"), max_length=1024, null=False)
    EA_CPAYLOAD = models.TextField(("Payload"), null=False)
    EA_NPASO = models.IntegerField(("Numero paso"), null=False)
    EA_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)

    class Meta:
        db_table = "ETAPA_ACCION"

class DATO_ACCION(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    EA_NID = models.ForeignKey(ETAPA_ACCION, verbose_name='Id etapa accion', on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, verbose_name='Id citacion', on_delete=models.PROTECT)
    DA_CRESPONSE = models.CharField(("Response"), max_length=2048, null=False)
    DA_CCODIGORETORNO = models.CharField(("Codigo Retorno"), max_length=128, null=False)
    DA_CPAYLOAD = models.TextField(("Payload"), null=False)
    DA_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)

    class Meta:
        db_table = "DATO_ACCION"

class DATO_OPERACION(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    SC_NID = models.ForeignKey(SECUENCIA, verbose_name='Id secuencia', on_delete=models.PROTECT)
    ET_NID = models.ForeignKey(ETAPA, verbose_name='Id etapa', on_delete=models.PROTECT)
    CAMP_NID = models.ForeignKey(CAMPO, verbose_name='Id campo', on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, verbose_name='Id citacion', on_delete=models.PROTECT)
    DO_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    DO_CVALOR = models.TextField(("Valor dato"), null=False)
    DO_NPESO = models.IntegerField(("Peso dato"), null=True, blank=True)

    class Meta:
        db_table = "DATO_OPERACION"


class CITACION_DOCUMENTO(models.Model):
    # Matches the existing 0077 migration and its deployed integer primary key.
    id = models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')
    TIPO_GUIA = 'GUIA'
    TIPO_TICKET_ORIGEN = 'TICKET_ORIGEN'
    TIPO_TICKET_ENT_MANUAL = 'TICKET_ENT_MANUAL'
    TIPO_TICKET_SAL_MANUAL = 'TICKET_SAL_MANUAL'
    TIPO_TICKET_MOP_MANUAL = 'TICKET_MOP_MANUAL'
    TIPO_CALIDAD_MANUAL = 'CALIDAD_MANUAL'
    TIPO_SERNAPESCA = 'SERNAPESCA'
    TIPO_IMAGEN_SELLO_DESPACHO = 'IMAGEN_SELLO_DESPACHO'
    TIPO_CONTROL_CARGUIO = 'CONTROL_CARGUIO'
    TIPO_RECEPCION_SERVICIO = 'RECEPCION_SERVICIO'
    TIPO_TRASLADO_GUIA = 'TRASLADO_GUIA'
    TIPO_TRASLADO_FOTO = 'TRASLADO_FOTO'
    TIPO_TRASLADO_ENTREGA = 'TRASLADO_ENTREGA'
    TIPO_TRASLADO_OTRO = 'TRASLADO_OTRO'

    TIPOS_INICIALES = (
        (TIPO_GUIA, 'Guia'),
        (TIPO_TICKET_ORIGEN, 'Ticket origen'),
        (TIPO_TICKET_ENT_MANUAL, 'Ticket COM_ENT manual'),
        (TIPO_TICKET_SAL_MANUAL, 'Ticket COM_SAL manual'),
        (TIPO_TICKET_MOP_MANUAL, 'Ticket MOP/Ejes manual'),
        (TIPO_CALIDAD_MANUAL, 'Resultado Calidad manual'),
        (TIPO_SERNAPESCA, 'Sernapesca'),
        (TIPO_IMAGEN_SELLO_DESPACHO, 'Imagen sello despacho'),
        (TIPO_CONTROL_CARGUIO, 'Control de Carguío'),
        (TIPO_RECEPCION_SERVICIO, 'Recepcion Servicio'),
        (TIPO_TRASLADO_GUIA, 'Guía traslado'),
        (TIPO_TRASLADO_FOTO, 'Foto traslado'),
        (TIPO_TRASLADO_ENTREGA, 'Documento de entrega traslado'),
        (TIPO_TRASLADO_OTRO, 'Otro documento traslado'),
    )

    CI_NID = models.ForeignKey(
        CITACION,
        verbose_name='Id citacion',
        on_delete=models.PROTECT,
        related_name='documentos_expediente'
    )
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    DO_NID = models.ForeignKey(
        DATO_OPERACION,
        verbose_name='Id dato operacion',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='documentos_expediente'
    )
    CD_CTIPO = models.CharField('Tipo documento', max_length=64, choices=TIPOS_INICIALES)
    CD_CORIGEN = models.CharField('Origen funcional', max_length=64, blank=True, default='')
    CD_CETAPA = models.CharField('Etapa funcional', max_length=64, blank=True, default='')
    CD_CRUTA_ARCHIVO = models.TextField('Ruta archivo')
    CD_CNOMBRE_ARCHIVO = models.CharField('Nombre archivo', max_length=255)
    CD_FFECHASUBIDA = models.DateTimeField('Fecha subida', auto_now_add=True)
    US_SUBE_NID = models.ForeignKey(
        User,
        verbose_name='Usuario subida',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='citacion_documentos_subidos'
    )
    CD_FFECHAMODIFICACION = models.DateTimeField('Fecha modificacion', null=True, blank=True)
    US_MODIFICA_NID = models.ForeignKey(
        User,
        verbose_name='Usuario modificacion',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='citacion_documentos_modificados'
    )
    CD_BACTIVO = models.BooleanField('Estado activo', default=True)

    class Meta:
        db_table = "CITACION_DOCUMENTO"
        indexes = [
            models.Index(fields=['EP_NID', 'CD_BACTIVO'], name='CIT_DOC_EP_ACT_idx'),
            models.Index(fields=['CI_NID', 'CD_CTIPO', 'CD_BACTIVO'], name='CIT_DOC_CI_TIPO_ACT_idx'),
            models.Index(fields=['CD_CTIPO'], name='CIT_DOC_TIPO_idx'),
            models.Index(fields=['CD_FFECHASUBIDA'], name='CIT_DOC_FECHA_idx'),
        ]


class RECEPCION_SERVICIO_DETALLE(models.Model):
    class TipoServicio(models.TextChoices):
        GAS = 'GAS', 'Gas'
        PALLET = 'PALLET', 'Pallet'
        MAXIS = 'MAXIS', 'Maxis'
        PETROLEO = 'PETROLEO', 'Petróleo'
        NITROGENO = 'NITROGENO', 'Nitrógeno'
        SIDELIFTER = 'SIDELIFTER', 'Sidelifter'

    EP_NID = models.ForeignKey(
        EMPRESA,
        verbose_name='Empresa',
        on_delete=models.PROTECT,
        related_name='recepciones_servicio',
    )
    CI_NID = models.OneToOneField(
        CITACION,
        verbose_name='Citación',
        on_delete=models.CASCADE,
        related_name='detalle_recepcion_servicio',
    )
    PRO_NID = models.ForeignKey(
        SOCIONEGOCIO,
        verbose_name='Proveedor',
        on_delete=models.PROTECT,
        related_name='recepciones_servicio',
    )
    RSD_CTIPO_SERVICIO = models.CharField(
        'Tipo de servicio',
        max_length=20,
        choices=TipoServicio.choices,
    )
    RSD_CPATENTE = models.CharField('Patente', max_length=32, db_index=True)
    RSD_CNOMBRE_CHOFER = models.CharField('Nombre chofer', max_length=256)
    RSD_COBSERVACION = models.TextField('Observación', blank=True)
    US_NID = models.ForeignKey(
        User,
        verbose_name='Usuario creación',
        on_delete=models.PROTECT,
        related_name='recepciones_servicio_creadas',
    )
    RSD_FFECHACREACION = models.DateTimeField('Fecha creación', auto_now_add=True)
    RSD_CIDEMPOTENCIA = models.UUIDField(
        'Clave idempotencia',
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )

    class Meta:
        db_table = 'RECEPCION_SERVICIO_DETALLE'
        indexes = [
            models.Index(fields=['EP_NID', 'RSD_CPATENTE'], name='RS_DET_EP_PAT_IDX'),
            models.Index(fields=['EP_NID', 'RSD_CTIPO_SERVICIO'], name='RS_DET_EP_TIPO_IDX'),
        ]

    def clean(self):
        super().clean()
        citacion_empresa_id = getattr(self.CI_NID, 'EP_NID_id', None)
        proveedor_empresa_id = getattr(self.PRO_NID, 'EP_NID_id', None)
        if self.EP_NID_id and citacion_empresa_id and self.EP_NID_id != citacion_empresa_id:
            raise ValidationError('El detalle de servicio debe pertenecer a la empresa de la citación.')
        if self.EP_NID_id and proveedor_empresa_id and self.EP_NID_id != proveedor_empresa_id:
            raise ValidationError('El proveedor del servicio debe pertenecer a la empresa seleccionada.')

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.get_RSD_CTIPO_SERVICIO_display()} - {self.RSD_CPATENTE} - Citación #{self.CI_NID_id}'


class DESPACHO_SERVICIO_DETALLE(models.Model):
    """Detalle independiente: el socio principal del despacho es un cliente SAP."""

    class TipoServicio(models.TextChoices):
        DESPUNTE = 'DESPUNTE', 'Despunte'
        MAXIS_INUTILIZADOS = 'MAXIS_INUTILIZADOS', 'Maxis Inutilizados'
        CARTONES = 'CARTONES', 'Cartones'
        TOLVA_BASURA = 'TOLVA_BASURA', 'Tolva de basura'
        INSUMOS_DISPOSICION_FINAL = 'INSUMOS_DISPOSICION_FINAL', 'Insumos disposición final'
        RESPEL = 'RESPEL', 'Respel'

    class TipoTransportista(models.TextChoices):
        MAESTRO = 'MAESTRO', 'Maestro'
        MANUAL = 'MANUAL', 'Externo / Manual'

    EP_NID = models.ForeignKey(EMPRESA, on_delete=models.PROTECT)
    CI_NID = models.OneToOneField(
        CITACION, on_delete=models.CASCADE, related_name='detalle_despacho_servicio',
    )
    CLI_NID = models.ForeignKey(SOCIONEGOCIO, on_delete=models.PROTECT)
    DSD_CTIPO_SERVICIO = models.CharField(
        'Tipo de servicio', max_length=32,
        choices=TipoServicio.choices,
    )
    DSD_CPATENTE = models.CharField('Patente', max_length=32, db_index=True)
    DSD_CNOMBRE_CHOFER = models.CharField('Nombre chofer', max_length=256)
    DSD_CTRANSPORTISTA = models.CharField('Transportista', max_length=128, blank=True)
    DSD_CTIPO_TRANSPORTISTA = models.CharField(
        'Tipo de transportista', max_length=16,
        choices=TipoTransportista.choices, null=True, blank=True,
    )
    DSD_TRANSPORTISTA_NID = models.ForeignKey(
        SOCIONEGOCIO, verbose_name='Transportista maestro',
        on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    DSD_CRUT_TRANSPORTISTA = models.CharField(
        'RUT transportista declarado', max_length=32, null=True, blank=True,
    )
    DSD_COBSERVACION = models.TextField('Observación', blank=True)
    US_NID = models.ForeignKey(User, on_delete=models.PROTECT)
    DSD_FFECHACREACION = models.DateTimeField(auto_now_add=True)
    DSD_CIDEMPOTENCIA = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    class Meta:
        db_table = 'DESPACHO_SERVICIO_DETALLE'

    def clean(self):
        super().clean()
        if self.EP_NID_id and self.CI_NID.EP_NID_id != self.EP_NID_id:
            raise ValidationError('La citación debe pertenecer a la empresa del servicio.')
        if self.EP_NID_id and self.CLI_NID.EP_NID_id != self.EP_NID_id:
            raise ValidationError('El cliente debe pertenecer a la empresa del servicio.')
        if self.CLI_NID.SN_CTIPO != 'C':
            raise ValidationError('El socio principal de Despacho Servicio debe ser cliente.')
        if self.DSD_CTIPO_TRANSPORTISTA == self.TipoTransportista.MANUAL:
            if not str(self.DSD_CTRANSPORTISTA or '').strip():
                raise ValidationError('Debe ingresar el nombre del transportista externo/manual.')
            if self.DSD_TRANSPORTISTA_NID_id:
                raise ValidationError('Un transportista manual no debe asociarse al maestro.')
        elif self.DSD_CTIPO_TRANSPORTISTA == self.TipoTransportista.MAESTRO:
            if not self.DSD_TRANSPORTISTA_NID_id:
                raise ValidationError('Debe seleccionar un transportista del maestro.')
            transportista = self.DSD_TRANSPORTISTA_NID
            if (
                transportista.EP_NID_id != self.EP_NID_id
                or transportista.SN_CTIPO != 'S'
                or not transportista.SN_BHABILITADO
            ):
                raise ValidationError(
                    'La empresa de transporte no pertenece al maestro habilitado de la empresa activa.'
                )

    @property
    def tipo_transportista_visible(self):
        if self.DSD_CTIPO_TRANSPORTISTA:
            return self.get_DSD_CTIPO_TRANSPORTISTA_display()
        return 'Histórico'

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class TRASLADO_BODEGA_UBICACION(models.Model):
    """Catálogo operacional de puntos válidos para traslados Terramar."""

    AMBITO_PLANTA = 'PLANTA'
    AMBITO_EXTERNO = 'EXTERNO'
    AMBITOS = (
        (AMBITO_PLANTA, 'Dentro de Planta'),
        (AMBITO_EXTERNO, 'Fuera de Planta'),
    )

    EP_NID = models.ForeignKey(EMPRESA, on_delete=models.PROTECT)
    TBU_CCODIGO = models.CharField('Código', max_length=32)
    TBU_CNOMBRE = models.CharField('Nombre', max_length=128)
    TBU_CAMBITO = models.CharField('Ambito', max_length=16, choices=AMBITOS)
    TBU_BHABILITADO = models.BooleanField('Habilitado', default=True)

    class Meta:
        db_table = 'TRASLADO_BODEGA_UBICACION'
        constraints = [
            models.UniqueConstraint(
                fields=['EP_NID', 'TBU_CCODIGO'],
                name='uq_traslado_bodega_ubicacion_codigo',
            ),
        ]
        ordering = ['TBU_CNOMBRE', 'id']

    def __str__(self):
        return self.TBU_CNOMBRE


class TRASLADO_BODEGA_DETALLE(models.Model):
    """Datos propios del traslado; evita sobrecargar CITACION_ITEM."""

    ESTADO_PLANIFICADO = 'PLANIFICADO'
    ESTADO_ACTIVO = 'EN_PROCESO'
    ESTADO_COMPLETADO = 'COMPLETADO'
    ESTADOS = (
        (ESTADO_PLANIFICADO, 'Planificado'),
        (ESTADO_ACTIVO, 'En proceso'),
        (ESTADO_COMPLETADO, 'Completado'),
    )

    EP_NID = models.ForeignKey(EMPRESA, on_delete=models.PROTECT)
    CI_NID = models.OneToOneField(
        CITACION, on_delete=models.CASCADE, related_name='detalle_traslado_bodega',
    )
    TBU_ORIGEN_NID = models.ForeignKey(
        TRASLADO_BODEGA_UBICACION, on_delete=models.PROTECT,
        related_name='traslados_origen', null=True, blank=True,
    )
    TBU_DESTINO_NID = models.ForeignKey(
        TRASLADO_BODEGA_UBICACION, on_delete=models.PROTECT,
        related_name='traslados_destino', null=True, blank=True,
    )
    TBD_CORIGEN = models.CharField('Bodega de origen', max_length=256, blank=True)
    TBD_CDESTINO = models.CharField('Bodega de destino', max_length=256, blank=True)
    TBD_CORIGEN_AMBITO = models.CharField(
        'Ámbito origen', max_length=16,
        choices=TRASLADO_BODEGA_UBICACION.AMBITOS, blank=True,
    )
    TBD_CDESTINO_AMBITO = models.CharField(
        'Ámbito destino', max_length=16,
        choices=TRASLADO_BODEGA_UBICACION.AMBITOS, blank=True,
    )
    CON_NID = models.ForeignKey(CONDUCTOR, on_delete=models.PROTECT)
    SN_TRANSPORTISTA_NID = models.ForeignKey(
        SOCIONEGOCIO, on_delete=models.PROTECT, related_name='traslados_bodega',
    )
    TAR_NID = models.ForeignKey(TARIFA_GLOBAL, on_delete=models.PROTECT)
    IT_NID = models.ForeignKey(
        ITEM, on_delete=models.PROTECT, null=True, blank=True,
        related_name='traslados_bodega',
    )
    TBD_CCONTENEDOR = models.CharField('Contenedor', max_length=128, blank=True)
    TBD_CITEM_CODE = models.CharField('Código SAP insumo', max_length=128, blank=True)
    TBD_CINSUMO = models.CharField('Insumo', max_length=256)
    TBD_CCONDUCTOR = models.CharField('Conductor snapshot', max_length=256)
    TBD_CCELULAR = models.CharField('Celular conductor snapshot', max_length=64)
    TBD_CPATENTE = models.CharField('Patente', max_length=32, db_index=True)
    TBD_CTRANSPORTISTA = models.CharField('Transportista snapshot', max_length=256)
    TBD_CTARIFA = models.CharField('Tarifa snapshot', max_length=256)
    TBD_NVALOR_TARIFA = models.DecimalField(
        'Valor tarifa snapshot', max_digits=18, decimal_places=5,
    )
    TBD_COBSERVACION = models.TextField('Observación', blank=True)
    TBD_CESTADO = models.CharField(
        'Estado', max_length=20, choices=ESTADOS, default=ESTADO_PLANIFICADO,
    )
    US_NID = models.ForeignKey(User, on_delete=models.PROTECT)
    TBD_FFECHACREACION = models.DateTimeField(auto_now_add=True)
    TBD_CIDEMPOTENCIA = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    class Meta:
        db_table = 'TRASLADO_BODEGA_DETALLE'
        indexes = [
            models.Index(fields=['EP_NID', 'TBD_CPATENTE'], name='TBD_EP_PAT_IDX'),
            models.Index(fields=['EP_NID', 'TBD_CESTADO'], name='TBD_EP_EST_IDX'),
        ]

    @property
    def cruza_porteria(self):
        return self.origen_ambito != self.destino_ambito

    @property
    def origen_nombre(self):
        return str(
            self.TBD_CORIGEN
            or getattr(self.TBU_ORIGEN_NID, 'TBU_CNOMBRE', '')
            or ''
        ).strip()

    @property
    def destino_nombre(self):
        return str(
            self.TBD_CDESTINO
            or getattr(self.TBU_DESTINO_NID, 'TBU_CNOMBRE', '')
            or ''
        ).strip()

    @property
    def origen_ambito(self):
        return str(
            self.TBD_CORIGEN_AMBITO
            or getattr(self.TBU_ORIGEN_NID, 'TBU_CAMBITO', '')
            or ''
        ).strip()

    @property
    def destino_ambito(self):
        return str(
            self.TBD_CDESTINO_AMBITO
            or getattr(self.TBU_DESTINO_NID, 'TBU_CAMBITO', '')
            or ''
        ).strip()

    @property
    def origen_ambito_display(self):
        return dict(TRASLADO_BODEGA_UBICACION.AMBITOS).get(
            self.origen_ambito, self.origen_ambito,
        )

    @property
    def destino_ambito_display(self):
        return dict(TRASLADO_BODEGA_UBICACION.AMBITOS).get(
            self.destino_ambito, self.destino_ambito,
        )

    @property
    def insumo_display(self):
        codigo = str(
            self.TBD_CITEM_CODE
            or getattr(self.IT_NID, 'IT_CCODIGO', '')
            or ''
        ).strip()
        nombre = str(
            self.TBD_CINSUMO
            or getattr(self.IT_NID, 'IT_CNOMBRE', '')
            or ''
        ).strip()
        return f'{codigo} — {nombre}' if codigo and nombre else (nombre or codigo)

    def clean(self):
        super().clean()
        if self.EP_NID_id != 1:
            raise ValidationError('Traslado entre bodegas solo está disponible para Terramar Chile.')
        origen = self.origen_nombre
        destino = self.destino_nombre
        if not origen or not destino:
            raise ValidationError('Debe ingresar la bodega de origen y la bodega de destino.')
        normalizar = lambda valor: ' '.join(str(valor or '').split()).casefold()
        if normalizar(origen) == normalizar(destino):
            raise ValidationError('La bodega de origen debe ser distinta de la bodega de destino.')
        ambitos_validos = {
            TRASLADO_BODEGA_UBICACION.AMBITO_PLANTA,
            TRASLADO_BODEGA_UBICACION.AMBITO_EXTERNO,
        }
        if self.origen_ambito not in ambitos_validos or self.destino_ambito not in ambitos_validos:
            raise ValidationError('Debe indicar si el origen y el destino corresponden a Planta o Externa.')
        relacionados = (
            self.CI_NID, self.TBU_ORIGEN_NID, self.TBU_DESTINO_NID,
            self.CON_NID, self.SN_TRANSPORTISTA_NID, self.TAR_NID, self.IT_NID,
        )
        if any(
            getattr(obj, 'EP_NID_id', None) != self.EP_NID_id
            for obj in relacionados if obj is not None
        ):
            raise ValidationError('Todos los datos del traslado deben pertenecer a Terramar Chile.')
        if self.SN_TRANSPORTISTA_NID.SN_CTIPO != 'S':
            raise ValidationError('La empresa de transporte seleccionada no es un transportista.')
        if self.TAR_NID.SN_NID_id != self.SN_TRANSPORTISTA_NID_id:
            raise ValidationError('La tarifa no pertenece a la empresa de transporte seleccionada.')

    def save(self, *args, **kwargs):
        self.TBD_CORIGEN = str(self.TBD_CORIGEN or '').strip()
        self.TBD_CDESTINO = str(self.TBD_CDESTINO or '').strip()
        self.full_clean()
        return super().save(*args, **kwargs)


class TRASLADO_BODEGA_COMENTARIO(models.Model):
    """Comentario editable de una revisión, separado del cierre operacional."""

    EP_NID = models.ForeignKey(EMPRESA, on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(
        CITACION, on_delete=models.CASCADE, related_name='comentarios_traslado_bodega',
    )
    TBD_NID = models.ForeignKey(
        TRASLADO_BODEGA_DETALLE,
        on_delete=models.CASCADE,
        related_name='comentarios_operacionales',
    )
    TBC_CPASO = models.CharField('Paso operacional', max_length=32)
    TBC_COBSERVACION = models.TextField('Comentario', blank=True)
    US_NID = models.ForeignKey(User, on_delete=models.PROTECT)
    TBC_FFECHACREACION = models.DateTimeField(auto_now_add=True)
    TBC_FFECHAMODIFICACION = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'TRASLADO_BODEGA_COMENTARIO'
        constraints = [
            models.UniqueConstraint(
                fields=['TBD_NID', 'TBC_CPASO'],
                name='uq_tb_comentario_detalle_paso',
            ),
        ]
        indexes = [
            models.Index(fields=['CI_NID', 'TBC_CPASO'], name='TBC_CI_PASO_IDX'),
        ]


class ESTANQUE_RESERVA(models.Model):
    ESTADO_OCUPADO = 'OCUPADO'
    ESTADO_LIBERADO = 'LIBERADO'
    ESTADOS = (
        (ESTADO_OCUPADO, 'Ocupado'),
        (ESTADO_LIBERADO, 'Liberado'),
    )

    US_NID = models.ForeignKey(User, verbose_name='Usuario asignacion', on_delete=models.PROTECT)
    US_LIBERA_NID = models.ForeignKey(
        User,
        verbose_name='Usuario liberacion',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='estanques_liberados'
    )
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Empresa', on_delete=models.PROTECT)
    PL_NID = models.ForeignKey('PLANIFICACION', verbose_name='Planificacion', on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, verbose_name='Citacion', on_delete=models.PROTECT)
    ER_CALMACEN = models.CharField('Almacen', max_length=128)
    ER_CESTANQUE = models.CharField('Estanque', max_length=128)
    ER_CPATENTE = models.CharField('Patente', max_length=128, null=True, blank=True)
    ER_CESTADO = models.CharField('Estado reserva', max_length=32, choices=ESTADOS, default=ESTADO_OCUPADO)
    ER_FFECHA_ASIGNACION = models.DateTimeField('Fecha asignacion', default=timezone.now)
    ER_FFECHA_LIBERACION = models.DateTimeField('Fecha liberacion', null=True, blank=True)
    ER_COBSERVACION = models.TextField('Observacion', null=True, blank=True)

    class Meta:
        db_table = "ESTANQUE_RESERVA"
        constraints = [
            models.UniqueConstraint(
                fields=['EP_NID', 'ER_CALMACEN', 'ER_CESTANQUE'],
                condition=models.Q(ER_CESTADO='OCUPADO'),
                name='unique_estanque_ocupado_empresa_almacen'
            )
        ]

    def __str__(self):
        return f'{self.ER_CALMACEN} - {self.ER_CESTANQUE} ({self.ER_CESTADO})'


class OPERACION_PLANTA_LOG(models.Model):
    ESTADO_PENDIENTE = 'PENDIENTE'
    ESTADO_COMPLETADO = 'COMPLETADO'
    ESTADOS = (
        (ESTADO_PENDIENTE, 'Pendiente'),
        (ESTADO_COMPLETADO, 'Completado'),
    )

    US_NID = models.ForeignKey(User, verbose_name='Usuario', on_delete=models.PROTECT)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Empresa', on_delete=models.PROTECT)
    PL_NID = models.ForeignKey('PLANIFICACION', verbose_name='Planificacion', on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, verbose_name='Citacion', on_delete=models.PROTECT)
    OPL_CPASO = models.CharField('Paso operacional', max_length=128)
    OPL_CPERFIL_RESPONSABLE = models.CharField('Perfil responsable', max_length=128)
    OPL_CESTADO = models.CharField('Estado', max_length=32, choices=ESTADOS, default=ESTADO_COMPLETADO)
    OPL_COBSERVACION = models.TextField('Observacion', null=True, blank=True)
    OPL_FFECHAREGISTRO = models.DateTimeField('Fecha registro', default=timezone.now)

    class Meta:
        db_table = "OPERACION_PLANTA_LOG"

    def __str__(self):
        return f'{self.CI_NID_id} - {self.OPL_CPASO} - {self.OPL_CESTADO}'


class RESULTADO_CALIDAD_OPERACION(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = 'PENDIENTE', 'Pendiente'
        APROBADO = 'APROBADO', 'Aprobado'
        RECHAZADO = 'RECHAZADO', 'Rechazado'
        RECHAZADO_PENDIENTE_REVISION = (
            'RECHAZADO_PENDIENTE_REVISION',
            'Rechazado - pendiente revision manual',
        )
        APRUEBA_CLIENTE = 'APRUEBA_CLIENTE', 'Aprueba cliente'

    class Origen(models.TextChoices):
        OPERACION_PLANTA = 'OPERACION_PLANTA', 'Operacion Planta'
        MANUAL_CALIDAD = 'MANUAL_CALIDAD', 'Manual Calidad'
        EXCEL_CALIDAD = 'EXCEL_CALIDAD', 'Excel Calidad'
        CORREO_CLIENTE = 'CORREO_CLIENTE', 'Correo cliente'
        REVISION_MANUAL = 'REVISION_MANUAL', 'Revision manual'
        MANUAL_PRUEBA = 'MANUAL_PRUEBA', 'Manual / prueba'

    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Empresa', on_delete=models.PROTECT)
    CI_NID = models.OneToOneField(
        CITACION,
        verbose_name='Citacion',
        on_delete=models.PROTECT,
        related_name='resultado_calidad_operacion',
    )
    PL_NID = models.ForeignKey(PLANIFICACION, verbose_name='Proceso Operacion Planta', on_delete=models.PROTECT)
    ET_NID = models.ForeignKey(ETAPA, verbose_name='Etapa operacional', on_delete=models.PROTECT, null=True, blank=True)
    CA_NID = models.ForeignKey(CAMION, verbose_name='Patente / camion', on_delete=models.PROTECT, null=True, blank=True)
    RCO_CNUMERO_GUIA = models.CharField('Numero de guia', max_length=128, null=True, blank=True, db_index=True)
    RCO_CESTADO = models.CharField('Estado actual', max_length=32, choices=Estado.choices, default=Estado.PENDIENTE)
    RCO_CORIGEN = models.CharField('Origen actualizacion', max_length=32, choices=Origen.choices, default=Origen.OPERACION_PLANTA)
    RCO_FINICIO = models.DateTimeField('Inicio analisis')
    RCO_FACTUALIZACION = models.DateTimeField('Ultimo cambio', default=timezone.now)
    RCO_FDETENCION_TEMPORIZADOR = models.DateTimeField('Detencion temporizador', null=True, blank=True)
    RCO_FSOLICITUD_CLIENTE = models.DateTimeField('Solicitud aprobacion cliente', null=True, blank=True)
    RCO_FRESOLUCION_FINAL = models.DateTimeField('Resolucion final', null=True, blank=True)
    RCO_FCIERRE = models.DateTimeField('Cierre definitivo', null=True, blank=True)
    RCO_COBSERVACION = models.TextField('Observacion', null=True, blank=True)
    US_NID = models.ForeignKey(User, verbose_name='Usuario responsable', on_delete=models.PROTECT, null=True, blank=True)
    RCO_CRESPONSABLE_SISTEMA = models.CharField('Sistema responsable', max_length=128, null=True, blank=True)
    RCO_BCIERRE_AUTOMATICO = models.BooleanField('Cierre automatico', default=False)
    RCO_BAUTORIZA_SALIDA = models.BooleanField('Autorizacion de salida', default=False)
    RCO_NDURACION_SEGUNDOS = models.BigIntegerField('Duracion acumulada analisis', default=0)

    class Meta:
        db_table = 'RESULTADO_CALIDAD_OPERACION'
        indexes = [
            models.Index(fields=['EP_NID', 'RCO_CNUMERO_GUIA'], name='RCO_EP_GUIA_IDX'),
            models.Index(fields=['EP_NID', 'RCO_CESTADO'], name='RCO_EP_ESTADO_IDX'),
        ]

    @property
    def temporizador_activo(self):
        return self.RCO_FDETENCION_TEMPORIZADOR is None and self.RCO_CESTADO == self.Estado.PENDIENTE

    def __str__(self):
        return f'{self.CI_NID_id} - {self.RCO_CESTADO}'


class RESULTADO_CALIDAD_HISTORIAL(models.Model):
    RCO_NID = models.ForeignKey(
        RESULTADO_CALIDAD_OPERACION,
        verbose_name='Resultado calidad',
        on_delete=models.CASCADE,
        related_name='historial',
    )
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Empresa', on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, verbose_name='Citacion', on_delete=models.PROTECT)
    RCH_CEVENTO = models.CharField('Evento', max_length=64)
    RCH_CESTADO_ANTERIOR = models.CharField('Estado anterior', max_length=32, null=True, blank=True)
    RCH_CESTADO_NUEVO = models.CharField('Estado nuevo', max_length=32)
    RCH_CORIGEN = models.CharField('Origen', max_length=32, choices=RESULTADO_CALIDAD_OPERACION.Origen.choices)
    RCH_CRESULTADO = models.CharField('Resultado', max_length=32, null=True, blank=True)
    RCH_COBSERVACION = models.TextField('Observacion', null=True, blank=True)
    US_NID = models.ForeignKey(User, verbose_name='Usuario responsable', on_delete=models.PROTECT, null=True, blank=True)
    RCH_CRESPONSABLE_SISTEMA = models.CharField('Sistema responsable', max_length=128, null=True, blank=True)
    RCH_FFECHAREGISTRO = models.DateTimeField('Fecha registro', default=timezone.now)

    class Meta:
        db_table = 'RESULTADO_CALIDAD_HISTORIAL'
        indexes = [
            models.Index(fields=['CI_NID', 'RCH_FFECHAREGISTRO'], name='RCH_CI_FECHA_IDX'),
        ]


class EVENTO_INTEGRACION_CALIDAD(models.Model):
    class EstadoProcesamiento(models.TextChoices):
        RECIBIDO = 'RECIBIDO', 'Recibido'
        PROCESADO = 'PROCESADO', 'Procesado'
        DUPLICADO = 'DUPLICADO', 'Duplicado'
        ERROR_VALIDACION = 'ERROR_VALIDACION', 'Error validacion'
        ERROR_PROCESAMIENTO = 'ERROR_PROCESAMIENTO', 'Error procesamiento'

    class EstadoTeams(models.TextChoices):
        NO_APLICA = 'NO_APLICA', 'No aplica'
        PENDIENTE = 'PENDIENTE', 'Pendiente'
        ENVIANDO = 'ENVIANDO', 'Enviando'
        ENVIADO = 'ENVIADO', 'Enviado'
        ERROR = 'ERROR', 'Error'

    EIC_CID_EVENTO = models.CharField('Id evento externo', max_length=128, unique=True)
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Empresa', on_delete=models.PROTECT, null=True, blank=True)
    EIC_CNUMERO_GUIA = models.CharField('Numero de guia', max_length=128, db_index=True)
    EIC_CESTADO_SOLICITADO = models.CharField('Estado solicitado', max_length=32)
    EIC_CORIGEN = models.CharField('Origen', max_length=32)
    EIC_FRESULTADO = models.DateTimeField('Fecha resultado externo', null=True, blank=True)
    EIC_FRECEPCION = models.DateTimeField('Fecha recepcion', default=timezone.now)
    EIC_FPROCESAMIENTO = models.DateTimeField('Fecha procesamiento', null=True, blank=True)
    EIC_CESTADO_PROCESAMIENTO = models.CharField(
        'Estado procesamiento',
        max_length=32,
        choices=EstadoProcesamiento.choices,
        default=EstadoProcesamiento.RECIBIDO,
    )
    EIC_CRESULTADO = models.CharField('Resultado procesamiento', max_length=128, null=True, blank=True)
    EIC_CMENSAJE_TECNICO = models.TextField('Mensaje tecnico', null=True, blank=True)
    RCO_NID = models.ForeignKey(
        RESULTADO_CALIDAD_OPERACION,
        verbose_name='Proceso calidad',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='eventos_integracion',
    )
    CI_NID = models.ForeignKey(CITACION, verbose_name='Citacion', on_delete=models.PROTECT, null=True, blank=True)
    EIC_CPAYLOAD_SANITIZADO = models.TextField('Payload sanitizado', null=True, blank=True)
    EIC_NCODIGO_RESPUESTA = models.PositiveSmallIntegerField('Codigo respuesta', null=True, blank=True)
    EIC_BDUPLICADO = models.BooleanField('Evento duplicado recibido', default=False)
    EIC_BTEAMS_PENDIENTE = models.BooleanField('Teams pendiente', default=False)
    EIC_BTEAMS_ENVIADO = models.BooleanField('Teams enviado', default=False)
    EIC_CESTADO_TEAMS = models.CharField(
        'Estado Teams',
        max_length=32,
        choices=EstadoTeams.choices,
        default=EstadoTeams.NO_APLICA,
    )
    EIC_NINTENTOS_TEAMS = models.PositiveSmallIntegerField('Intentos Teams', default=0)
    EIC_FULTIMO_INTENTO_TEAMS = models.DateTimeField('Ultimo intento Teams', null=True, blank=True)
    EIC_CERROR_TEAMS = models.TextField('Error Teams sanitizado', null=True, blank=True)

    class Meta:
        db_table = 'EVENTO_INTEGRACION_CALIDAD'
        indexes = [
            models.Index(fields=['EP_NID', 'EIC_CNUMERO_GUIA'], name='EIC_EP_GUIA_IDX'),
            models.Index(fields=['EIC_CESTADO_TEAMS', 'EIC_BTEAMS_PENDIENTE'], name='EIC_TEAMS_PEND_IDX'),
        ]

    def __str__(self):
        return f'{self.EIC_CID_EVENTO} - {self.EIC_CESTADO_PROCESAMIENTO}'


#####################################################################
########################## PERFILAMIENTO ############################
#####################################################################

class PERFIL(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)
    PR_CCODIGO = models.CharField(("Codigo perfil"), max_length=128, null=False)
    PR_CNOMBRE = models.CharField(("Nombre perfil"), max_length=128, null=False)
    PR_CDESCRIPCION = models.TextField(("Descripcion"), null=True, blank=True)
    PR_BHABILITADO = models.BooleanField(("Habilitado"), default=True)

    class Meta:
        db_table = "PERFIL"

    def __str__ (self):
        return self.PR_CNOMBRE
    @property
    def CHECK_PERMISOS(self, id_vista):
        permiso = PERMISO.objects.filter(PR_NID = self.pk , VI_NID = id_vista).first()
        return True if permiso else False

class VISTA(models.Model):

    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)    
    VI_CCODIGO = models.CharField(("Codigo vista"), max_length=128, null=False)
    VI_CNOMBRE = models.CharField(("Nombre vista"), max_length=128, null=False)
    VI_CDESCRIPCION = models.TextField(("Descripcion"), null=True, blank=True)
    VI_BHABILITADO = models.BooleanField(("Habilitado"), default=True)

    class Meta:
        db_table = "VISTA"

    def __str__ (self):
        return self.VI_CCODIGO

class PERMISO(models.Model):

    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)
    PR_NID = models.ForeignKey(PERFIL, verbose_name='Id perfil', on_delete=models.PROTECT)
    VI_NID = models.ForeignKey(VISTA, verbose_name='Id vista', on_delete=models.PROTECT)
    PE_BHABILITADO = models.BooleanField(("Habilitado"), default=True)

    class Meta:
        db_table = "PERMISO"

class PERFIL_USUARIO(models.Model):
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)
    PR_NID = models.ForeignKey(PERFIL, verbose_name='Id perfil', on_delete=models.PROTECT)
    PE_BHABILITADO = models.BooleanField(("Habilitado"), default=True)

    class Meta:
        db_table = "PERFIL_USUARIO"


class ARCHIVO_CITACION_USUARIO_EMPRESA(models.Model):
    US_NID = models.ForeignKey(User, on_delete=models.PROTECT, verbose_name='Usuario autorizado')
    EP_NID = models.ForeignKey(EMPRESA, on_delete=models.PROTECT, verbose_name='Empresa')
    habilitado = models.BooleanField(default=True)
    asignado_por = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name='asignaciones_archivo_citacion',
        verbose_name='Asignado por',
    )
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'ARCHIVO_CITACION_USUARIO_EMPRESA'
        verbose_name = 'Permiso de archivo por usuario y empresa'
        verbose_name_plural = 'Permisos de archivo por usuario y empresa'
        constraints = [models.UniqueConstraint(
            fields=['US_NID', 'EP_NID'], name='archivo_usuario_empresa_unico',
        )]

    def __str__(self):
        return f'{self.US_NID} / {self.EP_NID}'

class PROFORMA(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario', on_delete=models.PROTECT)
    SN_NID = models.ForeignKey(SOCIONEGOCIO, verbose_name='Id socionegocio', on_delete=models.PROTECT, null=True)
    PRO_CESTADO = models.CharField(("Estado proforma"), max_length=256, null=False)
    PRO_CCOMENTARIO = models.TextField(("Comentario"), null=True, blank=True)
    PRO_NSUBTOTAL = models.DecimalField(("Sub total"), decimal_places=5, max_digits=18, null=False)
    PRO_NIVA = models.DecimalField(("Iva"), decimal_places=5, max_digits=18, null=False)
    PRO_NTOTAL = models.DecimalField(("Total"), decimal_places=5, max_digits=18, null=False)
    PRO_NINGRESO = models.DecimalField(("Ingreso"), decimal_places=5, max_digits=18, null=False)
    PRO_NDESCUENTO = models.DecimalField(("Descuento"), decimal_places=5, max_digits=18, null=False)
    PRO_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    PRO_FFECHAEMISION = models.DateTimeField(("Fecha emision"), null=True)
    PRO_CTIPO = models.CharField(("Tipo citacion"), max_length=128, null=True, blank=True)
    PRO_DOC_NUM = models.CharField(("DocNum"), max_length=128, null=True, blank=True)
    PRO_DOC_ENTRY = models.IntegerField(("DocEntry"), null=True, blank=True)
    PRO_FOLIO = models.IntegerField(("Folio"), null=True, blank=True)
    PRO_CNUMERO_DOCUMENTO = models.CharField(("Numero documento"), max_length=128, null=True, blank=True)
    PRO_BBORRADOR = models.BooleanField(("Borrador"), default=True)
    PRO_BSINEXTRAS = models.BooleanField(("Sin Extras"), default=False)
    PRO_BSOLOEXTRAS = models.BooleanField(("Solo extras"), default=False)
    PRO_FPERIODO_INICIO = models.DateField(
        ("Inicio periodo"), null=True, blank=True, db_index=True
    )
    PRO_FPERIODO_FIN = models.DateField(
        ("Fin periodo"), null=True, blank=True, db_index=True
    )

    class Meta:
        db_table = "PROFORMA"
        constraints = [
            models.UniqueConstraint(
                fields=(
                    'EP_NID', 'SN_NID', 'PRO_CTIPO',
                    'PRO_FPERIODO_INICIO', 'PRO_FPERIODO_FIN',
                ),
                condition=models.Q(
                    EP_NID_id=1,
                    PRO_CESTADO='CREADO',
                    PRO_BBORRADOR=True,
                    PRO_FPERIODO_INICIO__isnull=False,
                    PRO_FPERIODO_FIN__isnull=False,
                ),
                name='uniq_proforma_terramar_borrador_periodo',
            ),
        ]

class EXTRA_PROFORMA(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    CIE_NID = models.ForeignKey(CITACION_EXTRA, verbose_name='Id citacion extra', on_delete=models.PROTECT)
    PRO_NID = models.ForeignKey(PROFORMA, verbose_name='Id Proforma', on_delete=models.PROTECT)
    EPR_NVALOR = models.DecimalField(("Valor"), decimal_places=5, max_digits=18, null=False)
    EPR_BINGRESO = models.BooleanField(("Ingreso"), default=False)
    EPR_BHABILITADO = models.BooleanField(("Habilitado"), default=True)
    EPR_NCANTIDAD = models.PositiveIntegerField(("Cantidad snapshot"), null=True, blank=True)
    EPR_NVALORUNITARIO = models.DecimalField(("Valor unitario snapshot"), decimal_places=5, max_digits=18, null=True, blank=True)

    class Meta:
        db_table = "EXTRA_PROFORMA"

class CITACION_PROFORMA(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, verbose_name='id citacion', on_delete=models.PROTECT)
    PRO_NID = models.ForeignKey(PROFORMA, verbose_name='Id Proforma', on_delete=models.PROTECT)
    CIP_NSUBTOTAL = models.DecimalField(("Subtotal"), max_digits=18, decimal_places=5, null=False)
    CIP_BREGLA_MENSUAL = models.BooleanField(default=False)

    class Meta:
        db_table = "CITACION_PROFORMA"
        constraints = [
            models.UniqueConstraint(
                fields=('CI_NID',),
                condition=models.Q(CIP_BREGLA_MENSUAL=True),
                name='uniq_citacion_proforma_mensual',
            ),
        ]
    
    def GET_ITEM_CODE(self):
        tipo_operacion_contable = None
        if self.EP_NID_id == 1 and self.CIP_BREGLA_MENSUAL:
            tipo_operacion_contable = self.CI_NID.CI_CTIPO
        item_code, account_number = get_citacion_item_code(
            self.CI_NID.CI_CTIPO_FLETE,
            self.EP_NID_id,
            tipo_operacion_contable,
        )
        return item_code, account_number

    def GET_CITACION_EXTRA(self):
        citacion_extra = list(CITACION_EXTRA.objects.filter(CI_NID = self.CI_NID).values_list("id"))
        if not citacion_extra:
            return 0
        
        extra_proformas = EXTRA_PROFORMA.objects.filter(CIE_NID__in = citacion_extra, EPR_BHABILITADO = True)
        if not extra_proformas:
            return 0
        
        total = 0
        for extra in extra_proformas:
            if extra.EPR_BINGRESO:
                total += extra.EPR_NVALOR
            else:
                total -= extra.EPR_NVALOR
        return total
    
class DOCUMENTO_PROFORMA(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    US_NID = models.ForeignKey(User, verbose_name='Id usuario creador', on_delete=models.PROTECT)
    PRO_NID = models.ForeignKey(PROFORMA, verbose_name="id_proforma_documento", on_delete=models.PROTECT)
    DP_CNOMBREDOCUMENTO = models.CharField(("Nombre documento"), max_length=128, null=False)
    DP_CRUTADOC = models.CharField(("Ruta documento"), max_length=128, null=False)
    DP_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), null=True, blank=True)
    DP_BHABILITADO = models.BooleanField(("Habilitado"), default=True)

    class Meta:
        db_table = 'DOCUMENTO_PROFORMA'

class LINEA_PROFORMA(models.Model):
    PRO_NID = models.ForeignKey(PROFORMA, verbose_name="id_proforma_manual", on_delete=models.PROTECT)
    LP_CTIPO_ITEM = models.CharField(("Tipo Item"), max_length=128, null=False)
    LP_NCANTIDAD = models.IntegerField(("Cantidad"), null=False)
    LP_NPRECIO_UNITARIO = models.DecimalField(("Precio unitario"), max_digits=18, decimal_places=2, null=False)
    LP_CDESCRIPCION = models.CharField(("Descripcion"), max_length=256, null=False)
    LP_FFECHACREACION = models.DateTimeField(("Fecha creacion"), auto_now_add=True)
    US_NID = models.ForeignKey(User, verbose_name="usuario_creado_fila", on_delete=models.PROTECT)
    
    class Meta:
        db_table = "LINEA_PROFORMA"

    def GET_ITEM_CODE(self):
        item_code, account_number = get_linea_item_code(self.LP_CTIPO_ITEM, self.PRO_NID.EP_NID_id)
        return item_code, account_number
    
    
#####################################################################
######################### NOTIFICACIONES ############################
#####################################################################

class NOTIFICACION(models.Model):
    USER_SENDER_ID = models.ForeignKey(User, verbose_name='id usuario emisor', on_delete=models.PROTECT, related_name='user_sender')
    USER_RECEIVER_ID = models.ForeignKey(User, verbose_name='id usuario receptor', on_delete=models.PROTECT, related_name='user_receiver')
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    NOT_CCONTENIDO = models.TextField(("Contenido"), null=False)
    NOT_CURL = models.CharField(("url"), max_length=1024, null=True, blank=True)
    NOT_BHABILITADO = models.BooleanField(("Habilitado"), default=True)
    NOT_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), auto_now_add=True)
    NOT_FFECHALEIDO = models.DateTimeField(("Fecha leido"), null=True, blank=True)
    NOT_BREAD = models.BooleanField(("Leido"), default=False)

    class Meta:
        db_table = "NOTIFICACION"


def camion_no_planificado_upload_path(instance, filename):
    empresa_id = instance.EP_NID_id or 'sin_empresa'
    planificacion_id = instance.PL_NID_id or 'sin_planificacion'
    return f'camiones_no_planificados/{empresa_id}/{planificacion_id}/{filename}'


class CAMION_NO_PLANIFICADO(models.Model):
    ESTADO_PENDIENTE = 'PENDIENTE_REVISION'
    ESTADO_PLANIFICADO = 'PLANIFICADO'
    ESTADO_RECHAZADO = 'RECHAZADO'
    ESTADO_CORRECCION = 'CORRECCION_SOLICITADA'

    ESTADO_CHOICES = [
        (ESTADO_PENDIENTE, 'Pendiente de revision'),
        (ESTADO_PLANIFICADO, 'Planificado'),
        (ESTADO_RECHAZADO, 'Rechazado'),
        (ESTADO_CORRECCION, 'Correccion solicitada'),
    ]

    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    PL_NID = models.ForeignKey(PLANIFICACION, verbose_name='Id planificacion', on_delete=models.PROTECT)
    US_GUARDIA_ID = models.ForeignKey(User, verbose_name='Usuario guardia', on_delete=models.PROTECT, related_name='camiones_no_planificados_solicitados')
    CLI_CCODIGO = models.CharField('Codigo cliente', max_length=128, null=True, blank=True)
    CLI_CNOMBRE = models.CharField('Cliente', max_length=256)
    CNP_CINSUMO = models.CharField('Insumo', max_length=256)
    CNP_CNUMEROGUIA = models.CharField('Numero guia', max_length=128)
    CNP_CPATENTE = models.CharField('Patente', max_length=32)
    CNP_CEMPRESATRANSPORTE = models.CharField('Empresa transporte', max_length=256)
    CNP_COBSERVACION = models.TextField('Observacion', null=True, blank=True)
    CNP_FARCHIVOGUIA = models.FileField('Archivo guia', upload_to=camion_no_planificado_upload_path)
    CNP_CESTADO = models.CharField('Estado', max_length=32, choices=ESTADO_CHOICES, default=ESTADO_PENDIENTE)
    US_PLANIFICADOR_ID = models.ForeignKey(User, verbose_name='Usuario planificador', on_delete=models.PROTECT, null=True, blank=True, related_name='camiones_no_planificados_resueltos')
    CNP_COBSERVACION_RECHAZO = models.TextField('Observacion rechazo', null=True, blank=True)
    CNP_FFECHACREACION = models.DateTimeField('Fecha creacion', auto_now_add=True)
    CNP_FFECHARESPUESTA = models.DateTimeField('Fecha respuesta', null=True, blank=True)

    class Meta:
        db_table = 'CAMION_NO_PLANIFICADO'
        indexes = [
            models.Index(fields=['EP_NID', 'PL_NID', 'CNP_CPATENTE', 'CNP_CESTADO']),
        ]

    def __str__(self):
        return f'{self.CNP_CPATENTE} - {self.CNP_CESTADO}'


def camion_patio_upload_path(instance, filename):
    camion = instance.CPA_NID
    empresa_id = camion.EP_NID_id or 'sin_empresa'
    patente = ''.join(ch for ch in (camion.CPA_CPATENTE or 'sin_patente').upper() if ch.isalnum())
    return f'camiones_patio/{empresa_id}/{patente}/{filename}'


TRANSPORTE_A_CARGO_CHOICES = [
    ('TERRAMAR', 'Terramar'),
    ('CLIENTE', 'Cliente'),
]


class CAMION_PATIO(models.Model):
    TIPO_DOCUMENTO_GUIA_DESPACHO = 'GD'
    TIPO_DOCUMENTO_FACTURA_ELECTRONICA = 'FE'
    TIPOS_DOCUMENTO = (
        (TIPO_DOCUMENTO_GUIA_DESPACHO, 'Guía de despacho'),
        (TIPO_DOCUMENTO_FACTURA_ELECTRONICA, 'Factura electrónica'),
    )

    ESTADO_PENDIENTE_ASOCIACION = 'PENDIENTE_ASOCIACION'
    ESTADO_EN_REVISION_RECEPCION = 'EN_REVISION_RECEPCION'
    ESTADO_ASOCIADO_CITACION = 'ASOCIADO_CITACION'
    ESTADO_FUERA_TEMPORAL = 'FUERA_TEMPORAL'
    ESTADO_SALIDA_CONFIRMADA = 'SALIDA_CONFIRMADA'
    ESTADO_RECHAZADO = 'RECHAZADO'
    ESTADO_CANCELADO = 'CANCELADO'

    ESTADOS_ACTIVOS = (
        ESTADO_PENDIENTE_ASOCIACION,
        ESTADO_ASOCIADO_CITACION,
        ESTADO_FUERA_TEMPORAL,
    )

    ESTADOS = (
        (ESTADO_PENDIENTE_ASOCIACION, 'Pendiente asociacion'),
        (ESTADO_EN_REVISION_RECEPCION, 'En revision recepcion'),
        (ESTADO_ASOCIADO_CITACION, 'Asociado a citacion'),
        (ESTADO_FUERA_TEMPORAL, 'Fuera temporalmente de planta'),
        (ESTADO_SALIDA_CONFIRMADA, 'Salida confirmada'),
        (ESTADO_RECHAZADO, 'Rechazado'),
        (ESTADO_CANCELADO, 'Cancelado'),
    )

    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Empresa', on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, verbose_name='Citacion asociada', on_delete=models.PROTECT, null=True, blank=True, related_name='camiones_patio')
    CON_NID = models.ForeignKey(CONDUCTOR, verbose_name='Conductor maestro', on_delete=models.SET_NULL, null=True, blank=True, related_name='camiones_patio')
    transporte_a_cargo = models.CharField('Transporte a cargo de', max_length=20, choices=TRANSPORTE_A_CARGO_CHOICES, default='TERRAMAR')
    CPA_CPATENTE = models.CharField('Patente camion', max_length=32)
    CPA_CPATENTE_RAMPLA = models.CharField('Patente rampla/acoplado', max_length=32, null=True, blank=True)
    CPA_CBODEGA = models.CharField('Bodega operacional', max_length=128, null=True, blank=True)
    CPA_CNOMBRE_CONDUCTOR = models.CharField('Nombre conductor', max_length=256)
    CPA_CRUT_CONDUCTOR = models.CharField('RUT conductor', max_length=32, null=True, blank=True)
    CPA_CTELEFONO_CONDUCTOR = models.CharField('Telefono conductor', max_length=64, null=True, blank=True)
    CPA_CCODIGO_PAIS_TELEFONO = models.CharField('Codigo pais telefono conductor', max_length=5, null=True, blank=True)
    CPA_CTRANSPORTISTA_DECLARADO = models.CharField('Transportista declarado', max_length=256, null=True, blank=True)
    CPA_CRUT_TRANSPORTISTA = models.CharField('RUT transportista del viaje', max_length=32, null=True, blank=True)
    CPA_CPROVEEDOR_DECLARADO = models.CharField('Proveedor declarado', max_length=256, null=True, blank=True)
    CPA_CPRODUCTO_DECLARADO = models.CharField('Producto declarado', max_length=256, null=True, blank=True)
    CPA_CINSUMO_DECLARADO_GUIA = models.CharField('Insumo declarado en guia', max_length=256, null=True, blank=True)
    CPA_CTIPO_RECEPCION = models.CharField('Tipo de recepcion', max_length=20, null=True, blank=True)
    CPA_CCDA = models.CharField('CDA', max_length=128, null=True, blank=True)
    CPA_CDI = models.CharField('DI', max_length=128, null=True, blank=True)
    CPA_CNAVE_NAVIERA = models.CharField('Nave / Naviera', max_length=256, null=True, blank=True)
    CPA_CFECHAPRODUCCION = models.CharField('Fecha produccion DDMMAAAA', max_length=8, null=True, blank=True)
    CPA_CFECHAVENCIMIENTOPRODUCTO = models.CharField('Fecha vencimiento producto DDMMAAAA', max_length=8, null=True, blank=True)
    CPA_CSUI = models.CharField('SUI', max_length=128, null=True, blank=True)
    CPA_CCLIENTE_DECLARADO = models.CharField('Cliente declarado', max_length=256, null=True, blank=True)
    CPA_CTIPO_DOCUMENTO = models.CharField('Tipo de documento', max_length=2, choices=TIPOS_DOCUMENTO)
    CPA_CNUMERO_GUIA = models.CharField('Numero guia/documento', max_length=128, null=True, blank=True)
    CPA_CBL = models.CharField('BL', max_length=128, null=True, blank=True)
    CPA_CCANTIDAD_EJES = models.CharField('Cantidad de ejes', max_length=64, null=True, blank=True)
    CPA_CLOTE_CONTENEDOR = models.CharField('Lote/contenedor', max_length=128, null=True, blank=True)
    CPA_COBSERVACION = models.TextField('Observacion', null=True, blank=True)
    CPA_CESTADO = models.CharField('Estado', max_length=32, choices=ESTADOS, default=ESTADO_PENDIENTE_ASOCIACION)
    US_GUARDIA_ID = models.ForeignKey(User, verbose_name='Usuario guardia', on_delete=models.PROTECT, related_name='camiones_patio_registrados')
    US_ASOCIA_ID = models.ForeignKey(User, verbose_name='Usuario asocia', on_delete=models.PROTECT, null=True, blank=True, related_name='camiones_patio_asociados')
    CPA_FFECHALLEGADA = models.DateTimeField('Fecha/hora llegada', default=timezone.now)
    CPA_FFECHACREACION = models.DateTimeField('Fecha creacion', auto_now_add=True)
    CPA_FFECHAACTUALIZACION = models.DateTimeField('Fecha actualizacion', auto_now=True)
    CPA_FFECHAASOCIACION = models.DateTimeField('Fecha asociacion', null=True, blank=True)

    class Meta:
        db_table = 'CAMION_PATIO'
        indexes = [
            models.Index(fields=['EP_NID', 'CPA_CESTADO'], name='CAM_PATIO_EP_EST_idx'),
            models.Index(fields=['EP_NID', 'CPA_CPATENTE'], name='CAM_PATIO_EP_PAT_idx'),
            models.Index(fields=['CI_NID'], name='CAM_PATIO_CIT_idx'),
        ]

    def __str__(self):
        return f'{self.CPA_CPATENTE} - {self.CPA_CESTADO}'


class MUESTREO_PATIO(models.Model):
    """Toma física previa al ingreso; independiente del resultado analítico en planta."""
    EP_NID = models.ForeignKey(EMPRESA, on_delete=models.PROTECT)
    CI_NID = models.ForeignKey(CITACION, on_delete=models.PROTECT, related_name='muestreos_patio')
    CPA_NID = models.ForeignKey(CAMION_PATIO, on_delete=models.PROTECT, related_name='muestreos')
    patente = models.CharField(max_length=32)
    inicio = models.DateTimeField(null=True, blank=True)
    termino = models.DateTimeField(null=True, blank=True)
    usuario_inicio = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    usuario_termino = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    comentario = models.TextField(blank=True, default='')
    resultado = models.CharField(max_length=24, blank=True, default='')
    fecha_resultado = models.DateTimeField(null=True, blank=True)
    usuario_resultado = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    observacion_resultado = models.TextField(blank=True, default='')
    aviso_calidad = models.DateTimeField(null=True, blank=True)
    aviso_cd = models.DateTimeField(null=True, blank=True)
    reconocido_planta = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'MUESTREO_PATIO'
        constraints = [
            models.UniqueConstraint(fields=['CI_NID', 'CPA_NID', 'patente'], name='muestra_patio_vinculo_unico'),
            models.CheckConstraint(check=models.Q(termino__isnull=True) | models.Q(inicio__isnull=False), name='muestra_patio_fin_con_inicio'),
        ]


class INGRESO_SAP_SBH(models.Model):
    CI_NID = models.OneToOneField(CITACION, on_delete=models.PROTECT)
    clave = models.UUIDField(unique=True)
    estado = models.CharField(max_length=24, default='NUEVO')
    payload = models.JSONField(default=dict)
    preparacion = models.JSONField(default=dict)
    respuesta = models.JSONField(default=dict)
    docentry = models.PositiveIntegerField(null=True, blank=True)
    error = models.TextField(blank=True, default='')
    actualizado = models.DateTimeField(auto_now=True)


class CAMION_PATIO_TRANSFERENCIA_SBH(models.Model):
    """Snapshot documental del ingreso nuevo; no altera ingresos históricos."""
    CPA_NID = models.OneToOneField(CAMION_PATIO, on_delete=models.PROTECT, related_name='guia_transferencia_sbh')
    CTS_JSNAPSHOT = models.JSONField()
    US_NID = models.ForeignKey(User, on_delete=models.PROTECT)
    CTS_FFECHA = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'CAMION_PATIO_TRANSFERENCIA_SBH'


class CAMION_PATIO_TRAZABILIDAD_PLANIFICACION(models.Model):
    """Auditoría de la carga voluntaria de datos de planificación en Patio."""
    CPA_NID = models.OneToOneField(CAMION_PATIO, on_delete=models.CASCADE, related_name='trazabilidad_planificacion')
    CI_NID = models.ForeignKey(CITACION, on_delete=models.PROTECT, null=True, blank=True)
    PL_NID = models.ForeignKey(PLANIFICACION, on_delete=models.PROTECT, null=True, blank=True)
    EP_NID = models.ForeignKey(EMPRESA, on_delete=models.PROTECT)
    CPTR_CPATENTE_CONSULTADA = models.CharField(max_length=32)
    CPTR_CRESULTADO_BUSQUEDA = models.CharField(max_length=32)
    CPTR_BCARGADO_DESDE_PLANIFICACION = models.BooleanField(default=False)
    CPTR_CPATENTE_PLANIFICADA = models.CharField(max_length=32, blank=True)
    CPTR_CPATENTE_LLEGADA = models.CharField(max_length=32, blank=True)
    CPTR_CGUIA_ESPERADA = models.CharField(max_length=128, blank=True)
    CPTR_CGUIA_RECIBIDA = models.CharField(max_length=128, blank=True)
    CPTR_CRESULTADO_GUIA = models.CharField(max_length=24, blank=True)
    CPTR_BDIFERENCIA_ACEPTADA = models.BooleanField(default=False)
    CPTR_COBSERVACION_DIFERENCIA = models.TextField(blank=True)
    US_NID = models.ForeignKey(User, on_delete=models.PROTECT)
    CPTR_FFECHACONSULTA = models.DateTimeField(null=True, blank=True)
    CPTR_FFECHAREGISTRO = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'CAMION_PATIO_TRAZABILIDAD_PLANIFICACION'

class CAMION_PATIO_ADJUNTO(models.Model):
    TIPO_GUIA = 'GUIA'
    TIPO_TICKET_ORIGEN = 'TICKET_ORIGEN'
    TIPO_SERNAPESCA = 'SERNAPESCA'
    TIPO_OTRO = 'OTRO'

    TIPOS = (
        (TIPO_GUIA, 'Guia'),
        (TIPO_TICKET_ORIGEN, 'Ticket origen'),
        (TIPO_SERNAPESCA, 'Sernapesca'),
        (TIPO_OTRO, 'Otro'),
    )

    CPA_NID = models.ForeignKey(CAMION_PATIO, verbose_name='Camion patio', on_delete=models.CASCADE, related_name='adjuntos')
    CPA_FARCHIVO = models.FileField('Archivo', upload_to=camion_patio_upload_path)
    CPA_CTIPO_DOCUMENTO = models.CharField('Tipo documento', max_length=64, choices=TIPOS, default=TIPO_OTRO)
    CPA_FFECHACARGA = models.DateTimeField('Fecha carga', auto_now_add=True)
    US_CARGA_ID = models.ForeignKey(User, verbose_name='Usuario carga', on_delete=models.PROTECT, related_name='camiones_patio_adjuntos')

    class Meta:
        db_table = 'CAMION_PATIO_ADJUNTO'
        indexes = [
            models.Index(fields=['CPA_NID', 'CPA_CTIPO_DOCUMENTO'], name='CAM_PAT_ADJ_TIPO_idx'),
        ]

    def __str__(self):
        return f'{self.CPA_NID_id} - {self.CPA_CTIPO_DOCUMENTO}'


class CAMION_PATIO_NO_PLANIFICADO(models.Model):
    ESTADO_PENDIENTE = 'PENDIENTE'
    ESTADO_APROBADO_PENDIENTE_PLANIFICACION = 'APROBADO_PENDIENTE_PLANIFICACION'
    ESTADO_APROBADO = 'APROBADO'
    ESTADO_RECHAZADO = 'RECHAZADO'

    ESTADOS = (
        (ESTADO_PENDIENTE, 'Pendiente de revision'),
        (ESTADO_APROBADO_PENDIENTE_PLANIFICACION, 'Aprobado pendiente de planificacion'),
        (ESTADO_APROBADO, 'Aprobado'),
        (ESTADO_RECHAZADO, 'Rechazado'),
    )

    CPA_NID = models.ForeignKey(
        CAMION_PATIO,
        verbose_name='Camion patio',
        on_delete=models.CASCADE,
        related_name='solicitudes_no_planificado'
    )
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Empresa', on_delete=models.PROTECT)
    CPNP_CESTADO = models.CharField('Estado', max_length=50, choices=ESTADOS, default=ESTADO_PENDIENTE)
    US_SOLICITA_ID = models.ForeignKey(
        User,
        verbose_name='Usuario solicitante',
        on_delete=models.PROTECT,
        related_name='camiones_patio_no_planificados_solicitados'
    )
    CPNP_FFECHASOLICITUD = models.DateTimeField('Fecha solicitud', auto_now_add=True)
    US_PLANIFICADOR_ID = models.ForeignKey(
        User,
        verbose_name='Usuario planificador',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='camiones_patio_no_planificados_resueltos'
    )
    CPNP_FFECHARESOLUCION = models.DateTimeField('Fecha resolucion', null=True, blank=True)
    CPNP_CMOTIVO_RECHAZO = models.TextField('Motivo rechazo', blank=True)
    CPNP_BTEAMS_ENVIADO = models.BooleanField('Teams enviado', default=False)
    CPNP_CTEAMS_ESTADO = models.CharField('Estado Teams', max_length=50, blank=True)
    CPNP_CTEAMS_DETALLE = models.TextField('Detalle Teams', blank=True)
    PL_NID = models.ForeignKey(
        PLANIFICACION,
        verbose_name='Planificacion creada',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='solicitudes_camion_patio_no_planificado'
    )
    CI_NID = models.ForeignKey(
        CITACION,
        verbose_name='Citacion creada',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='solicitudes_camion_patio_no_planificado'
    )

    class Meta:
        db_table = 'CAMION_PATIO_NO_PLANIFICADO'
        constraints = [
            models.UniqueConstraint(
                fields=['CPA_NID'],
                condition=models.Q(CPNP_CESTADO='PENDIENTE'),
                name='uniq_cam_pat_no_plan_pendiente'
            )
        ]
        indexes = [
            models.Index(fields=['EP_NID', 'CPNP_CESTADO'], name='CAM_PAT_NP_EP_EST_idx'),
        ]

    def __str__(self):
        return f'{self.CPA_NID_id} - {self.CPNP_CESTADO}'

#####################################################################
######################### CUPOS PROVEEDOR ###########################
#####################################################################

class CUPO_PROVEEDOR(models.Model):
    EP_NID = models.ForeignKey(EMPRESA, verbose_name='Id empresa', on_delete=models.PROTECT)
    PRO_NID = models.ForeignKey(SOCIONEGOCIO, verbose_name='Id socionegocio', on_delete=models.PROTECT)
    PLA_NID = models.ForeignKey(PLANIFICACION, verbose_name='Id planificacion', on_delete=models.PROTECT)
    CUP_NCUPOS = models.IntegerField(("Cupos"), null=False)
    CUP_BSOBRECUPO = models.BooleanField(("Sobre cupo"), default=False)
    CUP_FFECHAREGISTRO = models.DateTimeField(("Fecha registro"), auto_now_add=True)

    class Meta:
        db_table = "CUPO_PROVEEDOR"

    @property
    def CUPOS_DISPONIBLES(self):
        planificacion = self.PLA_NID
        citaciones = CITACION.objects.filter(CI_BHABILITADO = True, PL_NID = planificacion, CI_BARCHIVADO = False).count()
        return self.CUP_NCUPOS - citaciones
    
    @property
    def CUPOS_ASIGNADOS(self):
        planificacion = self.PLA_NID
        citaciones = CITACION.objects.filter(CI_BHABILITADO = True, PL_NID = planificacion, CI_BARCHIVADO = False).count()
        return citaciones
