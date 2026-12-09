"""db.py against a real (embedded) PostgreSQL."""

import threading

import psycopg
import pytest

from ui_sentinel.service import db

pytestmark = pytest.mark.db


@pytest.fixture
def conn(postgres_url):
    with psycopg.connect(postgres_url, autocommit=True) as connection:
        db.apply_schema(connection)
        yield connection


def new_job(conn, key="k1"):
    row, created = db.insert_or_get_job(conn, key, "o/r", 1, "abcdef1", {"intent": "x"})
    return row, created


def test_same_key_returns_the_existing_job(conn):
    first, created_first = new_job(conn)
    second, created_second = new_job(conn)
    assert (created_first, created_second) == (True, False)
    assert first["id"] == second["id"] and second["status"] == "queued"


def test_concurrent_identical_submissions_create_exactly_one_job(postgres_url, conn):
    results, barrier = [], threading.Barrier(16)

    def submit():
        with psycopg.connect(postgres_url, autocommit=True) as own:
            barrier.wait()  # release all 16 at once to maximize the race
            results.append(db.insert_or_get_job(own, "race", "o/r", 1, "abcdef1", {}))

    threads = [threading.Thread(target=submit) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(created for _, created in results) == 1
    assert len({row["id"] for row, _ in results}) == 1
    assert conn.execute("SELECT count(*) FROM check_jobs").fetchone()[0] == 1


def test_lifecycle_and_guards_against_moving_backwards(conn):
    job, _ = new_job(conn)
    running = db.mark_running(conn, job["id"])
    assert (running["status"], running["attempts"]) == ("running", 1)
    db.mark_retrying(conn, job["id"], "browser crashed")
    assert db.get_job(conn, job["id"])["status"] == "queued"
    assert db.mark_running(conn, job["id"])["attempts"] == 2
    db.mark_succeeded(conn, job["id"], {"regressions": 0})
    done = db.get_job(conn, job["id"])
    assert done["status"] == "succeeded" and done["result"] == {"regressions": 0} and done["error"] is None
    # A late duplicate worker can neither restart nor fail a finished job.
    assert db.mark_running(conn, job["id"]) is None
    db.mark_failed(conn, job["id"], "late failure")
    db.mark_retrying(conn, job["id"], "late retry")
    assert db.get_job(conn, job["id"])["status"] == "succeeded"


def test_failed_job_keeps_its_error(conn):
    job, _ = new_job(conn)
    db.mark_running(conn, job["id"])
    db.mark_failed(conn, job["id"], "page never became stable")
    row = db.get_job(conn, job["id"])
    assert (row["status"], row["error"]) == ("failed", "page never became stable")
    assert row["finished_at"] is not None


def test_only_the_first_check_run_id_is_kept(conn):
    job, _ = new_job(conn)
    assert db.claim_check_run_id(conn, job["id"], 111) == 111
    assert db.claim_check_run_id(conn, job["id"], 222) == 111   # a racing reporter gets the stored id
    assert db.get_job(conn, job["id"])["github_check_run_id"] == 111


def test_delete_only_removes_a_still_queued_job(conn):
    job, _ = new_job(conn)
    db.mark_running(conn, job["id"])
    db.delete_job(conn, job["id"])
    assert db.get_job(conn, job["id"]) is not None
    other, _ = new_job(conn, key="k2")
    db.delete_job(conn, other["id"])
    assert db.get_job(conn, other["id"]) is None


def test_stats_counts_and_latency(conn):
    for key in ("a", "b", "c"):
        job, _ = new_job(conn, key)
        db.mark_running(conn, job["id"])
        db.mark_succeeded(conn, job["id"], {})
    new_job(conn, "d")
    stats = db.stats(conn)
    assert stats["jobs_by_status"] == {"succeeded": 3, "queued": 1}
    assert stats["succeeded_latency_seconds"]["count"] == 3
    assert stats["succeeded_latency_seconds"]["p95"] >= stats["succeeded_latency_seconds"]["p50"] >= 0
