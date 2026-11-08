import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

from .adapters import registry
from .config import settings
from .database import mongo_repo
from .models import (
    DirectScrapeRequest,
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
