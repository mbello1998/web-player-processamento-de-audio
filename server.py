import collections
import contextlib
import http.server
import json
import logging
import os
import re
from pathlib import Path
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import urllib3
import yt_dlp

from json_store import file_lock, write_json_atomic

# Log com data/hora e nivel (configurado em run_server). LOG_LEVEL=DEBUG mostra o log de acesso.
log = logging.getLogger("drophunter")

PORT = 5050
QUEUE_FILE = Path("pending_queue.json")
SUGGESTIONS_FILE = Path("suggested_tracks.json")
SEEN_FILE = Path("seen_suggested_ids.json")
ROTATION_FILE = Path("genre_rotation.json")
LIBRARY_FILE = Path("complete_library.json")
HISTORY_FILE = Path("playback_history.json")
TRACK_STATS_FILE = Path("track_stats.json")

AUDIO_CACHE = {}
_HLS_CACHE_DIR = Path(tempfile.gettempdir()) / "drophunter_hls_cache"
_HLS_LOCKS = {}
_HLS_LOCKS_GUARD = threading.Lock()
_INFO_LOCKS = {}
_INFO_LOCKS_GUARD = threading.Lock()
_YOUTUBE_USE_HLS_UNTIL = 0.0
_YOUTUBE_HLS_MODE_TTL = 600  # 10 min: depois tenta URL direta de novo
_STREAM_CHUNK_SIZE = 262144  # 256 KB por chunk (menos overhead de syscall/write)

# Pool HTTPS keep-alive para reutilizar conexões TCP/TLS com a CDN do YouTube/SoundCloud
_CDN_POOL = urllib3.PoolManager(
    num_pools=16,
    maxsize=32,
    retries=False,
    timeout=urllib3.Timeout(connect=5.0, read=15.0),
)

# Cache em RAM dos primeiros 256 KB das faixas pré-aquecidas (LRU, máx 32 faixas ≈ 8 MB, TTL 10 min)
_CDN_HEAD_CACHE = collections.OrderedDict()
_CDN_HEAD_CACHE_LOCK = threading.Lock()
_CDN_HEAD_CACHE_MAX = 32
_CDN_HEAD_CACHE_TTL = 600
_CDN_HEAD_MAX_BYTES = _STREAM_CHUNK_SIZE

def _put_head_cache(video_id, data, content_type, total_size, duration=0):
    if not video_id or not data or len(data) > _CDN_HEAD_MAX_BYTES:
        return
    with _CDN_HEAD_CACHE_LOCK:
        _CDN_HEAD_CACHE[video_id] = {
            "data": data,
            "content_type": content_type,
            "total_size": total_size,
            "duration": duration,
            "time": time.time(),
        }
        _CDN_HEAD_CACHE.move_to_end(video_id)
        while len(_CDN_HEAD_CACHE) > _CDN_HEAD_CACHE_MAX:
            _CDN_HEAD_CACHE.popitem(last=False)

def _get_head_cache(video_id):
    with _CDN_HEAD_CACHE_LOCK:
        entry = _CDN_HEAD_CACHE.get(video_id)
        if not entry:
            return None
        if (time.time() - entry["time"]) >= _CDN_HEAD_CACHE_TTL:
            _CDN_HEAD_CACHE.pop(video_id, None)
            return None
        _CDN_HEAD_CACHE.move_to_end(video_id)
        return entry

# YoutubeDL reutilizável por thread (evita re-parse de cookies e setup de extratores a cada faixa)
_THREAD_YDL = threading.local()

def _get_thread_ydl():
    cookies_path = Path("cookies.txt")
    try:
        cookies_mtime = cookies_path.stat().st_mtime if cookies_path.exists() and cookies_path.stat().st_size > 0 else 0
    except OSError:
        cookies_mtime = 0
    ydl = getattr(_THREAD_YDL, "ydl", None)
    last_mtime = getattr(_THREAD_YDL, "cookies_mtime", -1)
    if ydl is None or last_mtime != cookies_mtime:
        ydl_opts = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "extract_flat": False,
            "skip_download": True,
            "socket_timeout": 8,
            # yt-dlp tenta de novo até 10x por padrão - sem isso, um YouTube lento podia
            # prender essa chamada por minutos (10 tentativas x 10s) antes de desistir.
            "retries": 2,
        }
        if cookies_mtime > 0:
            ydl_opts["cookiefile"] = "cookies.txt"
        ydl = yt_dlp.YoutubeDL(ydl_opts)
        _THREAD_YDL.ydl = ydl
        _THREAD_YDL.cookies_mtime = cookies_mtime
    return ydl

def _get_hls_lock(video_id):
    with _HLS_LOCKS_GUARD:
        lock = _HLS_LOCKS.get(video_id)
        if lock is None:
            lock = threading.Lock()
            _HLS_LOCKS[video_id] = lock
        return lock

def _get_info_lock(video_id):
    with _INFO_LOCKS_GUARD:
        lock = _INFO_LOCKS.get(video_id)
        if lock is None:
            lock = threading.Lock()
            _INFO_LOCKS[video_id] = lock
        return lock

def _get_cached_hls_file(video_id):
    if not video_id or is_soundcloud_id(video_id):
        return None
    # Evita path traversal se vier um id estranho
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,32}", video_id):
        return None
    cache_file = _HLS_CACHE_DIR / f"{video_id}.m4a"
    try:
        if cache_file.exists() and cache_file.stat().st_size > 0:
            return cache_file
    except OSError:
        return None
    return None

def ensure_youtube_hls_cached(video_id, duration=0):
    """Baixa/remuxa HLS (m3u8) para m4a em cache local (single-flight por video_id)."""
    _HLS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = _HLS_CACHE_DIR / f"{video_id}.m4a"

    if cache_file.exists() and cache_file.stat().st_size > 0:
        AUDIO_CACHE[video_id] = {"hls": True, "duration": duration or (AUDIO_CACHE.get(video_id) or {}).get("duration", 0), "time": time.time()}
        return cache_file, duration or (AUDIO_CACHE.get(video_id) or {}).get("duration", 0)

    lock = _get_hls_lock(video_id)
    with lock:
        if cache_file.exists() and cache_file.stat().st_size > 0:
            AUDIO_CACHE[video_id] = {"hls": True, "duration": duration or (AUDIO_CACHE.get(video_id) or {}).get("duration", 0), "time": time.time()}
            return cache_file, duration or (AUDIO_CACHE.get(video_id) or {}).get("duration", 0)

        ydl_opts = {
            "format": "bestaudio[protocol*=m3u8]/bestaudio/best",
            "quiet": True,
            "no_warnings": True,
            "extract_flat": False,
            "skip_download": True,
            "socket_timeout": 10,
            "retries": 2,
        }
        if Path("cookies.txt").exists() and Path("cookies.txt").stat().st_size > 0:
            ydl_opts["cookiefile"] = "cookies.txt"

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
                hls_url = info.get("url")
                duration = duration or info.get("duration") or 0
        except Exception as e:
            log.warning(f"stream: fallback HLS falhou ao extrair {video_id}: {e}")
            return None, duration

        if not hls_url:
            return None, duration

        tmp_file = _HLS_CACHE_DIR / f"{video_id}.{threading.get_ident()}.tmp.m4a"
        try:
            res = subprocess.run(
                ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", hls_url, "-vn", "-c:a", "copy", "-movflags", "+faststart", str(tmp_file)],
                capture_output=True,
                timeout=60,
            )
            if res.returncode != 0 or not tmp_file.exists() or tmp_file.stat().st_size == 0:
                err = res.stderr.decode("utf-8", "ignore").strip()
                log.warning(f"stream: ffmpeg HLS falhou para {video_id}: {err}")
                tmp_file.unlink(missing_ok=True)
                return None, duration
            tmp_file.replace(cache_file)
        except Exception as e:
            log.warning(f"stream: erro no fallback HLS de {video_id}: {e}")
            tmp_file.unlink(missing_ok=True)
            return None, duration

        AUDIO_CACHE[video_id] = {"hls": True, "duration": duration, "time": time.time()}
        return cache_file, duration

REMOTE_LOCK = threading.RLock()
REMOTE_STATE = {
    "track": None,
    "isPlaying": False,
    "currentTime": 0.0,
    "duration": 0.0,
    "volume": 100,
    "activePlayerId": None,
    "updatedAt": 0.0,
}
REMOTE_COMMANDS = []
REMOTE_CMD_SEQ = 0
AUDIO_CACHE_TTL = 3600  # 1 hora para evitar expiração de token do YouTube

# Serializa toda leitura-modificação-escrita dos JSONs compartilhados (fila, biblioteca,
# histórico, estatísticas) - sem isso, duas requisições quase simultâneas no ThreadingMixIn
# podem se atropelar e uma escrita se perder (ex.: dois "Favoritar" rápidos na mesma faixa).
# RLock (reentrante): load_track_stats() pega a trava pra sincronizar com o histórico e também
# é chamada de dentro de handlers que já estão segurando a trava (/api/curation/play, /skip).
class _DeferringRLock:
    """RLock que adia tarefas pedidas durante a trava para logo depois de solta-la (ainda na
    mesma thread, antes da resposta). Usado para recompilar o player.html (~1,5 MB) sem
    bloquear stats/fila/historico/curadoria, que dependem da mesma trava."""

    def __init__(self):
        self._lock = threading.RLock()
        self._local = threading.local()

    def __enter__(self):
        self._lock.acquire()
        self._local.depth = getattr(self._local, "depth", 0) + 1
        return self

    def __exit__(self, *exc):
        self._local.depth -= 1
        tarefas = []
        if self._local.depth == 0:
            tarefas, self._local.tasks = getattr(self._local, "tasks", []), []
        self._lock.release()
        for fn, args in tarefas:
            fn(*args)
        return False

    def after_release(self, fn, *args):
        if getattr(self._local, "depth", 0):
            self._local.tasks = getattr(self._local, "tasks", []) + [(fn, args)]
        else:
            fn(*args)


_FILE_LOCK = _DeferringRLock()
_REBUILD_LOCK = threading.Lock()  # uma recompilacao do player.html por vez


def rebuild_player(contexto: str) -> None:
    with _REBUILD_LOCK:
        try:
            import build_full_player
            build_full_player.rebuild_player_html()
        except Exception as err:
            log.error("%s: %s", contexto, err)


class StoreReadError(Exception):
    """O arquivo existe mas nao deu pra ler (corrompido, bloqueado). Quem vai GRAVAR em cima
    precisa parar aqui: seguir com []/{} apagaria a fila/biblioteca/historico/estatisticas."""



