"""Private build delivery using the hosted Telegram Bot API. Standard library only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

PART_BYTES = 45 * 1024 * 1024
API = "https://api.telegram.org"
MAX_ATTEMPTS = 4
# Telegram sendMessage accepts at most 4096 characters. Reports are ASCII.
MAX_REPORT_CHARS = 3500

class DeliveryError(Exception):
    pass

class RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()

def credentials():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    password = os.environ.get("BUILD_ARCHIVE_PASSWORD", "")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise DeliveryError("Set a valid TELEGRAM_BOT_TOKEN secret.")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", chat):
        raise DeliveryError("TELEGRAM_CHAT_ID must be the numeric ID of a private user chat.")
    if len(password) < 16 or any(ord(c) < 32 or ord(c) == 127 for c in password):
        raise DeliveryError("BUILD_ARCHIVE_PASSWORD must be at least 16 characters, without control characters.")
    return token, chat, password

def multipart(fields, path):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", path.name):
        raise DeliveryError("Unexpected delivery filename.")
    if path.stat().st_size > PART_BYTES:
        raise DeliveryError("A file exceeds the configured Bot API part limit.")
    boundary = uuid.uuid4().hex
    body = bytearray()
    for key, value in fields.items():
        body.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    body.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{path.name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode())
    body.extend(path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    return body, f"multipart/form-data; boundary={boundary}"

class Telegram:
    def __init__(self, token, chat, opener=None, sleep=time.sleep):
        self.token, self.chat = token, chat
        self.open = (opener or urllib.request.build_opener(RejectRedirect())).open
        self.sleep = sleep

    def call(self, method, fields, path=None):
        if method not in ("getChat", "sendMessage", "sendDocument"):
            raise DeliveryError("Unexpected API method.")
        if path is None:
            body = urllib.parse.urlencode(fields).encode()
            content_type = "application/x-www-form-urlencoded"
        else:
            body, content_type = multipart(fields, path)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            payload, status = None, None
            try:
                req = urllib.request.Request(f"{API}/bot{self.token}/{method}", data=body,
                    headers={"Content-Type": content_type}, method="POST")
                with self.open(req, timeout=120) as response:
                    status = response.status
                    payload = json.loads(response.read(1024 * 1024))
            except urllib.error.HTTPError as error:
                status = error.code
                try:
                    payload = json.loads(error.read(1024 * 1024))
                except (ValueError, OSError):
                    pass
                finally:
                    error.close()
            except (OSError, ValueError):
                # No exception strings: URLs can contain the bot token.
                pass
            if isinstance(payload, dict) and payload.get("ok") is True and status == 200:
                return payload.get("result")
            code = payload.get("error_code", status) if isinstance(payload, dict) else status
            retryable = code is None or code in (408, 429) or (isinstance(code, int) and 500 <= code <= 599)
            # HTTP 200 with an invalid response is ambiguous; retry, possibly duplicating a part.
            retryable = retryable or (status == 200 and payload is None)
            if not retryable or attempt == MAX_ATTEMPTS:
                raise DeliveryError(f"{method} failed (status {code if isinstance(code, int) else 'network'}; attempt {attempt}).")
            delay = min(45, 5 * 2 ** (attempt - 1))
            if code == 429 and isinstance(payload, dict):
                extra = payload.get("parameters")
                retry_after = extra.get("retry_after") if isinstance(extra, dict) else None
                if type(retry_after) is int and retry_after >= 0:
                    if retry_after > 120:
                        raise DeliveryError("Telegram requested a retry delay beyond the delivery budget.")
                    delay = max(delay, retry_after)
            print(f"{method}: transient failure, retrying in {delay}s.", flush=True)
            self.sleep(delay)
        raise DeliveryError("Delivery exhausted retries.")

    def verify_chat(self):
        result = self.call("getChat", {"chat_id": self.chat})
        if not isinstance(result, dict) or result.get("type") != "private" or str(result.get("id")) != self.chat:
            raise DeliveryError("Destination is not the expected private user chat.")

    def message(self, text):
        result = self.call("sendMessage", {"chat_id": self.chat, "text": text})
        self.verify_message(result)
        # Text is optional in the general Message schema. If present, check
        # that Telegram returned the expected plain-text message.
        if "text" in result and result["text"] != text:
            raise DeliveryError("Telegram returned different report text.")

    def verify_message(self, result):
        chat = result.get("chat") if isinstance(result, dict) else None
        if (not isinstance(chat, dict) or str(chat.get("id")) != self.chat
                or type(result.get("message_id")) is not int
                or result["message_id"] <= 0):
            raise DeliveryError("Telegram did not confirm delivery to the expected chat.")

    def document(self, path, caption):
        result = self.call("sendDocument", {"chat_id": self.chat, "caption": caption}, path)
        self.verify_message(result)
        doc = result.get("document")
        if not isinstance(doc, dict):
            raise DeliveryError("Telegram did not return document metadata.")
        # Preserve strict confirmation for binary archive parts, but never
        # print returned metadata, request URLs or credentials.
        if doc.get("file_name") != path.name:
            raise DeliveryError("Telegram document file_name is missing or mismatched.")
        if type(doc.get("file_size")) is not int or doc["file_size"] != path.stat().st_size:
            raise DeliveryError("Telegram document file_size is missing or mismatched.")

def seven_zip():
    candidates = [shutil.which("7z.exe"), shutil.which("7z"), shutil.which("7zz")]
    for variable in ("ProgramFiles", "ProgramW6432"):
        if os.environ.get(variable):
            candidates.append(str(Path(os.environ[variable]) / "7-Zip" / "7z.exe"))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())
    raise DeliveryError("7-Zip executable was not found on the runner.")

def run_7z(exe, args, cwd):
    # Do not log argument lists, tool output, or subprocess exception text (password).
    try:
        result = subprocess.run([exe, *args], cwd=cwd, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900)
    except (OSError, subprocess.TimeoutExpired):
        raise DeliveryError("7-Zip could not complete the operation.") from None
    if result.returncode != 0:
        raise DeliveryError(f"7-Zip operation failed (exit {result.returncode}).")

def aes256(info):
    # WinZip AES extension: version(2), vendor(2), strength(1), method(2).
    extra = info.extra
    offset = 0
    while offset + 4 <= len(extra):
        tag, length = struct.unpack_from("<HH", extra, offset)
        value = extra[offset+4:offset+4+length]
        if len(value) != length:
            break
        if tag == 0x9901 and length == 7:
            return bool(info.flag_bits & 1) and info.compress_type == 99 and value[2:4] == b"AE" and value[4] == 3
        offset += 4 + length
    return False

def make_archive(exe, source, archive, password):
    expected = {p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file()}
    if not expected or archive.exists():
        raise DeliveryError("Missing build files or existing archive.")
    run_7z(exe, ["a", "-tzip", "-mem=AES256", "-mx=5", "-y", "-p"+password, str(archive), "."], source)
    with zipfile.ZipFile(archive) as zip_file:
        files = [info for info in zip_file.infolist() if not info.is_dir()]
        if {entry.filename for entry in files} != expected or len(files) != len(expected):
            raise DeliveryError("Encrypted archive does not contain exactly the expected files.")
        if not all(aes256(entry) for entry in files):
            raise DeliveryError("Archive encryption verification failed.")
    run_7z(exe, ["t", "-y", "-p"+password, str(archive)], source)
    print("AES-256 ZIP encryption and archive integrity verified.", flush=True)

def split_archive(archive, limit=PART_BYTES):
    if archive.stat().st_size <= limit:
        return [archive]
    parts = []
    with archive.open("rb") as inp:
        while True:
            data = inp.read(limit)
            if not data:
                break
            part = archive.with_name(f"{archive.name}.{len(parts)+1:03d}")
            with part.open("xb") as out:
                out.write(data)
            parts.append(part)
    h = hashlib.sha256()
    for part in parts:
        with part.open("rb") as file:
            while data := file.read(1024 * 1024):
                h.update(data)
    if h.hexdigest() != sha256(archive) or sum(p.stat().st_size for p in parts) != archive.stat().st_size:
        raise DeliveryError("Split archive verification failed.")
    return parts

def make_manifest(archive, parts):
    lines = ["Delivery complete only when every listed file is received.",
             f"Archive: {archive.name}", f"Archive bytes: {archive.stat().st_size}",
             f"Archive SHA256: {sha256(archive)}", f"Parts: {len(parts)}",
             "Ordered files (SHA256 | bytes | filename):"]
    lines += [f"{sha256(part)} | {part.stat().st_size} | {part.name}" for part in parts]
    return "\n".join(lines)


def report_messages(archive, parts, *, preflight=False):
    # Keep each hash/filename line intact and repeat the archive identity
    # on each page. No parse_mode, URLs or Markdown escaping required.
    title = "PREFLIGHT TEST ONLY (not a build)" if preflight else "Build delivery report"
    lines = make_manifest(archive, parts).splitlines()
    header = f"{title} | {archive.name}"
    # There can be no more pages than lines; reserve the longest header.
    longest_prefix = f"{header} | report {len(lines)}/{len(lines)}\n"
    capacity = MAX_REPORT_CHARS - len(longest_prefix)
    pages, current = [], ""
    for line in lines:
        if not line.isascii() or len(line) > capacity:
            raise DeliveryError("Delivery report contains an invalid or oversized line.")
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > capacity:
            pages.append(current)
            current = line
        else:
            current = candidate
    if current:
        pages.append(current)
    return [f"{header} | report {index}/{len(pages)}\n{page}"
            for index, page in enumerate(pages, 1)]


def send_report(bot, messages):
    for index, message in enumerate(messages, 1):
        bot.message(message)
        print(f"Delivery report {index}/{len(messages)} confirmed.", flush=True)
        if index < len(messages):
            time.sleep(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("preflight", "send"))
    parser.add_argument("--configuration", required=True, choices=("Debug", "Release"))
    parser.add_argument("--version")
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    token, chat, password = credentials()
    bot = Telegram(token, chat)
    exe = seven_zip()
    run = os.environ.get("GITHUB_RUN_ID", "0")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    if not re.fullmatch(r"[0-9]+", run) or not re.fullmatch(r"[0-9]+", attempt):
        raise DeliveryError("Unexpected run identifier.")
    with tempfile.TemporaryDirectory(prefix="telegram-delivery-", dir=os.environ.get("RUNNER_TEMP")) as work:
        root = Path(work).resolve()
        bot.verify_chat()
        if args.mode == "preflight":
            probe = root / "probe"
            probe.mkdir()
            (probe / "test.txt").write_text("Telegram build delivery preflight.", encoding="utf-8")
            (probe / "nested").mkdir()
            (probe / "nested" / "check.txt").write_text("Nested archive path check.", encoding="utf-8")
            probe_zip = root / f"delivery-preflight-run{run}-a{attempt}.zip"
            make_archive(exe, probe, probe_zip, password)
            bot.document(probe_zip, f"Preflight test only (not the build): Windows x64 {args.configuration}, run {run}/{attempt}.")
            time.sleep(1)
            send_report(bot, report_messages(probe_zip, [probe_zip], preflight=True))
            print("Telegram private chat, encrypted ZIP, document upload and text report preflight passed.", flush=True)
            return
        if not args.version or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args.version):
            raise DeliveryError("Invalid version.")
        if args.source is None:
            raise DeliveryError("Build output path required.")
        source = args.source.resolve()
        for name in ("Telegram.exe", "modules/x64/TelegramWidgetHelper.exe", "SHA256.txt", "COMMIT.txt"):
            if not (source / name).is_file():
                raise DeliveryError("Required build output missing.")
        archive = root / f"Telegram-{args.version}-Windows-x64-{args.configuration}-run{run}-a{attempt}.zip"
        total = sum(p.stat().st_size for p in source.rglob("*") if p.is_file())
        if shutil.disk_usage(root).free < 2 * total + 128 * 1024 * 1024:
            raise DeliveryError("Insufficient temporary disk for encryption and splitting.")
        make_archive(exe, source, archive, password)
        parts = split_archive(archive)
        # Prepare and validate every report page before sending any build part.
        messages = report_messages(archive, parts)
        for index, part in enumerate(parts, 1):
            bot.document(part, f"Windows x64 {args.configuration} | {args.version} | run {run}/{attempt} | part {index}/{len(parts)}")
            print(f"Delivery part {index}/{len(parts)} confirmed.", flush=True)
            if index < len(parts):
                time.sleep(1)
        time.sleep(1)
        send_report(bot, messages)
        print("All files and delivery report confirmed by Telegram.", flush=True)

if __name__ == "__main__":
    try:
        main()
    except DeliveryError as error:
        print(f"::error::{error}", flush=True)
        raise SystemExit(1) from None
    except Exception:
        # Unhandled errors must not print tracebacks with secrets or request URLs.
        print("::error::Unexpected delivery error; no credentials or request URLs logged.", flush=True)
        raise SystemExit(1) from None
