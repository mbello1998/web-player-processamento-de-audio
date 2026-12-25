"""Trava entre processos (json_store.file_lock) e o sync da fila sem apagar o que entrou durante ele."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import json_store
import sync_pending_queue

ROOT = Path(__file__).resolve().parent.parent


def test_file_lock_blocks_other_process(tmp_path):
    alvo = tmp_path / "q.json"
    segura = (
        "import sys,time; sys.path.insert(0, sys.argv[2]); import json_store; from pathlib import Path\n"
        "with json_store.file_lock(Path(sys.argv[1])):\n"
        "    print('pegou', flush=True); time.sleep(0.8)\n"
    )
    p = subprocess.Popen([sys.executable, "-c", segura, str(alvo), str(ROOT)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "pegou"
    t0 = time.monotonic()
    with json_store.file_lock(alvo):
        esperou = time.monotonic() - t0
    p.wait(timeout=10)
    assert esperou > 0.3, "pegou a trava enquanto o outro processo segurava"


def test_stale_lock_from_dead_process_is_removed(tmp_path, monkeypatch):
    alvo = tmp_path / "q.json"
    lock = Path(str(alvo) + ".lock")
    lock.write_text("99999")
    velho = time.time() - 120
    os.utime(lock, (velho, velho))
    with json_store.file_lock(alvo, timeout=2):
        pass
    assert not lock.exists()


class _FakeYT:
    """Cliente do YouTube falso. Durante a 1a insercao, simula o player adicionando 'novo' na fila."""

    def __init__(self, queue_file):
        self.queue_file = queue_file
        self.inseridos = []

    def playlists(self):
        return self

    def list(self, **k):
        return self

    def playlistItems(self):
        return self

    def insert(self, part, body):
        vid = body["snippet"]["resourceId"]["videoId"]
        self.inseridos.append(vid)
        if len(self.inseridos) == 1:
            # o server.py grava pela mesma trava; aqui fora do sync, como ele faria
            with json_store.file_lock(self.queue_file):
                q = json.loads(self.queue_file.read_text(encoding="utf-8"))
                q.append({"video_id": "novo", "title": "entrou durante o sync"})
                json_store.write_json_atomic(self.queue_file, q)
        return self

    def execute(self):
        if self.inseridos and not hasattr(self, "_listou"):
            pass
        return {"items": [{"id": "PL1", "snippet": {"title": sync_pending_queue.PLAYLIST_TITLE}}]}


def test_sync_keeps_tracks_added_while_it_runs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    q = tmp_path / "pending_queue.json"
    q.write_text(json.dumps([{"video_id": "a", "title": "A"}, {"video_id": "b", "title": "B"}]), encoding="utf-8")
    fake = _FakeYT(q)
    monkeypatch.setattr(sync_pending_queue, "QUEUE_FILE", q)
    monkeypatch.setattr(sync_pending_queue, "get_youtube_client", lambda *a: fake)
    monkeypatch.setattr(sync_pending_queue.time, "sleep", lambda s: None)
    sync_pending_queue.sync_queue()
    assert fake.inseridos == ["a", "b"]
    assert [t["video_id"] for t in json.loads(q.read_text(encoding="utf-8"))] == ["novo"]


def test_failed_queue_update_is_remembered_and_not_reinserted(tmp_path, monkeypatch):
    import contextlib

    monkeypatch.chdir(tmp_path)
    q = tmp_path / "pending_queue.json"
    q.write_text(json.dumps([{"video_id": "a", "title": "A"}]), encoding="utf-8")
    done = tmp_path / "pending_queue.synced.json"
    monkeypatch.setattr(sync_pending_queue, "QUEUE_FILE", q)
    monkeypatch.setattr(sync_pending_queue, "DONE_FILE", done)
    monkeypatch.setattr(sync_pending_queue.time, "sleep", lambda s: None)

    @contextlib.contextmanager
    def ocupada(path, timeout=10.0):
        raise TimeoutError("trava ocupada")
        yield

    fake = _FakeYT(tmp_path / "outro.json")
    (tmp_path / "outro.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(sync_pending_queue, "get_youtube_client", lambda *a: fake)
    monkeypatch.setattr(sync_pending_queue, "file_lock", ocupada)
    sync_pending_queue.sync_queue()
    assert fake.inseridos == ["a"]
    assert json.loads(done.read_text(encoding="utf-8")) == ["a"]

    # proximo sync, trava livre: tira 'a' da fila sem reinserir
    monkeypatch.setattr(sync_pending_queue, "file_lock", json_store.file_lock)
    fake2 = _FakeYT(tmp_path / "outro.json")
    monkeypatch.setattr(sync_pending_queue, "get_youtube_client", lambda *a: fake2)
    sync_pending_queue.sync_queue()
    assert fake2.inseridos == []
    assert json.loads(q.read_text(encoding="utf-8")) == []
    assert not done.exists()
