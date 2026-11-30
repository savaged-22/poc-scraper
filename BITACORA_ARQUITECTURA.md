# Bitácora de Arquitectura: Scraper Distribuido como Servicio
**Proyecto:** Semillero de Ciberseguridad - Extracción de Inteligencia en Foros y Portales  
**Ruta:** `/home/savaged22/tools/poc-scraper`  
**Versión:** 2.0.0  

---

## 1. Contexto y Objetivos

Inicialmente se contaba con una prueba de concepto ([`prueba.py`](prueba.py)) que realizaba la extracción de hilos en el foro **Niflheim** (XenForo). Dicha prueba requería:
* Conversión de cookies Netscape con archivos temporales en disco (`cookies.txt` -> `cookies_limpio.txt`).
* Sesión sincrónica con `requests`.
* Extracción básica de texto plano con BeautifulSoup eliminando etiquetas `script`, `style` y `noscript`.

Para escalar esta solución y permitir que **múltiples integrantes del semillero agreguen portales independientes** (con diferentes mecanismos de sesión, estructuras y defensas), se transformó el sistema en un **servicio asíncrono desacoplado** expuesto vía API REST (FastAPI) y respaldado por **MongoDB**.

---

## 2. Arquitectura del Sistema

```
                             [ Cliente / Investigador ]
                                         │
                                         ▼
                             [ FastAPI - REST API ]
                       (POST /scrape/url, /scrape/thread, /search)
                                         │
                                         ▼
                                  [ Orchestrator ]
                                         │
                                         ▼
                              [ TaskQueue (asyncio) ]
                                         │
                                         ▼
                                  [ WorkerManager ]
                    ┌────────────────────┴────────────────────┐
           [ Semáforo Global ]                       [ Semáforos Dinámicos ]
           (e.g., max 8 tasks)                       (por portal: e.g., max 2)
                    └────────────────────┬────────────────────┘
                                         ▼
                                   [ RealScraper ]
                                         │
                                         ▼
                             [ Capa de Adaptadores ]
                   (Inyección de Cookies en Memoria vía Secrets)
            ┌────────────────────────────┼────────────────────────────┐
            ▼                            ▼                            ▼
   [ NiflheimAdapter ]         [ BlackHatWorldAdapter ]      [ Nuevos Portales... ]
      (XenForo Parser)            (Custom Parser)            (Semillero Team)
            └────────────────────────────┬────────────────────────────┘
                                         ▼
                               [ MongoRepository ]
                        (Upsert automático por URL / Post)
                                         │
                                         ▼
                                   [ MongoDB ]
                     (Colecciones: portal_niflheim, portal_...)
```

---

## 3. Componentes Implementados

### 3.1. Gestor Seguro de Cookies y Secretos ([`app/security.py`](app/security.py))
Permite consumir cookies y credenciales sin guardarlas en claro en el código ni depender de archivos temporales:
* **Formato Netscape Cookie File**: Limpieza y parsing en memoria con tolerancia a espacios y NBSP.
* **Formato Cabecera**: Soporta strings estilo `cookie1=valor; cookie2=valor`.
* **Prioridad de carga**:
  1. Variable de entorno: `PORTAL_{NOMBRE}_COOKIES` (contenido directo).
  2. Variable de entorno: `PORTAL_{NOMBRE}_COOKIE_FILE` (ruta a archivo).
  3. Archivo en `secrets/cookies/{nombre}.txt`.
  4. Archivos locales de compatibilidad (`cookies.txt` para Niflheim).

### 3.2. Capa Desacoplada de Adaptadores ([`app/adapters/`](app/adapters/))
Cada página o foro cuenta con su propio módulo aislado:
* [`app/adapters/base.py`](app/adapters/base.py): Interfaz abstracta `BasePortalAdapter` con métodos `scrape_url`, `scrape_thread` y `search`.
* [`app/adapters/niflheim.py`](app/adapters/niflheim.py): Adaptador para Niflheim con soporte de cookies de sesión, bypass de Cloudflare, extracción estructurada de mensajes XenForo (`article.message`, `bbWrapper`, `time.u-dt`) y texto completo.
* [`app/adapters/blackhatworld.py`](app/adapters/blackhatworld.py) y [`app/adapters/zxpk.py`](app/adapters/zxpk.py): Adaptadores modulares independientes.
* [`app/adapters/registry.py`](app/adapters/registry.py): Registro central que auto-descubre e infiere el portal adecuado según el dominio de la URL.

