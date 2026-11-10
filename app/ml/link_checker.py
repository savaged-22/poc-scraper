import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
import httpx

logger = logging.getLogger("ml.link_checker")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def extract_mega_id(url: str) -> Tuple[Optional[str], str]:
    """
    Extrae el ID del archivo o carpeta de MEGA y el tipo ('file' o 'folder').
    """
    # https://mega.nz/file/<id>#<key>
    m_file1 = re.search(r"mega\.nz/file/([a-zA-Z0-9_-]+)", url)
    if m_file1:
        return m_file1.group(1), "file"

    # https://mega.co.nz/#!<id>!<key>
    m_file2 = re.search(r"mega\.(?:co\.)?nz/#!([a-zA-Z0-9_-]+)", url)
    if m_file2:
        return m_file2.group(1), "file"

    # https://mega.nz/folder/<id>#<key>
    m_folder1 = re.search(r"mega\.nz/folder/([a-zA-Z0-9_-]+)", url)
    if m_folder1:
        return m_folder1.group(1), "folder"

    # https://mega.co.nz/#F!<id>!<key>
    m_folder2 = re.search(r"mega\.(?:co\.)?nz/#F!([a-zA-Z0-9_-]+)", url)
    if m_folder2:
        return m_folder2.group(1), "folder"

    return None, "unknown"


def extract_pixeldrain_id(url: str) -> Optional[str]:
    """Extrae el identificador de archivo en PixelDrain."""
    m = re.search(r"pixeldrain\.com/u/([a-zA-Z0-9_-]+)", url)
    return m.group(1) if m else None


async def check_mega_link(client: httpx.AsyncClient, mega_id: str, link_type: str) -> Dict[str, Any]:
    """
    Verifica un archivo en MEGA usando la API pública ligera de MEGA sin descargar el payload.
    """
    api_url = "https://g.api.mega.co.nz/cs?id=0"
    if link_type == "file":
        payload = [{"a": "g", "p": mega_id}]
    else:
        # Consulta de carpeta
        payload = [{"a": "f", "c": 1, "r": 1, "ca": 1}]

    try:
        r = await client.post(api_url, json=payload, timeout=7.0)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, list) and len(data) > 0:
                first = data[0]
                if isinstance(first, dict) and "s" in first:
                    return {
                        "status": "ALIVE",
                        "http_status": 200,
                        "size_bytes": first.get("s"),
                        "status_reason": "Archivo disponible en servidores MEGA",
                    }
                elif isinstance(first, int):
                    if first in (-2, -9):
                        return {
                            "status": "DEAD",
                            "http_status": 404,
                            "size_bytes": None,
                            "status_reason": "Archivo eliminado o no existente (MEGA -9/-2)",
                        }
                    elif first in (-11, -16):
                        return {
                            "status": "DMCA_REMOVED",
                            "http_status": 451,
                            "size_bytes": None,
                            "status_reason": "Archivo bloqueado por infracción de TOS/DMCA (MEGA -11/-16)",
                        }
                    else:
                        return {
                            "status": "DEAD",
                            "http_status": 400,
                            "size_bytes": None,
                            "status_reason": f"Código de error de MEGA: {first}",
                        }
        return {
            "status": "UNKNOWN",
            "http_status": r.status_code,
            "size_bytes": None,
            "status_reason": f"Respuesta inesperada de API MEGA: {r.status_code}",
        }
    except httpx.TimeoutException:
        return {
            "status": "TIMEOUT",
            "http_status": None,
            "size_bytes": None,
            "status_reason": "Tiempo de espera agotado al consultar API MEGA",
        }
    except Exception as e:
        return {
            "status": "ERROR",
            "http_status": None,
            "size_bytes": None,
            "status_reason": f"Excepción al verificar MEGA: {str(e)}",
        }


async def check_pixeldrain_link(client: httpx.AsyncClient, pxd_id: str) -> Dict[str, Any]:
    """
    Verifica un archivo en PixelDrain mediante su API REST pública oficial.
    """
    api_url = f"https://pixeldrain.com/api/file/{pxd_id}/info"
    try:
        r = await client.get(api_url, timeout=7.0)
        if r.status_code == 200:
            data = r.json()
            if data.get("success"):
                return {
                    "status": "ALIVE",
                    "http_status": 200,
                    "size_bytes": data.get("size"),
                    "file_name": data.get("name"),
                    "status_reason": "Archivo activo en PixelDrain",
                }
        elif r.status_code == 404:
            return {
                "status": "DEAD",
                "http_status": 404,
                "size_bytes": None,
                "status_reason": "Archivo expirado o eliminado de PixelDrain",
            }
        return {
            "status": "DEAD" if r.status_code in (404, 410) else "UNKNOWN",
            "http_status": r.status_code,
            "size_bytes": None,
            "status_reason": f"Respuesta PixelDrain HTTP {r.status_code}",
        }
    except httpx.TimeoutException:
        return {
            "status": "TIMEOUT",
            "http_status": None,
            "size_bytes": None,
            "status_reason": "Timeout consultando API PixelDrain",
        }
    except Exception as e:
        return {
            "status": "ERROR",
            "http_status": None,
            "size_bytes": None,
            "status_reason": f"Error conectando a PixelDrain: {str(e)}",
        }


