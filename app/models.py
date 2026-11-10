from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SearchStatus(str, Enum):
    CREATED = "CREATED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"


class TaskType(str, Enum):
    SEARCH = "SEARCH"
    SCRAPE_URL = "SCRAPE_URL"
    SCRAPE_THREAD = "SCRAPE_THREAD"


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    portals: list[str] | None = None


class ScrapeUrlRequest(BaseModel):
    url: str = Field(min_length=1)
    portal: str | None = None


class ScrapeThreadRequest(BaseModel):
    portal: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)


class DirectScrapeRequest(BaseModel):
    url: str | None = None
    portal: str | None = None
    thread_id: str | None = None
    save_to_db: bool = True


class ScrapedItem(BaseModel):
    portal: str

    title: str | None = None
    url: str
    final_url: str | None = None

    author: str | None = None

    published_at: datetime | None = None
    updated_at: datetime | None = None

    content_text: str | None = None
    content_html: str | None = None
    content: str | None = None  # Retrocompatibilidad con v1

    category: str | None = None
    thread_id: str | None = None
    post_id: str | None = None

    metadata: dict[str, Any] = Field(default_factory=dict)
    scraped_at: datetime = Field(default_factory=utc_now)


class ScrapingTask(BaseModel):
    task_id: str
    search_id: str
    task_type: TaskType = TaskType.SEARCH

    portal: str
    query: str | None = None
    url: str | None = None
    thread_id: str | None = None

    status: TaskStatus = TaskStatus.PENDING
    attempt: int = 0

    created_at: datetime = Field(default_factory=utc_now)
    queued_at: datetime = Field(default_factory=utc_now)

    started_at: datetime | None = None
    finished_at: datetime | None = None

    result: dict[str, Any] | None = None
    error: str | None = None


class SearchJob(BaseModel):
    search_id: str
    query: str
    job_type: TaskType = TaskType.SEARCH

    status: SearchStatus = SearchStatus.CREATED

    created_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    finished_at: datetime | None = None

    total_tasks: int = 0
    completed_tasks: int = 0
    successful_tasks: int = 0
    failed_tasks: int = 0

    tasks: list[str] = Field(default_factory=list)


class MLPredictRequest(BaseModel):
    text: str = Field(min_length=1, description="Texto o contenido de la publicación a analizar")
    title: str = Field(default="", description="Título del hilo o post")


class LinkCheckRequest(BaseModel):
    limit: int | None = Field(default=None, description="Límite máximo de enlaces a auditar")
    portal: str | None = Field(default=None, description="Filtrar por portal específico")
    force_recheck: bool = Field(default=False, description="Forzar re-verificación de enlaces ya comprobados")

