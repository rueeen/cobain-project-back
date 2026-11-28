import codecs
import csv
import io
import re
import unicodedata
import zipfile
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import PurePosixPath

from django.core.management.base import CommandError
from django.db import transaction

from .models import CIE10, DatoOficialDEIS, tramo_etario


COLUMNAS = {
    "anio": ("ANO_DEF", "AÑO", "ANO", "ANIO", "AÑO_DEF"),
    "fecha": ("FECHA_DEF", "FECHA_DEFUNCION"),
    "comuna": ("COMUNA_RESIDENCIA", "CODIGO_COMUNA_RESIDENCIA", "COD_COMUNA", "COMUNA"),
    "sexo": ("SEXO", "GLOSA_SEXO", "SEXO_NOMBRE"),
    "edad": ("EDAD_CANT", "EDAD_CANTIDAD", "EDAD"),
    "unidad_edad": ("EDAD_TIPO", "TIPO_EDAD"),
    "causa": ("CODIGO_CATEGORIA_DIAG1", "DIAG1", "CODIGO_SUBCATEGORIA_DIAG1", "CAUSA_BASICA", "COD_CAUSA"),
    "causa_externa": ("CODIGO_CATEGORIA_DIAG2", "CODIGO_SUBCATEGORIA_DIAG2", "DIAG2"),
}
COMUNA = 15101
SEXOS_DEIS = {
    "1": "M", "m": "M", "masculino": "M", "hombre": "M",
    "2": "F", "f": "F", "femenino": "F", "mujer": "F",
}


def normalizar_columna(nombre):
    letras = unicodedata.normalize("NFD", nombre.casefold())
    return "".join(letra for letra in letras if letra.isalnum())


def mapear_columnas(columnas):
    nombres = {normalizar_columna(columna): columna for columna in columnas}
    mapeo = {}
    for campo, alias in COLUMNAS.items():
        for nombre in alias:
            clave = normalizar_columna(nombre)
            if clave in nombres:
                mapeo[campo] = nombres[clave]
                break
    faltan = {"comuna", "sexo", "edad", "unidad_edad", "causa"} - mapeo.keys()
    if not ({"anio", "fecha"} & mapeo.keys()):
        faltan.add("anio o fecha")
    if faltan:
        encontradas = ", ".join(columnas) or "(ninguna)"
        raise CommandError(f"Faltan columnas: {', '.join(sorted(faltan))}. Columnas encontradas: {encontradas}.")
    return mapeo


@contextmanager
def abrir_tabla(archivo, nombre, exigir_zip=False):
    archivo.seek(0)
    es_zip = zipfile.is_zipfile(archivo)
    archivo.seek(0)
    if es_zip:
        with zipfile.ZipFile(archivo) as zip_deis:
            opciones = [
                entrada for entrada in zip_deis.infolist()
                if not entrada.is_dir() and PurePosixPath(entrada.filename).suffix.lower() in {".csv", ".txt"}
            ]
            if not opciones:
                raise CommandError("El ZIP DEIS no contiene un archivo CSV o TXT.")
            entrada = max(opciones, key=lambda item: item.file_size)
            with zip_deis.open(entrada) as contenido:
                yield contenido, entrada.filename
    elif exigir_zip or nombre.lower().endswith(".zip"):
        raise CommandError("La respuesta DEIS no es un ZIP válido.")
    else:
        yield archivo, nombre


def detectar_formato(entrada, encoding, delimitador):
    muestra = entrada.read(65536)
    entrada.seek(0)
    if not encoding:
        try:
            codecs.getincrementaldecoder("utf-8-sig")().decode(muestra)
            encoding = "utf-8-sig"
        except UnicodeDecodeError:
            encoding = "latin-1"
    if delimitador is not None:
        if len(delimitador) != 1:
            raise CommandError("El delimitador debe ser un carácter.")
    else:
        texto = codecs.getincrementaldecoder(encoding)().decode(muestra)
        lineas = texto.splitlines()
        if len(muestra) == 65536 and len(lineas) > 1:
            lineas.pop()
        try:
            delimitador = csv.Sniffer().sniff("\n".join(lineas[:20]), delimiters=";,|\t").delimiter
        except csv.Error:
            try:
                delimitador = csv.Sniffer().sniff(lineas[0], delimiters=";,|\t").delimiter
            except (csv.Error, IndexError):
                encontradas = lineas[0] if lineas else "(ninguna)"
                raise CommandError(f"No se detectó el delimitador. Columnas encontradas: {encontradas}.") from None
    return encoding, delimitador


