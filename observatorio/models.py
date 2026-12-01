import re

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction


TRAMOS = ("0-14", "15-19", "20-24", "25-29", "30-44", "45-59", "60+", "Sin dato")
SEXOS = ("M", "F", "Sin dato")
SECTORES = ("Arica urbano", "Valle de Azapa", "Valle de Lluta", "Otra comuna", "Sin dato")
TIPOS = ("caso", "estadistica", "campaña_prevencion", "opinion", "otro")
CIE10 = r"\AX(?:6[0-9]|7[0-9]|8[0-4])\Z"
validar_cie10 = RegexValidator(CIE10, "Introduce un código entre X60 y X84.")


def opciones(valores):
    return [(valor, valor) for valor in valores]


def tramo_etario(edad):
    if edad is None:
        return "Sin dato"
    for limite, tramo in zip((14, 19, 24, 29, 44, 59), TRAMOS):
        if edad <= limite:
            return tramo
    return "60+"


validar_parametros = RegexValidator(
    r"\A[a-z_]+(?:,[a-z_]+)*\Z", "Usa nombres en minúsculas separados por coma.",
)


class Medio(models.Model):
    class Tipo(models.TextChoices):
        LOCAL = "local"
        NACIONAL = "nacional"

    nombre = models.CharField(max_length=120)
    dominio = models.CharField(max_length=253, unique=True, validators=[
        RegexValidator(r"\A(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}\Z")
    ])
    activo = models.BooleanField(default=True)
    tipo = models.CharField(max_length=8, choices=Tipo.choices, default=Tipo.LOCAL)
    ruta = models.CharField(max_length=100, blank=True, validators=[
        RegexValidator(r"\A/(?!/)[^?#\s]*\Z", "Introduce una ruta que empiece por /, sin query ni fragmento.")
    ])

    parametros_conservados = models.CharField(max_length=100, blank=True, validators=[validar_parametros])

    def parametros_url(self):
        return tuple(self.parametros_conservados.split(",")) if self.parametros_conservados else ("p",)

    def __str__(self):
        return self.nombre


class FuenteListado(models.Model):
    class Tipo(models.TextChoices):
        HTML = "html"
        RSS = "rss"
        WORDPRESS_API = "wordpress_api"
        ID_SECUENCIAL = "id_secuencial"

    medio = models.ForeignKey(Medio, on_delete=models.CASCADE)
    activa = models.BooleanField(default=True)
    tipo = models.CharField(max_length=13, choices=Tipo.choices)
    url_listado = models.URLField(max_length=700)
    patron_paginacion = models.CharField(max_length=700, blank=True)
    patron_articulo = models.CharField(max_length=400)
    patron_excluir = models.CharField(max_length=400, blank=True)
    parametros_conservados = models.CharField(max_length=100, blank=True, validators=[validar_parametros])
    max_paginas_diario = models.PositiveIntegerField(default=3, validators=[MinValueValidator(1)])
    max_paginas_historico = models.PositiveIntegerField(default=50)
    ultima_lectura = models.DateTimeField(null=True, blank=True)
    ultimo_estado = models.CharField(max_length=40, blank=True)
    ultimo_error_detalle = models.CharField(max_length=200, blank=True)
    avance_historico = models.JSONField(default=dict, blank=True)

    def clean(self):
        from .fuentes import pertenece, url_y_dominio

        errores = {}
        for campo in ("patron_articulo", "patron_excluir"):
            try:
                re.compile(getattr(self, campo))
            except re.error:
                errores[campo] = "Introduce una expresión regular válida."
        if self.parametros_conservados:
            try:
                validar_parametros(self.parametros_conservados)
            except ValidationError as error:
                errores["parametros_conservados"] = error.messages
        for campo in ("url_listado", "patron_paginacion"):
            url = getattr(self, campo)
            if campo == "patron_paginacion" and not url:
                continue
            marcador = None
            if campo == "patron_paginacion":
                marcador = "{n}"
            elif self.tipo == self.Tipo.ID_SECUENCIAL:
                marcador = "{id}"
            if marcador:
                if marcador not in url:
                    errores[campo] = f"Usa {marcador} como marcador."
                    continue
                url = url.replace(marcador, "2")
            if "{" in url or "}" in url:
                errores[campo] = "La URL contiene un marcador desconocido."
                continue
            try:
                _, host = url_y_dominio(url)
                if self.medio_id and not pertenece(host, self.medio.dominio):
                    raise ValueError
            except ValueError:
                errores[campo] = "Introduce una URL HTTP o HTTPS del dominio del medio."
        if errores:
            raise ValidationError(errores)

    def parametros_url(self):
        if self.parametros_conservados:
            return tuple(self.parametros_conservados.split(","))
        return self.medio.parametros_url()

    def __str__(self):
        return self.url_listado


