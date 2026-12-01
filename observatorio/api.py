from collections.abc import Mapping
from tempfile import TemporaryFile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import CommandError
from django.db.models import Count
from django.http import FileResponse
from django.utils import timezone
import requests
from rest_framework import generics, serializers
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from .actualizacion_deis import actualizar_deis, resumen_actualizacion, ultima_actualizacion
from .articulos import ErrorArticulo
from .busqueda import PERIODOS, construir_tbs
from .estadisticas import estadisticas
from .excel import generar_excel, nombre_excel
from .fuentes import Descargador
from .lectores import leer_pagina
from .models import (
    SECTORES, SEXOS, TRAMOS, AliasCategoria, Articulo, RegistroBusqueda,
    Caso, DatoOficialDEIS, EjecucionPipeline, FuenteListado, Medio, resolver_alias,
)
from .pipeline import ejecutar_pipeline


class FiltroCaso(serializers.Serializer):
    anio = serializers.IntegerField(required=False, min_value=1, max_value=9999)
    sexo = serializers.ChoiceField(SEXOS, required=False)
    tramo = serializers.ChoiceField(TRAMOS, source="tramo_etario", required=False)


class FiltroCasos(FiltroCaso):
    sector = serializers.ChoiceField(SECTORES, required=False)


class FiltroArticulos(serializers.Serializer):
    estado = serializers.ChoiceField(Articulo.Estado.choices, required=False)
    medio = serializers.IntegerField(required=False, min_value=1, source="medio_id")


def filtros(clase, request):
    form = clase(data={k: v for k, v in request.query_params.items() if v})
    form.is_valid(raise_exception=True)
    return form.validated_data


class CasoSerializer(serializers.ModelSerializer):
    alias_categoria = serializers.SerializerMethodField()
    n_fuentes = serializers.IntegerField()

    def get_alias_categoria(self, caso):
        return resolver_alias(caso.grupo_cie10, self.context["categorias"])

    class Meta:
        model = Caso
        fields = ("codigo", "anio", "mes", "sexo", "edad", "tramo_etario", "sector",
                  "alias_categoria", "n_fuentes", "confianza")


class ArticuloSerializer(serializers.ModelSerializer):
    medio_nombre = serializers.CharField(source="medio.nombre")

    class Meta:
        model = Articulo
        fields = ("id", "medio", "medio_nombre", "url", "titulo", "fecha_publicacion",
                  "estado", "es_relevante", "tipo_nota", "cumple_pautas_oms", "incluye_linea_ayuda",
                  "intentos", "ultimo_error")


class MedioSerializer(serializers.ModelSerializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and isinstance(data.get("dominio"), str):
            data = data.copy()
            data["dominio"] = data["dominio"].strip().lower()
        return super().to_internal_value(data)

    class Meta:
        model = Medio
        fields = ("id", "nombre", "dominio", "activo", "tipo", "ruta", "parametros_conservados")


class Casos(generics.ListAPIView):
    serializer_class = CasoSerializer
    pagination_class = None

    def get_queryset(self):
        return Caso.objects.filter(**filtros(FiltroCasos, self.request)).annotate(
            n_fuentes=Count("articulos")
        ).order_by("-anio", "-mes", "pk")

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "categorias": list(AliasCategoria.objects.all())}


class Articulos(generics.ListAPIView):
    serializer_class = ArticuloSerializer
    pagination_class = None

    def get_queryset(self):
        criterios = filtros(FiltroArticulos, self.request)
        articulos = Articulo.objects.filter(**criterios)
        if "estado" not in criterios:
            articulos = articulos.exclude(estado=Articulo.Estado.SIN_COINCIDENCIA)
        return articulos.select_related("medio").order_by("-fecha_publicacion", "pk")


class Medios(generics.ListCreateAPIView):
    permission_classes = (IsAdminUser,)
    serializer_class = MedioSerializer
    queryset = Medio.objects.order_by("nombre", "pk")


class MedioDetalle(generics.UpdateAPIView):
    permission_classes = (IsAdminUser,)
    serializer_class = MedioSerializer
    queryset = Medio.objects.all()
    http_method_names = ["patch", "options"]


class Resumen(APIView):
    def get(self, request):
        ahora = timezone.localtime()
        inicio = ahora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return Response({
            "casos": Caso.objects.count(),
            "articulos_analizados": Articulo.objects.filter(estado=Articulo.Estado.ANALIZADO).count(),
            "articulos_sin_coincidencia": Articulo.objects.filter(
                estado=Articulo.Estado.SIN_COINCIDENCIA,
            ).count(),
            "articulos_duplicados": Articulo.objects.filter(estado=Articulo.Estado.DUPLICADO).count(),
            "pendientes_reintento": Articulo.objects.filter(
                estado=Articulo.Estado.ERROR, proximo_intento__isnull=False,
            ).count(),
            "articulos_descartados": Articulo.objects.filter(estado=Articulo.Estado.DESCARTADO).count(),
            "ultimo_pipeline": EjecucionPipeline.objects.order_by("-inicio", "-pk").values().first(),
            "consultas_serper_mes": RegistroBusqueda.objects.filter(fecha__gte=inicio).count(),
        })