def edad_en_anios(edad, unidad):
    if not edad.isdecimal():
        return None
    cantidad = int(edad)
    if unidad == "1" and cantidad <= 125:
        return cantidad
    if unidad in {"2", "3", "4"} and cantidad < 99:
        return 0
    return None


def anio_de_fila(datos):
    if datos.get("anio"):
        anio = int(datos["anio"])
    else:
        valor = datos.get("fecha", "").split("T")[0].split(" ")[0]
        try:
            anio = date.fromisoformat(valor).year
        except ValueError:
            formato = "%d/%m/%Y" if "/" in valor else "%d-%m-%Y"
            anio = datetime.strptime(valor, formato).year
    if not 1900 <= anio <= 2100:
        raise ValueError
    return anio


def normalizar_causa(causa):
    return re.sub(r"[\s.-]+", "", causa.upper())[:3]


def es_arica(datos):
    comuna = datos["comuna"]
    return comuna.isdecimal() and int(comuna) == COMUNA


def nueva_estadistica_anual():
    return {
        "filas_arica": 0,
        "arica_x60_x84_diag1": 0,
        "arica_x60_x84_diag2": 0,
        "arica_causas_externas_diag2": Counter(),
    }


def leer_ejemplos(lector, mapeo):
    ejemplos = []
    ejemplos_arica = []
    con_diag2 = "causa_externa" in mapeo
    for datos in filas_mapeadas(lector, mapeo):
        if len(ejemplos) < 3:
            ejemplos.append(datos)
        if con_diag2 and len(ejemplos_arica) < 3 and es_arica(datos):
            diag2 = normalizar_causa(datos["causa_externa"])
            if diag2.startswith(("V", "W", "X", "Y")):
                ejemplos_arica.append({
                    "anio": leer_anio(datos, lector.line_num),
                    "sexo": datos["sexo"], "edad": datos["edad"], "unidad_edad": datos["unidad_edad"],
                    "diag1": normalizar_causa(datos["causa"]), "diag2": diag2,
                })
        if len(ejemplos) == 3 and (not con_diag2 or len(ejemplos_arica) == 3):
            break
    return {"filas": ejemplos, "filas_arica_diag2": ejemplos_arica}


def filas_mapeadas(lector, mapeo):
    for fila in lector:
        if None in fila or any(fila[columna] is None for columna in mapeo.values()):
            raise CommandError(f"Fila incompleta o desalineada: {lector.line_num}.")
        yield {campo: fila[columna].strip() for campo, columna in mapeo.items()}


def leer_anio(datos, numero_fila):
    try:
        return anio_de_fila(datos)
    except ValueError:
        raise CommandError(f"Año o fecha DEIS inválidos en la fila {numero_fila}.") from None


