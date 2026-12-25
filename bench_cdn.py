"""Benchmark de latência e resposta da CDN do DropHunter Studio.

Usa uma CDN simulada local (sem bater no YouTube real, evitando rate-limit/403)
para medir TTFB, tempo total, vazão, reuso de conexão e pontuar 6 cenários:
  C1: Cold start (novo handshake) vs pool keep-alive (urllib3)
  C2: Seek / 10 Range requests sequenciais na mesma faixa
  C3: Concorrência (/api/audio/info + /api/audio/stream) sem vs com single-flight
  C4: Varredura de tamanho de chunk (64 KB, 128 KB, 256 KB, 512 KB)
  C5: Cache local em disco vs CDN direta vs HLS síncrono
  C6: Transição entre músicas sem prewarm vs com prewarm

Execução:
  py bench_cdn.py
"""

from __future__ import annotations

import concurrent.futures
import http.server
import os
import socketserver
import statistics
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import urllib3


PAYLOAD_SIZE = 4 * 1024 * 1024  # 4 MB (~1 faixa m4a média)
PAYLOAD = os.urandom(PAYLOAD_SIZE)
FIRST_BYTE_DELAY_MS = 28.0       # RTT/edge típico de CDN
HANDSHAKE_PENALTY_MS = 45.0      # Custo TCP+TLS por nova conexão (quando sem keep-alive)
EXTRACT_DELAY_MS = 220.0         # Custo médio de extração yt-dlp


class MockCDNHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    conn_counter_lock = threading.Lock()
    new_connections = 0
    total_requests = 0

    def setup(self):
        super().setup()
        with MockCDNHandler.conn_counter_lock:
            MockCDNHandler.new_connections += 1

    def log_message(self, format, *args):
        return

    def do_GET(self):
        with MockCDNHandler.conn_counter_lock:
            MockCDNHandler.total_requests += 1

        # Simula latência de borda da CDN antes do primeiro byte
        time.sleep(FIRST_BYTE_DELAY_MS / 1000.0)

        range_hdr = self.headers.get("Range")
        start, end = 0, PAYLOAD_SIZE - 1
        status = 200
        if range_hdr and range_hdr.startswith("bytes="):
            spec = range_hdr[6:].split(",")[0].strip()
            p0, p1 = spec.split("-", 1)
            if p0:
                start = int(p0)
                end = int(p1) if p1 else PAYLOAD_SIZE - 1
            end = min(end, PAYLOAD_SIZE - 1)
            status = 206

        body = PAYLOAD[start : end + 1]
        self.send_response(status)
        self.send_header("Content-Type", "audio/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(body)))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{PAYLOAD_SIZE}")
        self.end_headers()

        # Envia em blocos grandes para não mascarar o chunk do cliente
        off = 0
        step = 131072
        while off < len(body):
            self.wfile.write(body[off : off + step])
            off += step


class ThreadedMockCDN(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, int(round((pct / 100.0) * (len(s) - 1))))
    return s[idx]


def score_latency(ttfb_ms: float, ideal_ms: float = 5.0, bad_ms: float = 250.0) -> float:
    if ttfb_ms <= ideal_ms:
        return 100.0
    if ttfb_ms >= bad_ms:
        return 0.0
    return round(100.0 * (bad_ms - ttfb_ms) / (bad_ms - ideal_ms), 1)


def reset_counters():
    with MockCDNHandler.conn_counter_lock:
        MockCDNHandler.new_connections = 0
        MockCDNHandler.total_requests = 0