### 3.3. Estructura Homologada del Dataset ([`app/models.py`](app/models.py))
Preserva el formato probado en `prueba.py` y lo enriquece con campos estructurados:
```json
{
  "portal": "niflheim",
  "url": "https://niflheim.top/threads/1-1k-good-validity-mails-access-corps.185945/",
  "final_url": "https://niflheim.world/threads/1-1k-good-validity-mails-access-corps.185945/",
  "title": "Mail;Pass 1.1k GOOD VALIDITY MAILS ACCESS CORPS",
  "author": "MrCOMBOROBOA",
  "thread_id": "185945",
  "post_id": "post-425263",
  "published_at": "2026-09-27T18:58:21Z",
  "content_text": "Texto limpio sin etiquetas script/style/noscript...",
  "content_html": "<div class=\"bbWrapper\">...</div>",
  "metadata": {
    "status_code": 200,
    "bytes": 45120,
    "type": "forum_post"
  },
  "scraped_at": "2026-10-30T06:49:42Z"
}
```

### 3.4. Persistencia en MongoDB por Colección ([`app/database.py`](app/database.py))
* **Separación física**: Cada portal almacena sus documentos en `portal_{nombre}` (ej. `portal_niflheim`, `portal_blackhatworld`).
* **Idempotencia (Upsert)**: Previene registros duplicados si se scrapea el mismo hilo o post varias veces.
* **Resiliencia**: Funciona con `motor` (asíncrono) o `pymongo` (threadpool), y si MongoDB no está disponible, opera en memoria sin detener la ejecución de las tareas.

### 3.5. Control Dinámico de Concurrencia y Paralelismo ([`app/worker.py`](app/worker.py), [`app/config.py`](app/config.py))
* Semáforo global: Controla el máximo de tareas concurrentes en el servidor (`GLOBAL_CONCURRENCY`, defecto 8).
* Semáforos bajo demanda por portal: Se instancian automáticamente cuando ingresa una tarea.
* Configuración granular vía `.env` (ej. `PORTAL_NIFLHEIM_CONCURRENCY=1` para evitar bloqueos por rate limiting).

---

## 4. Guía para Nuevos Integrantes del Semillero

Para añadir un nuevo portal/página al sistema:

### Paso 1: Crear el adaptador
Crea el archivo `app/adapters/mi_portal.py`:
```python
from .base import BasePortalAdapter
from ..models import ScrapedItem
from ..security import CookieManager
import httpx
from bs4 import BeautifulSoup

class MiPortalAdapter(BasePortalAdapter):
    name = "mi_portal"
    base_url = "https://ejemplo-foro.com"

    async def scrape_url(self, url: str) -> list[ScrapedItem]:
        cookies = CookieManager.load_cookies_for_portal(self.name)
        async with httpx.AsyncClient(cookies=cookies, timeout=30.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()

            soup = BeautifulSoup(resp.text, "html.parser")
            for el in soup(["script", "style", "noscript"]):
                el.decompose()

            return [
                ScrapedItem(
                    portal=self.name,
                    url=url,
                    title=soup.title.string if soup.title else None,
                    content_text=soup.get_text("\n", strip=True),
                    content_html=resp.text,
                    metadata={"status_code": resp.status_code}
                )
            ]
```

### Paso 2: Registrar el adaptador
En `app/adapters/registry.py`:
```python
from .mi_portal import MiPortalAdapter
registry.register(MiPortalAdapter())
```

### Paso 3: Configurar Cookies o Secretos (si aplica)
Guarda tus cookies en:
`secrets/cookies/mi_portal.txt` (formato Netscape o clave-valor).

---

## 5. Endpoints de la API y Ejemplos de Consumo

### Iniciar el servidor

#### Opción A: Con Docker (Recomendado - Base de datos y API aisladas)
```bash
# 1. Compilar imagen
sudo docker build -t poc_scraper_api:latest .

# 2. Levantar servicios
sudo docker compose up -d
```

#### Opción B: Directo en local (entorno Python)
```bash
/home/savaged22/tools/tools_env/bin/uvicorn app.main:app --host 0.0.0.0 --port 8300
```