class ConsultaBusqueda(models.Model):
    texto = models.CharField(max_length=500, unique=True)
    medio = models.ForeignKey(Medio, null=True, blank=True, on_delete=models.SET_NULL)
    termino = models.CharField(max_length=100, blank=True)
    activa = models.BooleanField(default=True)
    ultima_ejecucion = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.texto


class Articulo(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "pendiente"
        DESCARGADO = "descargado"
        ANALIZADO = "analizado"
        DESCARTADO = "descartado"
        ERROR = "error"
        DUPLICADO = "duplicado"
        SIN_COINCIDENCIA = "sin_coincidencia"

    url = models.URLField(max_length=700, unique=True)
    medio = models.ForeignKey(Medio, on_delete=models.PROTECT)
    titulo = models.CharField(max_length=150, blank=True)
    fecha_publicacion = models.DateField(null=True, blank=True)
    hash_texto = models.CharField(max_length=64, blank=True, db_index=True)
    duplicado_de = models.ForeignKey(
        "self", null=True, blank=True, related_name="duplicados", on_delete=models.SET_NULL,
    )
    intentos = models.PositiveSmallIntegerField(default=0)
    ultimo_error = models.CharField(max_length=40, blank=True)
    proximo_intento = models.DateTimeField(null=True, blank=True)
    estado = models.CharField(max_length=16, choices=Estado.choices, default=Estado.PENDIENTE)
    es_relevante = models.BooleanField(default=False)
    tipo_nota = models.CharField(max_length=20, choices=opciones(TIPOS), default="otro")
    cumple_pautas_oms = models.BooleanField(null=True, blank=True)
    incluye_linea_ayuda = models.BooleanField(null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.titulo or f"Artículo {self.pk}"


class AliasCategoria(models.Model):
    alias = models.CharField(max_length=40, unique=True, validators=[
        RegexValidator(r"\ACategoría [A-Z]{1,3}\Z")
    ])
    grupo_cie10_desde = models.CharField(max_length=3, validators=[validar_cie10])
    grupo_cie10_hasta = models.CharField(max_length=3, validators=[validar_cie10])

    def clean(self):
        if self.grupo_cie10_desde > self.grupo_cie10_hasta:
            raise ValidationError("El rango está invertido.")
        if AliasCategoria.objects.exclude(pk=self.pk).filter(
            grupo_cie10_hasta__gte=self.grupo_cie10_desde,
            grupo_cie10_desde__lte=self.grupo_cie10_hasta,
        ).exists():
            raise ValidationError("El rango se superpone con otra categoría.")

    def __str__(self):
        return self.alias


def resolver_alias(grupo, categorias=None):
    if grupo:
        if categorias is None:
            categorias = AliasCategoria.objects.order_by("grupo_cie10_desde")
        for categoria in categorias:
            if categoria.grupo_cie10_desde <= grupo <= categoria.grupo_cie10_hasta:
                return categoria.alias
    return "Sin dato"


class Caso(models.Model):
    codigo = models.CharField(max_length=32, unique=True, editable=False, null=True)
    fecha_evento = models.DateField(null=True, blank=True)
    anio = models.PositiveSmallIntegerField(null=True, blank=True)
    mes = models.PositiveSmallIntegerField(null=True, blank=True, validators=[
        MinValueValidator(1), MaxValueValidator(12)
    ])
    sexo = models.CharField(max_length=8, choices=opciones(SEXOS), default="Sin dato")
    edad = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(125)])
    tramo_etario = models.CharField(max_length=8, choices=opciones(TRAMOS), editable=False)
    sector = models.CharField(max_length=20, choices=opciones(SECTORES), default="Sin dato")
    grupo_cie10 = models.CharField(max_length=3, null=True, blank=True, validators=[validar_cie10])
    articulos = models.ManyToManyField(Articulo, related_name="casos", blank=True)
    confianza = models.FloatField(validators=[MinValueValidator(0), MaxValueValidator(1)])

    @property
    def alias_categoria(self):
        return resolver_alias(self.grupo_cie10)

    def save(self, *args, **kwargs):
        self.tramo_etario = tramo_etario(self.edad)
        if self.fecha_evento:
            self.anio, self.mes = self.fecha_evento.year, self.fecha_evento.month
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"tramo_etario", "anio", "mes"}
        with transaction.atomic():
            super().save(*args, **kwargs)
            if self.codigo is None:
                self.codigo = f"ARI-{self.anio or 'SD'}-{self.pk:04d}"
                type(self).objects.filter(pk=self.pk).update(codigo=self.codigo)

    def __str__(self):
        return self.codigo or "Caso nuevo"


