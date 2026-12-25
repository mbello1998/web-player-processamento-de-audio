"""Persistência do server.py: escrita atômica, cache da biblioteca/catálogo, trava dos JSONs
compartilhados e 400 em JSON inválido. Tudo roda num diretório temporário (os caminhos do
server.py são relativos ao cwd), nunca nos dados reais."""
import http.client
import json
import os
import threading
import time

import pytest

import server


@pytest.fixture
def srv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    server._LIBRARY_CACHE.update(mtime=0.0, data=[])
    server._SPOTIFY_CACHE.update(mtime=None, body=b"{}")
    return server


@pytest.fixture
def http_srv(srv):
    httpd = server.ThreadingMusicServer(("127.0.0.1", 0), server.MusicServerHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def post(port, path, body: bytes):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("POST", path, body=body, headers={"Content-Type": "application/json", "Content-Length": str(len(body))})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def bump_mtime(path):
    # mtime do NTFS pode não andar entre duas escritas rápidas; força um valor diferente
    st = os.stat(path)
    os.utime(path, (st.st_atime, st.st_mtime + 5))


def test_write_json_atomic_writes_and_leaves_no_tmp(srv, tmp_path):
    target = tmp_path / "x.json"
    srv.write_json_atomic(target, {"a": "ção"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": "ção"}
    assert not (tmp_path / "x.json.tmp").exists()


def test_write_json_atomic_failure_keeps_old_file(srv, tmp_path):
    target = tmp_path / "x.json"
    srv.write_json_atomic(target, {"v": 1})
    with pytest.raises(TypeError):
        srv.write_json_atomic(target, {"v": object()})  # não serializável: falha no meio do dump
    assert json.loads(target.read_text(encoding="utf-8")) == {"v": 1}


def test_load_library_returns_independent_copy(srv):
    srv.save_library([{"video_id": "a", "category": "X"}])
    lib = srv.load_library()
    lib[0]["category"] = "Y"
    lib.insert(0, {"video_id": "b"})
    assert srv.load_library() == [{"video_id": "a", "category": "X"}]


def test_load_library_reloads_when_file_changes(srv):
    srv.save_library([{"video_id": "a"}])
    assert [t["video_id"] for t in srv.load_library()] == ["a"]
    srv.LIBRARY_FILE.write_text(json.dumps([{"video_id": "z"}]), encoding="utf-8")
    bump_mtime(srv.LIBRARY_FILE)
    assert [t["video_id"] for t in srv.load_library()] == ["z"]


def test_failed_save_does_not_leak_into_cache(srv, monkeypatch):
    srv.save_library([{"video_id": "a"}])
    lib = srv.load_library()
    lib.insert(0, {"video_id": "novo"})

    def boom(*a, **k):
        raise PermissionError("arquivo bloqueado")

    monkeypatch.setattr(srv, "write_json_atomic", boom)
    with pytest.raises(PermissionError):
        srv.save_library(lib)
    assert [t["video_id"] for t in srv.load_library()] == ["a"]


def test_spotify_catalog_cached_and_refreshed(srv):
    assert srv.spotify_catalog_body() == b"{}"
    srv.SPOTIFY_CATALOG_FILE.write_text(json.dumps({"p": [1]}), encoding="utf-8")
    assert json.loads(srv.spotify_catalog_body()) == {"p": [1]}
    srv.SPOTIFY_CATALOG_FILE.write_text("{corrompido", encoding="utf-8")
    bump_mtime(srv.SPOTIFY_CATALOG_FILE)
    assert json.loads(srv.spotify_catalog_body()) == {"p": [1]}  # mantém a última versão boa


def test_invalid_json_body_returns_400(http_srv):
    status, body = post(http_srv, "/api/queue/add", b"{nao e json")
    assert status == 400
    assert json.loads(body) == {"error": "Invalid JSON body"}


def test_concurrent_stat_plays_are_not_lost(srv, http_srv):
    # 40 "tocou" simultâneos + leituras de curadoria (que também gravam track_stats) no meio:
    # sem a trava, incrementos se perdiam no ler-modificar-gravar.
    n = 40
    erros = []

    def tocar():
        s, _ = post(http_srv, "/api/stats/play", json.dumps({"video_id": "v1"}).encode())
        if s != 200:
            erros.append(s)

    def curadoria():
        for _ in range(5):
            srv.load_track_stats()

    ts = [threading.Thread(target=tocar) for _ in range(n)] + [threading.Thread(target=curadoria) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=30)
    assert not erros
    stats = json.loads(srv.TRACK_STATS_FILE.read_text(encoding="utf-8"))
    assert stats["v1"]["plays"] == n


def test_track_stats_sync_with_history_is_reentrant(srv):
    # load_track_stats pega a trava e também roda dentro de handlers que já a seguram
    srv.HISTORY_FILE.write_text(json.dumps([{"video_id": "h"}, {"video_id": "h"}]), encoding="utf-8")
    done = []

    def dentro_da_trava():
        with srv._FILE_LOCK:
            done.append(srv.load_track_stats()["h"]["plays"])

    t = threading.Thread(target=dentro_da_trava)
    t.start()
    t.join(timeout=5)
    assert done == [2], "travou (deadlock) ou nao sincronizou com o historico"


def test_atomic_write_survives_concurrent_reader(srv, tmp_path):
    # Windows: os.replace sobre arquivo aberto por outro leitor da PermissionError; precisa retentar
    target = tmp_path / "h.json"
    srv.write_json_atomic(target, [1])
    f = open(target, "r", encoding="utf-8")
    threading.Timer(0.1, f.close).start()  # leitor segura o arquivo por 100 ms
    srv.write_json_atomic(target, [2])
    assert json.loads(target.read_text(encoding="utf-8")) == [2]


def test_seen_ids_merge_keeps_ids_from_concurrent_saves(srv):
    # duas descobertas carregaram o mesmo estado antigo e cada uma soma um id diferente
    antigo = srv.load_seen_ids()
    srv.save_seen_ids(antigo | {"a"})
    srv.save_seen_ids(antigo | {"b"})
    assert srv.load_seen_ids() == {"a", "b"}


@pytest.mark.parametrize("corpo", [b"[]", b'"x"', b"1"])
def test_non_object_json_body_returns_400(http_srv, corpo):
    status, body = post(http_srv, "/api/queue/add", corpo)
    assert status == 400
    assert json.loads(body) == {"error": "JSON body must be an object"}


def test_history_add_reports_failure_instead_of_ok(srv, http_srv, monkeypatch):
    def boom(*a, **k):
        raise PermissionError("bloqueado")

    monkeypatch.setattr(srv, "save_history", boom)
    status, body = post(http_srv, "/api/history/add", json.dumps({"track": {"video_id": "v", "title": "t", "category": "Outros"}}).encode())
    assert status == 500


def test_corrupt_library_is_not_overwritten_by_add(srv, http_srv, monkeypatch):
    # leitura que falha nao pode virar [] e gravar so a faixa nova por cima da biblioteca
    monkeypatch.setattr("build_full_player.rebuild_player_html", lambda: None, raising=False)
    srv.LIBRARY_FILE.write_text('[{"video_id": "a"}, {"video_id"', encoding="utf-8")  # truncado
    antes = srv.LIBRARY_FILE.read_bytes()
    status, _ = post(http_srv, "/api/library/add", json.dumps({"video_id": "novo", "title": "t", "category": "Outros"}).encode())
    assert status == 500
    assert srv.LIBRARY_FILE.read_bytes() == antes


def test_corrupt_history_is_not_overwritten_by_add(srv, http_srv):
    srv.HISTORY_FILE.write_text("[{", encoding="utf-8")
    status, _ = post(http_srv, "/api/history/add", json.dumps({"track": {"video_id": "v", "title": "t", "category": "Outros"}}).encode())
    assert status == 500
    assert srv.HISTORY_FILE.read_text(encoding="utf-8") == "[{"


def test_stats_save_failure_returns_500(srv, http_srv, monkeypatch):
    def boom(*a, **k):
        raise PermissionError("bloqueado")

    monkeypatch.setattr(srv, "write_json_atomic", boom)
    status, _ = post(http_srv, "/api/stats/play", json.dumps({"video_id": "v1"}).encode())
    assert status == 500


def test_genre_rotation_concurrent_calls_do_not_repeat(srv):
    cat = next(iter(srv.GENRE_SEARCH_QUERIES))
    n = len(srv.GENRE_SEARCH_QUERIES[cat])
    out = []
    ts = [threading.Thread(target=lambda: out.append(srv.get_next_query(cat))) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=10)
    assert json.loads(srv.ROTATION_FILE.read_text(encoding="utf-8"))[cat] == n