### 1. Scrapeo Directo e Inmediato (Pruebas Rápidas / Síncrono)
Ejecuta el adaptador directamente y retorna los posts y metadatos extraídos de inmediato en la respuesta HTTP:
```bash
curl -X POST http://localhost:8300/scrape/direct \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://hard-tm.com/threads/201369/",
    "save_to_db": true
  }'
```

### 2. Scrapear en Segundo Plano por URL (Asíncrono con Cola y Workers)
Encola el trabajo en la cola de workers con control de concurrencia y reintentos:
```bash
curl -X POST http://localhost:8300/scrape/url \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://niflheim.top/threads/1-1k-good-validity-mails-access-corps.185945/"
  }'
```
*Respuesta:* Retorna el `search_id` del trabajo encolado.

### 3. Scrapear un Hilo por ID
```bash
curl -X POST http://localhost:8300/scrape/thread \
  -H "Content-Type: application/json" \
  -d '{
    "portal": "niflheim",
    "thread_id": "185945"
  }'
```

### 4. Búsqueda por Palabra Clave
```bash
curl -X POST http://localhost:8300/search \
  -H "Content-Type: application/json" \
  -d '{
    "query": "mail:pass combo",
    "portals": ["niflheim", "hard_tm"]
  }'
```

### 5. Consultar Estado y Resultados del Trabajo Encolado
```bash
# Estado general del trabajo:
curl http://localhost:8300/search/<search_id>

# Detalle y datos extraídos de una tarea individual:
curl http://localhost:8300/task/<search_id>:niflheim
```

### 6. Ver Estado de Sesión y Cookies de un Portal
Verifica si el adaptador tiene cookies cargadas, cuántas y cuántos documentos hay en su base de datos:
```bash
curl http://localhost:8300/portals/hard_tm/status
curl http://localhost:8300/portals/niflheim/status
```

### 7. Consultar el Dataset Persistido en MongoDB
Consulta directamente los documentos extraídos para cualquier portal con paginación:
```bash
# Listar documentos guardados:
curl "http://localhost:8300/dataset/hard_tm?limit=10&skip=0"

# Estadísticas de la colección:
curl http://localhost:8300/dataset/hard_tm/stats
```

### 8. Ver Portales Registrados y Límites
```bash
curl http://localhost:8300/portals
```

### 9. Diagnóstico y Salud del Sistema
```bash
curl http://localhost:8300/health
```
Retorna el estado de workers, cola activa, portales conectados y conexión a MongoDB.

### 10. Métricas de Rendimiento y Rendición de Tareas
```bash
curl http://localhost:8300/metrics
```

---

## 6. Nuevo Portal Integrado: Hard-TM (`hard_tm`)

Se integró el adaptador para el portal **Hard-TM** ([`app/adapters/hard_tm.py`](app/adapters/hard_tm.py)) incorporando capacidades analíticas avanzadas para investigaciones de ciberseguridad:

1. **Resolución y Decodificación de Redirecciones Base64**:
   - Resuelve automáticamente los proxies de redirección de XenForo del tipo `/redirect/?to=<base64>` decodificando el enlace real (por ejemplo a servidores de descarga Mega, anonfiles, etc.).
2. **Soporte Flexible de Cookies (Cookie-Editor JSON y Netscape)**:
   - Permite cargar cookies directamente exportadas en JSON desde extensiones de navegador (`[{"name": "...", "value": "..."}]`) o en formato clásico Netscape mediante `CookieManager`.
3. **Extracción de Indicadores Forenses y Cyber Threat Intelligence (CTI)**:
   - Almacena en `metadata`:
     - `mentions_telegram`: Detección de canales o handles de Telegram (`@username`, `t.me/`).
     - `mentions_email`: Detección de correos electrónicos.
     - `mentions_database`: Menciones a bases de datos, combos, dumps o filtraciones.
     - `mentions_credentials`: Búsqueda de patrones `mail:pass`, `log:pass`, accesos y contraseñas.
     - `mentions_data_leak`: Identificación de leaks y brechas de seguridad.
     - `has_hidden_content`: Detección de contenido oculto bajo restricciones de likes o respuestas.
     - `links`: Listado completo de enlaces externos descubiertos tanto en tags `<a>` como vía regex en texto.