# Prefixo usado no próprio campo video_id para identificar faixas vindas do SoundCloud
# (ex.: "sc:2348326208"), em vez de criar um campo "source" novo que precisaria ser
# plugado nos ~160 lugares do player.js que já tratam video_id como identificador único.
SOUNDCLOUD_ID_PREFIX = "sc:"

def is_soundcloud_id(video_id) -> bool:
    return isinstance(video_id, str) and video_id.startswith(SOUNDCLOUD_ID_PREFIX)

def get_audio_info(video_id, force_refresh=False):
    if not video_id:
        return None
    cached = AUDIO_CACHE.get(video_id)
    if not force_refresh and cached:
        # Se for erro recente (ex.: restrição de idade ou indisponível), respeita TTL para evitar loops
        if cached.get("error"):
            if (time.time() - cached.get("time", 0)) < 600:  # 10 min de cache de erro
                return None
        elif (time.time() - cached.get("time", 0)) < AUDIO_CACHE_TTL:
            return cached

    # Single-flight por video_id: /api/audio/info e /api/audio/stream simultâneos não chamam yt-dlp 2x
    with _get_info_lock(video_id):
        cached = AUDIO_CACHE.get(video_id)
        if not force_refresh and cached:
            if cached.get("error"):
                if (time.time() - cached.get("time", 0)) < 600:
                    return None
            elif (time.time() - cached.get("time", 0)) < AUDIO_CACHE_TTL:
                return cached
        try:
            if is_soundcloud_id(video_id):
                sc_track_id = video_id[len(SOUNDCLOUD_ID_PREFIX):]
                source_url = f"https://api.soundcloud.com/tracks/{sc_track_id}"
            else:
                source_url = f"https://www.youtube.com/watch?v={video_id}"

            ydl = _get_thread_ydl()
            info = ydl.extract_info(source_url, download=False)
            if True:
                url = info.get("url")
                http_headers = info.get("http_headers") or {}
                if not url:
                    formats = info.get("formats", [])
                    audio_formats = [f for f in formats if f.get("acodec") != "none" and f.get("vcodec") == "none"]
                    if audio_formats:
                        m4a_fmts = [f for f in audio_formats if f.get("ext") == "m4a"]
                        chosen = m4a_fmts[-1] if m4a_fmts else audio_formats[-1]
                        url = chosen.get("url")
                        if chosen.get("http_headers"):
                            http_headers.update(chosen["http_headers"])
                    elif formats:
                        chosen = formats[-1]
                        url = chosen.get("url")
                        if chosen.get("http_headers"):
                            http_headers.update(chosen["http_headers"])

                duration = info.get("duration") or 0
                ext = info.get("ext") or "m4a"
                res = {
                    "url": url,
                    "duration": duration,
                    "ext": ext,
                    "http_headers": http_headers,
                    "time": time.time()
                }
                if url:
                    AUDIO_CACHE[video_id] = res
                return res
        except Exception as e:
            err_str = str(e)
            is_age = "Sign in to confirm your age" in err_str or "inappropriate for some users" in err_str
            is_unavail = "Video unavailable" in err_str or "This video is not available" in err_str or "Private video" in err_str

            # Armazena em cache de erro para não travar o servidor em loop de retentativas
            AUDIO_CACHE[video_id] = {
                "url": None,
                "error": "age_restricted" if is_age else "unavailable",
                "message": err_str,
                "time": time.time()
            }

            if is_age:
                log.warning(f"YouTube ({video_id}) requer confirmação de idade (+18). Adicione um arquivo 'cookies.txt' na raiz do projeto para desbloquear.")
            elif is_unavail:
                log.warning(f"Vídeo indisponível ou excluído no YouTube ({video_id}).")
            else:
                log.error(f"Erro ao extrair áudio de {video_id}: {e}")
            return None

def get_direct_audio_url(video_id):
    info = get_audio_info(video_id)
    return info["url"] if info else None

def prewarm_audio_cache(video_ids):
    def _worker():
        for vid in video_ids:
            if not vid:
                continue
            try:
                if _get_cached_hls_file(vid):
                    continue
                if not is_soundcloud_id(vid) and _YOUTUBE_USE_HLS_UNTIL > time.time():
                    cached = AUDIO_CACHE.get(vid)
                    if not (cached and cached.get("hls")):
                        ensure_youtube_hls_cached(vid, cached.get("duration", 0) if cached else 0)
                else:
                    info = get_audio_info(vid)
                    # Aquece conexão TCP/TLS + primeiros 256 KB em RAM (_CDN_HEAD_CACHE)
                    if info and info.get("url") and not _get_head_cache(vid):
                        headers = {
                            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
                            "Accept": "*/*",
                            "Accept-Encoding": "identity",
                            "Range": f"bytes=0-{_CDN_HEAD_MAX_BYTES - 1}",
                        }
                        if info.get("http_headers"):
                            headers.update(info["http_headers"])
                        resp = None
                        try:
                            resp = _CDN_POOL.request("GET", info["url"], headers=headers, preload_content=False)
                            if resp.status in (200, 206):
                                head_data = resp.read(_CDN_HEAD_MAX_BYTES)
                                ct = resp.headers.get("Content-Type", "audio/mp4")
                                total_size = 0
                                cr = resp.headers.get("Content-Range", "")
                                if "/" in cr:
                                    tail = cr.rsplit("/", 1)[-1].strip()
                                    if tail.isdigit():
                                        total_size = int(tail)
                                elif resp.status == 200 and resp.headers.get("Content-Length", "").isdigit():
                                    total_size = int(resp.headers.get("Content-Length"))
                                _put_head_cache(vid, head_data, ct, total_size, info.get("duration", 0))
                        except Exception:
                            pass
                        finally:
                            if resp is not None:
                                resp.release_conn()
            except Exception:
                pass
    threading.Thread(target=_worker, daemon=True).start()


GENRE_BPM_RANGES = {
    "Mega Funk & Ritmadas": (130, 150, 138),
    "Funk Paulista, BH & Mandelão": (128, 140, 130),
    "Eletrônica, House & Desande": (124, 128, 126),
    "Sertanejo Universitário & Atual": (110, 130, 118),
    "Sertanejo Antigo & Modão": (80, 110, 95),
    "Reggaeton, Cachengue & Latino": (90, 105, 96),
    "Samba & Pagode": (90, 115, 102),
    "Trap & Rap Nacional": (120, 145, 135),
    "Rock & Pop Nostalgia": (110, 135, 122),
    "Outros": (115, 130, 124)
}

# Termos que denunciam conteúdo que não é música de verdade (timers de treino, vídeo
# infantil, coletâneas genéricas de playlist de academia) - usados para filtrar resultados
# de busca das sugestões de IA, que vinham trazendo esse tipo de coisa como "parecida".
JUNK_CONTENT_MARKERS = (
    "countdown timer", "workout timer", "timer de treino", "para academia", "para treino",
    "kids", "infantil", "desenho animado", "compilation", "coletanea", "coletânea",
)

def is_junk_suggestion_title(title: str) -> bool:
    lower = (title or "").lower()
    return any(marker in lower for marker in JUNK_CONTENT_MARKERS)


def run_music_search(query: str, engine: str, excluded_ids: set, results: list, category: str,
                      limit: int, title_keywords: list = None, extra_fields: dict = None,
                      add_bpm_source_label: bool = False) -> None:
    """Executa uma busca de música (YouTube ou SoundCloud) e acrescenta candidatos
    normalizados em `results`, aplicando os mesmos filtros de duração/duplicata/conteúdo-lixo
    nos dois motores. Usada tanto pelas Novidades por categoria quanto pelas Faixas Parecidas,
    para que o SoundCloud alimente as duas sem duplicar a lógica de filtragem."""
    if len(results) >= limit:
        return
    search_prefix = "ytsearch25" if engine == "youtube" else "scsearch15"
    # socket_timeout ausente aqui deixava a busca travar sem limite nenhum se o YouTube ou o
    # SoundCloud ficassem lentos/fora do ar - as outras chamadas yt-dlp do arquivo já tinham
    # esse timeout, só essa (a mais usada: Novidades, Pesquisa Livre, Faixas Parecidas) não tinha.
    ydl_opts = {"extract_flat": True, "quiet": True, "no_warnings": True, "ignoreerrors": True, "socket_timeout": 10, "retries": 2}
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            res = ydl.extract_info(f"{search_prefix}:{query}", download=False)
            for e in res.get("entries") or []:
                if len(results) >= limit:
                    break
                raw_id = e.get("id")
                t_title = e.get("title")
                uploader = e.get("uploader") or e.get("channel") or ""
                dur = e.get("duration") or 0

                if not raw_id or not t_title:
                    continue
                # Filtra shorts muito curtos ou sets gigantescos de 3 horas
                if dur > 0 and (dur < 40 or dur > 2400):
                    continue

                v_id = f"{SOUNDCLOUD_ID_PREFIX}{raw_id}" if engine == "soundcloud" else raw_id
                if v_id in excluded_ids:
                    continue
                if any(r["video_id"] == v_id for r in results):
                    continue
                if is_junk_suggestion_title(t_title):
                    continue
                if title_keywords and any(kw in t_title.lower() for kw in title_keywords[:2]):
                    continue

                track_bpm = detect_or_estimate_bpm(t_title, category)
                item = {
                    "video_id": v_id,
                    "title": t_title,
                    "artist": uploader,
                    "category": category,
                    "duration": dur,
                    "bpm": track_bpm,
                }
                if add_bpm_source_label:
                    item["source"] = f"Spotify AI • {track_bpm} BPM"
                if extra_fields:
                    item.update(extra_fields)
                results.append(item)
    except Exception as ex:
        log.error(f"Erro ao buscar no {'SoundCloud' if engine == 'soundcloud' else 'YouTube'} ({query}): {ex}")


