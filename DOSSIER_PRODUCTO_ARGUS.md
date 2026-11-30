# ARGUS — Advanced Reconnaissance & Gathering of Underground Sources
## Documento de Arquitectura, Pipeline Post-Ingesta y Modelos de Inteligencia Artificial

---

## 1. Identidad y Visión del Producto

### 1.1. Definición
**ARGUS** es una plataforma distribuida de **Cyber Threat Intelligence (CTI)** diseñada para la vigilancia, extracción automatizada, normalización forense y clasificación mediante Machine Learning de amenazas en foros clandestinos, mercados de la deep web y canales de distribución de datos filtrados.

Inspirado en la figura mitológica de *Argos Panoptes* —el guardián de cien ojos que nunca descansa—, el sistema proporciona **visibilidad panóptica** sobre ecosistemas adversarios donde actores maliciosos intercambian credenciales, bases de datos gubernamentales y corporativas, accesos iniciales (*Initial Access Brokers*) y herramientas de intrusión.

### 1.2. Problema que Resuelve
1. **Pérdida de Contexto por Argot Criminal:** Los foros clandestinos (particularmente rusos y de habla eslava) utilizan jerga operativa (*slang* como *пробив, обнал, дедик, слив, отработка*) que los traductores automáticos convencionales corrompen, generando falsos negativos en los analistas de seguridad.
2. **Estructura Caótica y Destructiva:** Los scrapers genéricos aplanan tablas, eliminan sangrías en muestras CSV o SQL y descartan bloques de código donde residen los datos críticos.
3. **Volatilidad Extrema de Enlaces:** Los archivos filtrados en servicios en la nube (*MEGA, AnonFiles, Gofile, PixelDrain*) son dados de baja rápidamente por reclamos DMCA o abusos de servicio. Sin un validador en tiempo real, los equipos forenses persiguen rastros muertos.
4. **Sobrecarga de Ruido Comunitario:** Más del 70% de las publicaciones en foros corresponden a comentarios triviales (*"thanks for sharing"*, *"vouch +1"*). Se requiere filtrado inteligente para separar el ruido de las amenazas reales.

---

## 2. Arquitectura Global del Sistema

```mermaid
flowchart TD
    subgraph INGESTION["1. Capa de Ingesta y Anti-Detección"]
        A1[Fuentes: Hard-TM, Cracked, DarknetArmy, Niflheim] --> A2[Motor de Adaptadores Multi-Portal]
        A2 --> A3[Inyección de Sesión / Cookies en Memoria]
        A3 --> A4[WorkerManager + Semáforos de Concurrencia]
    end

    subgraph POST_INGESTION["2. Pipeline Post-Ingesta (ETL Forense)"]
        A4 --> B1[Extracción No Destructiva de Bloques de Código]
        B1 --> B2[Limpieza Forense de Ruido de Foros]
        B2 --> B3[Desofuscación de Jerga: Glosario Regex + Gemini API]
        B3 --> B4[Clasificación de Enlaces: Descargas vs Contactos]
        B4 --> B5[Parser Temporal Relativo UTC]
    end

    subgraph STORAGE["3. Almacén Canónico"]
        B5 --> C1[(unified_threat_posts: MongoDB 7.0)]
    end

    subgraph ML_ENGINE["4. Motor de Inteligencia y Machine Learning"]
        C1 --> D1[TF-IDF N-Gramas 1-2 + Logistic Regression]
        D1 --> D2[Inferencia en Tiempo Real ~1ms: POST /ml/predict]
        D2 --> D3[Cálculo de Severidad Contextual 0-100]
        D2 --> D4[Recomendaciones Tácticas Automatizadas]
        C1 --> D5[Auditor Asíncrono de Enlaces: Link Checker Worker]
        D5 --> C1
    end

    subgraph EXPORT_DELIVERY["5. Capa de Entrega y Consumo"]
        C1 --> E1[Exportador Tabular: Parquet, JSONL, CSV]
        D2 --> E2[API REST FastAPI en K8s]
        D5 --> E2
        E2 --> E3[Tailscale Operator: Ingress con Funnel Público SSL]
        E3 --> E4([Analistas de CTI / SOC / Modelos Externos])
    end

    style INGESTION fill:#1e293b,stroke:#3b82f6,stroke-width:2px,color:#fff
    style POST_INGESTION fill:#0f172a,stroke:#06b6d4,stroke-width:2px,color:#fff
    style STORAGE fill:#1e1e38,stroke:#8b5cf6,stroke-width:2px,color:#fff
    style ML_ENGINE fill:#311b92,stroke:#d946ef,stroke-width:2px,color:#fff
    style EXPORT_DELIVERY fill:#064e3b,stroke:#10b981,stroke-width:2px,color:#fff
```

