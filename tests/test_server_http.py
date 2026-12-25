"""HTTP/1.1 keep-alive, log, 500 sem detalhe interno e leitura estrita no server.py.
Servidor de verdade numa porta livre, com cwd num diretorio temporario."""
import http.client
import json
import logging
import socket
import threading
import time

import pytest

import server


@pytest.fixture
def port(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    server._LIBRARY_CACHE.update(mtime=0.0, data=[])
    server._QUEUE_CACHE.update(mtime=0.0, data=[])
    httpd = server.ThreadingMusicServer(("127.0.0.1", 0), server.MusicServerHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def call(conn, method, path, body=None):
    headers = {"Content-Type": "application/json"} if body is not None else {}
    conn.request(method, path, body=body, headers=headers)
    r = conn.getresponse()
    return r, r.read()


# ---------- keep-alive ----------
def test_keep_alive_reuses_connection_for_json_static_and_options(port, tmp_path):
    (tmp_path / "pagina.html").write_text("<p>oi</p>", encoding="utf-8")
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    r, _ = call(c, "GET", "/api/queue")
    assert r.version == 11 and r.status == 200
    sock = c.sock
    r, body = call(c, "GET", "/pagina.html")
    assert r.status == 200 and body == b"<p>oi</p>"
    r, body = call(c, "OPTIONS", "/api/queue")
    assert r.status == 200 and r.getheader("Content-Length") == "0" and body == b""
    r, _ = call(c, "POST", "/api/queue/add", json.dumps({"video_id": "v", "title": "t"}))
    assert r.status == 200
    assert c.sock is sock, "abriu conexao nova: keep-alive nao funcionou"
    c.close()


def test_route_that_forgets_to_respond_closes_connection_instead_of_hanging(port, monkeypatch):
    monkeypatch.setattr(server.MusicServerHandler, "do_GET", lambda self: None)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    t0 = time.monotonic()
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        call(c, "GET", "/qualquer")
    assert time.monotonic() - t0 < 3, "cliente ficou esperando: a conexao deveria fechar"


def test_idle_keep_alive_connection_is_closed(port, monkeypatch):
    monkeypatch.setattr(server.MusicServerHandler, "IDLE_TIMEOUT", 0.5)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    call(c, "GET", "/api/queue")
    c.sock.settimeout(5)
    time.sleep(1.2)
    assert c.sock.recv(1) == b"", "conexao ociosa continuou aberta (thread presa)"
    c.close()


# ---------- 500 sem detalhe interno ----------
def test_500_does_not_leak_internal_detail(port, monkeypatch):
    def boom():
        raise RuntimeError(r"C:\segredo\caminho interno")

    monkeypatch.setattr(server, "load_history", boom)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    r, body = call(c, "GET", "/api/history")
    assert r.status == 500
    assert json.loads(body) == {"error": "internal server error"}
    # e a conexao segue utilizavel depois do erro
    r, _ = call(c, "GET", "/api/queue")
    assert r.status == 200


# ---------- log ----------
def test_access_log_is_debug_and_server_errors_are_warning(port, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger="drophunter")
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    call(c, "GET", "/api/queue")
    monkeypatch.setattr(server, "load_history", lambda: 1 / 0)
    call(c, "GET", "/api/history")
    time.sleep(0.1)
    acesso_ok = [r for r in caplog.records if "/api/queue" in r.getMessage()]
    assert acesso_ok and all(r.levelno == logging.DEBUG for r in acesso_ok)
    erro = [r for r in caplog.records if r.levelno >= logging.ERROR and "/api/history" in r.getMessage()]
    assert erro and erro[0].exc_info, "erro sem stack trace no log"


# ---------- leitura estrita ----------
def test_corrupt_queue_is_not_overwritten(port, tmp_path):
    (tmp_path / "pending_queue.json").write_text('[{"video_id": "a"', encoding="utf-8")
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    r, body = call(c, "POST", "/api/queue/add", json.dumps({"video_id": "v", "title": "t"}))
    assert r.status == 500
    assert json.loads(body) == {"error": "storage file unreadable; nothing was written"}
    assert (tmp_path / "pending_queue.json").read_text(encoding="utf-8") == '[{"video_id": "a"'


def test_corrupt_track_stats_survives_get_and_post(port, tmp_path):
    (tmp_path / "playback_history.json").write_text('[{"video_id": "h"}]', encoding="utf-8")
    (tmp_path / "track_stats.json").write_text("{corrompido", encoding="utf-8")
    assert server.load_track_stats() == {}  # caminho de GET: segue sem gravar
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    r, _ = call(c, "POST", "/api/stats/play", json.dumps({"video_id": "h"}))
    assert r.status == 500
    assert (tmp_path / "track_stats.json").read_text(encoding="utf-8") == "{corrompido"


def test_corrupt_seen_ids_is_not_overwritten(port, tmp_path):
    (tmp_path / "seen_suggested_ids.json").write_text("[1,", encoding="utf-8")
    server.save_seen_ids({"novo"})
    assert (tmp_path / "seen_suggested_ids.json").read_text(encoding="utf-8") == "[1,"


def test_idle_close_is_not_a_warning(port, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger="drophunter")
    monkeypatch.setattr(server.MusicServerHandler, "IDLE_TIMEOUT", 0.3)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    call(c, "GET", "/api/queue")
    time.sleep(0.9)
    c.close()
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING], "fechar conexao ociosa virou alerta"


def test_player_rebuild_runs_outside_lock_but_before_response(port, monkeypatch):
    import build_full_player

    estado = {"rodou": False, "espera_trava": None}

    def rebuild_lento():
        # enquanto recompila, OUTRA thread precisa conseguir a trava na hora
        # (na mesma thread nao prova nada: a trava e reentrante)
        def outra():
            t0 = time.monotonic()
            with server._FILE_LOCK:
                estado["espera_trava"] = time.monotonic() - t0

        t = threading.Thread(target=outra)
        t.start()
        t.join(timeout=0.25)
        time.sleep(0.3)
        t.join(timeout=5)
        estado["rodou"] = True

    monkeypatch.setattr(build_full_player, "rebuild_player_html", rebuild_lento)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    r, _ = call(c, "POST", "/api/library/add", json.dumps({"video_id": "v", "title": "t", "category": "Outros", "bpm": 120}))
    assert r.status == 200
    assert estado["rodou"], "resposta saiu antes de recompilar o player"
    assert estado["espera_trava"] is not None and estado["espera_trava"] < 0.1
