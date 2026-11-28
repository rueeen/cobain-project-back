from collections.abc import Mapping
from tempfile import TemporaryFile

from django.core.management.base import CommandError
from django.db.models import Count
from django.http import FileResponse
from django.utils import timezone
from rest_framework import generics, serializers
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from .estadisticas import estadisticas
from .excel import generar_excel, nombre_excel
from .models import (
    SECTORES, SEXOS, TRAMOS, AliasCategoria, Articulo, BusquedaSerper,
    Caso, DatoOficialDEIS, EjecucionPipeline, Medio, resolver_alias,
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
                  "estado", "es_relevante", "tipo_nota", "cumple_pautas_oms", "incluye_linea_ayuda")


class MedioSerializer(serializers.ModelSerializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and isinstance(data.get("dominio"), str):
            data = data.copy()
            data["dominio"] = data["dominio"].strip().lower()
        return super().to_internal_value(data)

    class Meta:
        model = Medio
        fields = ("id", "nombre", "dominio", "activo")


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
        return Articulo.objects.filter(**filtros(FiltroArticulos, self.request)).select_related(
            "medio"
        ).order_by("-fecha_publicacion", "pk")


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
            "articulos_descartados": Articulo.objects.filter(estado=Articulo.Estado.DESCARTADO).count(),
            "ultimo_pipeline": EjecucionPipeline.objects.order_by("-inicio", "-pk").values().first(),
            "consultas_serper_mes": BusquedaSerper.objects.filter(fecha__gte=inicio).count(),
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


class Pipeline(APIView):
    permission_classes = (IsAdminUser,)

    def post(self, request):
        try:
            return Response(ejecutar_pipeline(limite=2, limite_articulos=10))
        except CommandError as error:
            return Response({"detail": str(error)}, status=503)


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
