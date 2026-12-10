#!/usr/bin/env python3
"""
scripts/backup_db_to_azure_blob.py
===================================
Streams PostgreSQL dumps (`pg_dump` -> gzip -> optional AES-256-CBC encryption)
or local archival files directly to Azure Blob Storage using SharedKey HMAC-SHA256
(Put Block / Put Block List for multi-GB streaming with bounded memory).

Zero external Azure SDK dependencies — uses Python stdlib only.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import email.utils
import gzip
import hashlib
import hmac
import io
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

API_VERSION = "2023-11-03"
DEFAULT_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB per block (up to ~190 GiB per blob)
DEFAULT_CONTAINER = "db-backups"


def load_dotenv_fallback(env_path: Optional[Path] = None) -> None:
    """Populate os.environ from repo `.env` only for keys not already set."""
    candidate = env_path or (Path(__file__).resolve().parents[1] / ".env")
    if not candidate.is_file():
        return
    try:
        for raw_line in candidate.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        return


def parse_connection_string(conn_str: str) -> Dict[str, str]:
    """Parse an Azure Storage ConnectionString into key/value parts."""
    parts: Dict[str, str] = {}
    for segment in (conn_str or "").split(";"):
        segment = segment.strip()
        if not segment or "=" not in segment:
            continue
        k, v = segment.split("=", 1)
        parts[k.strip()] = v.strip()
    if not parts.get("AccountName") or not parts.get("AccountKey"):
        raise ValueError(
            "Invalid Azure Storage connection string: AccountName and AccountKey are required."
        )
    parts.setdefault("DefaultEndpointsProtocol", "https")
    parts.setdefault("EndpointSuffix", "core.windows.net")
    return parts


def build_shared_key_headers(
    *,
    method: str,
    account_name: str,
    account_key_b64: str,
    container: str,
    blob_name: str,
    query_params: Optional[Dict[str, str]] = None,
    content_length: Optional[int] = None,
    content_type: str = "",
    extra_ms_headers: Optional[Dict[str, str]] = None,
    x_ms_date: Optional[str] = None,
) -> Dict[str, str]:
    """Build Azure Blob Storage SharedKey Authorization headers (2023-11-03)."""
    date_str = x_ms_date or email.utils.formatdate(usegmt=True)
    ms_headers: Dict[str, str] = {
        "x-ms-date": date_str,
        "x-ms-version": API_VERSION,
    }
    if extra_ms_headers:
        for k, v in extra_ms_headers.items():
            ms_headers[k.lower().strip()] = str(v).strip()

    canonical_headers = "".join(
        f"{k}:{ms_headers[k]}\n" for k in sorted(ms_headers.keys())
    )

    escaped_blob = urllib.parse.quote(blob_name.lstrip("/"), safe="/-_.~")
    canonical_resource = f"/{account_name}/{container.strip('/')}/{escaped_blob}"
    if query_params:
        for qk in sorted(query_params.keys(), key=lambda s: s.lower()):
            canonical_resource += f"\n{qk.lower()}:{query_params[qk]}"

    cl_str = "" if (content_length is None or content_length == 0 and method.upper() in ("GET", "HEAD", "DELETE")) else str(content_length)
    # Note: For PUT with 0-byte body, Content-Length is '0' if explicitly sent, or '' if omitted;
    # urllib always sends Content-Length for bytes bodies, so keep exact length for PUT.
    if method.upper() == "PUT" and content_length is not None:
        cl_str = str(content_length)

    string_to_sign = "\n".join(
        [
            method.upper(),
            "",  # Content-Encoding
            "",  # Content-Language
            cl_str,  # Content-Length
            "",  # Content-MD5
            content_type,  # Content-Type
            "",  # Date (using x-ms-date)
            "",  # If-Modified-Since
            "",  # If-Match
            "",  # If-None-Match
            "",  # If-Unmodified-Since
            "",  # Range
            canonical_headers + canonical_resource,
        ]
    )

    key_bytes = base64.b64decode(account_key_b64)
    sig = base64.b64encode(
        hmac.new(key_bytes, string_to_sign.encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")

    headers = dict(ms_headers)
    headers["Authorization"] = f"SharedKey {account_name}:{sig}"
    if content_type:
        headers["Content-Type"] = content_type
    if cl_str:
        headers["Content-Length"] = cl_str
    return headers


def build_block_list_xml(block_ids: List[str]) -> bytes:
    """Build Azure Put Block List XML payload."""
    entries = "".join(f"<Latest>{bid}</Latest>" for bid in block_ids)
    return f'<?xml version="1.0" encoding="utf-8"?><BlockList>{entries}</BlockList>'.encode(
        "utf-8"
    )


class AzureBlobClient:
    """Minimal HTTPS Azure Blob Storage client using SharedKey auth."""

    def __init__(self, conn_str: str, timeout: int = 120):
        parts = parse_connection_string(conn_str)
        self.account_name = parts["AccountName"]
        self.account_key = parts["AccountKey"]
        self.protocol = parts["DefaultEndpointsProtocol"]
        self.suffix = parts["EndpointSuffix"]
        self.base_url = f"{self.protocol}://{self.account_name}.blob.{self.suffix}"
        self.timeout = timeout

    def _request(
        self,
        *,
        method: str,
        container: str,
        blob_name: str,
        query_params: Optional[Dict[str, str]] = None,
        body: Optional[bytes] = None,
        content_type: str = "",
        extra_ms_headers: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, Dict[str, str]]:
        content_length = len(body) if body is not None else None
        headers = build_shared_key_headers(
            method=method,
            account_name=self.account_name,
            account_key_b64=self.account_key,
            container=container,
            blob_name=blob_name,
            query_params=query_params,
            content_length=content_length,
            content_type=content_type,
            extra_ms_headers=extra_ms_headers,
        )
        escaped_blob = urllib.parse.quote(blob_name.lstrip("/"), safe="/-_.~")
        url = f"{self.base_url}/{container.strip('/')}/{escaped_blob}"
        if query_params:
            qs = urllib.parse.urlencode(query_params)
            url = f"{url}?{qs}"
        req = urllib.request.Request(url, data=body, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                resp.read()
                return resp.status, dict(resp.headers)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(
                f"Azure Blob {method} {container}/{blob_name} failed ({exc.code}): {err_body}"
            ) from exc

    def put_blob(
        self,
        container: str,
        blob_name: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> int:
        status, _ = self._request(
            method="PUT",
            container=container,
            blob_name=blob_name,
            body=data,
            content_type=content_type,
            extra_ms_headers={"x-ms-blob-type": "BlockBlob"},
        )
        return status

    def delete_blob(self, container: str, blob_name: str) -> int:
        status, _ = self._request(
            method="DELETE",
            container=container,
            blob_name=blob_name,
        )
        return status

    def upload_stream_chunked(
        self,
        container: str,
        blob_name: str,
        stream: io.BufferedIOBase,
        *,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        content_type: str = "application/gzip",
    ) -> int:
        """Upload an arbitrarily large binary stream in blocks and commit BlockList."""
        block_ids: List[str] = []
        total_bytes = 0
        idx = 0
        while True:
            chunk = stream.read(chunk_size)
            if not chunk:
                break
            block_id = base64.b64encode(f"blk-{idx:08d}".encode("ascii")).decode("ascii")
            self._request(
                method="PUT",
                container=container,
                blob_name=blob_name,
                query_params={"comp": "block", "blockid": block_id},
                body=chunk,
                content_type="application/octet-stream",
            )
            block_ids.append(block_id)
            total_bytes += len(chunk)
            idx += 1
            if idx % 25 == 0:
                print(
                    f"  uploaded {total_bytes / (1024 * 1024):.1f} MiB ({idx} blocks)...",
                    flush=True,
                )

        if not block_ids:
            self.put_blob(container, blob_name, b"", content_type=content_type)
            return 0

        xml_body = build_block_list_xml(block_ids)
        self._request(
            method="PUT",
            container=container,
            blob_name=blob_name,
            query_params={"comp": "blocklist"},
            body=xml_body,
            content_type="application/xml",
            extra_ms_headers={"x-ms-blob-content-type": content_type},
        )
        return total_bytes


def verify_connectivity(client: AzureBlobClient, container: str) -> None:
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    probe_name = f"_health/probe-{ts}.txt"
    payload = f"theyownwhat-azure-probe {ts}\n".encode("utf-8")
    put_status = client.put_blob(
        container, probe_name, payload, content_type="text/plain; charset=utf-8"
    )
    del_status = client.delete_blob(container, probe_name)
    print(
        f"OK: Azure Blob connectivity verified for {client.account_name}/{container} "
        f"(put={put_status}, delete={del_status})."
    )


def _pg_dump_cmd(database_url: str) -> List[str]:
    if shutil.which("pg_dump"):
        return ["pg_dump", "--no-owner", "--no-privileges", database_url]
    # Fallback when executed on host where `pg_dump` is inside `ctdata_db` container.
    return [
        "docker",
        "exec",
        "ctdata_db",
        "pg_dump",
        "-U",
        "user",
        "--no-owner",
        "--no-privileges",
        "ctdata",
    ]


class _GzipStreamReader(io.RawIOBase):
    """Stream raw bytes from a subprocess through gzip (and optional OpenSSL enc) on the fly."""

    def __init__(self, source_proc: subprocess.Popen, enc_passphrase: Optional[str] = None):
        self._source_proc = source_proc
        self._gzip_proc: Optional[subprocess.Popen] = None
        self._enc_proc: Optional[subprocess.Popen] = None

        gzip_bin = shutil.which("gzip")
        if gzip_bin:
            self._gzip_proc = subprocess.Popen(
                [gzip_bin, "-c", "-6"],
                stdin=source_proc.stdout,
                stdout=subprocess.PIPE,
            )
            source_proc.stdout.close()
            out_stream = self._gzip_proc.stdout
        else:
            out_stream = source_proc.stdout

        if enc_passphrase:
            openssl_bin = shutil.which("openssl")
            if not openssl_bin:
                raise RuntimeError("AZURE_BACKUP_PASSPHRASE is set but `openssl` binary is missing.")
            env = os.environ.copy()
            env["AZURE_BACKUP_PASSPHRASE"] = enc_passphrase
            self._enc_proc = subprocess.Popen(
                [
                    openssl_bin,
                    "enc",
                    "-aes-256-cbc",
                    "-pbkdf2",
                    "-salt",
                    "-pass",
                    "env:AZURE_BACKUP_PASSPHRASE",
                ],
                stdin=out_stream,
                stdout=subprocess.PIPE,
                env=env,
            )
            out_stream.close()
            self._out = self._enc_proc.stdout
        else:
            self._out = out_stream

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        return self._out.read(size)

    def wait_and_check(self) -> None:
        self._out.close()
        procs = [self._source_proc, self._gzip_proc, self._enc_proc]
        for proc in procs:
            if proc is not None:
                rc = proc.wait()
                if rc != 0:
                    raise RuntimeError(f"Backup pipeline stage exited with status {rc}.")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stream ctdata PostgreSQL dumps or archives directly to Azure Blob Storage."
    )
    parser.add_argument(
        "--container",
        default=None,
        help="Target Blob container (defaults to AZURE_BACKUP_CONTAINER or 'db-backups').",
    )
    parser.add_argument(
        "--blob-name",
        default=None,
        help="Explicit target blob path inside container.",
    )
    parser.add_argument(
        "--local-file",
        default=None,
        help="Upload a specific local archive/dump file instead of running pg_dump.",
    )
    parser.add_argument(
        "--verify-connectivity",
        action="store_true",
        help="Upload and immediately delete a tiny probe blob to verify Azure Storage access.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configuration and print planned command/target without uploading.",
    )
    args = parser.parse_args(argv)

    load_dotenv_fallback()

    conn_str = (os.environ.get("AZURE_STORAGE_CONNECTION_STRING") or "").strip()
    if not conn_str:
        print(
            "SKIP: AZURE_STORAGE_CONNECTION_STRING is not configured.",
            file=sys.stderr,
        )
        return 1

    container = (
        args.container
        or os.environ.get("AZURE_BACKUP_CONTAINER")
        or DEFAULT_CONTAINER
    ).strip()

    client = AzureBlobClient(conn_str)

    if args.verify_connectivity:
        if args.dry_run:
            print(f"[DRY-RUN] Would verify probe upload/delete on {client.account_name}/{container}")
            return 0
        verify_connectivity(client, container)
        return 0

    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%S")

    if args.local_file:
        local_path = Path(args.local_file)
        if not local_path.is_file():
            print(f"ERROR: Local file not found: {local_path}", file=sys.stderr)
            return 2
        blob_name = args.blob_name or f"archives/{ts}_{local_path.name}"
        if args.dry_run:
            print(
                f"[DRY-RUN] Would upload {local_path} ({local_path.stat().st_size} bytes) "
                f"-> {client.account_name}/{container}/{blob_name}"
            )
            return 0
        with local_path.open("rb") as fh:
            uploaded = client.upload_stream_chunked(
                container, blob_name, fh, content_type="application/octet-stream"
            )
        print(
            f"OK: Uploaded {local_path.name} ({uploaded:,} bytes) to "
            f"{client.account_name}/{container}/{blob_name}"
        )
        return 0

    database_url = (
        os.environ.get("DATABASE_URL")
        or "postgresql://user:password@localhost:5432/ctdata"
    ).strip()
    enc_passphrase = (os.environ.get("AZURE_BACKUP_PASSPHRASE") or "").strip() or None
    ext = "sql.gz.enc" if enc_passphrase else "sql.gz"
    blob_name = args.blob_name or f"postgres/ctdata_db_{ts}.{ext}"
    dump_cmd = _pg_dump_cmd(database_url)

    if args.dry_run:
        redacted_cmd = [
            ("<DATABASE_URL>" if "postgresql://" in tok else tok) for tok in dump_cmd
        ]
        print(
            f"[DRY-RUN] Would run `{' '.join(redacted_cmd)}` -> "
            f"{'gzip+aes256' if enc_passphrase else 'gzip'} -> "
            f"{client.account_name}/{container}/{blob_name}"
        )
        return 0

    print(
        f"Starting PostgreSQL stream backup -> {client.account_name}/{container}/{blob_name}",
        flush=True,
    )
    dump_proc = subprocess.Popen(dump_cmd, stdout=subprocess.PIPE)
    reader = _GzipStreamReader(dump_proc, enc_passphrase=enc_passphrase)
    buffered = io.BufferedReader(reader, buffer_size=DEFAULT_CHUNK_SIZE)
    try:
        uploaded = client.upload_stream_chunked(
            container,
            blob_name,
            buffered,
            content_type="application/octet-stream" if enc_passphrase else "application/gzip",
        )
        reader.wait_and_check()
    except Exception:
        try:
            dump_proc.kill()
        except Exception:
            pass
        raise

    print(
        f"OK: Database backup uploaded ({uploaded / (1024 * 1024):.2f} MiB) to "
        f"{client.account_name}/{container}/{blob_name}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
