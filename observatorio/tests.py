from datetime import UTC, date, datetime, timedelta
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import requests

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from .articulos import ErrorArticulo, reintentar_errores
from .busqueda import buscar, construir_tbs
from .deduplicacion import deduplicar
from .fuentes import Descargador, descargar, huella, normalizar_url, url_publicable
from .lectores import leer_pagina
from .models import (
    AliasCategoria, Articulo, Caso, ConsultaBusqueda, DatoOficialDEIS, FuenteListado, Medio,
    RegistroBusqueda, tramo_etario,
)
from .pipeline import ejecutar_pipeline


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
        self.assertEqual(datos["por_anio"], [{"anio": 2026, "prensa": 1, "deis": 1, "deis_preliminar": False}])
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


@override_settings(DEIS_ACTUALIZAR_EN_PIPELINE=False)
class PipelineTest(TestCase):
    def setUp(self):
        FuenteListado.objects.update(activa=False)

    @override_settings(SERPER_ACTIVO=True, SERPER_API_KEY="simulada", ANTHROPIC_API_KEY="simulada")
    @patch("observatorio.analisis.anthropic.Anthropic")
    @patch("observatorio.fuentes.Descargador.extraer")
    @patch("observatorio.busqueda.requests.Session.post")
    def test_pipeline_sin_red_y_sin_texto_persistido(self, post, extraer, anthropic):
        call_command("sembrar_consultas", stdout=StringIO())
        ConsultaBusqueda.objects.exclude(medio__dominio="soychile.cl").update(activa=False)
        texto = "Texto del artículo: se quitó la vida."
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
        otro_medio = Medio.objects.get(dominio="biobiochile.cl")
        otro = Articulo.objects.create(medio=otro_medio, url="https://biobiochile.cl/nota")
        call_command("pipeline_completo", limite=1, stdout=StringIO())
        otro.refresh_from_db()
        articulo = Articulo.objects.get(medio__dominio="soychile.cl")
        self.assertEqual(articulo.estado, Articulo.Estado.DUPLICADO)
        self.assertEqual(articulo.duplicado_de, otro)
        self.assertEqual(articulo.titulo, "Nota sobre un caso")
        self.assertEqual(otro.estado, Articulo.Estado.ANALIZADO)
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
        self.assertEqual(RegistroBusqueda.objects.count(), 1)
        self.assertNotIn(texto, vars(articulo).values())
        self.assertEqual(extraer.call_count, 2)
        self.assertEqual(caso.articulos.count(), 2)
        self.assertEqual(respuesta.data[0]["n_fuentes"], 2)
        cliente.messages.create.assert_called_once()
        self.assertEqual(cliente.messages.create.call_args.kwargs["tool_choice"]["type"], "tool")

    @patch.object(Descargador, "obtener")
    def test_robots_denegado_evita_descarga(self, obtener):
        medio = Medio.objects.create(nombre="Medio", dominio="medio.cl")
        articulo = Articulo.objects.create(url="https://medio.cl/1", medio=medio)
        obtener.return_value = (200, b"User-agent: *\nDisallow: /")
        with self.assertRaisesRegex(ErrorArticulo, "^robots$"):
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
                self.assertEqual(url_publicable(url + "?utm_source=serper#nota")[0], url.replace("://www.", "://").rstrip("/"))
        url, _ = url_publicable("https://elmorrocotudo.cl/?p=345&utm_source=serper#nota")
        self.assertEqual(url, "https://elmorrocotudo.cl?p=345")

    def test_normaliza_variantes_amp(self):
        principal = "https://soychile.cl/arica/2026/11/20/912345/nota.html"
        for variante in (
            "http://www.soychile.cl/arica/2026/11/20/912345/nota.html/amp/",
            principal + ".amp", principal + "?outputType=amp", principal,
        ):
            with self.subTest(variante=variante):
                self.assertEqual(normalizar_url(variante), principal)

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


@override_settings(DEIS_ACTUALIZAR_EN_PIPELINE=False)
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

    @override_settings(MAX_ARTICULOS_POR_EJECUCION=30, SERPER_ACTIVO=True, SERPER_API_KEY="simulada")
    @patch("observatorio.pipeline.analizar")
    @patch("observatorio.fuentes.Descargador.extraer", return_value=("Nota sobre prevención del suicidio", None))
    @patch("observatorio.busqueda.requests.Session.post")
    def test_limita_busquedas_y_comparte_cupo_con_descargas_previas(self, post, extraer, analizar):
        FuenteListado.objects.update(activa=False)
        call_command("sembrar_consultas", stdout=StringIO())
        ConsultaBusqueda.objects.exclude(medio__dominio="soychile.cl").update(activa=False)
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


class BusquedaTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.medio = Medio.objects.create(nombre="Arica", dominio="medio.cl", ruta="/arica")
        cls.consulta = ConsultaBusqueda.objects.create(texto="Consulta de prueba", medio=cls.medio)

    def test_tbs(self):
        for periodo in "dwmy":
            self.assertEqual(construir_tbs(periodo), f"qdr:{periodo}")
        desde, hasta = date(2026, 1, 2), date(2026, 3, 4)
        self.assertEqual(construir_tbs(desde=desde, hasta=hasta), "cdr:1,cd_min:01/02/2026,cd_max:03/04/2026")
        for datos in ({"desde": desde}, {"desde": hasta, "hasta": desde},
                      {"periodo": "w", "desde": desde, "hasta": hasta}):
            with self.subTest(datos=datos), self.assertRaises(ValueError):
                construir_tbs(**datos)

    @override_settings(SERPER_API_KEY="simulada")
    @patch("observatorio.busqueda.requests.Session.post")
    def test_pagina_siguiente_solo_con_resultados_nuevos(self, post):
        enlaces = [
            {"link": f"https://www.medio.cl/arica/nota-{i}"} for i in range(9)
        ] + [{"link": "https://medio.cl/arica-otra/nota"}]
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"organic": enlaces}
        salida = buscar(periodo="w", max_paginas=3)
        self.assertEqual(salida["consultas_serper"], 2)
        self.assertEqual(salida["articulos_nuevos"], 9)
        self.assertEqual([c.kwargs["json"]["page"] for c in post.call_args_list], [1, 2])
        self.assertEqual(post.call_args.kwargs["json"]["tbs"], "qdr:w")
        self.assertEqual(buscar(periodo="w")["consultas_serper"], 1)

    @override_settings(SERPER_API_KEY="simulada")
    @patch("observatorio.busqueda.requests.Session.post")
    def test_reanuda_rango_fijo_desde_la_pagina_pendiente(self, post):
        desde, hasta = date(2026, 1, 1), date(2026, 3, 31)
        tbs = construir_tbs(desde=desde, hasta=hasta)
        RegistroBusqueda.objects.create(consulta=self.consulta, tbs=tbs, estado_http=200, resultados=10, nuevos=1)
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"organic": []}
        salida = buscar(desde=desde, hasta=hasta, max_paginas=3)
        self.assertEqual((salida["consultas_serper"], salida["consultas_omitidas"]), (1, 1))
        self.assertEqual(post.call_args.kwargs["json"]["page"], 2)
        post.reset_mock()
        salida = buscar(desde=desde, hasta=hasta, max_paginas=3)
        self.assertEqual((salida["consultas_serper"], salida["consultas_omitidas"]), (0, 2))
        post.assert_not_called()

    @patch("observatorio.busqueda.requests.Session.post")
    @override_settings(SERPER_ACTIVO=True)
    def test_estimacion_historica_no_llama_serper(self, post):
        RegistroBusqueda.objects.create(
            consulta=self.consulta, estado_http=200,
            tbs=construir_tbs(desde=date(2026, 1, 1), hasta=date(2026, 3, 31)),
        )
        salida = StringIO()
        call_command("carga_historica", "--desde", "2026-01-01", "--hasta", "2026-06-30",
                     "--tramo", "trimestral", "--max-paginas", "2", stdout=salida)
        self.assertIn("2 rangos × 1 consultas × 2 páginas = 4", salida.getvalue())
        self.assertIn("Registradas: 1", salida.getvalue())
        post.assert_not_called()

    def test_siembra_idempotente_reemplaza_consulta_antigua(self):
        self.consulta.delete()
        self.medio.delete()
        medio = Medio.objects.get(dominio="soychile.cl")
        medio.nombre = "Nombre propio"
        medio.save(update_fields=["nombre"])
        antigua = ConsultaBusqueda.objects.create(
            texto="(suicidio OR autoeliminación) Arica site:soychile.cl/arica", medio=medio,
        )
        anterior_simple = ConsultaBusqueda.objects.create(
            texto="suicidio Arica site:biobiochile.cl", activa=False,
        )
        for _ in range(2):
            call_command("sembrar_consultas", stdout=StringIO())
        antigua.refresh_from_db()
        anterior_simple.refresh_from_db()
        self.assertFalse(antigua.activa)
        self.assertTrue(anterior_simple.activa)
        self.assertEqual(anterior_simple.termino, "suicidio")
        activas = ConsultaBusqueda.objects.filter(activa=True)
        self.assertEqual(activas.count(), 60)
        self.assertFalse(activas.filter(texto__contains=" OR ").exists())
        consulta = activas.get(termino="se quitó la vida", medio=medio)
        self.assertEqual(consulta.texto, '"se quitó la vida" Arica site:soychile.cl/arica')
        self.assertEqual(consulta.medio.nombre, "Nombre propio")