---

## 3. Pipeline Post-Ingesta (Tratamiento Forense de Datos)

El pipeline post-ingesta se diseñó con un enfoque **no destructivo** que transforma texto caótico en artefactos normalizados listos para auditoría y Data Science.

```mermaid
sequenceDiagram
    participant Raw as Post Crudo de Foro
    participant Cleaner as cleaner.py
    participant Slang as glossary.py
    participant Trans as translator.py
    participant Pipe as pipeline.py
    participant DB as MongoDB (unified_threat_posts)

    Raw->>Cleaner: Texto HTML original
    Cleaner->>Cleaner: Preservar saltos de línea y code blocks (<pre>, <code>)
    Cleaner->>Cleaner: Clasificar URLs (Descarga vs Redes/Telegram)
    Cleaner->>Cleaner: Extraer heurísticas (conteo registros, mail:pass)
    Cleaner->>Slang: Texto limpio
    Slang->>Slang: Detección y enmascaramiento (__SLANG_X__) de jerga rusa
    Slang->>Trans: Texto enmascarado
    Trans->>Trans: Gemini 1.5 Flash API (o Glosario Local si no hay API key)
    Trans->>Pipe: Texto traducido y des-enmascarado
    Pipe->>Pipe: Parseo de fechas relativas (ej. "11 hours ago" -> UTC ISO)
    Pipe->>Pipe: Asignación de Canonical ID (portal_threadId_postId)
    Pipe->>DB: Inserción idempotente (upsert)
```

### 3.1. Pasos del Pipeline:

1. **Preservación Estructural:** A diferencia de scrapers comunes que ejecutan `re.sub(r'\s+', ' ', text)`, ARGUS utiliza `soup.get_text("\n", strip=True)` y extrae selectores de bloques de código (`.bbCodeBlock--code`, `<pre>`, `<code>`), preservando esquemas SQL, cabeceras CSV y líneas `mail:pass`.
2. **Inyección de Glosario y Traducción Neuronal Híbrida:**
   * **Nivel 1 (Enmascaramiento):** Detecta raíces gramaticales rusas (*клад, пробив, обнал, дроп, закладчик, забугор, слив, отработка, крипт, дедик*) mediante expresiones regulares tolerantes a declinaciones y las reemplaza por tokens protegidos.
   * **Nivel 2 (Traducción Cero-Carga):** Emplea la API en la nube de Google Gemini 1.5 Flash cuando hay conectividad, trasladando el cómputo pesado de IA fuera del servidor local para proteger la memoria RAM y la sesión remota. Si no hay conexión o no hay API key, se activa el fallback local por reemplazo contextual seguro.
3. **Minería y Clasificación de Enlaces:**
   * **`download_links`:** Identifica servidores de alojamiento temporal (MEGA, AnonFiles, Gofile, PixelDrain, UploadEE, MediaFire) y extrae textos de anclaje para conocer nombres de archivos comprimidos.
   * **`contact_channels`:** Aísla identificadores y canales de Telegram (`t.me/...`, `telegram.me/...`), servidores de Discord, correos electrónicos y direcciones Tox/Jabber.
