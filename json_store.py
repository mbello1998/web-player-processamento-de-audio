"""Gravação segura dos JSONs compartilhados entre o server.py e os scripts (sync_pending_queue.py).

- write_json_atomic: grava num .tmp e troca com os.replace, então um processo que cai no meio
  nunca deixa o arquivo truncado.
- file_lock: trava entre PROCESSOS (o threading.RLock do server.py só vale dentro dele). Usa um
  arquivo <nome>.lock criado com O_EXCL; quem não consegue criar espera. Lock esquecido por um
  processo que morreu é removido depois de STALE_SECONDS.
"""
import contextlib
import json
import os
import time
from pathlib import Path

STALE_SECONDS = 60


def write_json_atomic(path: Path, data) -> None:
    tmp_path = path.with_name(path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    # No Windows, os.replace falha com PermissionError (WinError 5) enquanto outra thread está
    # com o destino aberto pra leitura (os GETs leem sem trava). A leitura dura milissegundos:
    # tenta de novo com espera crescente (~1 s no total) antes de desistir.
    for attempt in range(10):
        try:
            os.replace(tmp_path, path)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.02 * (attempt + 1))


@contextlib.contextmanager
def file_lock(path: Path, timeout: float = 10.0):
    lock = Path(str(path) + ".lock")
    deadline = time.monotonic() + timeout
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > STALE_SECONDS:
                    lock.unlink()  # dono morreu sem soltar
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() > deadline:
                raise TimeoutError(f"{lock} ocupado ha mais de {timeout} s")
            time.sleep(0.02)
    try:
        yield
    finally:
        os.close(fd)
        try:
            lock.unlink()
        except FileNotFoundError:
            pass
