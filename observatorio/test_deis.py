import json
from contextlib import nullcontext
from datetime import date
from io import BytesIO, StringIO
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .actualizacion_deis import actualizar_deis, buscar_url
from .deis import leer_deis
from .models import ActualizacionDEIS, DatoOficialDEIS, FuenteListado
from .pipeline import ejecutar_pipeline


URL = ("https://repositoriodeis.minsal.cl/DatosAbiertos/VITALES/"
       "DEFUNCIONES_FUENTE_DEIS_2024_2026_24112026.zip")


def preparar_zip(texto):
    archivo = BytesIO()
    with ZipFile(archivo, "w") as comprimido:
        comprimido.writestr("nota.txt", b"Nota")
        comprimido.writestr("defunciones.csv", texto.encode("latin-1"))
    return archivo.getvalue()


CSV = (
    "AÑO;CODIGO_COMUNA_RESIDENCIA;GLOSA_SEXO;EDAD;TIPO_EDAD;CODIGO_SUBCATEGORIA_DIAG1;NOMBRE_PRIVADO\n"
    "2025;15101;Hombre;30;1;X61.0;NO EXPORTAR\n"
    "2025;5101;Mujer;57;1;X61.0;NO EXPORTAR\n"
    "2026;015101;Mujer;17;1;X62;NO EXPORTAR\n"
    "2026;15101;Mujer;17;1;A01;NO EXPORTAR\n"
)


def respuesta(estado, contenido=b"", tipo="application/zip"):
    return nullcontext(SimpleNamespace(
        status_code=estado, headers={"Content-Type": tipo},
        iter_content=lambda _: iter((contenido,)),
    ))


