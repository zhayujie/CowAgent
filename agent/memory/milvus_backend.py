"""Optional Milvus vector backend for memory search.

Selected with ``memory_vector_backend: "milvus"``. ``memory_milvus_uri`` names
a Milvus Lite file (the default, next to the index database) or a Milvus
server (``http://host:19530``); ``memory_milvus_token`` authenticates to a
server. Needs ``pymilvus`` (``pip install "pymilvus[milvus_lite]"``); Milvus
Lite does not run on Windows, where only a server URI works.

The SQLite ``chunks`` table stays the source of truth. Every write lands in
both stores: the ``embedding`` column inside the storage transaction, then
Milvus. A search asks Milvus for the best ids and reads those rows back from
SQLite, so text and metadata are never stale and an id SQLite no longer has is
dropped. ``reconcile`` makes Milvus match SQLite again from the stored
embeddings, without calling the embedding API; it runs when the backend is
attached and after every full index rebuild.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from agent.memory.vector_backend import (
    SQLiteVectorBackend,
    VectorBackend,
    VectorMatch,
    VectorRecord,
)
from common.log import logger

BACKEND_KEY = "memory_vector_backend"
URI_KEY = "memory_milvus_uri"
TOKEN_KEY = "memory_milvus_token"

_BATCH = 500
_ID_MAX = 128
_SCOPE_MAX = 32
_USER_MAX = 512
_SOURCE_MAX = 64
_PATH_MAX = 4096

_clients: Dict[Tuple[str, str], Any] = {}
_clients_lock = threading.Lock()


def _literal(value: Any) -> str:
    """A Milvus expression literal. JSON escaping covers quotes and backslashes."""
    return json.dumps(value, ensure_ascii=False)


def _client(uri: str, token: str):
    """One client per URI: Milvus Lite allows a single owner of each file."""
    from pymilvus import MilvusClient

    key = (uri, token)
    with _clients_lock:
        client = _clients.get(key)
        if client is None:
            client = MilvusClient(uri=uri, token=token) if token else MilvusClient(uri=uri)
            _clients[key] = client
        return client


def collection_name(db_path) -> str:
    """Unique per index database, so several Agents can share one server."""
    digest = hashlib.md5(os.path.realpath(str(db_path)).encode("utf-8")).hexdigest()[:12]
    return f"cowagent_memory_{digest}"


def default_uri(db_path) -> str:
    """A Milvus Lite file beside the index database."""
    path = os.fspath(db_path)
    return os.path.splitext(path)[0] + ".milvus.db"


class MilvusVectorBackend(VectorBackend):
    """Vectors in Milvus, rows and the authoritative embeddings in SQLite."""

    def __init__(self, connection: sqlite3.Connection, client: Any, collection: str):
        self.connection = connection
        self.sqlite = SQLiteVectorBackend(connection)
        self.rollback_backend = self.sqlite
        self.client = client
        self.collection = collection
        self._has_revision = False
        self._dim = self._collection_dim()

    # -- collection ---------------------------------------------------------

    def _collection_dim(self) -> Optional[int]:
        if not self.client.has_collection(self.collection):
            return None
        fields = self.client.describe_collection(self.collection).get("fields", [])
        self._has_revision = any(field.get("name") == "revision" for field in fields)
        for field in fields:
            if field.get("name") == "embedding":
                return int(field.get("params", {}).get("dim"))
        return None

    def _create(self, dim: int) -> None:
        from pymilvus import DataType, MilvusClient

        if self.client.has_collection(self.collection):
            self.client.drop_collection(self.collection)
        schema = MilvusClient.create_schema(auto_id=False, enable_dynamic_field=False)
        schema.add_field("id", DataType.VARCHAR, is_primary=True, max_length=_ID_MAX)
        schema.add_field("revision", DataType.VARCHAR, max_length=32)
        schema.add_field("embedding", DataType.FLOAT_VECTOR, dim=dim)
        schema.add_field("scope", DataType.VARCHAR, max_length=_SCOPE_MAX)
        schema.add_field("user_id", DataType.VARCHAR, max_length=_USER_MAX)
        schema.add_field("source", DataType.VARCHAR, max_length=_SOURCE_MAX)
        schema.add_field("path", DataType.VARCHAR, max_length=_PATH_MAX)
        index = self.client.prepare_index_params()
        index.add_index(field_name="embedding", index_type="AUTOINDEX", metric_type="COSINE")
        self.client.create_collection(self.collection, schema=schema, index_params=index)
        self._dim = dim
        self._has_revision = True

    # -- VectorBackend --------------------------------------------------------

    def upsert(self, records: Sequence[VectorRecord]) -> None:
        self.sqlite.upsert(records)
        cleared = [r.id for r in records if not r.embedding]
        if cleared and self._dim is not None:
            self.client.delete(self.collection, ids=cleared)
        rows = [r for r in records if r.embedding]
        if not rows:
            return
        if self._dim is None:
            self._create(len(rows[0].embedding))
        fitting = [r for r in rows if len(r.embedding) == self._dim]
        if len(fitting) < len(rows):
            # A new embedding model mid-index: SQLite keeps the vectors, and the
            # reconcile after the rebuild moves Milvus to the new dimension.
            logger.debug(
                "[MilvusVectorBackend] %d vectors do not match dim %d; kept in SQLite only",
                len(rows) - len(fitting), self._dim,
            )
        for start in range(0, len(fitting), _BATCH):
            self.client.upsert(self.collection, [self._entity(r.id, r.embedding, r.metadata)
                                                 for r in fitting[start:start + _BATCH]])

    def delete(
        self,
        ids: Optional[Sequence[str]] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> None:
        # Validates the arguments the same way and refuses an unbounded delete.
        self.sqlite.delete(ids=ids, metadata_filter=metadata_filter)
        if ids is not None and not ids:
            return
        if self._dim is None:
            return
        clauses = self._filter(metadata_filter, shared_visible_to_user=False)
        if clauses is None:
            return
        if ids is not None:
            clauses.append(f"id in [{', '.join(_literal(i) for i in ids)}]")
        self.client.delete(self.collection, filter=" and ".join(clauses))

    def search(
        self,
        query_embedding: Sequence[float],
        limit: int = 10,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> List[VectorMatch]:
        if limit <= 0 or not query_embedding or self._dim is None:
            return []
        if len(query_embedding) != self._dim:
            logger.warning(
                "[MilvusVectorBackend] Query dim %d != index dim %d; rebuild the index after "
                "changing the embedding model",
                len(query_embedding), self._dim,
            )
            return []
        clauses = self._filter(metadata_filter, shared_visible_to_user=True)
        if clauses is None:
            return []
        hits = self.client.search(
            self.collection,
            data=[[float(v) for v in query_embedding]],
            limit=limit,
            filter=" and ".join(clauses),
            search_params={"metric_type": "COSINE"},
        )[0]
        hits = [(str(hit["id"]), float(hit["distance"])) for hit in hits if hit["distance"] > 0]
        if not hits:
            return []
        rows = self._rows([hit_id for hit_id, _ in hits])
        # An id SQLite no longer has was deleted outside this backend; leave it
        # out rather than return text that is gone.
        return [SQLiteVectorBackend._match(rows[hit_id], score) for hit_id, score in hits if hit_id in rows]

    # -- reconcile ------------------------------------------------------------

    def reconcile(self, refresh: Iterable[str] = ()) -> Tuple[int, int]:
        """Make Milvus hold exactly the SQLite embeddings of the index dimension.

        The dimension is the one most stored embeddings have, so a rebuild with
        a new embedding model moves the collection to the new dimension. A changed
        vector or filter field is rewritten even if its id is unchanged. Ids in
        ``refresh`` are rewritten from SQLite even when Milvus has them: their
        vectors may be newer than a transaction SQLite rolled back.
        Returns ``(upserted, removed)``.
        """
        refresh = set(refresh)
        versions = self._sqlite_versions()
        if not versions:
            removed = len(self._milvus_revisions()) if self._dim is not None else 0
            if self._dim is not None:
                self.client.drop_collection(self.collection)
                self._dim = None
            return 0, removed
        target = Counter(dim for dim, _ in versions.values()).most_common(1)[0][0]
        removed = 0
        if self._dim != target:
            if self._dim is not None:
                removed = len(self._milvus_revisions())
            self._create(target)
        want = {key: rev for key, (dim, rev) in versions.items() if dim == target}
        present = self._milvus_revisions()
        extra = sorted(present.keys() - want.keys())
        for start in range(0, len(extra), _BATCH):
            batch = extra[start:start + _BATCH]
            self.client.delete(self.collection, ids=batch)
        changed = sorted(key for key, rev in want.items() if key in refresh or present.get(key) != rev)
        for start in range(0, len(changed), _BATCH):
            batch = changed[start:start + _BATCH]
            entities = [self._entity(row["id"], self._vector(row["embedding"]), row)
                        for row in self._rows(batch).values()]
            if entities:
                self.client.upsert(self.collection, entities)
        if changed:
            # Seal the bulk load so it is searched through the index, not as a
            # growing segment that Milvus scans row by row.
            self.client.flush(self.collection)
        if changed or extra:
            logger.info(
                "[MilvusVectorBackend] Reconciled %s: %d upserted, %d removed",
                self.collection, len(changed), removed + len(extra),
            )
        return len(changed), removed + len(extra)

    @staticmethod
    def _revision(raw: bytes, metadata) -> str:
        # A chunk keeps its id when an edit preserves path and line numbers.
        # Compare float32 bytes and the fields used by Milvus filters. Text is
        # read directly from SQLite and never needs to be copied to Milvus.
        fields = [metadata[key] or "" for key in ("scope", "user_id", "source", "path")]
        digest = hashlib.blake2b(raw, digest_size=16)
        digest.update(json.dumps(fields, ensure_ascii=False).encode("utf-8"))
        return digest.hexdigest()

    def _sqlite_versions(self) -> Dict[str, Tuple[int, str]]:
        versions = {}
        for row in self.connection.execute(
            "SELECT id, embedding, scope, user_id, source, path FROM chunks "
            "WHERE embedding IS NOT NULL"
        ):
            raw = row["embedding"]
            if not isinstance(raw, bytes):  # legacy JSON text
                raw = self.sqlite._encode_embedding(self._vector(raw))
            if raw:
                versions[row["id"]] = (len(raw) // 4, self._revision(raw, row))
        return versions

    def _milvus_revisions(self) -> Dict[str, str]:
        if self._dim is None:
            return {}
        revisions = {}
        # Older preview collections lack the scalar revision. Compare their
        # vectors in batches instead of discarding the collection on upgrade.
        fields = ["id", "revision"] if self._has_revision else [
            "id", "embedding", "scope", "user_id", "source", "path"
        ]
        iterator = self.client.query_iterator(
            self.collection, batch_size=1000, filter='id != ""', output_fields=fields
        )
        try:
            while True:
                batch = iterator.next()
                if not batch:
                    break
                for item in batch:
                    revisions[str(item["id"])] = (
                        item["revision"] if self._has_revision
                        else self._revision(self.sqlite._encode_embedding(item["embedding"]), item)
                    )
        finally:
            iterator.close()
        return revisions

    # -- helpers --------------------------------------------------------------

    def _rows(self, ids: Iterable[str]) -> Dict[str, sqlite3.Row]:
        ids = list(ids)
        if not ids:
            return {}
        rows = self.connection.execute(
            "SELECT * FROM chunks WHERE embedding IS NOT NULL AND id IN ({})".format(",".join("?" for _ in ids)),
            ids,
        ).fetchall()
        return {row["id"]: row for row in rows}

    @staticmethod
    def _vector(raw) -> Optional[List[float]]:
        decoded = SQLiteVectorBackend._decode_embedding(raw)
        return [float(v) for v in decoded] if decoded else None

    def _entity(self, chunk_id: str, embedding: Sequence[float], metadata) -> Dict[str, Any]:
        def get(key):
            try:
                value = metadata[key]
            except (KeyError, IndexError, TypeError):
                return None
            return value

        entity = {
            "id": chunk_id,
            "embedding": [float(v) for v in embedding],
            "scope": get("scope") or "",
            "user_id": get("user_id") or "",
            "source": get("source") or "",
            "path": get("path") or "",
        }
        if self._has_revision:
            entity["revision"] = self._revision(self.sqlite._encode_embedding(embedding), entity)
        return entity

    @staticmethod
    def _filter(metadata_filter, shared_visible_to_user: bool) -> Optional[List[str]]:
        """The SQLite backend's filter as Milvus clauses; None matches nothing."""
        clauses: List[str] = []
        metadata_filter = metadata_filter or {}
        scopes = metadata_filter.get("scopes")
        if scopes is not None:
            if not scopes:
                return None
            clauses.append(f"scope in [{', '.join(_literal(s) for s in scopes)}]")
        user_id = metadata_filter.get("user_id")
        if shared_visible_to_user and user_id:
            clauses.append(f'(scope == "shared" or user_id == {_literal(user_id)})')
        for key, value in metadata_filter.items():
            if key == "scopes" or (key == "user_id" and shared_visible_to_user) or value is None:
                continue
            if key not in SQLiteVectorBackend._FILTER_COLUMNS:
                raise ValueError("Unsupported vector metadata filter: {}".format(key))
            clauses.append(f"{key} == {_literal(value)}")
        return clauses