4. **Colección Dedicada en MongoDB**:
   - Los datos se almacenan automáticamente en la colección `portal_hard_tm` de MongoDB aplicando upsert por post e hilo.

#### Ejemplo de invocación para Hard-TM:
```bash
curl -X POST http://localhost:8300/scrape/url \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://hard-tm.com/threads/201369/"
  }'
```
*(El sistema detecta automáticamente que el dominio `hard-tm.com` corresponde al adaptador `hard_tm`)*.

---

## 7. Nuevo Portal Integrado: Cracked.st (`cracked_st`)

Se integró el adaptador para el foro **Cracked.st** ([`app/adapters/cracked_st.py`](app/adapters/cracked_st.py)), especializado en plataformas **MyBB** con mitigaciones anti-DDoS:

1. **Evasión de DDoS-Guard y Cloudflare con `cloudscraper`**:
   - Integra `cloudscraper` en un worker thread asíncrono (`asyncio.to_thread`) simulando perfiles de navegador desktop, con fallback automático a `httpx` si las cookies de sesión ya tienen los tokens válidos.
2. **Parser Especializado para MyBB**:
   - Extracción de publicaciones mediante contenedores `div.post-set`.
   - Resolución de autores y UIDs con triple estrategia: atributos `a[data-uid]`, análisis de URLs `action=profile&uid=(\d+)` y clases clásicas de autor (`.largetext, .username, .post_username`).
   - Captura de reputación y likes (`span.reputation_positive`).
   - Extracción del cuerpo (`div.post-content`), firmas (`div.signature`) y fechas precisas desde `span.post_date span[title]`.
3. **Indicadores de CTI (Cyber Threat Intel)**:
   - Indicadores para credenciales y tokens (`tokens`, `api key`, `credential`, `password`, `account`).
   - Menciones a filtraciones (`leak`, `breach`, `combo`, `dump`).
   - Enlaces y canales de Telegram (`@username`, `t.me`).
4. **Colección Dedicada en MongoDB**:
   - Los datos se almacenan en `portal_cracked_st` con upsert automático por post e hilo.

#### Ejemplo de invocación para Cracked.st:
```bash
curl -X POST http://localhost:8300/scrape/url \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://cracked.st/Thread-%E2%AD%90GOOGLE-GEMINI-%E2%AD%90-API-KEY-%E2%AD%90-220K-TOKENS-%E2%AD%90-Gemini-3-8-FLASH-%E2%AD%90-Gemini-3-1-Pro-%E2%AD%90TOKIES-%E2%AD%90--2179134"
  }'
```
*(El sistema detecta automáticamente que el dominio `cracked.st` corresponde al adaptador `cracked_st`)*.

---

## 8. Sesiones Activas y Detección Automática de Cookies

Se agregaron y normalizaron las cookies activas en `secrets/cookies/` para múltiples foros:
* `cookies-niflheim-top.txt` / `niflheim.txt`: Sesión activa para **Niflheim** (`xf_user`, `xf_session`, `cf_clearance`). Verificado live con status 200 y `data-logged-in: true`.
* `cookies-cracked-st.txt` / `cracked_st.txt`: Sesión activa para **Cracked.st** (`mybbuser`, `sid`, tokens `__ddg*`). Verificado live con evasión de DDoS-Guard y 8 posts extraídos.
* `cookies-hard-tm-com.txt` / `hard_tm.json` / `hard_tm.txt`: Sesión activa para **Hard-TM** (`xf_user`, `xf_session`, `xf_csrf`, `bsmad2_*`). Verificado live con status 200, sesión autenticada como `S3xD4ugsExt4si` y extracción exitosa de combolists y leaks hacia `portal_hard_tm`.
* `cookies-craxpro-st.txt` / `craxpro_st.txt`: Sesión XenForo para **Craxpro**.
* `cookies-darknetarmy-st.txt` / `darknetarmy_st.txt`: Sesión XenForo 2 para **DarkNetArmy**.

### Carga Flexible en `CookieManager`
El gestor `CookieManager` ([`app/security.py`](app/security.py)) fue optimizado para:
1. Localizar la carpeta `secrets/cookies/` de forma independiente al directorio de trabajo desde donde se invoque el comando o proceso.
2. Reconocer patrones dinámicos en los nombres de archivo (`cookies-<portal>-<tld>.txt`, `<portal>.txt`, `cookies_<portal>.txt`) sin necesidad de renombrarlos manualmente.