class ReintentosTest(TestCase):
    @patch("observatorio.articulos.timezone.now")
    @patch.object(Descargador, "extraer")
    def test_reintenta_temporales_y_no_reintenta_permanentes(self, extraer, ahora):
        ahora.return_value = datetime(2026, 1, 1, tzinfo=UTC)
        medio = Medio.objects.create(nombre="Medio", dominio="medio.cl")
        temporal = Articulo.objects.create(medio=medio, url="https://medio.cl/temporal")
        permanente = Articulo.objects.create(medio=medio, url="https://medio.cl/permanente")
        extraer.side_effect = [requests.Timeout(), ErrorArticulo("robots"), requests.Timeout(),
                               requests.Timeout(), requests.Timeout()]
        descargar(Descargador())
        permanente.refresh_from_db()
        self.assertIsNone(permanente.proximo_intento)
        self.assertEqual(permanente.ultimo_error, "robots")
        for intentos, horas in enumerate((1, 6, 24)):
            temporal.refresh_from_db()
            self.assertEqual(temporal.ultimo_error, "timeout")
            self.assertEqual(temporal.proximo_intento - ahora.return_value, timedelta(hours=horas))
            self.assertEqual(reintentar_errores(), 0)
            ahora.return_value += timedelta(hours=horas)
            self.assertEqual(reintentar_errores(), 1)
            temporal.refresh_from_db()
            self.assertEqual(temporal.intentos, intentos + 1)
            descargar(Descargador())
        temporal.refresh_from_db()
        self.assertIsNone(temporal.proximo_intento)
        self.assertEqual(temporal.estado, Articulo.Estado.ERROR)


class PipelineFechasTest(TestCase):
    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(user=get_user_model().objects.create_user(username="staff", is_staff=True))

    @patch("observatorio.api.ejecutar_pipeline")
    def test_valida_body_y_respeta_limites(self, pipeline):
        ruta = "/api/pipeline/ejecutar/"
        for datos in (
            {"periodo": "y", "desde": "2024-01-01", "hasta": "2024-06-01"},
            {"desde": "2024-01-01"}, {"desde": "2024-01-02", "hasta": "2024-01-01"},
            {"desde": "2024-01-01", "hasta": "2025-01-01"}, {"periodo": "x"},
            {"desde": "2024-01-01", "hasta": "9999-01-01"},
        ):
            with self.subTest(datos=datos):
                self.assertEqual(self.api.post(ruta, datos, format="json").status_code, 400)
        pipeline.assert_not_called()
        pipeline.return_value = {"consultas_omitidas": 1, "duplicados": 2}
        self.assertEqual(self.api.post(ruta, {"periodo": "m"}, format="json").status_code, 200)
        pipeline.assert_called_once_with(limite=2, limite_articulos=10, periodo="m")

    def test_registro_de_busquedas_staff(self):
        medio = Medio.objects.create(nombre="Arica", dominio="medio.cl")
        consulta = ConsultaBusqueda.objects.create(texto="Consulta", medio=medio)
        RegistroBusqueda.objects.create()
        RegistroBusqueda.objects.create(consulta=consulta, tbs="qdr:w", estado_http=200)
        respuesta = self.api.get("/api/busquedas/")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.data[0]["medio"], "Arica")
        self.assertEqual(respuesta.data[0]["consulta"], "Consulta")
        self.assertIsNone(respuesta.data[1]["consulta"])
        self.api.force_authenticate(user=get_user_model().objects.create_user(username="lectora"))
        self.assertEqual(self.api.get("/api/busquedas/").status_code, 403)


