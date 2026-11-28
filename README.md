# Observatorio de prevención del suicidio de Arica

Backend Django y Django REST Framework para analizar la cobertura de prensa, compararla con las defunciones oficiales del DEIS y generar informes Excel. Requiere Python 3.11 o posterior. El repositorio contiene el backend.

## Desarrollo local

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py sembrar_consultas
python manage.py createsuperuser
python manage.py runserver
```

Ajusta `.env` con los hosts y orígenes del frontend correspondientes. El entorno local usa SQLite. Define una clave propia con `python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())'`. El admin está en `/admin/`.

```bash
python manage.py check
python manage.py test
```

Las pruebas simulan Serper y Anthropic y usan una base de datos temporal. No requieren claves ni conexión con esos servicios.

## Ingesta y privacidad

Tras actualizar una instalación existente, ejecuta `python manage.py migrate` y luego `python manage.py sembrar_consultas` para activar las consultas por término. La migración conserva las llamadas Serper históricas en el contador mensual. Esas filas carecen del detalle de la consulta. También normaliza URLs existentes y reúne las fuentes de los casos.

Completa `SERPER_API_KEY` y `ANTHROPIC_API_KEY` en `.env` antes de ejecutar el pipeline. Configura `ANTHROPIC_MODEL` con un modelo disponible en tu cuenta que admita llamadas a herramientas. La plantilla incluye el identificador solicitado.

```bash
python manage.py pipeline_completo
```

`sembrar_consultas` es idempotente. La siembra crea una consulta simple por término y medio activo. Las consultas combinadas se desactivan y conservan su historial. Cada llamada a Serper queda registrada con sus resultados y su estado. El máximo se controla con `MAX_BUSQUEDAS_POR_EJECUCION` y se puede reducir por ejecución con `--limite 5`. `MAX_ARTICULOS_POR_EJECUCION` limita el procesamiento a 30 artículos por defecto y también se aplica al comando de descarga. El pipeline da prioridad a los artículos ya descargados y usa el cupo restante para los pendientes. La tarea diaria usa los valores de `.env`. La ejecución manual por API admite hasta 2 búsquedas y 10 artículos, respetando cualquier límite inferior configurado. El pipeline registra el resultado de cada fase y presenta errores en sus contadores. Los errores temporales se reintentan después de 1, 6 y 24 horas. Los errores permanentes quedan para revisión en el admin. Se conserva solo un código de error.

Comandos individuales, en orden:

```bash
python manage.py buscar_noticias --limite 5 --periodo w
python manage.py pipeline_completo --desde 2026-01-01 --hasta 2026-03-31
python manage.py reintentar_errores
python manage.py descargar_articulos
python manage.py analizar_con_claude
python manage.py deduplicar_casos
python manage.py exportar_excel
```

- Los títulos son etiquetas genéricas. Se conserva la ruta publicada por el medio, cuyo slug puede incluir información personal. Las URLs se normalizan a HTTPS, sin `www.`, barra final ni variantes AMP. Se eliminan fragmentos y parámetros, salvo el identificador numérico `p` de WordPress. Se omiten las portadas, búsquedas y páginas de etiquetas, categorías o autores.
- La descarga respeta `robots.txt` y conserva metadatos y la huella SHA-256. Si el mismo texto ya fue analizado o descartado, enlaza el artículo al original y agrega la fuente a sus casos sin volver a enviarlo a Claude. El pipeline mantiene el texto en memoria y lo envía a Anthropic para extraer los campos autorizados. El proveedor recibe el texto fuente, que podría contener datos personales. Evalúa el tratamiento y la retención del proveedor antes de usar fuentes reales.
- Si se ejecutan descarga y análisis por separado, el análisis vuelve a descargar el texto y comprueba la huella. Si cambió, el artículo pasa a `error` y vuelve a la cola cuando vence su plazo de reintento. Claude clasifica el método en un código CIE-10 cuando la nota lo menciona y devuelve solo ese código. API y Excel exportan únicamente el alias. Solo los superusuarios gestionan los rangos en el admin.
- La deduplicación compara casos de medios distintos con fecha cercana y el mismo sexo conocido. Edad, sector y categoría deben ser compatibles cuando ambos casos tienen el dato. Conserva el caso de mayor confianza y completa sus campos vacíos. La API y el Excel incluyen filas individuales con características demográficas, por lo que su acceso requiere usuarios autorizados y los informes deben manejarse como información de acceso restringido.

## Medios iniciales