4. **Extracción Heurística de Métricas de Amenaza:**
   * Patrones de combolists (`mail:pass`, `user:pass`).
   * Extracción cuantitativa de registros mediante regex numérico multiformato (`5kkk`, `1.2M`, `500,000`, `35k lines`).
   * Detección de extensiones de datos (`.sql`, `.csv`, `.combo`, `.txt`, `.log`, `.rar`, `.zip`).
5. **Normalización Temporal Universal:**
   * Conversión de formatos relativos de foro (*"Yesterday at 04:15 PM"*, *"11 hours ago"*, *"06:26 AM - 06 November, 2026"*) a marcas de tiempo estándar ISO-8601 en UTC.

---

## 4. Modelos de Machine Learning e Inteligencia Artificial

ARGUS cuenta con un subsistema de ML entrenado específicamente sobre publicaciones underground, optimizado para **latencias de inferencia de 1 milisegundo** y un consumo de memoria inferior a 2 MB en CPU.

### 4.1. Clasificador Supervisado CTI (`cti_classifier.joblib`)

* **Tipo de Tarea:** Clasificación multiclase en 5 categorías tácticas:
  * `DATABASE_LEAK`: Filtraciones de bases de datos empresariales, gubernamentales o de e-commerce.
  * `CREDENTIAL_COMBO`: Listas de credenciales de acceso masivo para ataques de *Credential Stuffing*.
  * `TOOL_OR_EXPLOIT`: Herramientas de hacking, *checkers*, *bruteforcers* o exploits.
  * `GENERAL_UNDERGROUND`: Servicios, discusiones operativas, solicitudes de compras o anuncios generales.
  * `COMMUNITY_REPLY`: Interacciones de soporte, agradecimientos o respuestas cortas de la comunidad.
* **Pipeline del Modelo:**
  1. **Vectorizador:** `TfidfVectorizer` con n-gramas `(1, 2)`, 2,500 características máximas, término de frecuencia sublineal (`sublinear_tf=True`) y tokenizador tolerante a caracteres alfanuméricos internacionales.
  2. **Estimador:** `LogisticRegression` ponderado (`class_weight='balanced'`), optimizador L-BFGS, regularización $C=1.5$.
* **Métricas de Evaluación Obtenidas (Conjunto de Prueba Estratificado):**
  * **Accuracy Global:** **85.0%**
  * **Weighted F1-Score:** **0.8545**

| Categoría | Precisión | Recall | F1-Score | Soporte |
| :--- | :---: | :---: | :---: | :---: |
| **DATABASE_LEAK** | **85.7%** | **100.0%** | **0.9231** | 6 |
| **CREDENTIAL_COMBO** | **100.0%** | **76.5%** | **0.8667** | 17 |
| **GENERAL_UNDERGROUND** | **90.0%** | **90.0%** | **0.9000** | 30 |
| **COMMUNITY_REPLY** | **55.6%** | **83.3%** | **0.6667** | 6 |

### 4.2. Motor de Severidad Contextual y Recomendación Táctica

El módulo de inferencia no se limita a predecir una etiqueta; calcula una puntuación de impacto de 0 a 100 y asigna una acción automatizada:

$$Severidad = \max(BaseCategorySeverity, HeuristicImpact) + RecordVolumeBonus$$

* `DATABASE_LEAK` $\rightarrow$ Severidad $\ge 85$ $\rightarrow$ Acción: `ALERT_CRITICAL_DATABASE_BREACH`
* `CREDENTIAL_COMBO` $\rightarrow$ Severidad $\ge 75$ $\rightarrow$ Acción: `ALERT_CREDENTIAL_STUFFING_RISK`
* `TOOL_OR_EXPLOIT` $\rightarrow$ Severidad $\ge 70$ $\rightarrow$ Acción: `INVESTIGATE_MALWARE_OR_EXPLOIT`
* Publicaciones con $> 100,000$ registros estimados reciben automáticamente $+10$ puntos de severidad (hasta 100).
* `COMMUNITY_REPLY` $\rightarrow$ Severidad $15$ $\rightarrow$ Acción: `IGNORE_COMMUNITY_CHATTER`