async def check_generic_link(client: httpx.AsyncClient, url: str) -> Dict[str, Any]:
    """
    Verifica un enlace genérico (UploadEE, Gofile, AnonFiles, MediaFire) vía HTTP GET/HEAD.
    """
    # Si la URL está concatenada (error en el post original)
    cleaned_url = url.split("https://")[1] if url.count("https://") > 1 else url
    if not cleaned_url.startswith("http"):
        cleaned_url = f"https://{cleaned_url}"

    try:
        r = await client.get(cleaned_url, follow_redirects=True, timeout=8.0)
        status = r.status_code
        text_sample = r.text[:1500].lower() if r.text else ""

        # Indicadores de caída o bloqueo
        dead_indicators = [
            "file not found",
            "file does not exist",
            "file was deleted",
            "the file you are trying to download is no longer available",
            "has been removed",
            "removed for violation",
            "this content does not exist",
        ]

        dmca_indicators = [
            "dmca",
            "copyright infringement",
            "terms of service violation",
            "infracción de derechos",
        ]

        if any(ind in text_sample for ind in dmca_indicators):
            return {
                "status": "DMCA_REMOVED",
                "http_status": status,
                "size_bytes": None,
                "status_reason": "Contenido bloqueado o retirado por reclamo DMCA/TOS",
            }

        if status in (404, 410) or any(ind in text_sample for ind in dead_indicators):
            return {
                "status": "DEAD",
                "http_status": 404 if status == 200 else status,
                "size_bytes": None,
                "status_reason": "El archivo fue eliminado o ya no existe en el servidor",
            }

        if status in (200, 301, 302, 307):
            return {
                "status": "ALIVE",
                "http_status": status,
                "size_bytes": None,
                "status_reason": f"Enlace accesible (HTTP {status})",
            }

        return {
            "status": "UNKNOWN",
            "http_status": status,
            "size_bytes": None,
            "status_reason": f"Respuesta HTTP inusual: {status}",
        }

    except httpx.ConnectError:
        return {
            "status": "DEAD",
            "http_status": None,
            "size_bytes": None,
            "status_reason": "Error de conexión (Dominio caído, expirado o inalcanzable)",
        }
    except httpx.TimeoutException:
        return {
            "status": "TIMEOUT",
            "http_status": None,
            "size_bytes": None,
            "status_reason": "Tiempo de espera agotado al conectar al servidor",
        }
    except Exception as e:
        return {
            "status": "ERROR",
            "http_status": None,
            "size_bytes": None,
            "status_reason": f"Error inesperado: {str(e)}",
        }


async def verify_single_url(client: httpx.AsyncClient, link_entry: Dict[str, Any]) -> Dict[str, Any]:
    """
    Enruta la validación del enlace hacia el verificador especializado según el servicio.
    """
    url = link_entry.get("url", "")
    service = link_entry.get("service", "")
    now_iso = datetime.now(timezone.utc).isoformat()

    mega_id, link_type = extract_mega_id(url)
    if mega_id:
        result = await check_mega_link(client, mega_id, link_type)
    elif "pixeldrain.com" in url or service == "PixelDrain":
        pxd_id = extract_pixeldrain_id(url)
        if pxd_id:
            result = await check_pixeldrain_link(client, pxd_id)
        else:
            result = await check_generic_link(client, url)
    else:
        result = await check_generic_link(client, url)

    # Fusionar con metadatos de auditoría
    link_entry["status"] = result["status"]
    link_entry["http_status"] = result.get("http_status")
    link_entry["status_reason"] = result.get("status_reason")
    link_entry["size_bytes"] = result.get("size_bytes")
    link_entry["checked_at"] = now_iso
    return link_entry