| Medio | Dominio | Tipo | Sección |
| --- | --- | --- | --- |
| La Estrella de Arica | `estrellaarica.cl` | local | |
| SoyChile (Arica) | `soychile.cl` | nacional | `/arica` |
| El Morrocotudo | `elmorrocotudo.cl` | local | |
| Radio Puerta Norte | `radiopuertanorte.cl` | local | |
| G5 Noticias | `g5noticias.cl` | nacional | |
| BioBioChile | `biobiochile.cl` | nacional | |
| El Mostrador – Aquí Arica | `elmostrador.cl` | nacional | `/aqui-arica` |
| 24 Horas (Arica) | `24horas.cl` | nacional | |
| La Tercera | `latercera.com` | nacional | |
| T13 | `t13.cl` | nacional | |
| Cooperativa | `cooperativa.cl` | nacional | |
| Radio U. de Chile | `radio.uchile.cl` | nacional | |

El 28 de noviembre de 2026 se intentó consultar `robots.txt` en los 12 dominios. El proxy del entorno rechazó las conexiones, por lo que la disponibilidad y los permisos de descarga siguen sin verificar. Compruébalos en PythonAnywhere para las rutas de artículos y el agente `ObservatorioArica/1.0`. Puedes desactivar un medio en el admin si bloquea la descarga.

## Fechas y consumo de búsquedas

La tarea diaria rota las consultas con `FRECUENCIA_BUSQUEDA_DIAS=7`. Ejecuta las que nunca tuvieron éxito o cuyo último éxito ocurrió hace siete días o más, hasta `MAX_BUSQUEDAS_POR_EJECUCION`. Usa un rango exacto con dos días de solapamiento desde el último éxito, o los últimos 30 días en la primera búsqueda. Con 48 consultas, el promedio esperado una vez repartida la rotación es de unas **7 llamadas diarias o 210 al mes**. Las primeras ejecuciones pueden concentrar más consultas.

Puedes usar `--periodo d|w|m|y` para día, semana, mes o año, o pasar `--desde` y `--hasta` para saltar la rotación y aplicar el mismo filtro a las consultas activas, dentro del límite configurado. `buscar_noticias` también admite `--pagina`. `BUSQUEDA_PERIODO_DEFECTO=w` solo aplica a la ejecución manual por API sin filtros. Las páginas de rango fijo ya completadas se omiten; las relativas pueden repetirse.

Las redirecciones de Google se resuelven antes de validar el medio y su sección. El resumen distingue `urls_redireccion_resueltas`, `urls_no_resueltas`, `urls_fuera_de_medio` y `urls_invalidas`. En una red con acceso restringido, habilita `google.com` y `www.google.com` si necesitas resolver enlaces codificados.

### Carga histórica

El comando muestra el máximo de llamadas como rangos × consultas activas × páginas, los registros que se omitirán y el costo restante aproximado según `SERPER_USD_POR_1000`. Por defecto usa tramos anuales y hasta tres páginas. Admite `--tramo mensual|trimestral|anual`; con 48 consultas, 28 trimestres y dos páginas, el máximo sería de 2.688 llamadas. Añade `--medios` y `--terminos` para acotar la carga.

Añade `--confirmar` para usar la API. El límite diario de búsquedas no se aplica a esta operación. Cada tanda aplica `MAX_ARTICULOS_POR_EJECUCION` a la cola y pide otra página solo si la anterior devolvió 10 resultados y creó al menos un artículo. Repite el comando con los mismos filtros para reanudar. Las páginas exitosas se omiten y la cola pendiente sigue procesándose.

Prueba manual con claves configuradas y una base sin ese rango registrado:

```bash
python manage.py sembrar_consultas
python manage.py carga_historica --desde 2025-01-01 --hasta 2025-12-31 --medios biobiochile.cl --terminos suicidio
python manage.py carga_historica --desde 2025-01-01 --hasta 2025-12-31 --medios biobiochile.cl --terminos suicidio --confirmar
```

La estimación para este filtro es de hasta tres llamadas. En la ejecución confirmada, revisa `articulos_nuevos` y el contador de redirecciones resueltas. Los resultados dependen del índice de Serper y de los artículos ya registrados.

## Datos oficiales del DEIS