@override_settings(SERPER_ACTIVO=True, SERPER_API_KEY="simulada", FRECUENCIA_BUSQUEDA_DIAS=7)
@override_settings(DEIS_ACTUALIZAR_EN_PIPELINE=False)
class RotacionTest(TestCase):
    def setUp(self):
        FuenteListado.objects.update(activa=False)

    @patch("observatorio.busqueda.requests.Session.post")
    def test_solo_ejecuta_consultas_vencidas_segun_exitos(self, post):
        ahora = datetime(2026, 11, 28, 16, tzinfo=UTC)
        reciente = ConsultaBusqueda.objects.create(texto="Reciente")
        vencida = ConsultaBusqueda.objects.create(texto="Vencida")
        nueva = ConsultaBusqueda.objects.create(texto="Nueva")
        for consulta, dias, estado in ((reciente, 6, 200), (vencida, 7, 200), (vencida, 1, 503)):
            registro = RegistroBusqueda.objects.create(consulta=consulta, estado_http=estado)
            RegistroBusqueda.objects.filter(pk=registro.pk).update(fecha=ahora - timedelta(days=dias))
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"organic": []}
        with patch("django.utils.timezone.now", return_value=ahora):
            salida = StringIO()
            call_command("pipeline_completo", stdout=salida)
            self.assertIn('"consultas_pendientes_hoy": 2', salida.getvalue())
            filtros = {c.kwargs["json"]["q"]: c.kwargs["json"]["tbs"] for c in post.call_args_list}
            self.assertEqual(filtros, {
                nueva.texto: "cdr:1,cd_min:10/29/2026,cd_max:11/28/2026",
                vencida.texto: "cdr:1,cd_min:11/19/2026,cd_max:11/28/2026",
            })
            post.reset_mock()
            salida = StringIO()
            call_command("pipeline_completo", stdout=salida)
            self.assertIn('"consultas_pendientes_hoy": 0', salida.getvalue())
            self.assertIn('"estado": "completado"', salida.getvalue())
            self.assertIn("No hay consultas programadas para hoy.", salida.getvalue())
            post.assert_not_called()

    def test_avisa_y_registra_estado_sin_consultas(self):
        from .models import EjecucionPipeline

        for comando in ("buscar_noticias", "pipeline_completo"):
            salida = StringIO()
            call_command(comando, stdout=salida)
            self.assertIn("No hay consultas activas. Ejecuta: python manage.py sembrar_consultas",
                          salida.getvalue())
        self.assertEqual(EjecucionPipeline.objects.get().estado, "sin_consultas")


@override_settings(SERPER_API_KEY="simulada")
class RedireccionesTest(TestCase):
    @patch("observatorio.busqueda.requests.Session.get")
    @patch("observatorio.busqueda.requests.Session.post")
    def test_omite_destinos_codificados_sin_contactar_google(self, post, get):
        medio = Medio.objects.create(nombre="Medio", dominio="medio.cl", ruta="/arica")
        consulta = ConsultaBusqueda.objects.create(texto="Consulta", medio=medio, termino="suicidio")
        enlaces = (
            "https://www.google.com/goto?url=CAESuno",
            "https://google.com/url?q=https%3A%2F%2Fmedio.cl%2Farica%2Fdirecto",
            "https://google.com/url?url=https%3A%2F%2Fotro.cl%2Fnota",
            "https://medio.cl/tag/etiqueta",
        )
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"organic": [{"link": url} for url in enlaces]}
        resumen = buscar()
        self.assertEqual(resumen["articulos_nuevos"], 1)
        self.assertEqual(resumen["urls_redireccion_resueltas"], 1)
        self.assertEqual(resumen["urls_no_resueltas"], 1)
        self.assertEqual(resumen["urls_fuera_de_medio"], 1)
        self.assertEqual(resumen["urls_invalidas"], 1)
        get.assert_not_called()
        self.assertEqual(Articulo.objects.get().url, "https://medio.cl/arica/directo")
        registro = RegistroBusqueda.objects.get(consulta=consulta)
        self.assertEqual((registro.resueltas, registro.no_resueltas, registro.fuera_de_medio), (1, 1, 1))


