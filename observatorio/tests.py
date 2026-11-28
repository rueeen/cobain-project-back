from datetime import date, timedelta
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from .deduplicacion import deduplicar
from .fuentes import Descargador, huella, url_publicable
from .models import (
    AliasCategoria, Articulo, BusquedaSerper, Caso, DatoOficialDEIS, Medio, tramo_etario,
)


class ModelosTest(TestCase):
    def test_tramos_en_limites(self):
        esperados = {
            None: "Sin dato", 0: "0-14", 14: "0-14", 15: "15-19", 19: "15-19",
            20: "20-24", 24: "20-24", 25: "25-29", 29: "25-29", 30: "30-44",
            44: "30-44", 45: "45-59", 59: "45-59", 60: "60+", 99: "60+",
        }
        for edad, tramo in esperados.items():
            with self.subTest(edad=edad):
                self.assertEqual(tramo_etario(edad), tramo)

    def test_alias_y_codigo(self):
        caso = Caso.objects.create(
            fecha_evento=date(2026, 1, 2), edad=23, grupo_cie10="X69", confianza=0.7
        )
        self.assertEqual(caso.alias_categoria, "Categoría A")
        self.assertEqual(caso.tramo_etario, "20-24")
        self.assertEqual((caso.anio, caso.mes), (2026, 1))
        self.assertRegex(caso.codigo, r"^ARI-2026-\d{4,}$")
        AliasCategoria.objects.filter(alias="Categoría A").update(alias="Categoría Z")
        self.assertEqual(caso.alias_categoria, "Categoría Z")

    def test_deduplicacion_conserva_mejor_y_fusiona_fuentes(self):
        base = date(2026, 1, 7)
        ids = []
        for indice, (dia, edad, confianza) in enumerate(((0, 21, 0.6), (2, 22, 0.9), (5, 21, 0.8))):
            medio = Medio.objects.create(nombre=f"Medio {indice}", dominio=f"medio{indice}.cl")
            articulo = Articulo.objects.create(url=f"https://{medio.dominio}/1", medio=medio)
            caso = Caso.objects.create(
                fecha_evento=base + timedelta(days=dia), edad=edad, confianza=confianza,
                sexo="M", sector="Arica urbano",
            )
            caso.articulos.add(articulo)
            ids.append(caso.pk)
        self.assertEqual(deduplicar(), {"casos_fusionados": 1})
        self.assertEqual(deduplicar(), {"casos_fusionados": 0})
        self.assertFalse(Caso.objects.filter(pk=ids[0]).exists())
        self.assertEqual(Caso.objects.get(pk=ids[1]).articulos.count(), 2)
        self.assertTrue(Caso.objects.filter(pk=ids[2]).exists())