def resolve_single_track(title: str, artist: str = "", duration_hint: int = None):
    """Acha o melhor candidato tocável pra uma faixa específica (título + artista),
    usado pelos scripts que montam as Playlists Spotify a partir da lista oficial:
    eles sabem o nome/artista de cada música mas precisam de um video_id pra tocar.
    Tenta o YouTube primeiro (ytsearch1, resultado único mais relevante) e só cai pro
    SoundCloud (scsearch1) quando o YouTube não acha nada - evita que faixas sem match
    no YouTube fiquem sem áudio tocável (ou, pior, caiam num ID de placeholder errado).
    Retorna {"video_id", "title", "artist", "duration", "source"} ou None."""
    query = f"{title} {artist}".strip()
    if not query:
        return None

    ydl_opts = {"extract_flat": True, "quiet": True, "no_warnings": True, "ignoreerrors": True, "socket_timeout": 8, "retries": 2}

    for engine, prefix in (("youtube", "ytsearch1"), ("soundcloud", "scsearch1")):
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                res = ydl.extract_info(f"{prefix}:{query}", download=False)
                entries = res.get("entries") or []
                if not entries:
                    continue
                e = entries[0]
                raw_id = e.get("id")
                if not raw_id:
                    continue
                return {
                    "video_id": f"{SOUNDCLOUD_ID_PREFIX}{raw_id}" if engine == "soundcloud" else raw_id,
                    "title": e.get("title") or title,
                    "artist": e.get("uploader") or e.get("channel") or artist,
                    "duration": int(e.get("duration") or duration_hint or 0),
                    "source": engine,
                }
        except Exception as ex:
            log.error(f"Erro ao resolver '{query}' no {engine}: {ex}")

    return None


def detect_or_estimate_bpm(title: str, category: str = "Outros") -> int:
    import re, hashlib
    if not title:
        return 120
    # 1. Procurar BPM explícito no título: ex. "135 BPM", "130bpm", "140 bpm"
    m = re.search(r'\b(1[0-9]{2}|[7-9][0-9])\s*bpm\b', title, re.IGNORECASE)
    if m:
        try:
            val = int(m.group(1))
            if 60 <= val <= 200:
                return val
        except Exception:
            pass
    # 2. Estimativa realista baseada no gênero musical com hash determinístico
    low, high, default = GENRE_BPM_RANGES.get(category, (115, 130, 124))
    offset = int(hashlib.md5(title.encode('utf-8', errors='ignore')).hexdigest(), 16) % (high - low + 1)
    return low + offset


GENRE_SEARCH_QUERIES = {
    "Mega Funk & Ritmadas": [
        "Mega Funk 2024 lancamento",
        "Ritmada DJ Graeff",
        "Mega Funk eletrofunk SC",
        "Mega Funk Sanchezz DJ",
        "Mega Funk automotivo som pesado",
        "Ritmada proibidona novidades",
        "Mega Funk dancante balada",
        "Mega Funk remix 2024 hits",
        "Eletrofunk SC Floripa",
        "Ritmada montagem funk"
    ],
    "Funk Paulista, BH & Mandelão": [
        "Funk BH 2024 lancamento",
        "Mandelao SP novidades",
        "Funk ritmado BH",
        "MC Luuky MC Meno K novidades",
        "Funk consciente SP 2024",
        "Mega funk mandelao",
        "Funk paulista pesado",
        "Funk de rua sp novidades",
        "Set de funk bh 2024"
    ],
    "Eletrônica, House & Desande": [
        "Tech House Brasil 2024",
        "Desande brasileiro novidades",
        "Brazilian Bass Vintage Culture Alok",
        "House music remix balada",
        "Nu disco house Brasil",
        "Deep house eletronica festa",
        "Eletronica festival Brasil",
        "Melodic techno Brasil 2024",
        "Slap house remix hits"
    ],
    "Sertanejo Universitário & Atual": [
        "Sertanejo universitario 2024 lancamento",
        "Henrique e Juliano novidades sertanejo",
        "Hugo e Guilherme novidades",
        "Sertanejo atual modao acustico",
        "Sertanejo balada festa 2024",
        "Zé Neto e Cristiano novidades",
        "Jorge e Mateus novidades",
        "Luan Santana hits sertanejo 2024"
    ],
    "Sertanejo Antigo & Modão": [
        "Modao sertanejo classico raiz",
        "Tiao Carreiro e Pardinho modao",
        "Milionario e Jose Rico modao bruto",
        "Chitãozinho e Xororó classicos",
        "Sertanejo raiz moda de viola",
        "Trio Parada Dura modao",
        "Geziel e Gabriel modao",
        "Modao bruto de fazenda"
    ],
    "Reggaeton, Cachengue & Latino": [
        "Reggaeton 2024 novidades latino",
        "Cachengue remix fiesta latina",
        "Bad Bunny Feid reggaeton hits",
        "Urbano latino perreo remix",
        "Plan B Wisin Yandel reggaeton classico",
        "Reggaeton bailable fiesta",
        "Cumbia cachengue argentina remix",
        "Dembow latino 2024"
    ],
    "Samba & Pagode": [
        "Pagode 2024 lancamento novidades",
        "Pagode Menos e Mais churrasco",
        "Ferrugem Dilsinho pagode atual",
        "Samba de raiz roda de samba",
        "Turma do Pagode novidades",
        "Grupo Revelacao Sorriso Maroto",
        "Pagode ao vivo churrasco balada",
        "Thiaguinho pagode hits"
    ],
    "Trap & Rap Nacional": [
        "Trap nacional 2024 lancamento",
        "Matue Teto WIU novidades trap",
        "KayBlack Veigh trap novidades",
        "Rap nacional underground",
        "Trap funk ritmado",
        "Filipe Ret L7NNON trap",
        "Cabelinho trap novidades",
        "Trap beat pesado Brasil"
    ],
    "Rock & Pop Nostalgia": [
        "Pop 2000 nostalgia hits",
        "Rock nacional anos 2000",
        "Charlie Brown Jr CPM 22 classicos",
        "Pop rock internacional flashback",
        "Indie pop rock nostalgia",
        "Nacional anos 90 e 2000",
        "Rock pop 2000 flashback hits"
    ],
    "Outros": [
        "Top musicas mais tocadas Brasil 2024",
        "Hits virais do momento Brasil",
        "Remix dancante novidades 2024",
        "Músicas em alta Brasil",
        "Supermix novidades musicais"
    ]
}


_QUEUE_CACHE = {"mtime": 0.0, "data": []}