---

## 5. Auditoría Automatizada del Ciclo de Vida de Enlaces

Los enlaces de descarga son artefactos perecederos. ARGUS incluye un **Link Checker Asíncrono** concurrente con semáforo de red que inspecciona la disponibilidad real de los archivos sin descargar el payload completo (previniendo infecciones de malware y saturación de ancho de banda).

### 5.1. Mecanismo de Verificación por Servicio:
* **MEGA (`mega.nz` / `mega.co.nz`):** Consulta directa a su API JSON ligera (`POST https://g.api.mega.co.nz/cs?id=0`). Determina disponibilidad en milisegundos, extrae el peso exacto del archivo en bytes (`s`) y distingue entre archivos borrados (`-9` / `-2`) y bloqueos por infracción legal de TOS/DMCA (`-11` / `-16`).
* **PixelDrain (`pixeldrain.com`):** Consulta a su API REST oficial (`/api/file/{id}/info`). Extrae nombre del archivo original, tamaño y fecha de subida.
* **Gofile, UploadEE, AnonFiles, MediaFire:** Inspección HTTP asíncrona (`httpx`) con análisis de códigos de respuesta (`404`, `410`, `451`) y heurísticas de texto para detectar páginas de error.

### 5.2. Hallazgos en el Dataset Actual:
* **Total de enlaces auditados:** 60 enlaces en 58 posts de amenazas.
* **Tasa de Supervivencia Global:** **46.67%** (28 enlaces activos vs 29 caídos y 3 retirados por DMCA).
* **Sobrevivencia por Servicio:**
  * **Gofile:** 100% (5/5 activos)
  * **PixelDrain:** 100% (2/2 activos)
  * **MediaFire:** 100% (1/1 activo)
  * **MEGA:** 42.9% (18 activos, 24 muertos)
  * **UploadEE:** 33.3% (1 activo, 2 muertos)
  * **AnonFiles:** 14.3% (1 activo en mirror nuevo, 6 dominios extintos)

---

## 6. Ecosistema de Datos y Exportación (Data Science Ready)

Para equipos de investigación o integración con modelos externos (Jupyter, PyTorch, BigQuery, Snowflake), el endpoint `/normalized/export` transforma el modelo canónico anidado en una estructura tabular plana con 21 columnas:

```
[id, portal, post_type, title, author, author_reputation, author_is_op, published_at,
 language, text_clean, text_translated_es, has_code_block, has_download_link,
 download_links_count, download_services, has_credentials_pattern, detected_slang,
 detected_file_formats, estimated_record_count, label_category, severity_score]
```

Formatos soportados nativamente en disco y descarga:
1. **Apache Parquet (`.parquet`):** Formato columnar comprimido mediante PyArrow, optimizado para alto rendimiento y bajo tamaño (195 KB para la totalidad de registros).
2. **JSON Lines (`.jsonl`):** Un objeto JSON por línea, estándar de la industria para entrenamiento de LLMs y pipelines de Hugging Face.
3. **CSV (`.csv`):** Compatible con hojas de cálculo, Pandas y librerías analíticas estándar.

---

## 7. Despliegue Cloud-Native y Exposición en Kubernetes

ARGUS opera en un clúster **K3s (v1.35.5)** bajo una arquitectura completamente contenerizada y segura:

```
                     Internet (Tráfico Público Cifrado)
                                    │
                                    ▼ (HTTPS Let's Encrypt - Puerto 443)
                   https://poc-scraper.tail09c500.ts.net
                                    │
        ┌───────────────────────────┴───────────────────────────┐
        │ Cluster Kubernetes (K3s)                              │
        │                                                       │
        │  [Tailscale Kubernetes Operator]                      │
        │           │ (Aprovisionamiento dinámico vía OAuth)    │
        │           ▼                                           │
        │  [Pod Proxy: ts-poc-scraper-ingress]                  │
        │           │                                           │
        │           ▼ (Enrutamiento interno ClusterIP)          │
        │  [Service: poc-scraper-service:8300]                  │
        │           │                                           │
        │           ▼                                           │
        │  [Deployment: poc-scraper-backend] (FastAPI)          │
        │           │                                           │
        │           ▼ (Conexión autenticada ClusterIP:27017)    │
        │  [StatefulSet: mongodb-scraper] (10GB Local-Path PVC) │
        └───────────────────────────────────────────────────────┘
```

### 7.1. Aspectos Clave de la Infraestructura:
* **Tailscale Kubernetes Operator:** Autenticado vía OAuth Client (`tag:k8s-operator`), gestiona automáticamente certificados Let's Encrypt y registra el MagicDNS del servicio sin necesidad de exponer puertos del servidor host ni modificar Traefik.
* **Persistencia Robusta:** MongoDB corre como `StatefulSet` montado sobre volúmenes persistentes gestionados por `local-path-provisioner`.
* **CI/CD Automatizado:** Pipeline en GitHub Actions conectado a un runner *self-hosted* en la máquina física, que compila la imagen en **GitHub Container Registry (GHCR)** y ejecuta los despliegues sin intervención manual.

---

## 8. Catálogo de Endpoints de Producción

| Endpoint | Método | Función Principal |
| :--- | :---: | :--- |
| `https://poc-scraper.tail09c500.ts.net/health` | GET | Healthcheck de base de datos, workers y adaptadores |
| `https://poc-scraper.tail09c500.ts.net/analysis/comprehensive` | GET | Informe analítico completo en 6 dimensiones CTI |
| `https://poc-scraper.tail09c500.ts.net/analysis/wordcloud` | GET | Pesos y frecuencias de términos clave para Word Cloud |
| `https://poc-scraper.tail09c500.ts.net/links/stats` | GET | Auditoría de supervivencia de enlaces de exfiltración |
| `https://poc-scraper.tail09c500.ts.net/ml/metrics` | GET | Matriz de clasificación, exactitud y F1-score del modelo |
| `https://poc-scraper.tail09c500.ts.net/ml/predict` | POST | Inferencia de clasificación y severidad en tiempo real |
| `https://poc-scraper.tail09c500.ts.net/ml/train` | POST | Reentrenamiento en caliente del modelo supervisado |
| `https://poc-scraper.tail09c500.ts.net/normalized/all` | GET | Extracción de todos los posts procesados (sin paginar) |
| `https://poc-scraper.tail09c500.ts.net/normalized/export` | GET | Descarga de datasets tabulares (`jsonl`, `parquet`, `csv`) |
| `https://poc-scraper.tail09c500.ts.net/scrape/direct` | POST | Extracción síncrona en caliente por URL o ID de hilo |
| `https://poc-scraper.tail09c500.ts.net/search` | POST | Búsqueda asíncrona distribuida por palabra clave |

---

## 9. Próximos Horizontes de Desarrollo (Roadmap)

1. **Búsqueda Semántica Vectorial (Embeddings):**
   * Integración de modelos de embeddings compactos (*BGE-Small-EN* o *Sentence-Transformers*) respaldados por una base vectorial ligera (Qdrant o Milvus) para detectar amenazas similares semánticamente, superando la búsqueda por palabras clave.
2. **Monitoreo Proactivo de Canales de Telegram / Discord:**
   * Adaptadores específicos para scraping continuo de los 46 canales de Telegram clandestinos identificados durante el análisis de correlación cruzada.
3. **Grafo de Relaciones de Amenazas (Threat Actor Graph):**
   * Mapeo en grafos (NetworkX / Neo4j) que interconecte autores idénticos o recurrentes en diferentes foros a través de sus billeteras cripto compartidas, alias de Telegram y cuentas bancarias de cobro (*дропы*).