class ApiTest(TestCase):
    def setUp(self):
        get_user_model().objects.create_user(username="lectora", password="clave-prueba-segura")
        self.client = APIClient()

    def autenticar(self):
        respuesta = self.client.post(
            "/api/token/", {"username": "lectora", "password": "clave-prueba-segura"}, format="json"
        )
        self.assertEqual(respuesta.status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {respuesta.data['access']}")

    def test_jwt_y_casos_sin_cie10(self):
        Caso.objects.create(anio=2026, sexo="M", edad=21, grupo_cie10="X69", confianza=0.8)
        self.assertEqual(self.client.get("/api/casos/").status_code, 401)
        self.autenticar()
        respuesta = self.client.get("/api/casos/?anio=2026&tramo=20-24")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(len(respuesta.data), 1)
        self.assertEqual(respuesta.data[0]["alias_categoria"], "Categoría A")
        self.assertNotIn("grupo_cie10", respuesta.data[0])
        self.assertEqual(self.client.get("/api/medios/").status_code, 403)
        self.assertEqual(self.client.post("/api/pipeline/ejecutar/").status_code, 403)

    def test_excel_deis_y_estadisticas(self):
        medio = Medio.objects.create(nombre="Prensa", dominio="medio.cl")
        articulo = Articulo.objects.create(
            url="https://medio.cl/1", medio=medio, estado=Articulo.Estado.ANALIZADO,
            cumple_pautas_oms=True,
        )
        caso = Caso.objects.create(anio=2026, edad=21, grupo_cie10="X69", confianza=0.8)
        caso.articulos.add(articulo)
        with TemporaryDirectory() as carpeta:
            csv = Path(carpeta) / "deis.csv"
            csv.write_text(
                "ANO_DEF;COMUNA_RESIDENCIA;SEXO;EDAD_CANT;EDAD_TIPO;DIAG1\n"
                "2026;15101;1;21;1;X69.0\n2026;15102;1;21;1;X69.0\n"
            )
            for _ in range(2):
                call_command("importar_deis", csv, stdout=StringIO())
        self.assertEqual(DatoOficialDEIS.objects.get().cantidad, 1)
        self.autenticar()
        datos = self.client.get("/api/estadisticas/?anio=2026&tramo=20-24").json()
        self.assertEqual(datos["por_anio"], [{"anio": 2026, "prensa": 1, "deis": 1}])
        self.assertEqual(datos["por_medio"][0]["porcentaje_oms"], 100)
        respuesta = self.client.get("/api/exportar/excel/")
        self.assertEqual(respuesta.status_code, 200)
        with ZipFile(BytesIO(b"".join(respuesta.streaming_content))) as libro:
            archivos = libro.namelist()
            self.assertEqual(sum(r.startswith("xl/charts/chart") for r in archivos), 4)
            self.assertIn(b"TablaCasos", libro.read("xl/tables/table1.xml"))
            self.assertIn(b"TablaDEIS", libro.read("xl/tables/table3.xml"))
            for archivo in archivos:
                if archivo.endswith(".xml"):
                    contenido = libro.read(archivo)
                    self.assertNotIn(b"grupo_cie10", contenido)
                    self.assertNotIn(b"X69", contenido)


class PipelineTest(TestCase):
    @override_settings(SERPER_API_KEY="simulada", ANTHROPIC_API_KEY="simulada")
    @patch("observatorio.analisis.anthropic.Anthropic")
    @patch("observatorio.fuentes.Descargador.extraer")
    @patch("observatorio.busqueda.requests.Session.post")
    def test_pipeline_sin_red_y_sin_texto_persistido(self, post, extraer, anthropic):
        call_command("sembrar_consultas", stdout=StringIO())
        texto = "Texto del artículo para una prueba local."
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"organic": [
            {"link": "https://soychile.cl/arica/nota-1?utm_source=prueba", "title": "Título privado"},
            {"link": "https://soychile.cl/tag/suicidio"},
            {"link": "https://soychile.cl.otro.cl/nota-2"},
        ]}
        extraer.return_value = (texto, date(2026, 1, 2))
        cliente = anthropic.return_value.__enter__.return_value
        cliente.messages.create.return_value = SimpleNamespace(stop_reason="tool_use", content=[
            SimpleNamespace(type="tool_use", name="registrar_analisis", input={
                "es_relevante": True, "ocurre_en_arica": True, "tipo_nota": "caso",
                "cumple_pautas_oms": None, "incluye_linea_ayuda": False,
                "casos": [{
                    "fecha_evento": "2026-01-01", "edad": 24, "sexo": "M", "sector": "Arica urbano",
                    "grupo_cie10": "X69", "confianza": 0.8,
                }],
            }),
        ])
        call_command("pipeline_completo", limite=1, stdout=StringIO())
        articulo = Articulo.objects.get()
        self.assertEqual(articulo.titulo, "Nota sobre un caso")
        self.assertEqual(articulo.estado, Articulo.Estado.ANALIZADO)
        self.assertEqual(articulo.hash_texto, huella(texto))
        self.assertEqual(articulo.url, "https://soychile.cl/arica/nota-1")
        caso = articulo.casos.get()
        self.assertEqual(caso.edad, 24)
        self.assertEqual(caso.grupo_cie10, "X69")
        api = APIClient()
        api.force_authenticate(user=get_user_model().objects.create_user(username="observadora"))
        respuesta = api.get("/api/casos/")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.data[0]["alias_categoria"], "Categoría A")
        self.assertNotIn("grupo_cie10", respuesta.data[0])
        self.assertEqual(BusquedaSerper.objects.count(), 1)
        self.assertNotIn(texto, vars(articulo).values())
        extraer.assert_called_once()
        self.assertEqual(cliente.messages.create.call_args.kwargs["tool_choice"]["type"], "tool")

    @patch.object(Descargador, "obtener")
    def test_robots_denegado_evita_descarga(self, obtener):
        medio = Medio.objects.create(nombre="Medio", dominio="medio.cl")
        articulo = Articulo.objects.create(url="https://medio.cl/1", medio=medio)
        obtener.return_value = (200, b"User-agent: *\nDisallow: /")
        with self.assertRaisesRegex(ValueError, "robots.txt"):
            Descargador().extraer(articulo)
        obtener.assert_called_once_with("https://medio.cl/robots.txt", "medio.cl")