Descarga los microdatos de **Defunciones** desde el [portal de Datos Abiertos del DEIS](https://deis.minsal.cl/#datosabiertos). Usa los archivos de defunciones y el diccionario de datos del período correspondiente. Importa archivos con **años completos**. Cada importación reemplaza, en una transacción, los agregados existentes de Arica para todos los años presentes en ese archivo.

```bash
python manage.py importar_deis ruta/defunciones.csv
python manage.py importar_deis ruta/defunciones.csv --encoding latin-1 --delimitador ';'
```

El CSV por defecto es UTF-8 con o sin BOM y separador punto y coma. El diccionario `COLUMNAS` al inicio de `observatorio/management/commands/importar_deis.py` permite adaptar estos encabezados al archivo descargado:

| Columna | Contenido |
| --- | --- |
| `ANO_DEF` | Año de defunción |
| `COMUNA_RESIDENCIA` | Código de comuna de residencia. Arica corresponde a `15101` |
| `SEXO` | `1` masculino, `2` femenino u otros valores para desconocido |
| `EDAD_CANT` | Cantidad de unidades de edad |
| `EDAD_TIPO` | `1` años, `2` meses, `3` días, `4` horas. Contrasta con el diccionario del archivo |
| `DIAG1` | Causa básica CIE-10, con o sin subcategoría decimal |

La importación guarda solo los conteos por año, sexo, tramo etario y grupo permitido. Una ausencia de agregado DEIS aparece como `null` en la comparación anual. La prensa se refiere al lugar del evento y esta serie oficial, a la comuna de residencia. Los datos de prensa subestiman los casos reales. La referencia oficial es el DEIS.

## API

Envía el token de acceso en la cabecera `Authorization: Bearer <access>`. El login recibe `username` y `password`. La renovación recibe `refresh`. El token de acceso dura 30 minutos e incluye `username` e `is_staff`. El token de renovación dura un día. Los endpoints de datos requieren JWT.

| Método | Ruta | Acceso y filtros |
| --- | --- | --- |
| POST | `/api/token/` | Credenciales del usuario |
| POST | `/api/token/refresh/` | Token de renovación |
| GET | `/api/resumen/` | Totales, última ejecución y consultas Serper del mes |
| GET | `/api/estadisticas/` | `anio`, `sexo`, `tramo`. Con filtros, las notas por medio corresponden a los casos asociados |
| GET | `/api/casos/` | `anio`, `sexo`, `tramo`, `sector`. Sin paginación |
| GET | `/api/articulos/` | `estado`, `medio` (ID). Sin paginación |
| GET, POST | `/api/medios/` | Solo staff |
| PATCH | `/api/medios/<id>/` | Solo staff |
| POST | `/api/pipeline/ejecutar/` | Solo staff. Hasta 2 búsquedas y 10 artículos, sujeto a límites inferiores en `.env`. Acepta `{"periodo":"w"}` o `{"desde":"2026-01-01","hasta":"2026-03-31"}`, hasta 366 días y sin fechas futuras. Sin body usa el periodo predeterminado |
| GET | `/api/busquedas/` | Solo staff. Últimas 100 llamadas Serper con consulta, término, medio, filtro, página, resultado y contadores de redirecciones |
| GET | `/api/exportar/excel/` | Descarga del informe XLSX |

El porcentaje OMS usa como denominador las notas analizadas con evaluación disponible. El Excel incluye Casos, Articulos, DEIS, Resumen e Instrucciones. Las hojas de datos usan tablas nativas de Excel. El resumen incluye gráficos para series con datos. Puedes insertar una tabla dinámica desde `TablaCasos` y actualizarla desde Excel al modificar el origen.

## Despliegue en PythonAnywhere

La cuenta gratuita restringe el acceso a internet a una lista blanca. Para descargar artículos de medios fuera de esa lista se necesita un plan pagado. Comprueba el acceso a los dominios de los medios, `google.serper.dev` y `api.anthropic.com` antes de programar el pipeline.

1. Coloca el checkout en `~/observatorio-arica-back`, crea el virtualenv en `.venv` con la versión elegida de Python y ejecuta `pip install -r requirements-mysql.txt` desde él.
2. En el panel **Databases**, crea la base MySQL. En `.env`, configura `DB_ENGINE=mysql`, `DB_NAME` con el nombre completo de la base, y `DB_USER`, `DB_PASSWORD` y `DB_HOST` con los datos del panel. Define `DEBUG=False`, una `SECRET_KEY` propia, el dominio real en `ALLOWED_HOSTS` y el origen HTTPS del frontend en `CORS_ALLOWED_ORIGINS`.
3. Ejecuta `python manage.py migrate`, `python manage.py createsuperuser`, `python manage.py sembrar_consultas` y `python manage.py collectstatic --noinput` con el virtualenv activo.
4. En **Web**, configura el virtualenv en `/home/TU_USUARIO/observatorio-arica-back/.venv` y asigna `/static/` a `/home/TU_USUARIO/observatorio-arica-back/staticfiles`. Habilita HTTPS y configura el archivo WSGI del panel así, sustituyendo `TU_USUARIO`:

   ```python
   import sys

   sys.path.insert(0, "/home/TU_USUARIO/observatorio-arica-back")
   from config.wsgi import application
   ```

5. Recarga la app. En **Tasks**, crea una Scheduled Task diaria. Usa el ejecutable del virtualenv para que el comando funcione sin una sesión interactiva:

   ```bash
   cd ~/observatorio-arica-back && .venv/bin/python manage.py pipeline_completo
   ```

   Revisa el log de la tarea y el resumen del pipeline después de la primera ejecución.