class DatoOficialDEIS(models.Model):
    anio = models.PositiveSmallIntegerField()
    comuna_codigo = models.CharField(max_length=5)
    sexo = models.CharField(max_length=8, choices=opciones(SEXOS))
    tramo_etario = models.CharField(max_length=8, choices=opciones(TRAMOS))
    grupo_cie10 = models.CharField(max_length=3, validators=[validar_cie10])
    cantidad = models.PositiveIntegerField()
    preliminar = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["anio", "comuna_codigo", "sexo", "tramo_etario", "grupo_cie10"],
            name="deis_grupo_unico",
        )]


class ActualizacionDEIS(models.Model):
    url = models.URLField(max_length=700)
    fecha_publicacion = models.DateField(null=True, blank=True)
    fecha_descarga = models.DateTimeField(auto_now_add=True)
    estado = models.CharField(max_length=12)
    filas_leidas = models.PositiveIntegerField(default=0)
    defunciones_incluidas = models.PositiveIntegerField(default=0)
    causa_x_no_reconocida = models.PositiveIntegerField(default=0)
    diagnostico_por_anio = models.JSONField(default=dict, blank=True)
    anios = models.JSONField(default=list)
    columnas_detectadas = models.JSONField(default=list)
    mensaje = models.TextField(blank=True)
    preliminar = models.BooleanField(default=True)

    class Meta:
        indexes = [models.Index(fields=["estado", "fecha_descarga"])]


class RegistroBusqueda(models.Model):
    consulta = models.ForeignKey(ConsultaBusqueda, null=True, on_delete=models.SET_NULL)
    tbs = models.CharField(max_length=60, blank=True)
    pagina = models.PositiveIntegerField(default=1)
    fecha = models.DateTimeField(auto_now_add=True, db_index=True)
    resultados = models.PositiveIntegerField(default=0)
    nuevos = models.PositiveIntegerField(default=0)
    estado_http = models.PositiveSmallIntegerField(null=True)
    resueltas = models.PositiveIntegerField(default=0)
    no_resueltas = models.PositiveIntegerField(default=0)
    fuera_de_medio = models.PositiveIntegerField(default=0)

    class Meta:
        indexes = [models.Index(fields=["consulta", "tbs", "pagina", "estado_http"])]


class EjecucionPipeline(models.Model):
    inicio = models.DateTimeField(auto_now_add=True)
    fin = models.DateTimeField(null=True)
    estado = models.CharField(max_length=16, default="en_curso")
    resumen = models.JSONField(default=dict)
