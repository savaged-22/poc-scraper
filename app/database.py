import asyncio
import logging
from typing import Any

from .config import settings
from .models import ScrapedItem

logger = logging.getLogger(__name__)

# Intentar importar motor primero, luego pymongo
_motor_available = False
_pymongo_available = False

try:
    from motor.motor_asyncio import AsyncIOMotorClient
    _motor_available = True
except ImportError:
    try:
        from pymongo import MongoClient
        _pymongo_available = True
    except ImportError:
        pass


class MongoRepository:
    """
    Repositorio de persistencia en MongoDB para el dataset de ciberseguridad.
    Crea dinámicamente colecciones por portal: 'portal_{nombre}'.
    Aplica upsert por URL o ID de post para evitar duplicados en el dataset.
    """

    def __init__(self):
        self.enabled = settings.mongo_enabled
        self._async_client = None
        self._sync_client = None
        self._initialized = False

    def _init_client(self):
        if not self.enabled or self._initialized:
            return

        try:
            if _motor_available:
                self._async_client = AsyncIOMotorClient(
                    settings.mongo_uri,
                    serverSelectionTimeoutMS=2500,
                )
                logger.info("Conexión a MongoDB inicializada usando motor (asíncrono).")
            elif _pymongo_available:
                self._sync_client = MongoClient(
                    settings.mongo_uri,
                    serverSelectionTimeoutMS=2500,
                )
                logger.info("Conexión a MongoDB inicializada usando pymongo (thread-pool).")
            else:
                logger.warning(
                    "Ni 'motor' ni 'pymongo' están instalados. Almacenamiento MongoDB deshabilitado."
                )
                self.enabled = False
        except Exception as exc:
            logger.warning(f"No se pudo conectar a MongoDB ({settings.mongo_uri}): {exc}")
            self.enabled = False
        finally:
            self._initialized = True

    async def save_items(self, portal: str, items: list[ScrapedItem]) -> int:
        """
        Guarda una lista de ScrapedItems en la colección 'portal_{portal}'.
        Realiza upsert para mantener los datos actualizados y prevenir duplicados.
        """
        if not self.enabled or not items:
            return 0

        self._init_client()
        collection_name = f"portal_{portal.lower().strip()}"

        try:
            if self._async_client:
                return await self._save_with_motor(collection_name, items)
            elif self._sync_client:
                return await asyncio.to_thread(
                    self._save_with_pymongo, collection_name, items
                )
        except Exception as exc:
            logger.error(f"Error guardando items en MongoDB ({collection_name}): {exc}")
            return 0

        return 0

    async def _save_with_motor(self, collection_name: str, items: list[ScrapedItem]) -> int:
        db = self._async_client[settings.mongo_db_name]
        collection = db[collection_name]

        saved_count = 0
        for item in items:
            doc = item.model_dump(mode="json")
            query_filter = self._build_filter(item)
            await collection.update_one(query_filter, {"$set": doc}, upsert=True)
            saved_count += 1

        return saved_count

    def _save_with_pymongo(self, collection_name: str, items: list[ScrapedItem]) -> int:
        db = self._sync_client[settings.mongo_db_name]
        collection = db[collection_name]

        saved_count = 0
        for item in items:
            doc = item.model_dump(mode="json")
            query_filter = self._build_filter(item)
            collection.update_one(query_filter, {"$set": doc}, upsert=True)
            saved_count += 1

        return saved_count

    @staticmethod
    def _build_filter(item: ScrapedItem) -> dict[str, Any]:
        """
        Construye el filtro único para el documento:
        - Si tiene post_id e hilo, busca por url + post_id.
        - De lo contrario, busca por URL única.
        """
        if item.post_id:
            return {"url": item.url, "post_id": item.post_id}
        return {"url": item.url}

    async def health_check(self) -> dict[str, Any]:
        """
        Verifica el estado de la conexión a MongoDB.
        """
        if not self.enabled:
            return {"status": "disabled"}

        self._init_client()
        try:
            if self._async_client:
                await self._async_client.admin.command("ping")
                return {"status": "connected", "driver": "motor"}
            elif self._sync_client:
                await asyncio.to_thread(self._sync_client.admin.command, "ping")
                return {"status": "connected", "driver": "pymongo"}
        except Exception as exc:
            return {"status": "error", "detail": str(exc)}

        return {"status": "disconnected"}

    async def get_items(
        self, portal: str, limit: int = 50, skip: int = 0
    ) -> list[dict[str, Any]]:
        """
        Consulta los documentos guardados en MongoDB para un portal dado.
        """
        if not self.enabled:
            return []

        self._init_client()
        collection_name = f"portal_{portal.lower().strip()}"

        try:
            if self._async_client:
                db = self._async_client[settings.mongo_db_name]
                cursor = (
                    db[collection_name]
                    .find({}, {"_id": 0})
                    .sort("scraped_at", -1)
                    .skip(skip)
                    .limit(limit)
                )
                return await cursor.to_list(length=limit)
            elif self._sync_client:
                def _fetch():
                    db = self._sync_client[settings.mongo_db_name]
                    cursor = (
                        db[collection_name]
                        .find({}, {"_id": 0})
                        .sort("scraped_at", -1)
                        .skip(skip)
                        .limit(limit)
                    )
                    return list(cursor)

                return await asyncio.to_thread(_fetch)
        except Exception as exc:
            logger.error(f"Error consultando items en MongoDB ({collection_name}): {exc}")
            return []

        return []

    async def count_items(self, portal: str) -> int:
        """
        Retorna la cantidad total de documentos en la colección del portal.
        """
        if not self.enabled:
            return 0

        self._init_client()
        collection_name = f"portal_{portal.lower().strip()}"

        try:
            if self._async_client:
                db = self._async_client[settings.mongo_db_name]
                return await db[collection_name].count_documents({})
            elif self._sync_client:
                db = self._sync_client[settings.mongo_db_name]
                return await asyncio.to_thread(db[collection_name].count_documents, {})
        except Exception as exc:
            logger.error(f"Error contando items en MongoDB ({collection_name}): {exc}")
            return 0

        return 0

    def get_sync_db(self):
        """
        Retorna la base de datos sincrónica de PyMongo para operaciones de lote o migraciones.
        """
        self._init_client()
        if self._sync_client:
            return self._sync_client[settings.mongo_db_name]
        try:
            from pymongo import MongoClient
            self._sync_client = MongoClient(settings.mongo_uri, serverSelectionTimeoutMS=2500)
            return self._sync_client[settings.mongo_db_name]
        except Exception as e:
            logger.error(f"Error obteniendo sync DB: {e}")
            return None

    async def get_normalized_items(
        self,
        portal: str = None,
        post_type: str = None,
        category: str = None,
        has_download_link: bool = None,
        limit: int = 50,
        skip: int = 0,
    ) -> list[dict]:
        """
        Consulta documentos canónicos en la colección 'unified_threat_posts'.
        """
        if not self.enabled:
            return []

        filter_q = {}
        if portal:
            filter_q["portal"] = portal
        if post_type:
            filter_q["post_type"] = post_type
        if category:
            filter_q["ml_features.rule_based_category"] = category
        if has_download_link is not None:
            filter_q["ml_features.has_download_link"] = has_download_link

        def _fetch():
            db = self.get_sync_db()
            if db is None:
                return []
            cursor = db["unified_threat_posts"].find(filter_q, {"_id": 0}).sort("temporal.published_at", -1)
            if skip and skip > 0:
                cursor = cursor.skip(skip)
            if limit and limit > 0:
                cursor = cursor.limit(limit)
            return list(cursor)

        return await asyncio.to_thread(_fetch)

    async def count_normalized_items(self, filter_q: dict = None) -> int:
        def _count():
            db = self.get_sync_db()
            if db is None:
                return 0
            return db["unified_threat_posts"].count_documents(filter_q or {})

        return await asyncio.to_thread(_count)

    async def get_normalized_stats(self) -> dict:
        """
        Genera métricas consolidadas sobre la colección 'unified_threat_posts'.
        """
        def _stats():
            db = self.get_sync_db()
            if db is None:
                return {}
            col = db["unified_threat_posts"]
            total = col.count_documents({})

            # Agregaciones rápidas
            by_portal = {}
            for row in col.aggregate([{"$group": {"_id": "$portal", "count": {"$sum": 1}}}]):
                by_portal[row["_id"]] = row["count"]

            by_post_type = {}
            for row in col.aggregate([{"$group": {"_id": "$post_type", "count": {"$sum": 1}}}]):
                by_post_type[row["_id"]] = row["count"]

            by_category = {}
            for row in col.aggregate([{"$group": {"_id": "$ml_features.rule_based_category", "count": {"$sum": 1}}}]):
                by_category[row["_id"]] = row["count"]

            by_lang = {}
            for row in col.aggregate([{"$group": {"_id": "$content.language", "count": {"$sum": 1}}}]):
                by_lang[row["_id"]] = row["count"]

            with_download = col.count_documents({"ml_features.has_download_link": True})
            with_code = col.count_documents({"ml_features.has_code_block": True})

            return {
                "total_documents": total,
                "with_download_link": with_download,
                "with_code_block": with_code,
                "by_portal": by_portal,
                "by_post_type": by_post_type,
                "by_category": by_category,
                "by_language": by_lang,
            }

        return await asyncio.to_thread(_stats)


# Instancia global del repositorio
mongo_repo = MongoRepository()

