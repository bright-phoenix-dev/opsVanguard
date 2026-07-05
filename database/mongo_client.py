"""
OpsVanguard — MongoDB Client
==============================
Async MongoDB client using Motor for:
- Agent turn-by-turn state logs
- Memory traces
- Incident histories
- Observability tool-call logs

Includes an in-memory fallback when MongoDB is unreachable.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from models.agent_state import AgentTurn, ToolCallRecord

logger = logging.getLogger("opsvanguard.database.mongo")


class InMemoryDocumentStore:
    """
    Lightweight in-memory fallback mimicking MongoDB collections.
    Used when a live MongoDB instance is unavailable.
    """

    def __init__(self) -> None:
        self._collections: Dict[str, List[Dict[str, Any]]] = {}

    def _get_collection(self, name: str) -> List[Dict[str, Any]]:
        if name not in self._collections:
            self._collections[name] = []
        return self._collections[name]

    async def insert_one(self, collection: str, document: Dict[str, Any]) -> str:
        doc = {**document, "_id": f"mem-{len(self._get_collection(collection))}"}
        self._get_collection(collection).append(doc)
        return doc["_id"]

    async def find(
        self,
        collection: str,
        query: Optional[Dict[str, Any]] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        docs = self._get_collection(collection)
        if query:
            results = []
            for doc in docs:
                match = True
                for k, v in query.items():
                    if isinstance(v, dict) and "$regex" in v:
                        import re
                        flags = re.IGNORECASE if v.get("$options") == "i" else 0
                        if not re.search(v["$regex"], str(doc.get(k, "")), flags):
                            match = False
                            break
                    elif doc.get(k) != v:
                        match = False
                        break
                if match:
                    results.append(doc)
            return results[:limit]
        return docs[:limit]

    async def update_one(
        self, collection: str, query: Dict[str, Any], update: Dict[str, Any]
    ) -> int:
        docs = self._get_collection(collection)
        for doc in docs:
            if all(doc.get(k) == v for k, v in query.items()):
                if "$set" in update:
                    doc.update(update["$set"])
                if "$push" in update:
                    for k, v in update["$push"].items():
                        if k not in doc:
                            doc[k] = []
                        doc[k].append(v)
                return 1
        return 0

    async def count(self, collection: str, query: Optional[Dict[str, Any]] = None) -> int:
        if query:
            return len(await self.find(collection, query))
        return len(self._get_collection(collection))

    async def aggregate(
        self, collection: str, pipeline: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Simplified aggregation — supports basic $match and $group."""
        docs = self._get_collection(collection)

        for stage in pipeline:
            if "$match" in stage:
                matched = []
                for doc in docs:
                    if all(doc.get(k) == v for k, v in stage["$match"].items()):
                        matched.append(doc)
                docs = matched
            elif "$group" in stage:
                groups: Dict[str, Dict[str, Any]] = {}
                group_spec = stage["$group"]
                id_field = group_spec.get("_id", None)
                for doc in docs:
                    key = str(doc.get(id_field.lstrip("$"), "null")) if id_field else "null"
                    if key not in groups:
                        groups[key] = {"_id": key, "count": 0}
                    groups[key]["count"] += 1
                docs = list(groups.values())
            elif "$sort" in stage:
                sort_field = list(stage["$sort"].keys())[0]
                reverse = stage["$sort"][sort_field] == -1
                docs = sorted(docs, key=lambda d: d.get(sort_field, 0), reverse=reverse)
            elif "$limit" in stage:
                docs = docs[: stage["$limit"]]

        return docs


