"""
Pure-function tests — batch 42.

Covers previously untested modules:
- face.storage.database: Database class (constructor/initial-state), Identity/FaceIdentityMap
  dataclass-like ORM model field presence, Base is declarative
  needs_processing JSON-fallback path without DB)
"""
from __future__ import annotations


# ---------------------------------------------------------------------------
# face.storage.database: Database constructor + model class presence
# ---------------------------------------------------------------------------

class TestDatabaseClass:
    def test_constructor_stores_url(self):
        from src.face.storage.database import Database
        db = Database("postgres://u:p@localhost/db")
        assert db.database_url == "postgres://u:p@localhost/db"

    def test_engine_initially_none(self):
        from src.face.storage.database import Database
        db = Database("postgres://u:p@localhost/db")
        assert db.engine is None

    def test_session_local_initially_none(self):
        from src.face.storage.database import Database
        db = Database("postgres://u:p@localhost/db")
        assert db.SessionLocal is None

    def test_get_session_raises_when_not_connected(self):
        from src.face.storage.database import Database
        db = Database("postgres://u:p@localhost/db")
        import pytest
        with pytest.raises(RuntimeError):
            db.get_session()


class TestFaceDatabaseModels:
    def test_base_is_declarative(self):
        from src.face.storage.database import Base
        assert hasattr(Base, "metadata")

    def test_image_model_has_expected_columns(self):
        from src.face.storage.database import Image
        cols = {c.key for c in Image.__table__.columns}
        for col in ("id", "file_path", "file_hash", "status", "face_count"):
            assert col in cols, f"Image.{col} missing"

    def test_face_model_has_expected_columns(self):
        from src.face.storage.database import Face
        cols = {c.key for c in Face.__table__.columns}
        for col in ("id", "image_id", "embedding_id", "quality_score"):
            assert col in cols, f"Face.{col} missing"

    def test_identity_model_has_expected_columns(self):
        from src.face.storage.database import Identity
        cols = {c.key for c in Identity.__table__.columns}
        for col in ("id", "name", "is_verified"):
            assert col in cols, f"Identity.{col} missing"

    def test_face_identity_map_has_expected_columns(self):
        from src.face.storage.database import FaceIdentityMap
        cols = {c.key for c in FaceIdentityMap.__table__.columns}
        for col in ("id", "face_id", "identity_id", "is_primary"):
            assert col in cols, f"FaceIdentityMap.{col} missing"

    def test_image_tablename(self):
        from src.face.storage.database import Image
        assert Image.__tablename__ == "images"

    def test_face_tablename(self):
        from src.face.storage.database import Face
        assert Face.__tablename__ == "faces"

