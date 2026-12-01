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

Ejecuta `python manage.py migrate` para instalar los listados iniciales. Configura `ANTHROPIC_API_KEY` y un `ANTHROPIC_MODEL` que admita llamadas a herramientas. `SERPER_ACTIVO=False` viene por defecto. Las fuentes directas funcionan sin clave de Serper.

```bash
python manage.py pipeline_completo
```

El pipeline lee listados regionales, agrega enlaces inéditos a la cola y descarga sus notas respetando `robots.txt`. Se detiene en la primera página sin enlaces nuevos, o al alcanzar el tope diario de cada fuente. Solo envía a Claude las notas cuyo texto coincide con algún término de `TERMINOS_FILTRO`, editable en `.env` con separador `|`. La comparación ignora tildes y mayúsculas. Las demás quedan en `sin_coincidencia` con metadatos y huella, y se omiten del Excel y de la API de artículos salvo filtro explícito.

`MAX_ARTICULOS_POR_EJECUCION` limita el procesamiento diario a 30 artículos por defecto. La ejecución manual por API procesa hasta 10 y, si Serper está activo, hace hasta 2 búsquedas. Los errores temporales se reintentan tras 1, 6 y 24 horas. El resumen incluye fuentes y páginas leídas, nuevas URLs de listados, artículos sin coincidencia y errores de fuente.

Comandos individuales, en orden:

```bash
python manage.py reintentar_errores
python manage.py descargar_articulos
python manage.py analizar_con_claude
python manage.py deduplicar_casos
python manage.py exportar_excel
```

- Los títulos son etiquetas genéricas. Se conserva la ruta publicada por el medio, cuyo slug puede incluir información personal. Las URLs se normalizan a HTTPS, sin `www.`, barra final ni variantes AMP. Se eliminan los fragmentos y solo se conservan los parámetros configurados con valores numéricos. Por defecto se conserva `p`; Chasquis conserva `id`. Se omiten las portadas, búsquedas y páginas de etiquetas, categorías o autores.
- La descarga respeta `robots.txt` y conserva metadatos y la huella SHA-256. Si el mismo texto ya fue analizado o descartado, enlaza el artículo al original y agrega la fuente a sus casos sin volver a enviarlo a Claude. El pipeline mantiene el texto en memoria y lo envía a Anthropic para extraer los campos autorizados. El proveedor recibe el texto fuente, que podría contener datos personales. Evalúa el tratamiento y la retención del proveedor antes de usar fuentes reales.
- Si se ejecutan descarga y análisis por separado, el análisis vuelve a descargar el texto y comprueba la huella. Si cambió, el artículo pasa a `error` y vuelve a la cola cuando vence su plazo de reintento. Claude clasifica el método en un código CIE-10 cuando la nota lo menciona y devuelve solo ese código. API y Excel exportan únicamente el alias. Solo los superusuarios gestionan los rangos en el admin.
- La deduplicación compara casos de medios distintos con fecha cercana y el mismo sexo conocido. Edad, sector y categoría deben ser compatibles cuando ambos casos tienen el dato. Conserva el caso de mayor confianza y completa sus campos vacíos. La API y el Excel incluyen filas individuales con características demográficas, por lo que su acceso requiere usuarios autorizados y los informes deben manejarse como información de acceso restringido.

## Fuentes directas iniciales