class URLsTest(TestCase):
    def test_admite_urls_editoriales(self):
        urls = (
            "https://www.soychile.cl/arica/policial/2026/11/20/912345/joven-muere-en-arica.html",
            "https://www.estrellaarica.cl/impresa/2026/11/20/full/cuerpo-principal/5/",
            "https://www.biobiochile.cl/noticias/nacional/region-de-arica-y-parinacota/2026/11/20/titulo-de-nota.shtml",
            "https://elmorrocotudo.cl/noticia/sociedad/titulo-de-la-nota",
        )
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(url_publicable(url + "?utm_source=serper#nota")[0], url)
        url, _ = url_publicable("https://elmorrocotudo.cl/?p=345&utm_source=serper#nota")
        self.assertEqual(url, "https://elmorrocotudo.cl/?p=345")

    def test_rechaza_rutas_no_editoriales(self):
        rutas = ("/", "/tag/suicidio", "/tags/arica", "/buscar", "/search", "/categoria/notas", "/autor/juan")
        for ruta in rutas:
            with self.subTest(ruta=ruta), self.assertRaises(ValueError):
                url_publicable(f"https://elmorrocotudo.cl{ruta}")


class DuplicadosTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.articulos = []
        for indice in range(2):
            medio = Medio.objects.create(nombre=f"Medio {indice}", dominio=f"medio{indice}.cl")
            cls.articulos.append(Articulo.objects.create(url=f"https://{medio.dominio}/nota", medio=medio))

    def crear_caso(self, fuente, **datos):
        caso = Caso.objects.create(
            fecha_evento=date(2026, 1, 7), sexo="M",
            **{"confianza": 0.7, **datos},
        )
        caso.articulos.add(self.articulos[fuente])
        return caso

    def test_completa_datos_del_caso_mas_confiable(self):
        mejor = self.crear_caso(0, confianza=0.9)
        self.crear_caso(1, edad=24, sector="Arica urbano", grupo_cie10="X69")
        self.assertEqual(deduplicar()["casos_fusionados"], 1)
        mejor.refresh_from_db()
        self.assertEqual((mejor.edad, mejor.tramo_etario), (24, "20-24"))
        self.assertEqual((mejor.sector, mejor.grupo_cie10), ("Arica urbano", "X69"))
        self.assertEqual(mejor.articulos.count(), 2)

    def test_edades_incompatibles(self):
        self.crear_caso(0, edad=20)
        self.crear_caso(1, edad=22)
        self.assertEqual(deduplicar()["casos_fusionados"], 0)

    def test_sectores_incompatibles(self):
        self.crear_caso(0, sector="Arica urbano")
        self.crear_caso(1, sector="Valle de Azapa")
        self.assertEqual(deduplicar()["casos_fusionados"], 0)

    def test_codigos_incompatibles(self):
        self.crear_caso(0, grupo_cie10="X69")
        self.crear_caso(1, grupo_cie10="X70")
        self.assertEqual(deduplicar()["casos_fusionados"], 0)


class PipelineManualTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_user(
            username="equipo", password="clave-prueba-segura", is_staff=True,
        )

    def test_token_para_staff(self):
        respuesta = self.client.post("/api/token/", {
            "username": "equipo", "password": "clave-prueba-segura",
        })
        self.assertEqual(respuesta.status_code, 200)
        access = AccessToken(respuesta.json()["access"])
        refresh = RefreshToken(respuesta.json()["refresh"])
        self.assertIs(access["is_staff"], True)
        self.assertEqual(access["username"], "equipo")
        self.assertEqual(access["exp"] - access["iat"], 1800)
        self.assertEqual(refresh["exp"] - refresh["iat"], 86400)

    @override_settings(MAX_ARTICULOS_POR_EJECUCION=30, SERPER_API_KEY="simulada")
    @patch("observatorio.pipeline.analizar")
    @patch("observatorio.fuentes.Descargador.extraer", return_value=("Nota", None))
    @patch("observatorio.busqueda.requests.Session.post")
    def test_limita_busquedas_y_comparte_cupo_con_descargas_previas(self, post, extraer, analizar):
        call_command("sembrar_consultas", stdout=StringIO())
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"organic": [
            {"link": f"https://soychile.cl/arica/nota-{i}"} for i in range(12)
        ]}
        medio = Medio.objects.get(dominio="soychile.cl")
        previo = Articulo.objects.create(
            medio=medio, url="https://soychile.cl/arica/otra-nota", estado=Articulo.Estado.DESCARGADO,
        )
        analizar.return_value = {}
        api = APIClient()
        api.force_authenticate(user=self.staff)
        respuesta = api.post("/api/pipeline/ejecutar/")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.data["consultas_serper"], 2)
        self.assertEqual(respuesta.data["descargados"], 9)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(extraer.call_count, 9)
        seleccionados = analizar.call_args.kwargs["ids"]
        self.assertEqual(len(seleccionados), 10)
        self.assertIn(previo.pk, seleccionados)
        self.assertEqual(Articulo.objects.filter(estado=Articulo.Estado.PENDIENTE).count(), 3)