class ActualizacionDEISTest(TestCase):
    @patch("observatorio.actualizacion_deis.time.sleep")
    @patch("observatorio.actualizacion_deis.timezone.localdate", return_value=date(2026, 11, 27))
    @patch("observatorio.actualizacion_deis.requests.Session.head")
    def test_descubre_ultimo_zip_en_cuarta_fecha(self, head, hoy, pausa):
        head.side_effect = [respuesta(404), respuesta(404), respuesta(404), respuesta(200)]
        from requests import Session

        with Session() as sesion:
            self.assertEqual(buscar_url(sesion, 21), (URL, date(2026, 11, 24)))
        self.assertEqual(head.call_count, 4)
        self.assertEqual(pausa.call_count, 3)
        self.assertTrue(head.call_args.args[0].endswith("_24112026.zip"))

    @patch("observatorio.actualizacion_deis.requests.Session.get")
    def test_importa_alias_latinos_y_no_descarga_dos_veces(self, get):
        get.side_effect = lambda *args, **kwargs: respuesta(200, preparar_zip(CSV))
        primero = actualizar_deis(url=URL)
        segundo = actualizar_deis(url=URL)
        self.assertEqual(primero["anios"], [2025, 2026])
        self.assertEqual(primero["filas_leidas"], 4)
        self.assertEqual(primero["defunciones_incluidas"], 2)
        self.assertTrue(primero["preliminar"])
        self.assertEqual(primero["fecha_publicacion"], "2026-11-24")
        self.assertEqual(segundo["estado"], "sin_cambios")
        self.assertEqual(ActualizacionDEIS.objects.count(), 1)
        self.assertEqual(list(DatoOficialDEIS.objects.order_by("anio").values_list(
            "sexo", "grupo_cie10", "preliminar",
        )), [("M", "X61", True), ("F", "X62", True)])
        get.assert_called_once()
        self.assertEqual(get.call_args.kwargs["timeout"], 60)
        self.assertTrue(get.call_args.kwargs["stream"])

    def test_error_lista_columnas_encontradas(self):
        entrada = BytesIO(preparar_zip("AÑO;COLUMNA_DESCONOCIDA\n2026;1\n"))
        with self.assertRaisesRegex(CommandError, "Columnas encontradas: AÑO, COLUMNA_DESCONOCIDA"):
            leer_deis(entrada, "datos.zip", exigir_zip=True)

    @patch("observatorio.actualizacion_deis.requests.Session.get")
    def test_solo_columnas_no_escribe_y_omita_campos_no_mapeados(self, get):
        get.return_value = respuesta(200, preparar_zip(CSV))
        salida = StringIO()
        call_command("actualizar_deis", "--url", URL, "--solo-columnas", stdout=salida)
        datos = json.loads(salida.getvalue())
        self.assertEqual((datos["archivo"], datos["encoding"], datos["delimitador"]),
                         ("defunciones.csv", "latin-1", ";"))
        self.assertEqual(len(datos["filas"]), 3)
        self.assertNotIn("NO EXPORTAR", salida.getvalue())
        self.assertFalse(DatoOficialDEIS.objects.exists())
        self.assertFalse(ActualizacionDEIS.objects.exists())

    @override_settings(DEIS_ACTUALIZAR_EN_PIPELINE=True, SERPER_ACTIVO=False)
    @patch("observatorio.pipeline.actualizar_deis")
    def test_pipeline_respeta_semana_desde_ultimo_exito(self, actualizar):
        FuenteListado.objects.update(activa=False)
        ActualizacionDEIS.objects.create(url=URL, estado="ok")
        ejecutar_pipeline()
        actualizar.assert_not_called()

    @patch("observatorio.api.actualizar_deis", return_value={"estado": "ok"})
    def test_endpoints_y_permisos(self, actualizar):
        ActualizacionDEIS.objects.create(url=URL, estado="ok", anios=[2024, 2026], defunciones_incluidas=7)
        api = APIClient()
        self.assertEqual(api.get("/api/deis/estado/").status_code, 401)
        api.force_authenticate(user=get_user_model().objects.create_user(username="lector"))
        datos = api.get("/api/deis/estado/").json()
        self.assertTrue(datos["preliminar"])
        self.assertEqual(datos["defunciones_incluidas"], 7)
        self.assertEqual(api.post("/api/deis/actualizar/").status_code, 403)
        api.force_authenticate(user=get_user_model().objects.create_user(username="operador", is_staff=True))
        self.assertEqual(api.post("/api/deis/actualizar/").status_code, 200)
        actualizar.assert_called_once()

    @patch("observatorio.actualizacion_deis.requests.Session.get")
    def test_importa_cuatro_defunciones_de_arica_con_variantes_cie10(self, get):
        csv = (
            "AÑO;COMUNA;SEXO;EDAD;TIPO_EDAD;DIAG1\n"
            "2026;15101;1;30;1;X700\n"
            "2026;15101;1;30;1;X68X\n"
            "2026;15101;1;30;1;X80X\n"
            "2026;15101;1;30;1;X80.X\n"
            "2026;13101;1;30;1;X70\n"
            "2026;15101;1;30;1;I219\n"
        )
        get.return_value = respuesta(200, preparar_zip(csv))
        resumen = actualizar_deis(url=URL)
        self.assertEqual(resumen["defunciones_incluidas"], 4)
        self.assertEqual(resumen["causa_x_no_reconocida"], 0)
        self.assertEqual(list(DatoOficialDEIS.objects.order_by("grupo_cie10").values_list(
            "grupo_cie10", "cantidad",
        )), [("X68", 1), ("X70", 1), ("X80", 2)])

    @patch("observatorio.actualizacion_deis.requests.Session.get")
    def test_prefiere_categoria_y_registra_solo_x_de_arica_no_reconocidas(self, get):
        csv = (
            "AÑO;COMUNA;SEXO;EDAD;TIPO_EDAD;CODIGO_CATEGORIA_DIAG1;CODIGO_SUBCATEGORIA_DIAG1\n"
            "2026;15101;1;30;1;x 80-;X70\n"
            "2026;13101;1;30;1;X99;X70\n"
        ) + "".join(f"2026;15101;1;30;1;X9{n};X70\n" for n in range(6))
        get.return_value = respuesta(200, preparar_zip(csv))
        salida = StringIO()
        call_command("actualizar_deis", "--url", URL, stdout=salida)
        resumen = json.loads(salida.getvalue())
        self.assertEqual(DatoOficialDEIS.objects.get().grupo_cie10, "X80")
        self.assertEqual(resumen["causa_x_no_reconocida"], 6)
        self.assertEqual(resumen["ejemplos_causa_x_no_reconocida"], ["X90", "X91", "X92", "X93", "X94"])
        self.assertEqual(ActualizacionDEIS.objects.get().causa_x_no_reconocida, 6)