class Estadisticas(APIView):
    def get(self, request):
        criterios = filtros(FiltroCaso, request)
        casos = Caso.objects.filter(**criterios)
        oficiales = DatoOficialDEIS.objects.filter(comuna_codigo="15101", **criterios)
        articulos = Articulo.objects.all()
        if criterios:
            articulos = articulos.filter(casos__in=casos).distinct()
            # La subconsulta evita multiplicar notas que mencionan varios casos.
            articulos = Articulo.objects.filter(pk__in=articulos.values("pk"))
        return Response(estadisticas(casos, oficiales, articulos, list(AliasCategoria.objects.all())))


class FiltroPipeline(serializers.Serializer):
    periodo = serializers.ChoiceField(choices=PERIODOS, required=False)
    desde = serializers.DateField(required=False)
    hasta = serializers.DateField(required=False)

    def validate(self, attrs):
        try:
            construir_tbs(**attrs)
        except ValueError as error:
            raise serializers.ValidationError(str(error)) from error
        if "desde" in attrs:
            if attrs["hasta"] > timezone.localdate():
                raise serializers.ValidationError("Hasta no puede ser una fecha futura.")
            if (attrs["hasta"] - attrs["desde"]).days >= 366:
                raise serializers.ValidationError("El rango máximo es de 366 días.")
        return attrs


class Pipeline(APIView):
    permission_classes = (IsAdminUser,)

    def post(self, request):
        filtro = FiltroPipeline(data=request.data)
        filtro.is_valid(raise_exception=True)
        opciones = filtro.validated_data or {"periodo": settings.BUSQUEDA_PERIODO_DEFECTO}
        try:
            return Response(ejecutar_pipeline(limite=2, limite_articulos=10, **opciones))
        except CommandError as error:
            return Response({"detail": str(error)}, status=503)


class FuenteListadoSerializer(serializers.ModelSerializer):
    medio_nombre = serializers.CharField(source="medio.nombre", read_only=True)

    class Meta:
        model = FuenteListado
        fields = ("id", "medio", "medio_nombre", "activa", "tipo", "url_listado", "patron_paginacion",
                  "patron_articulo", "patron_excluir", "parametros_conservados", "max_paginas_diario", "max_paginas_historico",
                  "ultima_lectura", "ultimo_estado", "ultimo_error_detalle")
        read_only_fields = ("ultima_lectura", "ultimo_estado", "ultimo_error_detalle")

    def validate(self, attrs):
        campos = ("medio", "tipo", "url_listado", "patron_paginacion", "patron_articulo",
                  "patron_excluir", "parametros_conservados")
        valores = {campo: getattr(self.instance, campo) for campo in campos} if self.instance else {}
        valores.update(attrs)
        try:
            FuenteListado(**valores).clean()
        except ValidationError as error:
            raise serializers.ValidationError(error.message_dict) from error
        return attrs


class Fuentes(generics.ListCreateAPIView):
    permission_classes = (IsAdminUser,)
    serializer_class = FuenteListadoSerializer
    queryset = FuenteListado.objects.select_related("medio").order_by("pk")


class FuenteDetalle(generics.UpdateAPIView):
    permission_classes = (IsAdminUser,)
    serializer_class = FuenteListadoSerializer
    queryset = FuenteListado.objects.select_related("medio")
    http_method_names = ["patch", "options"]


class ProbarFuente(generics.GenericAPIView):
    permission_classes = (IsAdminUser,)
    queryset = FuenteListado.objects.select_related("medio")

    def post(self, request, *args, **kwargs):
        fuente = self.get_object()
        try:
            notas, encontradas = leer_pagina(Descargador(), fuente)
        except (OSError, ValueError, requests.RequestException) as error:
            codigo = error.codigo if isinstance(error, ErrorArticulo) else "error_lectura"
            return Response({"estado": codigo}, status=422)
        existentes = set(Articulo.objects.filter(url__in=[url for url, _ in notas])
                         .values_list("url", flat=True))
        return Response({
            "urls_encontradas": encontradas, "urls_coincidentes": len(notas),
            "urls_nuevas": sum(url not in existentes for url, _ in notas),
            "ejemplos": [url for url, _ in notas[:5]],
        })


class BusquedaSerializer(serializers.ModelSerializer):
    consulta = serializers.CharField(source="consulta.texto", default=None)
    termino = serializers.CharField(source="consulta.termino", default=None)
    medio = serializers.CharField(source="consulta.medio.nombre", default=None)

    class Meta:
        model = RegistroBusqueda
        fields = ("fecha", "consulta", "termino", "medio", "tbs", "pagina", "resultados",
                  "nuevos", "estado_http", "resueltas", "no_resueltas", "fuera_de_medio")


class Busquedas(generics.ListAPIView):
    permission_classes = (IsAdminUser,)
    serializer_class = BusquedaSerializer
    pagination_class = None
    queryset = RegistroBusqueda.objects.select_related("consulta__medio").order_by("-fecha", "-pk")[:100]


class Excel(APIView):
    def get(self, request):
        archivo = TemporaryFile()
        try:
            generar_excel(archivo)
            archivo.seek(0)
        except Exception:
            archivo.close()
            raise
        return FileResponse(archivo, as_attachment=True, filename=nombre_excel())


class EstadoDEIS(APIView):
    def get(self, request):
        ultima = ultima_actualizacion()
        return Response(resumen_actualizacion(ultima) if ultima else None)


class ActualizarDEIS(APIView):
    permission_classes = (IsAdminUser,)

    def post(self, request):
        try:
            return Response(actualizar_deis())
        except CommandError as error:
            return Response({"detail": str(error)}, status=503)
