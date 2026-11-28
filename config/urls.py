from django.contrib import admin
from django.urls import path
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from observatorio import api
from observatorio.tokens import TokenObservatorioSerializer

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/token/", TokenObtainPairView.as_view(serializer_class=TokenObservatorioSerializer), name="token"),
    path("api/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("api/resumen/", api.Resumen.as_view(), name="resumen"),
    path("api/estadisticas/", api.Estadisticas.as_view(), name="estadisticas"),
    path("api/casos/", api.Casos.as_view(), name="casos"),
    path("api/articulos/", api.Articulos.as_view(), name="articulos"),
    path("api/medios/", api.Medios.as_view(), name="medios"),
    path("api/medios/<int:pk>/", api.MedioDetalle.as_view(), name="medio_detalle"),
    path("api/deis/estado/", api.EstadoDEIS.as_view(), name="deis_estado"),
    path("api/deis/actualizar/", api.ActualizarDEIS.as_view(), name="deis_actualizar"),
    path("api/fuentes/", api.Fuentes.as_view(), name="fuentes"),
    path("api/fuentes/<int:pk>/", api.FuenteDetalle.as_view(), name="fuente_detalle"),
    path("api/fuentes/<int:pk>/probar/", api.ProbarFuente.as_view(), name="probar_fuente"),
    path("api/busquedas/", api.Busquedas.as_view(), name="busquedas"),
    path("api/pipeline/ejecutar/", api.Pipeline.as_view(), name="ejecutar_pipeline"),
    path("api/exportar/excel/", api.Excel.as_view(), name="exportar_excel"),
]