def leer_filas(lector, mapeo):
    conteo = Counter()
    por_anio = defaultdict(nueva_estadistica_anual)
    filas_leidas = 0
    causa_x_no_reconocida = 0
    ejemplos_causa_x = []
    for datos in filas_mapeadas(lector, mapeo):
        filas_leidas += 1
        anio = leer_anio(datos, lector.line_num)
        estadistica = por_anio[str(anio)]
        if not es_arica(datos):
            continue
        diag1 = normalizar_causa(datos["causa"])
        diag2 = normalizar_causa(datos.get("causa_externa", ""))
        estadistica["filas_arica"] += 1
        estadistica["arica_x60_x84_diag1"] += bool(re.fullmatch(CIE10, diag1))
        estadistica["arica_x60_x84_diag2"] += bool(re.fullmatch(CIE10, diag2))
        if re.fullmatch(r"[VWXY][0-9]{2}", diag2):
            estadistica["arica_causas_externas_diag2"][diag2] += 1

        usa_diag2 = diag2.startswith(("V", "W", "X", "Y"))
        grupo = diag2 if usa_diag2 else diag1
        if not re.fullmatch(CIE10, grupo):
            if grupo.startswith("X"):
                causa_x_no_reconocida += 1
                if len(ejemplos_causa_x) < 5:
                    causa = datos["causa_externa" if usa_diag2 else "causa"]
                    ejemplo = re.sub(r"[^A-Za-z0-9 .-]", "", causa)[:32]
                    if ejemplo not in ejemplos_causa_x:
                        ejemplos_causa_x.append(ejemplo)
            continue
        sexo = SEXOS_DEIS.get(datos["sexo"].casefold(), "Sin dato")
        tramo = tramo_etario(edad_en_anios(datos["edad"], datos["unidad_edad"]))
        conteo[anio, sexo, tramo, grupo] += 1
    if not por_anio:
        raise CommandError("El archivo no contiene defunciones.")
    avisos = []
    for anio, estadistica in sorted(por_anio.items()):
        estadistica["arica_causas_externas_diag2"] = dict(
            estadistica["arica_causas_externas_diag2"].most_common(10)
        )
        if not estadistica["filas_arica"]:
            avisos.append(f"No se encontraron filas de la comuna 15101 en {anio}; revisa la columna de comuna.")
    resumen = {
        "filas_leidas": filas_leidas, "defunciones_incluidas": sum(conteo.values()),
        "anios": sorted(map(int, por_anio)), "grupos": len(conteo), "diagnostico_por_anio": dict(por_anio),
        "causa_x_no_reconocida": causa_x_no_reconocida,
        "ejemplos_causa_x_no_reconocida": ejemplos_causa_x, "mensaje": " ".join(avisos),
    }
    return resumen, conteo


def leer_deis(archivo, nombre, *, encoding=None, delimitador=None, exigir_zip=False, solo_columnas=False):
    try:
        with abrir_tabla(archivo, nombre, exigir_zip) as (contenido, interno):
            detectado, separador = detectar_formato(contenido, encoding, delimitador)
            while True:
                try:
                    texto = io.TextIOWrapper(contenido, encoding=detectado, newline="")
                    try:
                        lector = csv.DictReader(texto, delimiter=separador, strict=True)
                        columnas = lector.fieldnames or []
                        mapeo = mapear_columnas(columnas)
                        if solo_columnas:
                            ejemplos = leer_ejemplos(lector, mapeo)
                        else:
                            resumen, conteo = leer_filas(lector, mapeo)
                    finally:
                        texto.detach()
                    break
                except UnicodeDecodeError:
                    if encoding or detectado != "utf-8-sig":
                        raise
                    contenido.seek(0)
                    detectado, separador = detectar_formato(contenido, "latin-1", delimitador)
    except (OSError, ValueError, LookupError, csv.Error, zipfile.BadZipFile, RuntimeError) as error:
        raise CommandError(f"No se pudo leer la base DEIS ({type(error).__name__}).") from None
    if solo_columnas:
        return {"archivo": interno, "encoding": detectado, "delimitador": separador,
                "columnas_detectadas": columnas, "mapeo": mapeo, **ejemplos}
    resumen["columnas_detectadas"] = columnas
    return resumen, conteo


@transaction.atomic
def guardar_deis(resumen, conteo, preliminar):
    DatoOficialDEIS.objects.filter(comuna_codigo=str(COMUNA), anio__in=resumen["anios"]).delete()
    DatoOficialDEIS.objects.bulk_create([
        DatoOficialDEIS(anio=anio, comuna_codigo=str(COMUNA), sexo=sexo, tramo_etario=tramo,
                        grupo_cie10=grupo, cantidad=cantidad, preliminar=preliminar)
        for (anio, sexo, tramo, grupo), cantidad in conteo.items()
    ])