def attach_configured_backend(storage, db_path) -> Optional[VectorBackend]:
    """Swap ``storage``'s vector backend for the configured one.

    Leaves the SQLite backend in place, with the reason logged, when the
    setting asks for SQLite, names an unknown backend, or Milvus cannot be
    used (pymilvus missing, Milvus Lite on Windows, server unreachable).
    """
    try:
        from config import conf

        settings = conf()
        name = str(settings.get(BACKEND_KEY) or "sqlite").strip().lower()
    except Exception:
        return None
    if name == "sqlite":
        return None
    if name != "milvus":
        logger.warning(f"[Memory] Unknown {BACKEND_KEY} {name!r}; using SQLite")
        return None
    uri = str(settings.get(URI_KEY) or "").strip() or default_uri(db_path)
    token = str(settings.get(TOKEN_KEY) or "").strip()
    try:
        backend = MilvusVectorBackend(storage.conn, _client(uri, token), collection_name(db_path))
        with storage._lock:
            upserted, removed = backend.reconcile()
    except ImportError:
        logger.error(
            f'[Memory] {BACKEND_KEY} is "milvus" but pymilvus is not installed '
            '(pip install "pymilvus[milvus_lite]"); using SQLite'
        )
        return None
    except Exception as e:
        local = "://" not in uri
        hint = " Milvus Lite does not run on Windows; point memory_milvus_uri at a Milvus server." \
            if local and os.name == "nt" else ""
        logger.error(f"[Memory] Milvus at {uri} is not usable ({e}); using SQLite.{hint}")
        return None
    storage.vector_backend = backend
    logger.info(f"[Memory] Vector search uses Milvus at {uri} ({upserted} upserted, {removed} removed on start)")
    return backend