class CostoHistoricoTest(TestCase):
    @override_settings(SERPER_ACTIVO=True, SERPER_USD_POR_1000="2.00")
    @patch("observatorio.busqueda.requests.Session.post")
    def test_estima_solo_medio_y_termino_seleccionados(self, post):
        call_command("sembrar_consultas", stdout=StringIO())
        salida = StringIO()
        call_command("carga_historica", "--desde", "2025-01-01", "--hasta", "2025-12-31",
                     "--medios", "biobiochile.cl", "--terminos", "suicidio", stdout=salida)
        self.assertIn("1 rangos × 1 consultas × 3 páginas = 3", salida.getvalue())
        self.assertIn("USD 0.006", salida.getvalue())
        post.assert_not_called()


@override_settings(SERPER_ACTIVO=False, ANTHROPIC_API_KEY="simulada")
@override_settings(DEIS_ACTUALIZAR_EN_PIPELINE=False)
class FuentesDirectasTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        FuenteListado.objects.update(activa=False)
        cls.medio = Medio.objects.create(nombre="Medio local", dominio="medio.cl")
        cls.fuente = FuenteListado.objects.create(
            medio=cls.medio, tipo="html", url_listado="https://medio.cl/region",
            patron_paginacion="https://medio.cl/region/p/{n}",
            patron_articulo=r"^https://medio\.cl/nota/",
        )

    @patch.object(Descargador, "leer")
    def test_html_soychile_filtra_otras_regiones(self, leer):
        fuente = FuenteListado.objects.get(medio__dominio="soychile.cl")
        leer.return_value = (200, b"""
            <a href="/arica/policial/2026/11/20/912345/nota.html">Arica</a>
            <a href="/iquique/policial/2026/11/20/912345/nota.html">Iquique</a>
            <a href="https://otro.cl/arica/policial/2026/11/20/912345/nota.html">Otro sitio</a>
        """, fuente.url_listado)
        notas, total = leer_pagina(Descargador(), fuente)
        self.assertEqual(total, 3)
        self.assertEqual(notas, [("https://soychile.cl/arica/policial/2026/11/20/912345/nota.html",
                                  date(2026, 11, 20))])

    @patch.object(Descargador, "leer")
    def test_wordpress_api_y_fallback_html(self, leer):
        fuente = FuenteListado.objects.get(medio__dominio="radiopuertanorte.cl")
        leer.return_value = (200, b'[{"link":"https://radiopuertanorte.cl/2025/05/01/nota",'
                            b'"date":"2025-05-01T10:20:30"}]', fuente.url_listado)
        notas, _ = leer_pagina(Descargador(), fuente, 2, desde=date(2025, 1, 1), hasta=date(2025, 12, 31))
        self.assertEqual(notas[0][1], date(2025, 5, 1))
        api = leer.call_args.args[0]
        self.assertIn("/wp-json/wp/v2/posts?per_page=50&page=2", api)
        self.assertIn("after=2025-01-01", api)
        leer.reset_mock(return_value=True)
        leer.side_effect = [
            (404, b"", api),
            (200, b'<a href="/2025/04/30/otra">Nota</a>', fuente.url_listado + "/page/2/"),
        ]
        notas, _ = leer_pagina(Descargador(), fuente, 2)
        self.assertEqual(notas, [("https://radiopuertanorte.cl/2025/04/30/otra", date(2025, 4, 30))])
        self.assertEqual(leer.call_args.args[0], "https://radiopuertanorte.cl/page/2/")

    @patch.object(Descargador, "leer")
    def test_rss_usa_pubdate(self, leer):
        self.fuente.tipo = "rss"
        leer.return_value = (200, b"""<rss><channel><item>
          <link>https://medio.cl/nota/rss</link><pubDate>Tue, 25 Nov 2025 01:14:00 GMT</pubDate>
          </item></channel></rss>""", self.fuente.url_listado)
        self.assertEqual(leer_pagina(Descargador(), self.fuente)[0], [
            ("https://medio.cl/nota/rss", date(2025, 11, 25)),
        ])

    @patch("observatorio.busqueda.requests.Session.post")
    @patch("observatorio.analisis.anthropic.Anthropic")
    @patch.object(Descargador, "extraer")
    @patch.object(Descargador, "leer")
    def test_diario_detiene_paginacion_y_aplica_prefiltro_sin_serper(self, leer, extraer, anthropic, post):
        ConsultaBusqueda.objects.create(texto="Consulta", medio=self.medio)
        leer.side_effect = [
            (200, b'<a href="/nota/deportes">Deportes</a><a href="/nota/tema">Tema</a>', self.fuente.url_listado),
            (200, b'<a href="/nota/tema">Repetida</a>', self.fuente.url_listado),
        ]
        extraer.side_effect = [("Ganó el equipo local.", None), ("La nota dice que se quitó la vida.", None)]
        cliente = anthropic.return_value.__enter__.return_value
        cliente.messages.create.return_value = SimpleNamespace(stop_reason="tool_use", content=[
            SimpleNamespace(type="tool_use", name="registrar_analisis", input={
                "es_relevante": True, "ocurre_en_arica": True, "tipo_nota": "otro",
                "cumple_pautas_oms": None, "incluye_linea_ayuda": None, "casos": [],
            }),
        ])
        resumen = ejecutar_pipeline()
        self.assertEqual((resumen["paginas_leidas"], resumen["urls_nuevas_listados"]), (2, 2))
        self.assertEqual(resumen["sin_coincidencia"], 1)
        self.assertEqual(Articulo.objects.get(url__endswith="/deportes").estado, "sin_coincidencia")
        self.assertEqual(Articulo.objects.get(url__endswith="/tema").estado, "analizado")
        cliente.messages.create.assert_called_once()
        post.assert_not_called()

    @patch.object(Descargador, "obtener")
    def test_robots_impide_leer_y_actualiza_estado_fuente(self, obtener):
        obtener.return_value = (200, b"User-agent: *\nDisallow: /")
        resumen = ejecutar_pipeline()
        self.fuente.refresh_from_db()
        self.assertEqual(self.fuente.ultimo_estado, "robots")
        self.assertEqual(self.fuente.ultimo_error_detalle, "p1: robots")
        self.assertEqual(resumen["errores_fuente"], 1)
        obtener.assert_called_once_with("https://medio.cl/robots.txt", self.medio.dominio)
        self.assertFalse(Articulo.objects.exists())

    @patch.object(Descargador, "extraer", return_value=("Nota deportiva.", date(2025, 8, 1)))
    @patch.object(Descargador, "leer")
    def test_historico_reanuda_y_corta_por_fecha(self, leer, extraer):
        leer.side_effect = [
            (200, b'<a href="/nota/sin-fecha">En rango</a>', self.fuente.url_listado),
            (503, b"", self.fuente.url_listado),
        ]
        filtros = dict(desde=date(2025, 1, 1), hasta=date(2025, 12, 31), historico=True)
        primero = ejecutar_pipeline(**filtros)
        self.assertEqual(primero["urls_nuevas_listados"], 1)
        self.assertEqual(primero["sin_coincidencia"], 1)
        self.assertEqual(primero["errores_fuente"], 1)
        self.fuente.refresh_from_db()
        self.assertEqual(self.fuente.ultimo_error_detalle, "p2: HTTP 503")
        extraer.assert_called_once()
        leer.side_effect = None
        leer.reset_mock()
        leer.return_value = (200, b'<a href="/nota/2024/12/31/anterior">Anterior</a>', self.fuente.url_listado)
        segundo = ejecutar_pipeline(**filtros)
        self.assertEqual(segundo["urls_nuevas_listados"], 0)
        self.assertEqual(segundo["paginas_leidas"], 1)
        leer.assert_called_once_with("https://medio.cl/region/p/2", self.medio)
        self.fuente.refresh_from_db()
        self.assertEqual(self.fuente.avance_historico["2025-01-01:2025-12-31"],
                         {"pagina": 2, "completo": True})

    @patch.object(Descargador, "leer")
    def test_probar_fuente_no_crea_articulos_y_valida_edicion(self, leer):
        leer.return_value = (200, b'<a href="/nota/1">Nota</a>', self.fuente.url_listado)
        api = APIClient()
        api.force_authenticate(user=get_user_model().objects.create_user(username="staff-fuentes", is_staff=True))
        base = f"/api/fuentes/{self.fuente.pk}/"
        respuesta = api.post(base + "probar/")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.data["urls_nuevas"], 1)
        self.assertFalse(Articulo.objects.exists())
        self.assertEqual(api.patch(base, {"patron_articulo": "["}, format="json").status_code, 400)
        self.assertEqual(api.patch(base, {"url_listado": "https://otro.cl/"}, format="json").status_code, 400)
        self.assertEqual(api.patch(base, {"max_paginas_diario": 4}, format="json").status_code, 200)

    def test_sin_fuentes(self):
        FuenteListado.objects.update(activa=False)
        self.assertEqual(ejecutar_pipeline()["estado"], "sin_fuentes")


