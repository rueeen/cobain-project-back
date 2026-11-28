from django.contrib import admin

from .models import (
    ActualizacionDEIS, AliasCategoria, Articulo, RegistroBusqueda, Caso, ConsultaBusqueda,
    DatoOficialDEIS, EjecucionPipeline, FuenteListado, Medio,
)


class SoloSuperusuario(admin.ModelAdmin):
    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


admin.site.register(AliasCategoria, SoloSuperusuario)
admin.site.register(DatoOficialDEIS, SoloSuperusuario)
admin.site.register(ActualizacionDEIS, SoloSuperusuario)


@admin.register(Caso)
class CasoAdmin(admin.ModelAdmin):
    list_display = ("codigo", "anio", "mes", "sexo", "tramo_etario", "sector", "confianza")
    list_filter = ("anio", "sexo", "tramo_etario", "sector")
    readonly_fields = ("codigo", "tramo_etario")
    filter_horizontal = ("articulos",)

    def get_exclude(self, request, obj=None):
        return () if request.user.is_superuser else ("grupo_cie10",)


@admin.register(Articulo)
class ArticuloAdmin(admin.ModelAdmin):
    list_display = ("titulo", "medio", "fecha_publicacion", "estado", "tipo_nota")
    list_filter = ("estado", "medio", "tipo_nota")
    readonly_fields = ("titulo", "url", "hash_texto")

    def has_add_permission(self, request):
        return False


admin.site.register([Medio, ConsultaBusqueda, RegistroBusqueda, EjecucionPipeline])


@admin.register(FuenteListado)
class FuenteListadoAdmin(admin.ModelAdmin):
    list_display = ("url_listado", "medio", "tipo", "activa", "ultima_lectura", "ultimo_estado")
    list_filter = ("activa", "tipo")
    readonly_fields = ("ultima_lectura", "ultimo_estado", "ultimo_error_detalle", "avance_historico")