| Medio | Tipo | Listado | Paginación |
| --- | --- | --- | --- |
| BioBioChile | HTML | [Arica y Parinacota](https://www.biobiochile.cl/lista/categorias/region-de-arica-y-parinacota) | Primera página |
| 24 Horas | HTML | [Arica](https://www.24horas.cl/regiones/zona-norte/arica) | `/p/{n}` |
| SoyChile | HTML | [Arica](https://www.soychile.cl/arica/) | Primera página, con patrón que excluye otras regiones |
| Radio Puerta Norte | WordPress | [Portada](https://radiopuertanorte.cl) | API de entradas, con alternativa HTML `/page/{n}/` |
| El Mostrador | HTML | [Aquí Arica](https://www.elmostrador.cl/categoria/aqui-arica/) | Primera página |
| Arica al Día | WordPress | [Portada](https://www.aricaldia.cl) | API o HTML `/page/{n}/` |
| Arica365 | WordPress | [Portada](https://www.arica365.cl) | API o primera página HTML |
| Arica Hoy | WordPress | [Portada](https://www.aricahoy.cl) | API o HTML `/page/{n}/` |
| Chasquis | HTML | [Portada](https://www.chasquis.cl/) | Primera página, conserva `id` |
| Frontera Norte | WordPress | [Portada](https://www.fronteranorte.cl) | Solo modo diario |
| Frontera Norte | HTML | [Policial](https://www.fronteranorte.cl/category/policial/) | Una página en modo diario y hasta 100 en histórico |

La Estrella de Arica queda desactivada porque su `robots.txt` prohíbe la descarga automatizada. El Morrocotudo queda desactivado porque su portada muestra contenido de 2014. G5, La Tercera, T13, Cooperativa y Radio U. de Chile también quedan sin listado. El proxy del entorno devolvió 403 al comprobar la segunda página de El Mostrador, así que el listado inicial se limita a la primera. El proxy también bloqueó la comprobación de la página 2 de Arica365. Su respaldo HTML queda limitado a la primera página hasta verificar `/blog/category/arica/page/{n}/` desde el servidor de despliegue.

### Configurar y probar una fuente

Crea un `FuenteListado` en Django admin o envía `POST /api/fuentes/` con el ID del medio, `tipo`, `url_listado` y `patron_articulo`. Para un listado paginado, indica un `patron_paginacion` con `{n}`. Las URLs deben pertenecer al dominio del medio. `patron_articulo` selecciona enlaces con una expresión regular y `patron_excluir` descarta secciones, autores o páginas aunque coincidan. `parametros_conservados` acepta nombres separados por coma y conserva solo valores numéricos. Una fuente sin valor propio usa la configuración del medio. Usa `POST /api/fuentes/<id>/probar/` para revisar la página uno. Devuelve los totales de URLs encontradas, coincidentes y nuevas, y hasta cinco ejemplos, sin crear artículos. La API de fuentes requiere permisos de staff.

### Carga histórica

```bash
python manage.py carga_historica --desde 2025-01-01 --hasta 2025-12-31 --medios 24horas.cl radiopuertanorte.cl
python manage.py carga_historica --desde 2025-01-01 --hasta 2025-12-31 --medios 24horas.cl radiopuertanorte.cl --confirmar
```

Sin `--confirmar`, el comando estima las páginas pendientes, el volumen de notas y el tiempo de espera sin contactar a los medios. Usa 50 notas por página de WordPress y 20 para HTML o RSS, con dos segundos por descarga estimada de listado o nota. La latencia de red, `robots.txt` y el análisis pueden aumentar el tiempo real.

La carga se detiene cuando una página está vacía, todas sus notas son anteriores al rango o alcanza el máximo histórico de la fuente. Usa la fecha del listado, de la URL o de los metadatos de la nota. Las notas sin fecha verificable se omiten en histórico. Los comandos de ingesta imprimen el avance por página, descarga y análisis, y terminan con el resumen JSON. Repite el mismo rango para continuar desde la última página guardada. Los listados sin paginación solo ofrecen las notas de su primera página.

Para el histórico de Chasquis, activa en el admin la fuente `id_secuencial` sembrada con `?id={id}` y ejecuta `carga_historica --medios chasquis.cl --desde AAAA-MM-DD --hasta AAAA-MM-DD --confirmar`. El lector parte del ID más alto de la portada y revisa hasta diez IDs por cada página de cupo histórico. Omite los 404 y se detiene tras 50 IDs seguidos sin nota o al encontrar una fecha anterior al rango. Repetir el mismo rango reanuda el recorrido desde el último ID procesado.

### Serper opcional

Para añadir búsquedas, configura `SERPER_ACTIVO=True`, `SERPER_API_KEY` y ejecuta `python manage.py sembrar_consultas`. Se conserva la rotación habitual y el historial de búsquedas. En carga histórica, `--terminos`, `--tramo` y `--max-paginas` se aplican a Serper. Los enlaces de Google con destino legible se validan contra el medio; los codificados se cuentan como no resueltos sin contactar a Google. `buscar_noticias` sigue disponible para búsquedas explícitas.

## Datos oficiales del DEIS

La publicación semanal **Defunciones por Causa 2024–2026** es preliminar. El comando busca el ZIP más reciente en el [repositorio de datos abiertos del DEIS](https://deis.minsal.cl/#datosabiertos), valida el dominio oficial y evita repetir importaciones de la misma URL.

```bash
python manage.py actualizar_deis
python manage.py actualizar_deis --dias-atras 14
python manage.py actualizar_deis --url 'https://repositoriodeis.minsal.cl/DatosAbiertos/VITALES/DEFUNCIONES_FUENTE_DEIS_2024_2026_24112026.zip' --solo-columnas
```

Ajusta `DEIS_URL_PLANTILLA`, `DEIS_ANIO_DESDE` y `DEIS_ANIO_HASTA` cuando cambie la publicación. Usa `--forzar` para volver a importar una URL registrada y recalcular los conteos de una publicación ya procesada sin la regla de DIAG2. `--solo-columnas` inspecciona el archivo, el formato y hasta tres filas limitadas a las columnas mapeadas, sin modificar la base. El entorno de desarrollo recibió un 403 del proxy al intentar acceder al ZIP de ejemplo. En una red restringida se requiere acceso a `repositoriodeis.minsal.cl`.

En PythonAnywhere conviene programar `cd ~/observatorio-arica-back && .venv/bin/python manage.py actualizar_deis` como Scheduled Task semanal. El pipeline diario comprueba por defecto que hayan pasado siete días desde la última importación exitosa. Si programas una tarea semanal independiente, puedes desactivar el paso del pipeline con `DEIS_ACTUALIZAR_EN_PIPELINE=False`. El endpoint de actualización ejecuta la descarga de forma síncrona, por lo que un ZIP grande puede superar el tiempo máximo de una petición web.

### Años consolidados 2016–2023

Descarga los archivos consolidados de defunciones desde el portal del DEIS, junto con el diccionario de variables de cada período. Usa archivos que cubran años completos. Cada importación reemplaza los agregados de Arica para todos los años presentes en el archivo.

```bash
python manage.py importar_deis ruta/defunciones_2016_2023.zip --no-preliminar
python manage.py importar_deis ruta/defunciones.csv --encoding latin-1 --delimitador ';'
```

Ambos comandos comparten el detector de CSV, TXT y ZIP. Prueban UTF-8 con BOM opcional y luego Latin-1. Admiten punto y coma, coma, barra vertical o tabulador. Se usan alias para año o fecha de defunción, comuna de residencia, sexo, edad, unidad de edad y causa básica. El diccionario `COLUMNAS` en `observatorio/deis.py` contiene los nombres reconocidos. Verifica que la unidad de edad del período use `1` para años y `2`, `3`, `4` para meses, días y horas. Si importas manualmente una publicación preliminar, añade `--preliminar`.

La importación guarda únicamente conteos para la comuna `15101`, agrupados por año, sexo, tramo etario y grupo de causa. Cuando DIAG2 indica una causa externa (V, W, X o Y), prevalece sobre DIAG1. El diagnóstico anual informa filas de Arica, coincidencias X60–X84 por cada columna y las diez causas externas DIAG2 más frecuentes. `--solo-columnas` también muestra hasta tres ejemplos de Arica con DIAG2, limitados a año, sexo, edad, unidad y categorías diagnósticas. La API y el Excel identifican los datos preliminares, que pueden cambiar con nuevas publicaciones. Una ausencia de agregado DEIS aparece como `null` en la comparación anual. La prensa se refiere al lugar del evento y esta serie oficial, a la comuna de residencia. Los datos de prensa subestiman los casos reales y el DEIS es la referencia oficial.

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
| GET | `/api/deis/estado/` | Última importación automática exitosa |
| POST | `/api/deis/actualizar/` | Solo staff. Actualiza de forma síncrona |
| GET, POST | `/api/fuentes/` | Solo staff. Lista o crea fuentes e informa el último error por página |
| PATCH | `/api/fuentes/<id>/` | Solo staff. Edita una fuente |
| POST | `/api/fuentes/<id>/probar/` | Solo staff. Comprueba la primera página sin crear artículos |
| GET | `/api/busquedas/` | Solo staff. Últimas 100 llamadas Serper con consulta, término, medio, filtro, página, resultado y contadores de redirecciones |
| GET | `/api/exportar/excel/` | Descarga del informe XLSX |

El porcentaje OMS usa como denominador las notas analizadas con evaluación disponible. El Excel incluye Casos, Articulos, DEIS, Resumen e Instrucciones. Las hojas de datos usan tablas nativas de Excel. El resumen incluye gráficos para series con datos. Puedes insertar una tabla dinámica desde `TablaCasos` y actualizarla desde Excel al modificar el origen.

## Despliegue en PythonAnywhere

La cuenta gratuita restringe el acceso a internet a una lista blanca. Para descargar artículos de medios fuera de esa lista se necesita un plan pagado. Comprueba el acceso a los dominios de los medios y `api.anthropic.com`. Si habilitas Serper, comprueba también `google.serper.dev` antes de programar el pipeline.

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