---

## 9. Nuevo Portal Integrado: DarkNetArmy (`darknetarmy_st`)

Se integró el adaptador para el foro **DarkNetArmy** ([`app/adapters/darknetarmy.py`](app/adapters/darknetarmy.py)), basado en **XenForo 2 con prefijo de cookies `xf2_`**:

1. **Autenticación con Cookies de Sesión (`xf2_user`, `xf2_session`, `xf2_csrf`)**:
   - Consume automáticamente las cookies almacenadas en `secrets/cookies/darknetarmy_st.txt`.
   - Se validó la autenticación en vivo en el hilo solicitado (`data-logged-in: true`, usuario: `S3xD4ugsExt4si`).
2. **Extracción Forense de Publicaciones y Enlaces de Descarga**:
   - Parsea cada mensaje (`article.message`) extrayendo autor (`SUB-ZER0`), UID (`123157`), fechas precisas y contenido limpio.
   - Extrae enlaces de descarga externos (como `https://anonfilesnew.com/s/...`), filtrando las acciones internas del foro (`/bookmark`, `/report`, etc.).
   - Clasifica y etiqueta automáticamente indicadores de inteligencia de amenazas (`mentions_database: True`, `mentions_data_leak: True`).
3. **Persistencia en MongoDB**:
   - Almacena automáticamente los registros en la colección dedicada:
     ```text
     db.portal_darknetarmy_st
     ```
     con `upsert` por identificador de post (`post_id`) y URL.

#### Ejemplo de invocación para DarkNetArmy:
```bash
# Prueba inmediata directa:
curl -X POST http://localhost:8300/scrape/direct \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://darknetarmy.st/threads/database-france-cigarette-electronique-toulouse-fr-repost.210711/",
    "save_to_db": true
  }'

# Ver estado de sesión y cookies:
curl http://localhost:8300/portals/darknetarmy_st/status
```

---

## 10. Enriquecimiento y Extracción No Destructiva de Posts

Tras revisar las extracciones frente a la estructura visual de los foros (como en hilos de bases de datos y combolists en `darknetarmy.st` y `hard-tm.com`), se detectó que el aplanamiento de espacios (`re.sub(r"\s+", " ", ...)`) destruía la estructura tabular de las muestras y omitía bloques de datos cruciales para la investigación de amenazas.

Se estandarizó la extracción en todos los adaptadores (`darknetarmy_st`, `hard_tm`, `cracked_st`, `niflheim`):

1. **Preservación de Saltos de Línea en `content_text` y `content`**:
   - Se utiliza `soup.get_text("\n", strip=True)` para mantener la estructura de líneas, columnas CSV, tablas y parámetros del post original.
2. **Extracción Estructurada de Bloques de Código (`code_blocks`)**:
   - Se extraen de forma dedicada los bloques `<pre>`, `<code>`, `.bbCodeBlock--code .bbCodeCode` y MyBB `.codeblock`.
   - Permite capturar las muestras íntegras de dumps de bases de datos (ej. CSV de clientes, hashes, esquemas de tablas) sin perder indentación ni formato.
3. **Enlaces Ricos con Texto de Anclaje (`rich_links`)**:
   - Además de almacenar URLs crudas en `links`, se almacena una lista `rich_links`:
     ```json
     [
       {
         "url": "https://anonfilesnew.com/s/ei3gRlNgMtU",
         "text": "cigarette-electronique-toulouse.fr.rar - AnonFiles"
       }
     ]
     ```
     permitiendo conocer el nombre del archivo y el servicio de almacenamiento (AnonFiles, Mega, etc.).
4. **Perfil y Métricas de Reputación del Autor (`author_banners`, `author_stats`, `is_thread_author`)**:
   - `author_banners`: Insignias como `["Infinity Member", "Golden Member"]` o `["Топ #11"]`.
   - `author_stats`: Métricas de confianza (`joined`, `messages`, `reaction_score`, `points`, `регистрация`, `лайки`).
   - `is_thread_author`: Indicador booleano que identifica al autor del hilo u OP mediante atributos XenForo/MyBB.

---

## 11. Pipeline de Normalización y Colección Canónica para Machine Learning

