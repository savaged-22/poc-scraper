import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from .adapters import registry
from .config import settings
from .database import mongo_repo
from .models import (
    DirectScrapeRequest,
    LinkCheckRequest,
    MLPredictRequest,
    ScrapeThreadRequest,
    ScrapeUrlRequest,
    ScrapingTask,
    SearchJob,
    SearchRequest,
)
from .orchestrator import Orchestrator
from .queue import TaskQueue
from .scraper import RealScraper
from .security import CookieManager
from .worker import WorkerManager
from .ml import (
    cti_predictor,
    export_dataset,
    get_link_health_stats,
    run_link_health_check,
    train_threat_classifier,
)

logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s "
        "%(levelname)s "
        "%(name)s "
        "%(message)s"
    ),
)
logger = logging.getLogger("scraper-api")

queue = TaskQueue(max_size=settings.queue_max_size)
orchestrator = Orchestrator(queue)
scraper = RealScraper()

worker_manager = WorkerManager(
    queue,
    scraper,
    orchestrator.tasks,
    orchestrator.searches,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Iniciando servicio de scraping...")
    await worker_manager.start()
    yield
    logger.info("Deteniendo servicio de scraping...")
    await worker_manager.stop()


app = FastAPI(
    title=settings.app_name,
    description="Servicio distribuido de scraping para investigación en foros de ciberseguridad.",
    version="2.0.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health():
    db_health = await mongo_repo.health_check()
    return {
        "status": "ok",
        "workers": worker_manager.worker_count,
        "active_tasks": worker_manager.active_tasks,
        "queue_size": worker_manager.queue_size,
        "portals": registry.list_portals(),
        "database": db_health,
    }


@app.get("/portals")
async def get_portals():
    """
    Lista los portales registrados y sus límites de concurrencia.
    """
    portals = registry.list_portals()
    return {
        "portals": [
            {
                "name": p,
                "concurrency_limit": settings.get_portal_limit(p),
            }
            for p in portals
        ]
    }


@app.post(
    "/search",
    response_model=SearchJob,
    summary="Búsqueda por término en múltiples portales",
)
async def create_search(request: SearchRequest):
    return await orchestrator.create_search(request)


@app.post(
    "/scrape/url",
    response_model=SearchJob,
    summary="Scrapeo directo de una URL específica",
)
async def scrape_url(request: ScrapeUrlRequest):
    try:
        return await orchestrator.create_url_scrape(request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post(
    "/scrape/thread",
    response_model=SearchJob,
    summary="Scrapeo de un hilo por ID en un portal específico",
)
async def scrape_thread(request: ScrapeThreadRequest):
    try:
        return await orchestrator.create_thread_scrape(request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get(
    "/search/{search_id}",
    response_model=SearchJob,
    summary="Estado de un trabajo de búsqueda o scrapeo",
)
async def get_search(search_id: str):
    job = orchestrator.get_search(search_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado")
    return job


@app.get(
    "/task/{task_id}",
    response_model=ScrapingTask,
    summary="Estado y resultados de una tarea individual",
)
async def get_task(task_id: str):
    task = orchestrator.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Tarea no encontrada")
    return task


@app.post(
    "/scrape/direct",
    summary="Scrapeo directo e inmediato (síncrono, ideal para pruebas rápidas y depuración)",
)
async def scrape_direct(request: DirectScrapeRequest):
    """
    Ejecuta el adaptador directamente y retorna los datos extraídos de inmediato
    sin pasar por la cola de workers.
    """
    portal = request.portal
    if not portal and request.url:
        portal = registry.detect_portal_by_url(request.url)

    if not portal:
        raise HTTPException(
            status_code=400,
            detail="No se pudo determinar el portal. Especifique 'portal' o use una URL reconocida.",
        )

    adapter = registry.get(portal)
    if not adapter:
        raise HTTPException(
            status_code=404,
            detail=f"No hay adaptador configurado para el portal: '{portal}'. Disponibles: {registry.list_portals()}",
        )

    try:
        if request.url:
            items = await adapter.scrape_url(request.url)
        elif request.thread_id:
            items = await adapter.scrape_thread(request.thread_id)
        else:
            raise HTTPException(
                status_code=400,
                detail="Debe proporcionar al menos 'url' o 'thread_id'.",
            )

        saved_count = 0
        if request.save_to_db:
            saved_count = await mongo_repo.save_items(portal, items)
            # Enriquecimiento y normalización automática hacia unified_threat_posts
            try:
                from .normalizer.pipeline import normalizer
                db = mongo_repo.get_sync_db()
                if db is not None:
                    for item in items:
                        norm_doc = await normalizer.normalize(item.model_dump(mode="json"), portal_fallback=portal)
                        db["unified_threat_posts"].update_one(
                            {"_id": norm_doc["_id"]},
                            {"$set": norm_doc},
                            upsert=True,
                        )
            except Exception as e:
                logger.warning(f"Error normalizando en caliente para {portal}: {e}")

        return {
            "portal": portal,
            "target": request.url or request.thread_id,
            "count": len(items),
            "saved_to_db": saved_count,
            "items": [item.model_dump(mode="json") for item in items],
        }
    except Exception as exc:
        logger.error(f"Error en scrape_direct para {portal}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@app.get(
    "/portals/{portal}/status",
    summary="Verifica la configuración y presencia de cookies de un portal",
)
async def get_portal_status(portal: str):
    adapter = registry.get(portal)
    if not adapter:
        raise HTTPException(status_code=404, detail=f"Portal '{portal}' no encontrado")

    cookies = CookieManager.load_cookies_for_portal(portal)
    doc_count = await mongo_repo.count_items(portal)

    return {
        "portal": portal,
        "base_url": adapter.base_url,
        "concurrency_limit": settings.get_portal_limit(portal),
        "has_cookies": bool(cookies),
        "cookies_loaded": len(cookies),
        "cookie_names": list(cookies.keys()),
        "total_documents_in_db": doc_count,
    }


@app.get(
    "/dataset/{portal}",
    summary="Consulta los documentos guardados en MongoDB para un portal",
)
async def get_dataset(portal: str, limit: int = 50, skip: int = 0):
    adapter = registry.get(portal)
    if not adapter:
        raise HTTPException(status_code=404, detail=f"Portal '{portal}' no encontrado")

    docs = await mongo_repo.get_items(portal, limit=limit, skip=skip)
    total = await mongo_repo.count_items(portal)

    return {
        "portal": portal,
        "total": total,
        "skip": skip,
        "limit": limit,
        "count": len(docs),
        "documents": docs,
    }


@app.get(
    "/dataset/{portal}/stats",
    summary="Estadísticas de la colección en MongoDB para un portal",
)
async def get_dataset_stats(portal: str):
    adapter = registry.get(portal)
    if not adapter:
        raise HTTPException(status_code=404, detail=f"Portal '{portal}' no encontrado")

    total = await mongo_repo.count_items(portal)
    latest_items = await mongo_repo.get_items(portal, limit=1)

    latest_date = latest_items[0].get("scraped_at") if latest_items else None

    return {
        "portal": portal,
        "total_documents": total,
        "latest_scraped_at": latest_date,
    }


@app.get("/metrics", summary="Métricas de rendimiento y tiempos de respuesta")
async def metrics():
    return worker_manager.metrics()


# ==========================================
# ENDPOINTS DE NORMALIZACIÓN Y MACHINE LEARNING
# ==========================================

@app.post(
    "/normalize/run",
    summary="Ejecuta el pipeline de normalización y traducción CTI sobre las colecciones raw",
)
async def trigger_normalization(limit_per_portal: int = None):
    """
    Lee todas las colecciones 'portal_*', limpia el texto, estandariza fechas a UTC,
    clasifica tipo de post (OP vs Reply), traduce y protege jerga rusa, clasifica enlaces
    y upserta en la colección canónica 'unified_threat_posts'.
    """
    from .normalizer.migration import run_full_normalization

    db = mongo_repo.get_sync_db()
    if db is None:
        raise HTTPException(
            status_code=500, detail="No se pudo obtener conexión a MongoDB."
        )

    try:
        stats = await run_full_normalization(db, limit_per_portal=limit_per_portal)
        return {
            "status": "success",
            "message": "Pipeline de normalización completado con éxito.",
            "stats": stats,
        }
    except Exception as exc:
        logger.error(f"Error en trigger_normalization: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@app.get(
    "/normalized/posts",
    summary="Consulta los documentos canónicos en 'unified_threat_posts' con filtros de ML",
)
async def get_normalized_posts(
    portal: str = None,
    post_type: str = None,
    category: str = None,
    has_download_link: bool = None,
    limit: int = 50,
    skip: int = 0,
):
    docs = await mongo_repo.get_normalized_items(
        portal=portal,
        post_type=post_type,
        category=category,
        has_download_link=has_download_link,
        limit=limit,
        skip=skip,
    )
    total = await mongo_repo.count_normalized_items({
        **({"portal": portal} if portal else {}),
        **({"post_type": post_type} if post_type else {}),
        **({"ml_features.rule_based_category": category} if category else {}),
        **({"ml_features.has_download_link": has_download_link} if has_download_link is not None else {}),
    })

    return {
        "total": total,
        "count": len(docs),
        "skip": skip,
        "limit": limit,
        "documents": docs,
    }


@app.get(
    "/normalized/stats",
    summary="Métricas agregadas del dataset canónico 'unified_threat_posts' para ML",
)
async def get_normalized_stats():
    stats = await mongo_repo.get_normalized_stats()
    return stats


@app.get(
    "/normalized/all",
    summary="Consulta TODOS los documentos del dataset unificado sin límite de paginación",
)
async def get_all_normalized_posts(
    portal: str = None,
    post_type: str = None,
    category: str = None,
    has_download_link: bool = None,
):
    """
    Retorna la totalidad de los documentos procesados en 'unified_threat_posts'.
    Sin límites de paginación, con filtros opcionales por portal, tipo de post y categoría.
    """
    docs = await mongo_repo.get_normalized_items(
        portal=portal,
        post_type=post_type,
        category=category,
        has_download_link=has_download_link,
        limit=0,  # 0 indica sin límite
        skip=0,
    )
    return {
        "total_documents": len(docs),
        "portal_filter": portal or "TODOS",
        "post_type_filter": post_type or "TODOS",
        "documents": docs,
    }


@app.get(
    "/analysis/comprehensive",
    summary="Genera el análisis profundo de CTI en 6 dimensiones sobre todos los datos",
)
async def get_comprehensive_cti_analysis():
    """
    Ejecuta el análisis de Inteligencia de Amenazas cubriendo:
    1. Perfilamiento de Actores
    2. Infraestructura y Exfiltración
    3. Geografía y Victimología
    4. Dimensiones del Impacto y Formatos
    5. Ciclo de Vida del Enlace (Respuestas / Sentiment)
    6. Correlación Cruzada entre Plataformas
    """
    from .normalizer.analyzer import generate_comprehensive_cti_report

    db = mongo_repo.get_sync_db()
    if db is None:
        raise HTTPException(
            status_code=500, detail="No se pudo conectar a MongoDB para el reporte analítico."
        )

    return generate_comprehensive_cti_report(db)


@app.get(
    "/analysis/wordcloud",
    summary="Genera frecuencias de términos, categorías CTI y pesos para Word Cloud",
)
async def get_wordcloud_data(
    portal: str = None,
    post_type: str = None,
    min_freq: int = 3,
    top_n: int = 80,
):
    from .normalizer.analyzer import analyze_posts_vocabulary

    db = mongo_repo.get_sync_db()
    if db is None:
        raise HTTPException(
            status_code=500, detail="No se pudo conectar a MongoDB para el análisis de texto."
        )

    return analyze_posts_vocabulary(
        db,
        portal=portal,
        post_type=post_type,
        min_freq=min_freq,
        top_n=top_n,
    )


# ==========================================
# MACHINE LEARNING & DATASET EXPORT ENDPOINTS (PASO 1 & 2)
# ==========================================

@app.get(
    "/normalized/export",
    summary="Exporta el dataset 'unified_threat_posts' en formatos estándar para Data Science (JSONL, Parquet, CSV)",
)
async def export_normalized_dataset(
    format: str = "jsonl",
    post_type: str = "ORIGINAL_POST",
    portal: str = None,
    download: bool = True,
):
    """
    Exporta documentos canónicos normalizados y estructurados para investigación en Data Science y NLP.
    Formatos soportados: 'jsonl', 'parquet', 'csv'.
    """
    db = mongo_repo.get_sync_db()
    if db is None:
        raise HTTPException(
            status_code=500, detail="No se pudo conectar a MongoDB para la exportación."
        )

    try:
        res = export_dataset(
            db,
            format_type=format,
            post_type=post_type,
            portal=portal,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error durante exportación: {str(e)}")

    if res.get("status") == "empty":
        return res

    file_path = res["file_path"]
    file_name = res["file_name"]

    if download:
        media_types = {
            "jsonl": "application/x-jsonlines",
            "parquet": "application/octet-stream",
            "csv": "text/csv",
        }
        return FileResponse(
            path=file_path,
            filename=file_name,
            media_type=media_types.get(format.lower(), "application/octet-stream"),
        )

    return res


@app.post(
    "/ml/predict",
    summary="Clasifica en tiempo real una publicación o texto libre en categorías de Inteligencia de Amenazas (CTI)",
)
async def predict_threat_category(request: MLPredictRequest):
    """
    Inferencia de baja latencia (~1ms) utilizando el modelo supervisado TF-IDF + LogisticRegression.
    Retorna la categoría estimada, probabilidad, severidad contextual (0-100) y recomendación de respuesta.
    """
    try:
        result = cti_predictor.predict(text=request.text, title=request.title)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error durante la inferencia ML: {str(e)}")


@app.post(
    "/ml/train",
    summary="Reentrena el clasificador supervisado de CTI con todos los datos disponibles en MongoDB",
)
async def trigger_model_training(min_samples_per_class: int = 3):
    """
    Ejecuta el pipeline de reentrenamiento de Scikit-Learn sobre 'unified_threat_posts'.
    Actualiza el artefacto serializado 'cti_classifier.joblib' y recarga el predictor en memoria sin reiniciar el servicio.
    """
    db = mongo_repo.get_sync_db()
    if db is None:
        raise HTTPException(
            status_code=500, detail="No se pudo conectar a MongoDB para el reentrenamiento."
        )

    try:
        metrics = train_threat_classifier(db, min_samples_per_class=min_samples_per_class)
        cti_predictor._load_model()
        return metrics
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error en el reentrenamiento: {str(e)}")


@app.get(
    "/ml/metrics",
    summary="Consulta las métricas y desempeño de evaluación del clasificador CTI actual",
)
async def get_model_metrics():
    """
    Retorna la matriz de confusión, precisión, recall y F1-score del modelo entrenado.
    """
    from pathlib import Path
    import json
    metrics_path = Path(__file__).resolve().parent / "ml" / "models" / "training_metrics.json"
    if not metrics_path.exists():
        raise HTTPException(
            status_code=404, detail="No hay métricas de entrenamiento disponibles. Ejecute /ml/train primero."
        )

    with open(metrics_path, "r", encoding="utf-8") as f:
        return json.load(f)


# ==========================================
# LINK LIFECYCLE & EXFILTRATION HEALTH ENDPOINTS (PASO 3)
# ==========================================

@app.post(
    "/links/check",
    summary="Ejecuta la auditoría activa del ciclo de vida de los enlaces de exfiltración (MEGA, AnonFiles, Gofile, PixelDrain)",
)
async def check_download_links_lifecycle(request: LinkCheckRequest = None):
    """
    Verifica asíncronamente el estado de los enlaces almacenados en 'artifacts.download_links'.
    Detecta enlaces caídos (DEAD), bloqueos legales (DMCA_REMOVED), timeouts y enlaces activos (ALIVE).
    Actualiza de forma persistente cada documento en MongoDB.
    """
    db = mongo_repo.get_sync_db()
    if db is None:
        raise HTTPException(
            status_code=500, detail="No se pudo conectar a MongoDB para verificar enlaces."
        )

    req = request or LinkCheckRequest()
    try:
        result = await run_link_health_check(
            db,
            limit=req.limit,
            portal=req.portal,
            force_recheck=req.force_recheck,
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error en la verificación de enlaces: {str(e)}")


@app.get(
    "/links/stats",
    summary="Métricas agregadas sobre la tasa de supervivencia de enlaces de descarga y desglose por servicio",
)
async def get_links_health_summary():
    """
    Consulta inmediata sin llamadas de red: retorna la proporción de enlaces vivos vs caídos y el detalle por servidor.
    """
    db = mongo_repo.get_sync_db()
    if db is None:
        raise HTTPException(
            status_code=500, detail="No se pudo conectar a MongoDB para consultar métricas de enlaces."
        )

    return get_link_health_stats(db)