async def run_link_health_check(
    db,
    limit: Optional[int] = None,
    portal: Optional[str] = None,
    force_recheck: bool = False,
    concurrency: int = 5,
) -> Dict[str, Any]:
    """
    Ejecuta el ciclo de vida y auditoría de salud de enlaces sobre 'unified_threat_posts'.
    Actualiza la base de datos de manera atómica para cada documento procesado.
    """
    col = db["unified_threat_posts"]
    query: Dict[str, Any] = {"ml_features.has_download_link": True}
    if portal and portal != "ALL":
        query["portal"] = portal

    if not force_recheck:
        # Solo verificar los que no tienen status asignado
        query["artifacts.download_links.status"] = {"$exists": False}

    cursor = col.find(query)
    if limit and limit > 0:
        cursor = cursor.limit(limit)

    docs = list(cursor)
    if not docs and not force_recheck:
        # Si no hay pendientes sin verificar, verificar todos
        cursor = col.find({"ml_features.has_download_link": True})
        if limit and limit > 0:
            cursor = cursor.limit(limit)
        docs = list(cursor)

    total_posts = len(docs)
    total_links_checked = 0
    stats = {
        "ALIVE": 0,
        "DEAD": 0,
        "DMCA_REMOVED": 0,
        "TIMEOUT": 0,
        "ERROR": 0,
        "UNKNOWN": 0,
    }

    semaphore = asyncio.Semaphore(concurrency)
    headers = {"User-Agent": DEFAULT_USER_AGENT}

    async with httpx.AsyncClient(headers=headers, timeout=10.0) as client:
        for doc in docs:
            doc_id = doc["_id"]
            download_links = doc.get("artifacts", {}).get("download_links", [])
            updated_links = []
            alive_count = 0
            dead_count = 0

            for dl in download_links:
                async with semaphore:
                    # Pequeña pausa de 100ms para evitar saturar sockets locales
                    await asyncio.sleep(0.1)
                    checked = await verify_single_url(client, dict(dl))
                    updated_links.append(checked)
                    total_links_checked += 1

                    status = checked.get("status", "UNKNOWN")
                    stats[status] = stats.get(status, 0) + 1

                    if status == "ALIVE":
                        alive_count += 1
                    elif status in ("DEAD", "DMCA_REMOVED", "ERROR"):
                        dead_count += 1

            now_iso = datetime.now(timezone.utc).isoformat()
            link_health = {
                "has_alive_links": alive_count > 0,
                "total_links": len(updated_links),
                "alive_count": alive_count,
                "dead_count": dead_count,
                "last_checked_at": now_iso,
            }

            # Actualizar documento en MongoDB
            col.update_one(
                {"_id": doc_id},
                {
                    "$set": {
                        "artifacts.download_links": updated_links,
                        "ml_features.link_health": link_health,
                    }
                },
            )

    survival_rate = (
        round((stats["ALIVE"] / total_links_checked) * 100, 2)
        if total_links_checked > 0
        else 0.0
    )

    return {
        "status": "success",
        "posts_inspected": total_posts,
        "total_links_checked": total_links_checked,
        "survival_rate_percent": survival_rate,
        "breakdown": stats,
    }


def get_link_health_stats(db) -> Dict[str, Any]:
    """
    Genera estadísticas agregadas sobre el estado y salud de los enlaces de descarga.
    """
    col = db["unified_threat_posts"]
    docs = list(col.find({"ml_features.has_download_link": True}, {"artifacts.download_links": 1, "ml_features.link_health": 1}))

    total_links = 0
    service_breakdown: Dict[str, Dict[str, int]] = {}
    status_counts: Dict[str, int] = {}

    for d in docs:
        links = d.get("artifacts", {}).get("download_links", [])
        for link in links:
            total_links += 1
            st = link.get("status", "UNCHECKED")
            svc = link.get("service", "Desconocido")

            status_counts[st] = status_counts.get(st, 0) + 1

            if svc not in service_breakdown:
                service_breakdown[svc] = {"total": 0, "alive": 0, "dead": 0, "unchecked": 0}

            service_breakdown[svc]["total"] += 1
            if st == "ALIVE":
                service_breakdown[svc]["alive"] += 1
            elif st in ("DEAD", "DMCA_REMOVED", "ERROR"):
                service_breakdown[svc]["dead"] += 1
            else:
                service_breakdown[svc]["unchecked"] += 1

    alive_total = status_counts.get("ALIVE", 0)
    survival_rate = round((alive_total / total_links) * 100, 2) if total_links > 0 else 0.0

    return {
        "total_download_links": total_links,
        "posts_with_downloads": len(docs),
        "survival_rate_percent": survival_rate,
        "status_summary": status_counts,
        "by_service": service_breakdown,
    }