Para preparar los datos para análisis y modelos de ML sin saturar los recursos del servidor ni comprometer la conexión remota SSH, se desarrolló el módulo [`app/normalizer/`](app/normalizer/):

1. **Colección Centralizada `unified_threat_posts`**:
   - Esquema uniforme y normalizado con índices en `canonical_id`, `portal`, `post_type`, `published_at` y `rule_based_category`.
   - Distingue claramente `ORIGINAL_POST` (hilos principales con amenazas/filtraciones) de `REPLY` (respuestas de la comunidad).
2. **Estrategia Híbrida de Traducción CTI (Zero-Overhead Local)**:
   - **Google Gemini API (`GeminiTranslator`)**: Traslada el cómputo pesado de IA a la nube con cero impacto en CPU/VRAM local y sin peligro de caída de la sesión SSH. Se activa automáticamente con la variable `GEMINI_API_KEY`.
   - **Glosario Local con Enmascaramiento (`LocalGlossaryTranslator`)**: Fallback local inmediato que identifica y protege jerga rusa (*клад, пробив, обнал, дроп, закладчик, забугор, слив, отработка, крипт*) mediante regex tolerante a declinaciones gramaticales y placeholders `__SLANG_X__`.
3. **Limpieza Forense de Ruido y Clasificación de Enlaces**:
   - Elimina botones de foros y cabeceras de navegación.
   - Clasifica automáticamente URLs en `download_links` (MEGA, AnonFiles, PixelDrain, etc.) y `contact_channels` (Telegram, Discord, Email).
   - Extrae métricas clave para ML: estimación de registros (`estimated_record_count`), patrones de credenciales (`mail:pass`), formatos de archivo y severidad preliminar.
4. **Endpoints REST Implementados**:
   - `POST /normalize/run`: Ejecuta la migración y normalización masiva de todas las colecciones.
   - `GET /normalized/posts`: Consulta con filtros específicos para datasets de ML (`post_type`, `category`, `has_download_link`).
   - `GET /normalized/stats`: Métricas consolidadas del dataset.
   - `GET /normalized/all`: Consulta de todos los documentos sin límite de paginación.
   - `GET /analysis/comprehensive`: Generación de reporte analítico profundo en 6 dimensiones CTI.
   - `GET /analysis/wordcloud`: Frecuencias y ponderación de términos para nube de palabras.

---

## 12. Módulo de Machine Learning, Exportación y Verificación de Enlaces (Pasos 1 a 3)

Se implementó el paquete [`app/ml/`](app/ml/) con una arquitectura orientada a la eficiencia y el control de cómputo local (CPU/VRAM seguras, prevención de caídas SSH):

### Paso 1: Exportador de Datasets para Data Science (`app/ml/exporter.py`)
- Transforma documentos canónicos anidados en registros tabulares planos con 21 variables optimizadas para investigación y feature engineering (`id`, `portal`, `post_type`, `author`, `author_reputation`, `language`, `text_clean`, `text_translated_es`, `download_services`, `detected_slang`, `detected_file_formats`, `estimated_record_count`, `label_category`, `severity_score`).
- Formatos soportados: **JSONL**, **Apache Parquet** (compresión columnar eficiente) y **CSV**.
- Endpoint: `GET /normalized/export?format=jsonl|parquet|csv&download=true|false`.

### Paso 2: Clasificador CTI Supervisado e Inferencia en Tiempo Real (`app/ml/train.py`, `app/ml/predictor.py`)
- Modelo multiclase entrenado sobre los 296 posts con balanceo de clases: **TF-IDF (1,2-gramas, 2500 features) + Regresión Logística Ponderada**.
- Rendimiento obtenido:
  - **Accuracy global**: 85.0%
  - **F1 ponderado**: 0.8545
  - **F1 Database Leaks**: 92.3% (Recall 100%, Precision 85.7%)
  - **F1 Credential Combos**: 86.7%
- Inferencia ultra-rápida (~1ms por post, memoria < 2 MB, sin consumo de GPU).
- Endpoints:
  - `POST /ml/predict`: Inferencia en tiempo real con probabilidades por clase, cálculo de severidad (0-100) y recomendación táctica (ej. `ALERT_CRITICAL_DATABASE_BREACH`, `ALERT_CREDENTIAL_STUFFING_RISK`).
  - `POST /ml/train`: Reentrenamiento en caliente sin reiniciar el servicio.
  - `GET /ml/metrics`: Consulta de matriz de clasificación y métricas detalladas.