def load_queue(strict: bool = False) -> list[dict]:
    # copia, como load_library: os handlers fazem append antes de salvar
    if not QUEUE_FILE.exists():
        return []
    try:
        mtime = QUEUE_FILE.stat().st_mtime
        if mtime != _QUEUE_CACHE["mtime"] or not _QUEUE_CACHE["data"]:
            with open(QUEUE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            _QUEUE_CACHE["mtime"] = mtime
            _QUEUE_CACHE["data"] = data
    except Exception as e:
        if strict:
            raise StoreReadError(f"{QUEUE_FILE}: {e}") from e
    return [dict(t) for t in _QUEUE_CACHE["data"]]


@contextlib.contextmanager
def queue_lock():
    # trava das threads deste servidor + trava entre processos (o sync_pending_queue.py roda
    # como subprocesso e tambem le-modifica-grava pending_queue.json)
    with _FILE_LOCK, file_lock(QUEUE_FILE):
        yield


def save_queue(queue: list[dict]) -> None:
    write_json_atomic(QUEUE_FILE, queue)
    try:
        _QUEUE_CACHE["mtime"] = QUEUE_FILE.stat().st_mtime
        _QUEUE_CACHE["data"] = queue
    except Exception:
        pass


_LIBRARY_CACHE = {"mtime": 0.0, "data": []}

def _copy_tracks(tracks: list[dict]) -> list[dict]:
    # Cópia da lista E de cada faixa: os handlers mutam no lugar (insert, t["category"] = ...)
    # antes de salvar - se a gravação falhar, o cache não pode ficar com um estado que não
    # está no disco. Copiar 725 dicts rasos custa ~0,2 ms, bem menos que reparsear o JSON.
    return [dict(t) for t in tracks]




def load_library(strict: bool = False) -> list[dict]:
    """Lê complete_library.json com cache por mtime - evita reparsear 725+ faixas do
    disco em toda busca/descoberta/curadoria. Sempre devolve uma cópia própria do chamador.
    strict=True (caminhos que gravam): leitura que falha levanta StoreReadError."""
    if not LIBRARY_FILE.exists():
        return []
    try:
        mtime = LIBRARY_FILE.stat().st_mtime
        if mtime != _LIBRARY_CACHE["mtime"] or not _LIBRARY_CACHE["data"]:
            with open(LIBRARY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            _LIBRARY_CACHE["mtime"] = mtime
            _LIBRARY_CACHE["data"] = data
    except Exception as e:
        if strict:
            raise StoreReadError(f"{LIBRARY_FILE}: {e}") from e
    return _copy_tracks(_LIBRARY_CACHE["data"])


def save_library(lib: list[dict]) -> None:
    write_json_atomic(LIBRARY_FILE, lib)
    # só chega aqui se a gravação deu certo: aí sim o cache passa a refletir o disco
    try:
        _LIBRARY_CACHE["mtime"] = LIBRARY_FILE.stat().st_mtime
        _LIBRARY_CACHE["data"] = _copy_tracks(lib)
    except Exception:
        pass


# Catálogo do Spotify (~1,3 MB): mesmo cache por mtime, mas guardando a resposta já
# serializada - o custo era reparsear e reserializar o arquivo inteiro a cada requisição.
SPOTIFY_CATALOG_FILE = Path("spotify_playlists_catalog.json")
_SPOTIFY_CACHE = {"mtime": None, "body": b"{}"}


def spotify_catalog_body() -> bytes:
    if not SPOTIFY_CATALOG_FILE.exists():
        return b"{}"
    try:
        mtime = SPOTIFY_CATALOG_FILE.stat().st_mtime
        if mtime != _SPOTIFY_CACHE["mtime"]:
            with open(SPOTIFY_CATALOG_FILE, "r", encoding="utf-8") as f:
                catalog = json.load(f)
            _SPOTIFY_CACHE["body"] = json.dumps(catalog, ensure_ascii=False).encode("utf-8")
            _SPOTIFY_CACHE["mtime"] = mtime
    except Exception:
        # arquivo corrompido/no meio de uma escrita: mantém a última versão boa
        # (antes virava {} - na primeira leitura sem cache continua sendo {})
        pass
    return _SPOTIFY_CACHE["body"]


def load_history(strict: bool = False) -> list[dict]:
    if not HISTORY_FILE.exists():
        return []
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        if strict:
            raise StoreReadError(f"{HISTORY_FILE}: {e}") from e
        return []


def save_history(history: list[dict]) -> None:
    write_json_atomic(HISTORY_FILE, history)


# --- CURADORIA DE MÚSICAS (ASSISTIDA POR IA) ---
# Guarda, por faixa, quantas vezes ela tocou até o fim/crossfade natural (plays) vs quantas
# vezes o usuário pulou ela manualmente ainda no começo (skips) - é o sinal real de "gosto"
# usado pra sugerir o que promover (toca muito, quase nunca pulada) e o que tirar da rotação
# (pulada na maioria das vezes que toca).
def load_track_stats(strict: bool = False) -> dict:
    # Lê track_stats.json e sincroniza com o histórico de reprodução real (playback_history.json).
    # Tudo sob _FILE_LOCK: isto lê-modifica-grava track_stats.json e é chamado por GETs também
    # (curadoria/discover) - sem a trava, um /api/curation/play no meio perdia o incremento.
    with _FILE_LOCK:
        return _load_and_sync_track_stats(strict)


def _load_and_sync_track_stats(strict: bool = False) -> dict:
    stats = {}
    if TRACK_STATS_FILE.exists():
        try:
            with open(TRACK_STATS_FILE, "r", encoding="utf-8") as f:
                stats = json.load(f)
        except Exception as e:
            if strict:
                raise StoreReadError(f"{TRACK_STATS_FILE}: {e}") from e
            # GET (curadoria): nao sincroniza nem grava por cima - perderia plays/skips
            log.error("track_stats.json ilegivel, curadoria sem estatisticas: %s", e)
            return {}
    try:
        history = load_history()
        counts = {}
        for item in history:
            vid = item.get("video_id")
            if vid:
                counts[vid] = counts.get(vid, 0) + 1

        modified = False
        for vid, count in counts.items():
            entry = stats.setdefault(vid, {"plays": 0, "skips": 0, "last_played": None})
            if entry.get("plays", 0) < count:
                entry["plays"] = count
                modified = True
        if modified:
            save_track_stats(stats)
    except Exception as e:
        log.error("Erro ao sincronizar histórico com track_stats: %s", e)

    return stats


def save_track_stats(stats: dict) -> None:
    # sem try: em /api/stats/play|skip a falha precisa virar 500 (antes respondia success sem salvar)
    write_json_atomic(TRACK_STATS_FILE, stats)


CURATION_MIN_SAMPLES = 3  # amostra mínima pra uma faixa virar favorita confirmada (>= 3 plays)
CURATION_PROMOTE_MAX_SKIP_RATE = 0.20
CURATION_REMOVE_MIN_SKIP_RATE = 0.50


def build_curation_suggestions() -> dict:
    stats = load_track_stats()
    lib = load_library()
    lib_by_id = {t.get("video_id"): t for t in lib if t.get("video_id")}

    history_tracks = {}
    for h in load_history():
        vid = h.get("video_id")
        if vid and vid not in history_tracks:
            history_tracks[vid] = h

    promote, remove_candidates, in_observation = [], [], []
    for vid, s in stats.items():
        track = lib_by_id.get(vid) or history_tracks.get(vid)
        if not track:
            continue  # já não está mais na biblioteca nem no histórico
        plays = s.get("plays", 0)
        skips = s.get("skips", 0)
        if plays <= 0:
            continue
        # "plays" já conta TODA vez que a faixa começou a tocar, inclusive as que depois
        # viraram skip - skips é um SUBCONJUNTO de plays, não uma contagem separada. Taxa
        # de pulo é skips/plays (pulou 8 de 10 vezes que tocou = 80%), nunca
        # skips/(plays+skips), que diluiria pela metade uma faixa pulada quase sempre.
        skip_rate = min(1.0, skips / plays) if plays else 0.0
        item = dict(track)
        item["plays"] = plays
        item["skips"] = skips
        item["skip_rate"] = round(skip_rate, 2)

        if plays >= CURATION_MIN_SAMPLES:
            if skip_rate <= CURATION_PROMOTE_MAX_SKIP_RATE:
                promote.append(item)
            elif skip_rate >= CURATION_REMOVE_MIN_SKIP_RATE:
                remove_candidates.append(item)
            else:
                in_observation.append(item)
        else:
            in_observation.append(item)

    # Se ainda não houver faixas com 3 plays, mas o usuário já tocou várias músicas,
    # usa as mais ouvidas (plays >= 2) como favoritas provisórias para nunca deixar a curadoria vazia
    if not promote and in_observation:
        valid_candidates = [t for t in in_observation if t["skip_rate"] <= 0.25]
        valid_candidates.sort(key=lambda x: (-x["plays"], x["skip_rate"]))
        if valid_candidates and valid_candidates[0]["plays"] >= 2:
            promote = valid_candidates[:10]

    promote.sort(key=lambda x: (-x["plays"], x["skip_rate"]))
    remove_candidates.sort(key=lambda x: (-x["skip_rate"], -x["skips"]))
    in_observation.sort(key=lambda x: (-x["plays"], x["skip_rate"]))

    return {
        "promote": promote[:15],
        "remove_candidates": remove_candidates[:15],
        "in_observation": in_observation[:15],
        "tracked_count": len(stats),
        "total_plays": sum(s.get("plays", 0) for s in stats.values()),
        "total_skips": sum(s.get("skips", 0) for s in stats.values()),
    }


def load_seen_ids(strict: bool = False) -> set[str]:
    if not SEEN_FILE.exists():
        return set()
    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return set(data) if isinstance(data, list) else set()
    except Exception as e:
        if strict:
            raise StoreReadError(f"{SEEN_FILE}: {e}") from e
        return set()


def save_seen_ids(seen: set[str]) -> None:
    # Só acrescenta: todos os chamadores carregam, somam ids novos e salvam - às vezes depois de
    # minutos buscando no YouTube. Mesclar com o que está no disco, sob a trava, garante que
    # duas descobertas/favoritos simultâneos não apaguem os ids "já vistos" um do outro.
    with _FILE_LOCK:
        try:
            merged = load_seen_ids(strict=True) | set(seen)
        except StoreReadError as e:
            # "ja vistos" e conveniencia: melhor nao gravar do que apagar a lista inteira
            log.error("seen_suggested_ids.json ilegivel, nao gravado: %s", e)
            return
        write_json_atomic(SEEN_FILE, sorted(merged))


def get_next_query(category: str) -> str:
    queries = GENRE_SEARCH_QUERIES.get(category) or GENRE_SEARCH_QUERIES["Outros"]
    # sob a trava: duas descobertas simultâneas liam o mesmo índice e repetiam a busca
    with _FILE_LOCK:
        rotation = {}
        if ROTATION_FILE.exists():
            try:
                with open(ROTATION_FILE, "r", encoding="utf-8") as f:
                    rotation = json.load(f)
            except Exception:
                pass
        curr_idx = rotation.get(category, 0)
        query = queries[curr_idx % len(queries)]
        rotation[category] = curr_idx + 1
        try:
            write_json_atomic(ROTATION_FILE, rotation)
        except Exception:
            pass  # rotação é só conveniência: perder um avanço não pode derrubar a descoberta
    return query


def discover_tracks(category: str, custom_query: str = None, seed_bpm: int = None, limit: int = 12) -> list[dict]:
    """Busca novas músicas no YouTube para o gênero, garantindo ZERO repetição."""
    excluded_ids = set()

    # Exclusão de duplicatas apenas para descobertas/sugestões automáticas (não na pesquisa do usuário)
    if not custom_query:
        # 1. Biblioteca completa do usuário (725 faixas)
        excluded_ids.update(t.get("video_id") for t in load_library() if t.get("video_id"))

        # 2. Músicas já adicionadas à fila
        queue = load_queue()
        excluded_ids.update(t.get("video_id") for t in queue if t.get("video_id"))

        # 3. Músicas já sugeridas anteriormente (histórico de vistos)
        seen_ids = load_seen_ids()
        excluded_ids.update(seen_ids)

    query = custom_query if custom_query else get_next_query(category)

    results = []
    # Cota fixa pro YouTube (~60%) em vez de "YouTube até encher, SoundCloud só se sobrar":
    # o ytsearch25 sozinho quase sempre enche o limite todo, então sem reservar espaço o
    # SoundCloud nunca aparecia de verdade - ficava um fallback que praticamente nunca rodava.
    yt_quota = max(1, round(limit * 0.6))
    run_music_search(query, "youtube", excluded_ids, results, category, yt_quota,
                      extra_fields={"query_used": query})
    run_music_search(query, "soundcloud", excluded_ids, results, category, limit,
                      extra_fields={"query_used": query})

    # Registra novos IDs como vistos apenas para descobertas automáticas de gênero
    if not custom_query:
        new_ids = {r["video_id"] for r in results}
        seen_ids = load_seen_ids()
        seen_ids.update(new_ids)
        save_seen_ids(seen_ids)

    # Ordena pelo encaixe harmônico mais próximo ao BPM da música atual (para transição perfeita).
    # Só faz sentido pra descoberta automática por gênero: numa busca livre do usuário (custom_query)
    # isso descartava a ordem de relevância que o próprio YouTube/SoundCloud já devolveu, jogando
    # o match exato pro fim da lista só porque o BPM dele ficou longe do BPM médio do gênero.
    if not custom_query:
        target_bpm = seed_bpm if seed_bpm else GENRE_BPM_RANGES.get(category, (115, 130, 124))[2]
        results.sort(key=lambda x: abs(x.get("bpm", 130) - target_bpm))

    return results


def discover_related_tracks(title: str, artist: str, category: str, current_video_id: str = None, target_bpm: int = None, limit: int = 12) -> list[dict]:
    """Busca músicas semelhantes à música que está tocando agora (Spotify AI Rádio com BPM e Ritmo)."""
    import re
    clean_title = re.sub(r'\(.*?\)|\[.*?\]|feat\..*|ft\..*|clipe oficial|vídeo oficial|official video|lyric video', '', title, flags=re.IGNORECASE).strip()
    clean_artist = re.sub(r'\(.*?\)|\[.*?\]', '', artist).strip()

    excluded_ids = set()
    if current_video_id:
        excluded_ids.add(current_video_id)
    excluded_ids.update(t.get("video_id") for t in load_library() if t.get("video_id"))

    queue = load_queue()
    excluded_ids.update(t.get("video_id") for t in queue if t.get("video_id"))

    seen_ids = load_seen_ids()
    excluded_ids.update(seen_ids)

    # BPM alvo para busca acústica sincronizada
    seed_bpm = target_bpm or detect_or_estimate_bpm(clean_title or title, category)

    # Palavras do título atual para filtrar e NUNCA trazer versões da mesma música
    stop_words = {"de", "da", "do", "das", "dos", "e", "em", "um", "uma", "a", "o", "as", "os", "ao", "na", "no", "com", "por", "para", "remix", "feat", "ft", "mc", "dj", "official", "video", "clipe"}
    raw_words = re.findall(r'[a-zA-Z0-9áéíóúâêîôûãõçÁÉÍÓÚÂÊÎÔÛÃÕÇ]{3,}', clean_title.lower())
    title_keywords = [w for w in raw_words if w not in stop_words]

    # Queries no estilo Spotify AI Recommendation (Mesmo ritmo e gênero da faixa de origem).
    # Importante: NÃO usar termos de "treino/academia/motivação/cardio" aqui - eles levam o
    # YouTube a devolver coletâneas de playlist de academia (timers, infantil, compilações de
    # 30min+ de qualquer gênero) que não têm nada a ver com o estilo da música buscada. A busca
    # tem que ficar ancorada no gênero/artista real da faixa, não num contexto de uso genérico.
    queries = [
        f"{category} {seed_bpm} bpm lancamento",
        f"ritmo {category} {seed_bpm} bpm",
        f"set {category} {seed_bpm} bpm",
        f"novidades {category} {seed_bpm} bpm hits 2024"
    ]

    genre_list = GENRE_SEARCH_QUERIES.get(category, [])
    import random
    if genre_list:
        sample_queries = random.sample(genre_list, min(3, len(genre_list)))
        queries.extend(sample_queries)

    if clean_artist:
        queries.insert(0, f"artistas parecidos com {clean_artist}")
        queries.append(f"{clean_artist} remix {seed_bpm} bpm")

    results = []
    resolved_category = category or "Relacionadas"

    # Consultas pares vão pro YouTube, ímpares pro SoundCloud, com uma cota fixa pro YouTube
    # (~60% do limite) em vez de deixar ele esgotar o limite sozinho antes do SoundCloud ter
    # chance de rodar - a primeira consulta de 15 resultados já enchia a cota inteira sozinha.
    yt_quota = max(1, round(limit * 0.6))
    for i, q in enumerate(queries):
        if len(results) >= limit:
            break
        if i % 2 == 0:
            if len(results) >= yt_quota:
                continue
            run_music_search(q, "youtube", excluded_ids, results, resolved_category, yt_quota,
                              title_keywords=title_keywords, add_bpm_source_label=True)
        else:
            run_music_search(q, "soundcloud", excluded_ids, results, resolved_category, limit,
                              title_keywords=title_keywords, add_bpm_source_label=True)

    new_ids = {r["video_id"] for r in results}
    seen_ids.update(new_ids)
    save_seen_ids(seen_ids)

    # Ordena pelo encaixe harmônico mais próximo ao BPM da música atual (para transição perfeita)
    target_bpm = seed_bpm if seed_bpm else GENRE_BPM_RANGES.get(category, (115, 130, 124))[2]
    results.sort(key=lambda x: abs(x.get("bpm", 130) - target_bpm))

    return results


def build_curation_discovery(limit: int = 15) -> dict:
    """Usa as faixas que o usuário REALMENTE gosta (seção "promote" da curadoria: toca muito,
    quase nunca pula) como semente pra descobrir música NOVA, de fora da biblioteca, parecida
    no padrão de gênero/ritmo/artista dessas favoritas - mais preciso que "parecidas com a
    faixa atual" porque olha várias favoritas reais de uma vez, não só a que está tocando."""
    import random
    from collections import Counter

    suggestions = build_curation_suggestions()
    favorites = suggestions.get("promote", [])
    if not favorites:
        return {
            "tracks": [],
            "based_on": [],
            "message": "Ainda não há favoritas suficientes na curadoria pra basear a busca. Continue ouvindo normalmente.",
        }

    seed = favorites[:5]
    based_on = [{"title": t.get("title"), "artist": t.get("artist")} for t in seed]

    cat_counter = Counter(t.get("category") for t in seed if t.get("category"))
    dominant_category = cat_counter.most_common(1)[0][0] if cat_counter else "Outros"

    bpms = [t.get("bpm") for t in seed if t.get("bpm")]
    avg_bpm = round(sum(bpms) / len(bpms)) if bpms else GENRE_BPM_RANGES.get(dominant_category, (115, 130, 124))[2]

    artists = []
    seen_artists = set()
    for t in seed:
        a = re.sub(r'\(.*?\)|\[.*?\]', '', t.get("artist") or "").strip()
        key = a.lower()
        if a and key not in seen_artists:
            seen_artists.add(key)
            artists.append(a)

    excluded_ids = set()
    excluded_ids.update(t.get("video_id") for t in load_library() if t.get("video_id"))
    excluded_ids.update(t.get("video_id") for t in load_queue() if t.get("video_id"))
    seen_ids = load_seen_ids()
    excluded_ids.update(seen_ids)

    queries = [
        f"{dominant_category} {avg_bpm} bpm lancamento",
        f"novidades {dominant_category} {avg_bpm} bpm hits 2026",
    ]
    genre_list = GENRE_SEARCH_QUERIES.get(dominant_category, [])
    if genre_list:
        queries.extend(random.sample(genre_list, min(2, len(genre_list))))
    for artist in artists[:3]:
        queries.append(f"artistas parecidos com {artist}")
        queries.append(f"{artist} lancamento {avg_bpm} bpm")

    results = []
    yt_quota = max(1, round(limit * 0.6))
    for i, q in enumerate(queries):
        if len(results) >= limit:
            break
        if i % 2 == 0:
            if len(results) >= yt_quota:
                continue
            run_music_search(q, "youtube", excluded_ids, results, dominant_category, yt_quota, add_bpm_source_label=True)
        else:
            run_music_search(q, "soundcloud", excluded_ids, results, dominant_category, limit, add_bpm_source_label=True)

    new_ids = {r["video_id"] for r in results}
    seen_ids.update(new_ids)
    save_seen_ids(seen_ids)

    return {
        "tracks": results[:limit],
        "based_on": based_on,
        "category": dominant_category,
        "avg_bpm": avg_bpm,
    }


def build_curation_discovery_per_favorite(limit_per_favorite: int = 8, max_favorites: int = 3) -> dict:
    """Mesma ideia de build_curation_discovery, mas em vez de misturar o sinal de todas as
    favoritas numa busca só, roda uma busca "Faixas Parecidas" dedicada pra CADA favorita
    (reaproveitando discover_related_tracks, a mesma função do botão Parecidas) - pra
    mostrar, dentro do próprio modal de Curadoria, uma lista de novidades por favorita."""
    suggestions = build_curation_suggestions()
    favorites = suggestions.get("promote", [])[:max_favorites]
    if not favorites:
        return {
            "favorites": [],
            "message": "Ainda não há favoritas suficientes na curadoria pra basear a busca. Continue ouvindo normalmente.",
        }

    results = []
    for fav in favorites:
        tracks = discover_related_tracks(
            fav.get("title", ""),
            fav.get("artist", ""),
            fav.get("category", "Outros"),
            current_video_id=fav.get("video_id"),
            target_bpm=fav.get("bpm"),
            limit=limit_per_favorite,
        )
        results.append({
            "video_id": fav.get("video_id"),
            "title": fav.get("title"),
            "artist": fav.get("artist"),
            "cover_url": fav.get("cover_url"),
            "plays": fav.get("plays"),
            "tracks": tracks,
        })

    return {"favorites": results}


OFFICIAL_CATEGORIES = [
    "Mega Funk & Ritmadas",
    "Funk Paulista, BH & Mandelão",
    "Eletrônica, House & Desande",
    "Sertanejo Universitário & Atual",
    "Sertanejo Antigo & Modão",
    "Reggaeton, Cachengue & Latino",
    "Samba & Pagode",
    "Trap & Rap Nacional",
    "Rock & Pop Nostalgia",
    "Outros"
]

def resolve_official_category(title: str, artist: str = "", default_cat: str = "Outros") -> str:
    text = (str(title) + " " + str(artist)).lower()
    if re.search(r'cumbia|villera|santafesina|charanga|chicha|cuarteto|reggaeton|latino|dembow|perreo|bachata|sonido profesional|fiestero|cachengue|el reja', text):
        return "Reggaeton, Cachengue & Latino"
    if re.search(r'megafunk|mega funk|ritmada|eletrofunk|eletro funk', text):
        return "Mega Funk & Ritmadas"
    if re.search(r'funk|mandel|bh|fluxo|favela|kondzilla|gr6|mc |montagem', text):
        return "Funk Paulista, BH & Mandelão"
    if re.search(r'eletr|house|desande|edm|techno|trance|psy|rave|alok|vintage', text):
        return "Eletrônica, House & Desande"
    if re.search(r'sertanejo|universit|agronejo|modao|modão|gusttavo|jorge|marilia|zeneto', text):
        return "Sertanejo Universitário & Atual"
    if re.search(r'samba|pagode|ferrugem|dilsinho|sorriso maroto|turma do pagode', text):
        return "Samba & Pagode"
    if re.search(r'trap|rap|drill|hip hop|hip-hop|matue|kayblack|veigh|filipe ret', text):
        return "Trap & Rap Nacional"
    if re.search(r'rock|pop|nostalgia|anos 80|anos 90|anos 2000', text):
        return "Rock & Pop Nostalgia"
    return default_cat if default_cat in OFFICIAL_CATEGORIES else "Outros"

def search_tracks(query: str, category: str = "", limit: int = 15) -> dict:
    """Pesquisa livre: busca tanto na biblioteca local (725+ músicas) quanto no YouTube com IA."""
    query = (query or "").strip()
    lib_matches = []
    library_tracks = load_library()

    lib_vids = {t.get("video_id") for t in library_tracks if t.get("video_id")}

    if query:
        import unicodedata
        def strip_acc(s):
            return "".join(c for c in unicodedata.normalize("NFD", str(s)) if unicodedata.category(c) != "Mn").lower()
        q_words = strip_acc(query).split()
        for t in library_tracks:
            t_str = strip_acc(f"{t.get('title', '')} {t.get('artist', '')} {t.get('category', '')} {t.get('bpm', '')}")
            if all(w in t_str for w in q_words):
                item = dict(t)
                item["in_library"] = True
                lib_matches.append(item)
                if len(lib_matches) >= 50:
                    break

    yt_tracks = []
    if query:
        try:
            yt_tracks = discover_tracks(category or "Personalizada", custom_query=query, limit=limit)
            for t in yt_tracks:
                t["in_library"] = (t.get("video_id") in lib_vids)
                cat = t.get("category")
                if not cat or cat == "Personalizada" or cat not in OFFICIAL_CATEGORIES:
                    t["category"] = resolve_official_category(t.get("title", ""), t.get("artist", ""))
        except Exception as err:
            log.error("Erro ao buscar novidades no YouTube: %s", err)
            yt_tracks = []

    combined = list(lib_matches)
    for yt in yt_tracks:
        if not any(c.get("video_id") == yt.get("video_id") for c in combined):
            combined.append(yt)

    return {
        "tracks": combined,
        "library_tracks": lib_matches,
        "youtube_tracks": [t for t in yt_tracks if not t.get("in_library")],
        "count": len(combined)
    }


class MusicServerHandler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "application/javascript",
        ".mjs": "application/javascript",
        ".css": "text/css",
        ".json": "application/json",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".svg": "image/svg+xml",
        ".ico": "image/x-icon",
        ".html": "text/html",
    }

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    # HTTP/1.1: o navegador reusa a conexao (keep-alive) em vez de abrir uma nova por requisicao.
    # Exige que TODA resposta diga onde termina (Content-Length) ou feche a conexao - ver
    # send_response/handle_one_request abaixo e o stream de audio.
    protocol_version = "HTTP/1.1"
    IDLE_TIMEOUT = 75  # s esperando a proxima requisicao numa conexao parada (libera a thread)

    def handle_one_request(self):
        self._responded = False
        # timeout so na espera ocioso; parse_request tira antes de processar (stream longo nao cai)
        self.connection.settimeout(self.IDLE_TIMEOUT)
        super().handle_one_request()
        if not self._responded:
            # rede de seguranca: caminho que terminou sem responder fecha a conexao,
            # como no HTTP/1.0 - senao o navegador ficaria esperando a resposta
            self.close_connection = True

    def parse_request(self):
        ok = super().parse_request()
        self.connection.settimeout(None)
        return ok

    def send_response(self, code, message=None):
        self._responded = True
        super().send_response(code, message)

    def fail(self, err):
        # detalhe (stack trace, caminho de arquivo) so no log; o cliente recebe mensagem fixa
        log.error("erro em %s %s: %s", self.command, self.path, err, exc_info=err)
        if getattr(self, "_responded", False):
            self.close_connection = True  # resposta ja comecou: a conexao ficou inconsistente
            return
        msg = "storage file unreadable; nothing was written" if isinstance(err, StoreReadError) else "internal server error"
        try:
            self.send_json({"error": msg}, status=500)
        except Exception:
            self.close_connection = True

    # log de acesso em DEBUG (terminal quieto); 5xx em WARNING; erros do http.server em WARNING
    def log_request(self, code="-", size="-"):
        code_i = code.value if hasattr(code, "value") else (int(code) if str(code).isdigit() else 0)
        (log.warning if code_i >= 500 else log.debug)('%s "%s" %s', self.address_string(), self.requestline, code)

    def log_error(self, format, *args):
        msg = format % args
        # conexao keep-alive ociosa fechada pelo IDLE_TIMEOUT: fim normal, nao alerta
        (log.debug if msg.startswith("Request timed out") else log.warning)("%s %s", self.address_string(), msg)

    def log_message(self, format, *args):
        log.debug("%s %s", self.address_string(), format % args)

    def send_json(self, data, status=200):
        self.send_json_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"), status)

    def send_json_bytes(self, body: bytes, status=200):
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, ConnectionError, OSError):
            pass

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/history":
                self.send_json({"history": load_history()})
                return

            if path == "/api/remote/state":
                params = urllib.parse.parse_qs(parsed.query)
                try:
                    after_seq = int(params.get("after", ["0"])[0])
                except ValueError:
                    after_seq = 0
                with REMOTE_LOCK:
                    cmds = [c for c in REMOTE_COMMANDS if c["id"] > after_seq]
                    state_copy = dict(REMOTE_STATE)
                    last_seq = REMOTE_CMD_SEQ
                self.send_json({
                    "state": state_copy,
                    "commands": cmds,
                    "lastSeq": last_seq,
                })
                return

            if path == "/api/queue":
                self.send_json(load_queue())
                return

            if path == "/api/suggestions":
                suggestions = []
                if SUGGESTIONS_FILE.exists():
                    try:
                        with open(SUGGESTIONS_FILE, "r", encoding="utf-8") as f:
                            suggestions = json.load(f)
                    except Exception:
                        pass
                self.send_json(suggestions)
                return

            if path == "/api/search":
                params = urllib.parse.parse_qs(parsed.query)
                q = params.get("q", [""])[0] or params.get("query", [""])[0]
                cat = params.get("category", [""])[0]
                res = search_tracks(q, cat)
                self.send_json(res)
                return

            if path == "/api/spotify/playlists":
                self.send_json_bytes(spotify_catalog_body())
                return

            if path == "/api/curation/suggestions":
                self.send_json(build_curation_suggestions())
                return

            if path == "/api/curation/discover":
                self.send_json(build_curation_discovery())
                return

            if path == "/api/curation/discover-per-favorite":
                self.send_json(build_curation_discovery_per_favorite())
                return

            if path == "/api/curation/track-novidades":
                params = urllib.parse.parse_qs(parsed.query)
                vid = params.get("video_id", [""])[0]
                title = params.get("title", [""])[0]
                artist = params.get("artist", [""])[0]
                category = params.get("category", ["Outros"])[0]
                bpm_val = params.get("bpm", [""])[0]
                limit_val = params.get("limit", ["3"])[0]
                limit = int(limit_val) if limit_val and limit_val.isdigit() else 3

                # Se veio apenas video_id, busca os metadados na biblioteca ou histórico
                if vid and not title:
                    lib = load_library()
                    t_match = next((t for t in lib if t.get("video_id") == vid), None)
                    if not t_match:
                        t_match = next((t for t in load_history() if t.get("video_id") == vid), None)
                    if t_match:
                        title = t_match.get("title", "")
                        artist = t_match.get("artist", "")
                        category = t_match.get("category", "Outros")
                        if not bpm_val:
                            bpm_val = str(t_match.get("bpm", 128))

                target_bpm = int(bpm_val) if bpm_val and bpm_val.isdigit() else None
                tracks = discover_related_tracks(title, artist, category, current_video_id=vid, target_bpm=target_bpm, limit=limit)
                self.send_json({
                    "success": True,
                    "video_id": vid,
                    "title": title,
                    "artist": artist,
                    "category": category,
                    "target_bpm": target_bpm,
                    "tracks": tracks[:limit],
                    "count": len(tracks[:limit])
                })
                return

            if path == "/api/suggestions/discover":
                params = urllib.parse.parse_qs(parsed.query)
                cat = params.get("category", ["Mega Funk & Ritmadas"])[0]
                tracks = discover_tracks(cat)
                self.send_json({"category": cat, "tracks": tracks, "count": len(tracks)})
                return

            if path == "/api/suggestions/related":
                params = urllib.parse.parse_qs(parsed.query)
                title = params.get("title", [""])[0]
                artist = params.get("artist", [""])[0]
                category = params.get("category", ["Outros"])[0]
                vid = params.get("video_id", [None])[0]
                bpm_val = params.get("bpm", [None])[0]
                target_bpm = int(bpm_val) if bpm_val and bpm_val.isdigit() else None
                tracks = discover_related_tracks(title, artist, category, vid, target_bpm=target_bpm)
                self.send_json({
                    "success": True,
                    "title": title,
                    "artist": artist,
                    "category": category,
                    "target_bpm": target_bpm,
                    "tracks": tracks,
                    "count": len(tracks)
                })
                return

            if path == "/api/audio/stream":
                params = urllib.parse.parse_qs(parsed.query)
                vid = params.get("id", [None])[0]
                if not vid:
                    self.send_error(400, "Missing video id")
                    return
                self.handle_audio_stream(vid)
                return

            if path == "/api/audio/url" or path == "/api/audio/info":
                params = urllib.parse.parse_qs(parsed.query)
                vid = params.get("id", [None])[0]
                if not vid:
                    self.send_json({"error": "Missing video id"}, status=400)
                    return
                info = get_audio_info(vid)
                if info:
                    self.send_json({
                        "video_id": vid,
                        "url": info.get("url"),
                        "duration": info.get("duration", 0),
                        "ext": info.get("ext", "m4a")
                    })
                else:
                    self.send_json({"video_id": vid, "url": None, "duration": 0}, status=404)
                return

            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return

            if path == "/" or path == "":
                self.path = "/player.html"

            return super().do_GET()
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, ConnectionError, OSError) as e:
            if isinstance(e, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, ConnectionError)) or getattr(e, "winerror", None) in (10053, 10054):
                self.close_connection = True
                return
            self.fail(e)
        except Exception as err:
            self.fail(err)

    def _serve_file_with_range(self, file_path, content_type="audio/mp4", duration=0):
        size = file_path.stat().st_size
        range_hdr = self.headers.get("Range")
        start, end = 0, size - 1
        status = 200

        if range_hdr and range_hdr.startswith("bytes="):
            spec = range_hdr[6:].split(",")[0].strip()
            parts = spec.split("-", 1)
            if parts[0]:
                start = int(parts[0])
                end = int(parts[1]) if parts[1] else size - 1
            elif parts[1]:
                start = max(0, size - int(parts[1]))
            end = min(end, size - 1)
            if start > end or start >= size:
                self.send_error(416, "Requested Range Not Satisfiable")
                return True
            status = 206

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if duration:
            self.send_header("X-Audio-Duration", str(duration))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Range, Content-Type")
        self.send_header("Access-Control-Expose-Headers", "Content-Range, Content-Length, Accept-Ranges, X-Audio-Duration")
        self.end_headers()

        try:
            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(_STREAM_CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, ConnectionError, OSError):
            self.close_connection = True
        return True

    def _stream_youtube_hls_ffmpeg(self, video_id, duration=0):
        """Fallback when direct YouTube CDN URLs return 403/410: remux HLS (m3u8) to cached m4a for full Range/duration support."""
        cache_file, duration = ensure_youtube_hls_cached(video_id, duration)
        if not cache_file:
            return False
        return self._serve_file_with_range(cache_file, "audio/mp4", duration)

    def handle_audio_stream(self, video_id):
        global _YOUTUBE_USE_HLS_UNTIL
        range_hdr = self.headers.get("Range")

        cached = AUDIO_CACHE.get(video_id)
        if cached and cached.get("error"):
            self.send_error(404, f"Audio unavailable: {cached.get('error')}")
            return

        # Cache local em disco sobrevive a reinícios do servidor (< 5ms por Range request)
        disk_file = _get_cached_hls_file(video_id)
        if disk_file is not None:
            dur = cached.get("duration", 0) if cached else 0
            if self._serve_file_with_range(disk_file, "audio/mp4", dur):
                return

        # Cache em RAM dos primeiros 256 KB para respostas de probe/início ultrarrápidas (< 0.5ms)
        if range_hdr and range_hdr.startswith("bytes="):
            head = _get_head_cache(video_id)
            if head is not None:
                spec = range_hdr[6:].split(",")[0].strip()
                if "-" in spec:
                    p0, p1 = spec.split("-", 1)
                    if p0.isdigit() and p1.isdigit():
                        start_b, end_b = int(p0), int(p1)
                        hdata = head["data"]
                        if 0 <= start_b <= end_b < len(hdata):
                            chunk = hdata[start_b : end_b + 1]
                            self.send_response(206)
                            self.send_header("Content-Type", head["content_type"])
                            self.send_header("Accept-Ranges", "bytes")
                            self.send_header("Content-Length", str(len(chunk)))
                            total_sz = head["total_size"] or "*"
                            self.send_header("Content-Range", f"bytes {start_b}-{end_b}/{total_sz}")
                            if head["duration"]:
                                self.send_header("X-Audio-Duration", str(head["duration"]))
                            self.send_header("Access-Control-Allow-Origin", "*")
                            self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
                            self.send_header("Access-Control-Allow-Headers", "Range, Content-Type")
                            self.send_header("Access-Control-Expose-Headers", "Content-Range, Content-Length, Accept-Ranges, X-Audio-Duration")
                            self.end_headers()
                            self.wfile.write(chunk)
                            return

        if not is_soundcloud_id(video_id) and _YOUTUBE_USE_HLS_UNTIL > time.time():
            if self._stream_youtube_hls_ffmpeg(video_id, cached.get("duration", 0) if cached else 0):
                return

        for attempt in range(2):
            force_refresh = (attempt > 0)
            info = get_audio_info(video_id, force_refresh=force_refresh)
            if not info or not info.get("url"):
                if attempt == 0 and not (AUDIO_CACHE.get(video_id) and AUDIO_CACHE[video_id].get("error")):
                    continue
                self.send_error(404, "Audio not found or unavailable")
                return

            url = info["url"]
            duration = info.get("duration", 0)
            ext = info.get("ext", "m4a")
            ct_fallback = "audio/mp4" if ext == "m4a" else "audio/webm"

            req_headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
                "Accept": "*/*",
                "Accept-Encoding": "identity",
            }
            if info.get("http_headers"):
                req_headers.update(info["http_headers"])
            if range_hdr:
                req_headers["Range"] = range_hdr

            resp = None
            try:
                resp = _CDN_POOL.request("GET", url, headers=req_headers, preload_content=False)
                if resp.status in (403, 410):
                    code = resp.status
                    resp.drain_conn()
                    resp.release_conn()
                    resp = None
                    if attempt == 0:
                        log.debug(f"stream: HTTP {code} para {video_id}. Renovando URL direta do YouTube...")
                        AUDIO_CACHE.pop(video_id, None)
                        continue
                    elif not is_soundcloud_id(video_id):
                        _YOUTUBE_USE_HLS_UNTIL = time.time() + _YOUTUBE_HLS_MODE_TTL
                        log.debug(f"stream: HTTP {code} persistente para {video_id}. Usando fallback HLS (m3u8 + ffmpeg) por {_YOUTUBE_HLS_MODE_TTL}s...")
                        if self._stream_youtube_hls_ffmpeg(video_id, duration):
                            return
                        self.send_error(code, f"YouTube CDN Error: {code}")
                        return
                    else:
                        self.send_error(code, f"YouTube CDN Error: {code}")
                        return
                elif resp.status >= 400:
                    code = resp.status
                    resp.drain_conn()
                    resp.release_conn()
                    resp = None
                    log.warning(f"stream: HTTPError {code} ao reproduzir {video_id}")
                    self.send_error(code, f"YouTube CDN Error: {code}")
                    return

                self.send_response(resp.status)
                ct = resp.headers.get("Content-Type", ct_fallback)
                self.send_header("Content-Type", ct)
                self.send_header("Accept-Ranges", "bytes")
                if resp.headers.get("Content-Range"):
                    self.send_header("Content-Range", resp.headers.get("Content-Range"))
                if resp.headers.get("Content-Length"):
                    self.send_header("Content-Length", resp.headers.get("Content-Length"))
                else:
                    # sem tamanho o corpo so termina quando a conexao fecha
                    self.send_header("Connection", "close")
                    self.close_connection = True
                if duration:
                    self.send_header("X-Audio-Duration", str(duration))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Range, Content-Type")
                self.send_header("Access-Control-Expose-Headers", "Content-Range, Content-Length, Accept-Ranges, X-Audio-Duration")
                self.end_headers()

                for chunk in resp.stream(_STREAM_CHUNK_SIZE, decode_content=False):
                    if not chunk:
                        continue
                    self.wfile.write(chunk)
                return
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, ConnectionError, OSError) as e:
                self.close_connection = True
                if isinstance(e, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, ConnectionError)) or getattr(e, "winerror", None) in (10053, 10054):
                    return  # o player fechou a conexao (pulou faixa, seek): normal
                log.warning("stream: falha de rede em %s: %s", video_id, e)
                if not self._responded:
                    try:
                        self.send_error(502, "Upstream audio unavailable")
                    except Exception:
                        pass
                return
            except urllib3.exceptions.HTTPError as e:
                self.close_connection = True
                log.warning("stream: falha urllib3 em %s: %s", video_id, e)
                if not self._responded:
                    try:
                        self.send_error(502, "Upstream audio unavailable")
                    except Exception:
                        pass
                return
            except Exception as e:
                log.error(f"stream: erro no stream de {video_id}: {e}")
                self.close_connection = True
                if not self._responded:
                    try:
                        self.send_error(500, "Stream error")
                    except Exception:
                        pass
                return
            finally:
                if resp is not None:
                    resp.release_conn()

    def do_POST(self):
        try:
            content_len = int(self.headers.get("Content-Length", 0))
            post_body = self.rfile.read(content_len) if content_len > 0 else b"{}"

            try:
                data = json.loads(post_body.decode("utf-8"))
            except Exception:
                self.send_json({"error": "Invalid JSON body"}, status=400)
                return
            if not isinstance(data, dict):
                # [] / "x" / 1 são JSON válido, mas todos os handlers fazem data.get(...)
                self.send_json({"error": "JSON body must be an object"}, status=400)
                return

            if self.path == "/api/remote/role":
                client_id = data.get("clientId")
                role = data.get("role")
                if not client_id or role not in ("player", "remote"):
                    self.send_json({"error": "clientId and valid role required"}, status=400)
                    return
                with REMOTE_LOCK:
                    if role == "player":
                        REMOTE_STATE["activePlayerId"] = client_id
                    elif REMOTE_STATE.get("activePlayerId") == client_id:
                        REMOTE_STATE["activePlayerId"] = None
                    REMOTE_STATE["updatedAt"] = time.time()
                    active_id = REMOTE_STATE["activePlayerId"]
                self.send_json({"success": True, "activePlayerId": active_id})
                return

            if self.path == "/api/remote/state":
                with REMOTE_LOCK:
                    for key in ("track", "isPlaying", "currentTime", "duration", "volume"):
                        if key in data:
                            REMOTE_STATE[key] = data[key]
                    REMOTE_STATE["updatedAt"] = time.time()
                self.send_json({"success": True})
                return

            if self.path == "/api/remote/command":
                action = data.get("action")
                if not action or not isinstance(action, str):
                    self.send_json({"error": "action required"}, status=400)
                    return
                payload = data.get("payload")
                if not isinstance(payload, dict):
                    payload = {}
                with REMOTE_LOCK:
                    global REMOTE_CMD_SEQ
                    REMOTE_CMD_SEQ += 1
                    cmd = {
                        "id": REMOTE_CMD_SEQ,
                        "action": action,
                        "payload": payload,
                        "ts": time.time(),
                    }
                    REMOTE_COMMANDS.append(cmd)
                    if len(REMOTE_COMMANDS) > 50:
                        del REMOTE_COMMANDS[:-50]
                self.send_json({"success": True, "id": cmd["id"]})
                return

            if self.path == "/api/audio/prewarm":
                video_ids = data.get("video_ids", [])
                if isinstance(video_ids, list):
                    prewarm_audio_cache(video_ids[:10])
                self.send_json({"success": True, "count": len(video_ids)})
                return

            if self.path == "/api/queue/add":
                video_id = data.get("video_id")
                title = data.get("title")
                artist = data.get("artist", "")
                category = data.get("category", "Outros")

                if not video_id or not title:
                    self.send_json({"error": "video_id and title required"}, status=400)
                    return

                with queue_lock():
                    queue = load_queue(strict=True)
                    if not any(item.get("video_id") == video_id for item in queue):
                        queue.append({
                            "video_id": video_id,
                            "title": title,
                            "artist": artist,
                            "category": category
                        })
                        save_queue(queue)

                self.send_json({"success": True, "count": len(queue), "queue": queue})
                return

            if self.path == "/api/queue/remove":
                video_id = data.get("video_id")
                with queue_lock():
                    queue = load_queue(strict=True)
                    queue = [item for item in queue if item.get("video_id") != video_id]
                    save_queue(queue)
                self.send_json({"success": True, "count": len(queue), "queue": queue})
                return

            if self.path == "/api/queue/clear":
                with queue_lock():
                    save_queue([])
                self.send_json({"success": True, "count": 0, "queue": []})
                return

            if self.path == "/api/queue/reorder":
                video_ids = data.get("video_ids", [])
                with queue_lock():
                    queue = load_queue(strict=True)
                    by_id = {item.get("video_id"): item for item in queue}
                    reordered = [by_id[vid] for vid in video_ids if vid in by_id]
                    # Mantém no fim qualquer item que não veio na lista nova (nunca perde música por divergência)
                    seen = {item.get("video_id") for item in reordered}
                    reordered.extend(item for item in queue if item.get("video_id") not in seen)
                    save_queue(reordered)
                self.send_json({"success": True, "count": len(reordered), "queue": reordered})
                return

            if self.path == "/api/suggestions/discover":
                category = data.get("category", "Mega Funk & Ritmadas")
                title = data.get("title", "")
                bpm = data.get("bpm") or detect_or_estimate_bpm(title, category)
                custom_q = data.get("query")
                tracks = discover_tracks(category, custom_query=custom_q, seed_bpm=bpm)
                self.send_json({
                    "success": True,
                    "category": category,
                    "tracks": tracks,
                    "count": len(tracks)
                })
                return

            if self.path == "/api/suggestions/related":
                title = data.get("title", "")
                artist = data.get("artist", "")
                category = data.get("category", "Outros")
                vid = data.get("video_id")
                target_bpm = data.get("bpm")
                if target_bpm and not isinstance(target_bpm, int):
                    try:
                        target_bpm = int(target_bpm)
                    except Exception:
                        target_bpm = None
                tracks = discover_related_tracks(title, artist, category, vid, target_bpm=target_bpm)
                self.send_json({
                    "success": True,
                    "title": title,
                    "artist": artist,
                    "category": category,
                    "target_bpm": target_bpm,
                    "tracks": tracks,
                    "count": len(tracks)
                })
                return

            if self.path == "/api/suggestions/reset-seen":
                if SEEN_FILE.exists():
                    SEEN_FILE.unlink(missing_ok=True)
                self.send_json({"success": True, "message": "Histórico de sugestões resetado com sucesso."})
                return

            if self.path == "/api/search":
                query = data.get("query", "").strip()
                category = data.get("category", "")
                res = search_tracks(query, category)
                self.send_json(res)
                return

            if self.path == "/api/stats/play":
                video_id = data.get("video_id")
                if not video_id:
                    self.send_json({"error": "video_id required"}, status=400)
                    return
                with _FILE_LOCK:
                    stats = load_track_stats(strict=True)
                    entry = stats.setdefault(video_id, {"plays": 0, "skips": 0, "last_played": None})
                    entry["plays"] = entry.get("plays", 0) + 1
                    entry["last_played"] = time.time()
                    save_track_stats(stats)
                self.send_json({"success": True})
                return

            if self.path == "/api/stats/skip":
                video_id = data.get("video_id")
                if not video_id:
                    self.send_json({"error": "video_id required"}, status=400)
                    return
                with _FILE_LOCK:
                    stats = load_track_stats(strict=True)
                    entry = stats.setdefault(video_id, {"plays": 0, "skips": 0, "last_played": None})
                    entry["skips"] = entry.get("skips", 0) + 1
                    save_track_stats(stats)
                self.send_json({"success": True})
                return

            if self.path == "/api/history/add":
                track = data.get("track")
                if not track or not track.get("video_id"):
                    self.send_json({"error": "track required"}, status=400)
                    return
                with _FILE_LOCK:
                    history = load_history(strict=True)
                    if not history or history[0].get("video_id") != track.get("video_id"):
                        cat = track.get("category")
                        if not cat or cat == "Personalizada" or cat not in OFFICIAL_CATEGORIES:
                            track["category"] = resolve_official_category(track.get("title", ""), track.get("artist", ""))
                        history.insert(0, track)
                        history = history[:200]
                        try:
                            save_history(history)
                        except Exception as e:
                            log.error("Erro ao salvar playback_history.json: %s", e)
                            self.send_json({"error": "could not save history"}, status=500)
                            return
                self.send_json({"status": "ok", "count": len(history)})
                return

            if self.path == "/api/history/clear":
                with _FILE_LOCK:
                    try:
                        save_history([])
                    except Exception as e:
                        log.error("Erro ao limpar playback_history.json: %s", e)
                        self.send_json({"error": "could not clear history"}, status=500)
                        return
                self.send_json({"status": "cleared", "count": 0})
                return

            if self.path == "/api/history/remove":
                video_id = data.get("video_id")
                with _FILE_LOCK:
                    history = load_history(strict=True)
                    initial_len = len(history)
                    history = [t for t in history if t.get("video_id") != video_id]
                    try:
                        save_history(history)
                    except Exception as e:
                        log.error("Erro ao salvar playback_history.json na remoção: %s", e)
                        self.send_json({"error": "could not save history"}, status=500)
                        return
                self.send_json({"status": "ok", "removed": initial_len - len(history), "count": len(history)})
                return

            if self.path == "/api/library/add":
                video_id = data.get("video_id")
                title = data.get("title")
                artist = data.get("artist", "")
                category = data.get("category", "")
                if not category or category == "Personalizada" or category not in OFFICIAL_CATEGORIES:
                    category = resolve_official_category(title, artist)
                source = data.get("source", "Sugestões (Favoritada)")
                bpm = data.get("bpm") or detect_or_estimate_bpm(title, category)

                if not video_id or not title:
                    self.send_json({"error": "video_id and title required"}, status=400)
                    return

                with _FILE_LOCK:
                    lib = load_library(strict=True)
                    if not any(t.get("video_id") == video_id for t in lib):
                        new_item = {
                            "title": title,
                            "artist": artist,
                            "category": category,
                            "video_id": video_id,
                            "source": source,
                            "bpm": bpm
                        }
                        lib.insert(0, new_item)
                        save_library(lib)  # falha aqui vira 500: o cliente precisa saber que não salvou
                        _FILE_LOCK.after_release(rebuild_player, "Erro ao recompilar player.html")  # fora da trava

                seen = load_seen_ids()
                seen.add(video_id)
                save_seen_ids(seen)

                self.send_json({
                    "success": True,
                    "video_id": video_id,
                    "title": title,
                    "category": category,
                    "count": len(lib)
                })
                return

            if self.path == "/api/library/remove":
                video_id = data.get("video_id")
                category = data.get("category")
                if not video_id:
                    self.send_json({"error": "video_id required"}, status=400)
                    return

                with _FILE_LOCK:
                    lib = load_library(strict=True)
                    initial_len = len(lib)
                    # Remove incondicionalmente por video_id para garantir que nunca falhe por divergência de categoria
                    lib = [t for t in lib if t.get("video_id") != video_id]
                    removed_count = initial_len - len(lib)

                    save_library(lib)  # falha aqui vira 500: o cliente precisa saber que não salvou
                    _FILE_LOCK.after_release(rebuild_player, "Erro ao recompilar player.html na remoção")  # fora da trava

                self.send_json({
                    "success": True,
                    "removed_count": removed_count,
                    "video_id": video_id,
                    "count": len(lib)
                })
                return

            if self.path == "/api/library/move":
                video_id = data.get("video_id")
                new_category = data.get("new_category")
                old_category = data.get("old_category")
                if not video_id or not new_category:
                    self.send_json({"error": "video_id and new_category required"}, status=400)
                    return

                with _FILE_LOCK:
                    lib = load_library(strict=True)
                    moved = False
                    # 1. Tenta correspondência exata ou por old_category
                    for t in lib:
                        if t.get("video_id") == video_id:
                            if not old_category or str(t.get("category")).strip() == str(old_category).strip():
                                t["category"] = new_category
                                moved = True
                                break

                    # 2. Fallback: encontra qualquer entrada com video_id e atualiza a categoria
                    if not moved:
                        for t in lib:
                            if t.get("video_id") == video_id:
                                t["category"] = new_category
                                moved = True
                                break

                    if moved:
                        save_library(lib)  # falha aqui vira 500: o cliente precisa saber que não salvou
                        _FILE_LOCK.after_release(rebuild_player, "Erro ao recompilar player.html na mudança de categoria")  # fora da trava

                self.send_json({
                    "success": moved,
                    "video_id": video_id,
                    "new_category": new_category,
                    "count": len(lib)
                })
                return

            if self.path == "/api/library/reorder":
                category = data.get("category")
                video_ids = data.get("video_ids", [])
                if not category or not isinstance(video_ids, list):
                    self.send_json({"error": "category and video_ids required"}, status=400)
                    return

                with _FILE_LOCK:
                    lib = load_library(strict=True)
                    # Índices que a categoria ocupa no array plano, na ordem atual - reordenar só
                    # troca o CONTEÚDO desses mesmos índices, nunca move faixas de outra categoria.
                    cat_indexes = [i for i, t in enumerate(lib) if t.get("category") == category]
                    cat_tracks = [lib[i] for i in cat_indexes]
                    by_id = {t.get("video_id"): t for t in cat_tracks}

                    new_order = [by_id[vid] for vid in video_ids if vid in by_id]
                    seen = {t.get("video_id") for t in new_order}
                    # Mantém no fim qualquer faixa da categoria que não veio na lista nova
                    new_order.extend(t for t in cat_tracks if t.get("video_id") not in seen)

                    for idx, track in zip(cat_indexes, new_order):
                        lib[idx] = track

                    save_library(lib)  # falha aqui vira 500: o cliente precisa saber que não salvou
                    _FILE_LOCK.after_release(rebuild_player, "Erro ao recompilar player.html na reordenação")  # fora da trava

                self.send_json({"success": True, "category": category, "count": len(new_order)})
                return

            if self.path == "/api/sync-youtube":
                def run_sync_bg():
                    try:
                        import subprocess
                        # timeout: se o sync travar (rede/OAuth), a thread não fica presa pra sempre
                        subprocess.run([sys.executable, "sync_pending_queue.py"], capture_output=True, text=True, timeout=900)
                    except Exception as e:
                        log.error("Erro no background sync: %s", e)

                threading.Thread(target=run_sync_bg, daemon=True).start()
                queue = load_queue()
                # Faixas do SoundCloud não têm como entrar numa playlist do YouTube
                ids = [t.get("video_id") for t in queue if t.get("video_id") and not is_soundcloud_id(t.get("video_id"))][:50]
                playlist_url = f"https://www.youtube.com/watch_videos?video_ids={','.join(ids)}" if ids else "https://www.youtube.com"

                self.send_json({
                    "success": True,
                    "message": "Sincronização iniciada com sua playlist no YouTube!",
                    "queue_count": len(queue),
                    "playlist_url": playlist_url
                })
                return

            self.send_json({"error": "Not found"}, status=404)
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, ConnectionError, OSError) as e:
            if isinstance(e, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, ConnectionError)) or getattr(e, "winerror", None) in (10053, 10054):
                self.close_connection = True
                return
            self.fail(e)
        except Exception as err:
            self.fail(err)


class ThreadingMusicServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64

    def get_request(self):
        sock, addr = super().get_request()
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        return sock, addr

    def handle_error(self, request, client_address):
        exc_type, exc_val, exc_tb = sys.exc_info()
        if exc_type and (
            issubclass(exc_type, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, ConnectionError))
            or (issubclass(exc_type, OSError) and getattr(exc_val, "winerror", None) in (10053, 10054))
        ):
            # Client closed socket connection prematurely (expected on audio skip/crossfade)
            return
        super().handle_error(request, client_address)


def run_server():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # Força yt-dlp a carregar seus plugins (PO Token providers etc.) aqui, numa
    # única thread, antes do ThreadingMixIn começar a atender requisições. Sem
    # isso, duas requisições simultâneas no primeiro load de página disparam a
    # inicialização lazy do registro de plugins em paralelo e colidem
    # ("PoTokenProvider BgUtilHTTP already registered").
    yt_dlp.YoutubeDL()
    with ThreadingMusicServer(("", PORT), MusicServerHandler) as httpd:
        log.info("servidor no ar em http://localhost:%s (LOG_LEVEL=%s)", PORT, logging.getLevelName(log.getEffectiveLevel()))
        httpd.serve_forever()


if __name__ == "__main__":
    run_server()
