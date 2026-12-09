"""Shared fixtures. `postgres_url` gives each test its own fresh database on one embedded PostgreSQL.

The embedded server (pgserver) is a real PostgreSQL 16, started once per test
session (~3 s); no Docker needed. Tests that use it are marked `db`.
"""

import tempfile
import uuid

import pytest


@pytest.fixture(scope="session")
def _pg_server():
    pgserver = pytest.importorskip("pgserver")
    data_dir = tempfile.mkdtemp(prefix="ui-sentinel-pg-")
    server = pgserver.get_server(data_dir, cleanup_mode="stop")
    yield server
    server.cleanup()


@pytest.fixture
def postgres_url(_pg_server):
    import psycopg

    admin_url = _pg_server.get_uri()
    name = f"test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    # Same server, the new database: replace the database name at the end of the URI.
    base, _, _ = admin_url.rpartition("/")
    yield f"{base}/{name}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