### Paso 3: Verificador Asíncrono del Ciclo de Vida de Enlaces (`app/ml/link_checker.py`)
- Auditoría automatizada de los enlaces de exfiltración identificados (`artifacts.download_links`):
  - **MEGA**: Inspección vía API JSON ligera (`https://g.api.mega.co.nz/cs?id=0`) que determina disponibilidad sin descargar el payload, detecta códigos `-9` (eliminado) y `-11/-16` (bloqueo por DMCA/TOS) y extrae el tamaño exacto del archivo en bytes.
  - **PixelDrain**: Validación vía API REST oficial (`/api/file/{id}/info`).
  - **Gofile, UploadEE, MediaFire, AnonFiles**: Validación HTTP asíncrona concurrente (`httpx`) con análisis heurístico de páginas de caída y respuestas 404/410/451.
- Resultados consolidados sobre los 60 enlaces auditados:
  - **Tasa de Supervivencia Global**: 46.67%
  - **Enlaces Activos (ALIVE)**: 28 enlaces (MEGA: 18, Gofile: 5, PixelDrain: 2, UploadEE: 1, MediaFire: 1, AnonFiles: 1).
  - **Enlaces Caídos (DEAD)**: 29 enlaces (MEGA: 24, AnonFiles: 6, UploadEE: 2).
  - **Retirados por DMCA/TOS (DMCA_REMOVED)**: 3 enlaces (MEGA).
- Endpoints:
  - `POST /links/check`: Ejecución controlada con semáforo de concurrencia y actualización atómica en MongoDB.
  - `GET /links/stats`: Consulta instantánea de estadísticas agregadas de salud de enlaces.

---

## 13. Despliegue en Kubernetes (K3s), CI/CD con GHCR y Exposición con Tailscale Funnel

El sistema se migró a producción en **Kubernetes (k3s)** bajo el namespace `poc-scraper`:

1. **Persistencia y Base de Datos**:
   - `mongodb-scraper`: StatefulSet MongoDB 7.0 con volumen persistente de 10GB (`local-path-provisioner`).
   - Migración automática de datos ejecutada desde Docker (`poc_scraper_db`) hacia K8s mediante [`scripts/migrate_mongo_to_k8s.sh`](scripts/migrate_mongo_to_k8s.sh), preservando los 296 posts unificados y sus métricas CTI.
2. **Empaquetado y CI/CD**:
   - Pipeline de GitHub Actions ([`.github/workflows/deploy-production.yml`](.github/workflows/deploy-production.yml)) ejecutado en el runner self-hosted `aaghp-14server`.
   - Compilación y publicación automática en **GitHub Packages (GHCR)**: `ghcr.io/savaged-22/poc-scraper:<sha>` y `:latest`.
3. **Exposición Nativa vía Tailscale Kubernetes Operator (Directo al Pod/Servicio)**:
   - Se instaló el **Tailscale Kubernetes Operator** en este cluster K3s (`kube-system/tailscale-operator`), autenticado mediante OAuth Client con permisos completos y tag `tag:k8s-operator`.
   - Se configuró el recurso Ingress nativo [`k8s/backend-ingress.yaml`](k8s/backend-ingress.yaml) con `ingressClassName: tailscale` y la anotación `tailscale.com/funnel: "true"`.
   - El operador aprovisionó automáticamente el pod proxy `ts-poc-scraper-ingress`, emitió el certificado SSL oficial de **Let's Encrypt** y publicó el nodo en MagicDNS sin requerir ninguna authKey manual.
   - **URL Pública y Directa del Servicio**:
     - Endpoint Base: `https://poc-scraper.tail09c500.ts.net/`
     - Health check: `https://poc-scraper.tail09c500.ts.net/health`
     - Métricas de Inteligencia: `https://poc-scraper.tail09c500.ts.net/normalized/stats`
     - Inferencia ML en tiempo real: `POST https://poc-scraper.tail09c500.ts.net/ml/predict`
     - Supervivencia de Enlaces CTI: `https://poc-scraper.tail09c500.ts.net/links/stats`
     - Descarga de Datasets: `https://poc-scraper.tail09c500.ts.net/normalized/export?format=jsonl`