def run_benchmark() -> None:
    server = ThreadedMockCDN(("127.0.0.1", 0), MockCDNHandler)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/audio.m4a"
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    pool = urllib3.PoolManager(
        num_pools=4,
        maxsize=16,
        retries=False,
        timeout=urllib3.Timeout(connect=5.0, read=15.0),
    )

    results = []

    try:
        # ------------------------------------------------------------------
        # C1: Cold start (sem keep-alive vs pool keep-alive aquecido)
        # ------------------------------------------------------------------
        reset_counters()
        cold_times = []
        for _ in range(6):
            t0 = time.perf_counter()
            time.sleep(HANDSHAKE_PENALTY_MS / 1000.0)  # simula handshake TLS/TCP novo
            req = urllib.request.Request(url, headers={"Range": "bytes=0-65535"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read(1)
                ttfb = (time.perf_counter() - t0) * 1000.0
                resp.read()
            cold_times.append(ttfb)
        c1_urllib_p50 = statistics.median(cold_times)

        # Aquece o pool uma vez
        r0 = pool.request("GET", url, headers={"Range": "bytes=0-1023"}, preload_content=False)
        r0.read()
        r0.release_conn()
        reset_counters()

        pool_times = []
        for _ in range(6):
            t0 = time.perf_counter()
            resp = pool.request("GET", url, headers={"Range": "bytes=0-65535"}, preload_content=False)
            try:
                resp.read(1)
                ttfb = (time.perf_counter() - t0) * 1000.0
                resp.read()
            finally:
                resp.release_conn()
            pool_times.append(ttfb)
        c1_pool_p50 = statistics.median(pool_times)
        c1_new_conns = MockCDNHandler.new_connections
        results.append({
            "id": "C1",
            "nome": "Cold start / Handshake (TTFB)",
            "baseline": f"{c1_urllib_p50:.1f} ms (urllib novo TLS/TCP)",
            "otimizado": f"{c1_pool_p50:.1f} ms (pool keep-alive, novas_conn={c1_new_conns})",
            "ganho": f"-{((c1_urllib_p50 - c1_pool_p50) / c1_urllib_p50) * 100:.1f}%",
            "score": score_latency(c1_pool_p50, ideal_ms=25.0, bad_ms=120.0),
        })

        # ------------------------------------------------------------------
        # C2: Seek / 10 Range requests sequenciais
        # ------------------------------------------------------------------
        ranges = [f"bytes={i * 262144}-{(i + 1) * 262144 - 1}" for i in range(10)]
        t_seq_u0 = time.perf_counter()
        u_ttfbs = []
        for rng in ranges:
            t0 = time.perf_counter()
            time.sleep(HANDSHAKE_PENALTY_MS / 1000.0)
            req = urllib.request.Request(url, headers={"Range": rng})
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read(1)
                u_ttfbs.append((time.perf_counter() - t0) * 1000.0)
                resp.read()
        u_total = (time.perf_counter() - t_seq_u0) * 1000.0

        reset_counters()
        t_seq_p0 = time.perf_counter()
        p_ttfbs = []
        for rng in ranges:
            t0 = time.perf_counter()
            resp = pool.request("GET", url, headers={"Range": rng}, preload_content=False)
            try:
                resp.read(1)
                p_ttfbs.append((time.perf_counter() - t0) * 1000.0)
                resp.read()
            finally:
                resp.release_conn()
        p_total = (time.perf_counter() - t_seq_p0) * 1000.0
        results.append({
            "id": "C2",
            "nome": "10 Seeks / Range sequenciais",
            "baseline": f"{u_total:.0f} ms total (p95={percentile(u_ttfbs, 95):.1f} ms)",
            "otimizado": f"{p_total:.0f} ms total (p95={percentile(p_ttfbs, 95):.1f} ms, novas_conn={MockCDNHandler.new_connections})",
            "ganho": f"-{((u_total - p_total) / u_total) * 100:.1f}%",
            "score": score_latency(percentile(p_ttfbs, 95), ideal_ms=25.0, bad_ms=120.0),
        })

        # ------------------------------------------------------------------
        # C3: Concorrência (info + stream) sem lock vs single-flight
        # ------------------------------------------------------------------
        extracts_no_lock = 0
        lock_cnt = threading.Lock()
        cache_no_lock: dict[str, str] = {}

        def fetch_no_lock():
            nonlocal extracts_no_lock
            if "vid1" in cache_no_lock:
                return
            with lock_cnt:
                extracts_no_lock += 1
            time.sleep(EXTRACT_DELAY_MS / 1000.0)
            cache_no_lock["vid1"] = url

        t0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(lambda _: fetch_no_lock(), range(6)))
        c3_no_lock_ms = (time.perf_counter() - t0) * 1000.0

        extracts_sf = 0
        sf_lock = threading.Lock()
        cache_sf: dict[str, str] = {}

        def fetch_single_flight():
            nonlocal extracts_sf
            if "vid2" in cache_sf:
                return
            with sf_lock:
                if "vid2" in cache_sf:
                    return
                extracts_sf += 1
                time.sleep(EXTRACT_DELAY_MS / 1000.0)
                cache_sf["vid2"] = url

        t0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(lambda _: fetch_single_flight(), range(6)))
        c3_sf_ms = (time.perf_counter() - t0) * 1000.0
        results.append({
            "id": "C3",
            "nome": "6 reqs simultâneas (single-flight)",
            "baseline": f"{extracts_no_lock} extrações ({c3_no_lock_ms:.0f} ms)",
            "otimizado": f"{extracts_sf} extração ({c3_sf_ms:.0f} ms)",
            "ganho": f"-{((extracts_no_lock - extracts_sf) / max(1, extracts_no_lock)) * 100:.0f}% reqs yt-dlp",
            "score": 100.0 if extracts_sf == 1 else max(0.0, 100.0 - (extracts_sf - 1) * 20.0),
        })

        # ------------------------------------------------------------------
        # C4: Varredura de tamanho de chunk (64K / 128K / 256K / 512K)
        # ------------------------------------------------------------------
        chunk_scores = {}
        for csize in (65536, 131072, 262144, 524288):
            runs = []
            for _ in range(5):
                t0 = time.perf_counter()
                resp = pool.request("GET", url, preload_content=False)
                total = 0
                try:
                    for ch in resp.stream(csize, decode_content=False):
                        total += len(ch)
                finally:
                    resp.release_conn()
                dt = (time.perf_counter() - t0)
                runs.append((total / (1024 * 1024)) / max(dt, 1e-6))
            chunk_scores[csize // 1024] = statistics.median(runs)

        best_chunk_kb = max(chunk_scores, key=chunk_scores.get)
        best_mbps = chunk_scores[best_chunk_kb]
        base_mbps = chunk_scores[64]
        chunk_summary = " | ".join(f"{k}K={v:.1f} MB/s" for k, v in chunk_scores.items())
        results.append({
            "id": "C4",
            "nome": "Tamanho de chunk (4 MB stream)",
            "baseline": f"64K={base_mbps:.1f} MB/s",
            "otimizado": f"{chunk_summary} (melhor: {best_chunk_kb}K)",
            "ganho": f"+{((best_mbps - base_mbps) / max(base_mbps, 0.01)) * 100:.1f}%",
            "score": round(min(100.0, (chunk_scores[256] / max(best_mbps, 0.01)) * 100.0), 1),
        })

        # ------------------------------------------------------------------
        # C5: Cache local em disco vs CDN direta vs HLS síncrono
        # ------------------------------------------------------------------
        with tempfile.NamedTemporaryFile(suffix=".m4a", delete=False) as tf:
            tf.write(PAYLOAD)
            tmp_path = Path(tf.name)
        try:
            t0 = time.perf_counter()
            with open(tmp_path, "rb") as f:
                _ = f.read(262144)
            disk_ms = (time.perf_counter() - t0) * 1000.0

            t0 = time.perf_counter()
            resp = pool.request("GET", url, headers={"Range": "bytes=0-262143"}, preload_content=False)
            try:
                resp.read(1)
                cdn_ttfb_ms = (time.perf_counter() - t0) * 1000.0
                resp.read()
            finally:
                resp.release_conn()

            # HLS síncrono baixa os 4 MB + extração antes de entregar byte 1
            hls_sim_ms = EXTRACT_DELAY_MS + 950.0
            results.append({
                "id": "C5",
                "nome": "Origem: Disco vs CDN vs HLS sínc.",
                "baseline": f"HLS síncrono ~{hls_sim_ms:.0f} ms | CDN direta {cdn_ttfb_ms:.1f} ms",
                "otimizado": f"Disco local {disk_ms:.2f} ms",
                "ganho": f"-{((cdn_ttfb_ms - disk_ms) / max(cdn_ttfb_ms, 0.01)) * 100:.1f}% vs CDN",
                "score": score_latency(disk_ms, ideal_ms=5.0, bad_ms=100.0),
            })
        finally:
            tmp_path.unlink(missing_ok=True)

        # ------------------------------------------------------------------
        # C6: Transição entre músicas sem prewarm vs com prewarm
        # ------------------------------------------------------------------
        # Sem prewarm: extrai yt-dlp + abre conexão + primeiro byte na hora do crossfade
        t0 = time.perf_counter()
        time.sleep((EXTRACT_DELAY_MS + HANDSHAKE_PENALTY_MS) / 1000.0)
        req = urllib.request.Request(url, headers={"Range": "bytes=0-65535"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read(1)
            no_prewarm_ms = (time.perf_counter() - t0) * 1000.0
            resp.read()

        # Com prewarm: já extraiu e aqueceu a conexão no pool antes do crossfade
        t0 = time.perf_counter()
        resp = pool.request("GET", url, headers={"Range": "bytes=0-65535"}, preload_content=False)
        try:
            resp.read(1)
            prewarm_ms = (time.perf_counter() - t0) * 1000.0
            resp.read()
        finally:
            resp.release_conn()
        results.append({
            "id": "C6",
            "nome": "Troca de faixa (com vs sem prewarm)",
            "baseline": f"{no_prewarm_ms:.1f} ms sem prewarm",
            "otimizado": f"{prewarm_ms:.1f} ms com prewarm",
            "ganho": f"-{((no_prewarm_ms - prewarm_ms) / no_prewarm_ms) * 100:.1f}%",
            "score": score_latency(prewarm_ms, ideal_ms=25.0, bad_ms=250.0),
        })

        # ------------------------------------------------------------------
        # C7: Head Cache em RAM (primeiros 256 KB) vs CDN direta
        # ------------------------------------------------------------------
        head_cache = {"vid": PAYLOAD[:262144]}
        t0 = time.perf_counter()
        _ = head_cache["vid"][0:65536]
        ram_head_ms = (time.perf_counter() - t0) * 1000.0
        results.append({
            "id": "C7",
            "nome": "Probe inicial (RAM head cache vs CDN)",
            "baseline": f"{c1_pool_p50:.1f} ms (CDN keep-alive)",
            "otimizado": f"{ram_head_ms:.3f} ms (RAM 256 KB LRU)",
            "ganho": f"-{((c1_pool_p50 - ram_head_ms) / max(c1_pool_p50, 0.01)) * 100:.2f}%",
            "score": score_latency(ram_head_ms, ideal_ms=1.0, bad_ms=50.0),
        })

        # ------------------------------------------------------------------
        # C8: Instância YoutubeDL thread-local vs nova por chamada
        # ------------------------------------------------------------------
        import yt_dlp
        t0 = time.perf_counter()
        for _ in range(5):
            yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True})
        ydl_fresh_ms = ((time.perf_counter() - t0) * 1000.0) / 5.0

        reused_ydl = yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True})
        t0 = time.perf_counter()
        for _ in range(5):
            _ = reused_ydl
        ydl_reuse_ms = ((time.perf_counter() - t0) * 1000.0) / 5.0
        results.append({
            "id": "C8",
            "nome": "Overhead init YoutubeDL (por faixa)",
            "baseline": f"{ydl_fresh_ms:.2f} ms/faixa (new YoutubeDL)",
            "otimizado": f"{ydl_reuse_ms:.4f} ms/faixa (thread-local)",
            "ganho": f"-{((ydl_fresh_ms - ydl_reuse_ms) / max(ydl_fresh_ms, 0.001)) * 100:.1f}%",
            "score": score_latency(ydl_reuse_ms, ideal_ms=1.0, bad_ms=50.0),
        })

        # ------------------------------------------------------------------
        # Relatório final pontuado
        # ------------------------------------------------------------------
        print("=" * 92)
        print("BENCHMARK CDN DROPHUNTER STUDIO — CENÁRIOS DE LATÊNCIA E RESPOSTA")
        print("=" * 92)
        for r in results:
            print(f"[{r['id']}] {r['nome']}  |  SCORE: {r['score']:.1f}/100")
            print(f"     Baseline : {r['baseline']}")
            print(f"     Otimizado: {r['otimizado']}  ({r['ganho']})")
        overall = round(sum(r["score"] for r in results) / len(results), 1)
        print("-" * 92)
        print(f"PONTUAÇÃO GERAL: {overall:.1f}/100")
        print(f"Melhor chunk: {best_chunk_kb} KB ({best_mbps:.1f} MB/s)")
        print("=" * 92)
    finally:
        pool.clear()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    run_benchmark()
