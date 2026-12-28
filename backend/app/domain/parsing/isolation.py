"""Run untrusted-file parsing in a child process with a wall-clock timeout and (on POSIX) a memory cap.

A pathological PDF can make a parser spin or allocate without bound. Running it in a separate process means
the worker can kill it, record a clear failure and move on, instead of hanging or being OOM-killed itself.
On Windows `RLIMIT_AS` is unavailable; the timeout still applies and Docker deployments add a cgroup limit.
"""

from __future__ import annotations

import multiprocessing as mp
import traceback
from multiprocessing.connection import Connection
from typing import Any

from app.domain.parsing.model import ParsedDocument, ParseError


def _limit_memory(memory_mb: int) -> None:
    try:
        import resource  # POSIX only

        limit = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # type: ignore[attr-defined,unused-ignore]
    except (ImportError, ValueError, OSError):
        pass


def _child(conn: Connection, kind: str, path: str, opts: dict[str, Any]) -> None:
    _limit_memory(int(opts.get("memory_mb", 1024)))
    try:
        if kind == "pdf":
            from app.domain.parsing.pdf import parse_pdf

            result: ParsedDocument = parse_pdf(
                path, opts["max_pages"], opts["render_scale"], opts.get("ocr_timeout", 60)
            )
        else:
            from pathlib import Path

            from app.domain.parsing.text import parse_text

            result = parse_text(Path(path).read_bytes(), opts["max_chars"])
        conn.send(("ok", result))
    except ParseError as exc:
        conn.send(("err", exc.code, exc.message, exc.retryable))
    except MemoryError:
        conn.send(("err", "parse_memory", "The document needs more memory to parse than the limit allows.", False))
    except Exception:
        conn.send(("err", "parse_failed", "Unexpected parser error: " + traceback.format_exc(limit=3)[-400:], True))
    finally:
        conn.close()


def parse_isolated(kind: str, path: str, opts: dict[str, Any], timeout: int) -> ParsedDocument:
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_child, args=(child, kind, path, opts), daemon=True)
    proc.start()
    child.close()
    try:
        if not parent.poll(timeout):
            proc.kill()
            raise ParseError("parse_timeout", f"Parsing took longer than {timeout} s and was stopped.", retryable=True)
        try:
            msg = parent.recv()
        except EOFError as exc:
            raise ParseError(
                "parse_crashed", "The parser process exited unexpectedly (possibly the memory limit).", retryable=False
            ) from exc
    finally:
        parent.close()
        proc.join(5)
        if proc.is_alive():
            proc.kill()
    if msg[0] == "ok":
        doc: ParsedDocument = msg[1]
        return doc
    _, code, message, retryable = msg
    raise ParseError(code, message, retryable)