@override_settings(DEIS_ACTUALIZAR_EN_PIPELINE=False, SERPER_ACTIVO=False)
class FuentesAriquenasTest(TestCase):
    def test_normaliza_parametros_configurados_en_orden(self):
        url = "http://www.chasquis.cl/diario/page.php?id=24457&utm_source=test&p=9&otro=texto"
        self.assertEqual(normalizar_url(url), "https://chasquis.cl/diario/page.php?p=9")
        self.assertEqual(normalizar_url(url, ("p", "id", "otro")),
                         "https://chasquis.cl/diario/page.php?id=24457&p=9")

    @patch.object(Descargador, "leer")
    def test_chasquis_separa_ids_y_elimina_tracking(self, leer):
        fuente = FuenteListado.objects.get(medio__dominio="chasquis.cl", tipo="html")
        leer.return_value = (200, b"""
            <a href="/diario/page.php?id=24457&amp;utm_source=test">Una</a>
            <a href="/diario/page.php?id=24458">Otra</a>
            <a href="/diario/page.php?id=seccion">Seccion</a>
            <a href="https://externo.cl/diario/page.php?id=24459">Otro medio</a>
        """, fuente.url_listado)
        notas, _ = leer_pagina(Descargador(), fuente)
        self.assertEqual(notas, [
            ("https://chasquis.cl/diario/page.php?id=24457", None),
            ("https://chasquis.cl/diario/page.php?id=24458", None),
        ])
        # La descarga usa la URL canónica guardada, incluido el ID.
        articulo = Articulo.objects.create(url=notas[0][0], medio=fuente.medio)
        leer.return_value = (404, b"", articulo.url)
        with self.assertRaises(ErrorArticulo):
            Descargador().extraer(articulo)
        leer.assert_called_with(articulo.url, fuente.medio)

    @patch.object(Descargador, "leer")
    def test_exclusiones_de_wordpress_y_fallback_html(self, leer):
        for dominio in ("aricaldia.cl", "aricahoy.cl"):
            with self.subTest(dominio=dominio):
                fuente = FuenteListado.objects.get(medio__dominio=dominio)
                leer.side_effect = [
                    (404, b"", fuente.url_listado),
                    (200, b"""
                        <a href="/category/arica/">Seccion</a><a href="/page/2/">Pagina</a>
                        <a href="/feed/">Feed</a><a href="/reapertura-cuevas-anzota/">Nota</a>
                    """, fuente.url_listado),
                ]
                notas, _ = leer_pagina(Descargador(), fuente)
                self.assertEqual(notas, [(f"https://{dominio}/reapertura-cuevas-anzota", None)])

    @patch.object(Descargador, "leer")
    @patch.object(Descargador, "extraer")
    def test_historico_secuencial_ignora_404_sueltos_y_corta_en_50(self, extraer, leer):
        FuenteListado.objects.update(activa=False)
        fuente = FuenteListado.objects.get(medio__dominio="chasquis.cl", tipo="id_secuencial")
        fuente.activa = True
        fuente.save(update_fields=["activa"])
        leer.return_value = (200, b'<a href="/diario/page.php?id=100">Nota</a>', "https://www.chasquis.cl/")
        def extraer_nota(articulo):
            if articulo.url.endswith("id=99"):
                return "Nota regional sin coincidencia.", date(2025, 6, 1)
            raise ErrorArticulo("http_4xx", http=404)

        extraer.side_effect = extraer_nota
        opciones = {"historico": True, "desde": date(2025, 1, 1), "hasta": date(2025, 12, 31)}
        resumen = ejecutar_pipeline(**opciones)
        self.assertEqual(extraer.call_count, 52)
        self.assertTrue(extraer.call_args.args[0].url.endswith("id=49"))
        self.assertEqual(resumen["urls_nuevas_listados"], 1)
        self.assertEqual(resumen["errores_fuente"], 0)
        self.assertEqual(Articulo.objects.get().url, "https://chasquis.cl/diario/page.php?id=99")
        self.assertEqual(ejecutar_pipeline(**opciones)["paginas_leidas"], 0)