class MongoDBClient:
    """
    Async MongoDB client with graceful in-memory fallback.
    All write operations are designed for non-blocking observability logging.
    """

    def __init__(self, uri: str, db_name: str, fallback: bool = True) -> None:
        self._uri = uri
        self._db_name = db_name
        self._fallback_enabled = fallback
        self._motor_client: Any = None
        self._db: Any = None
        self._memory_store: Optional[InMemoryDocumentStore] = None
        self._using_fallback = False

    async def connect(self) -> None:
        """Attempt MongoDB connection; fall back to in-memory if configured."""
        try:
            import motor.motor_asyncio as motor

            self._motor_client = motor.AsyncIOMotorClient(
                self._uri, serverSelectionTimeoutMS=3000
            )
            # Ping to verify connectivity
            await self._motor_client.admin.command("ping")
            self._db = self._motor_client[self._db_name]
            self._using_fallback = False
            logger.info("Connected to MongoDB at %s", self._uri)
        except Exception as exc:
            if self._fallback_enabled:
                logger.warning(
                    "MongoDB unavailable (%s), using in-memory fallback", exc
                )
                self._memory_store = InMemoryDocumentStore()
                self._using_fallback = True
            else:
                raise ConnectionError(
                    f"Cannot connect to MongoDB at {self._uri}: {exc}"
                ) from exc

    async def disconnect(self) -> None:
        """Close the MongoDB connection."""
        if self._motor_client:
            self._motor_client.close()
            logger.info("Disconnected from MongoDB")

    @property
    def is_fallback(self) -> bool:
        return self._using_fallback

    # ── Core Operations ───────────────────────────────────────────────

    async def insert_document(
        self, collection: str, document: Dict[str, Any]
    ) -> str:
        """Insert a document into the named collection."""
        if self._using_fallback:
            return await self._memory_store.insert_one(collection, document)  # type: ignore
        result = await self._db[collection].insert_one(document)
        return str(result.inserted_id)

    async def find_documents(
        self,
        collection: str,
        query: Optional[Dict[str, Any]] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Find documents matching the query."""
        if self._using_fallback:
            return await self._memory_store.find(collection, query, limit)  # type: ignore
        cursor = self._db[collection].find(query or {}).limit(limit)
        return await cursor.to_list(length=limit)

    async def update_document(
        self, collection: str, query: Dict[str, Any], update: Dict[str, Any]
    ) -> int:
        """Update a single document matching the query."""
        if self._using_fallback:
            return await self._memory_store.update_one(collection, query, update)  # type: ignore
        result = await self._db[collection].update_one(query, update)
        return result.modified_count

    async def aggregate_documents(
        self, collection: str, pipeline: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Run an aggregation pipeline."""
        if self._using_fallback:
            return await self._memory_store.aggregate(collection, pipeline)  # type: ignore
        cursor = self._db[collection].aggregate(pipeline)
        return await cursor.to_list(length=1000)

    # ── High-Level Helpers ────────────────────────────────────────────

    async def log_agent_turn(
        self, incident_id: str, turn: AgentTurn
    ) -> str:
        """Persist an agent conversation turn."""
        doc = {
            "incident_id": incident_id,
            **turn.model_dump(mode="json"),
        }
        return await self.insert_document("agent_turns", doc)

    async def log_tool_call(
        self, incident_id: str, record: ToolCallRecord
    ) -> str:
        """Persist a tool call record for observability."""
        doc = {
            "incident_id": incident_id,
            **record.model_dump(mode="json"),
        }
        return await self.insert_document("tool_calls", doc)

    async def store_incident(self, incident_dict: Dict[str, Any]) -> str:
        """Store a full incident document."""
        return await self.insert_document("incidents", incident_dict)

    async def update_incident_status(
        self, incident_id: str, status: str, **extra_fields: Any
    ) -> int:
        """Update an incident's status and any extra fields."""
        update_fields = {"status": status, **extra_fields}
        return await self.update_document(
            "incidents",
            {"id": incident_id},
            {"$set": update_fields},
        )

    async def get_incident(self, incident_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a single incident by ID."""
        results = await self.find_documents("incidents", {"id": incident_id}, limit=1)
        return results[0] if results else None

    async def get_incident_logs(
        self, incident_id: str, limit: int = 200
    ) -> List[Dict[str, Any]]:
        """Retrieve all observability logs for an incident."""
        tool_calls = await self.find_documents(
            "tool_calls", {"incident_id": incident_id}, limit=limit
        )
        agent_turns = await self.find_documents(
            "agent_turns", {"incident_id": incident_id}, limit=limit
        )
        all_logs = tool_calls + agent_turns
        all_logs.sort(key=lambda d: d.get("timestamp", ""))
        return all_logs

    async def search_logs(
        self,
        pattern: str,
        collection: str = "application_logs",
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Search application logs by regex pattern."""
        query = {"message": {"$regex": pattern, "$options": "i"}}
        return await self.find_documents(collection, query, limit)

    async def get_error_frequency(
        self,
        collection: str = "application_logs",
        group_field: str = "$error_type",
    ) -> List[Dict[str, Any]]:
        """Aggregate error counts grouped by error type."""
        pipeline = [
            {"$match": {"level": "ERROR"}},
            {"$group": {"_id": group_field, "count": {"$sum": 1}}},
            {"$sort": {"count": -1}},
            {"$limit": 20},
        ]
        return await self.aggregate_documents(collection, pipeline)
