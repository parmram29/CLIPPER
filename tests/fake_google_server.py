"""A stand-in for Google, running on this computer: the sign-in endpoints, the part of the Drive API that CLIPPER uses, and the part of
the YouTube Data API that uploads a video.

It checks what the real service checks that matters here: the PKCE verifier against the challenge from the sign-in address, the client
secret, the return address, that an authorization code works once, a refresh token that has been revoked, a bearer token that has
expired (401) or that does not carry the permission the call needs (403), and byte ranges. It can also misbehave on request: cut a
download off part-way, ignore a range, refuse a query, answer with an error, or redirect a download to another host.

For YouTube it follows the resumable upload as Google's published API description gives it: a POST that starts the upload (the title,
description and tags are checked against the limits in that description) and answers with the address to send to; pieces sent with PUT and
a Content-Range, each but the last a whole multiple of 256 KiB; a 308 with a Range header for how much is held (no Range at all when
nothing is); a "bytes */total" question; a 200 with the video when the last byte is in. A test can make the next piece fail, drop the
connection before or after the piece arrived, or take only part of it. What is known about the real APIs comes from Google's published
descriptions (see the notes in clipper/drive.py and clipper/youtube.py); this is not Google.
"""

import base64
import hashlib
import json
import random
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

DRIVE_READONLY = "https://www.googleapis.com/auth/drive.readonly"
YOUTUBE_UPLOAD = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_START = "/resumable/upload/youtube/v3/videos"  # where an upload is started
YOUTUBE_PIECES = "/upload/youtube/v3/videos"  # where its pieces go (the address the start hands back)
PIECE_UNIT = 256 * 1024


class FakeFile:
    def __init__(self, file_id, name, content, mime="video/mp4", modified="2026-11-20T10:00:00.000Z", duration_ms=None, width=1920, height=1080,
                 can_download=True, checksum=True, trashed=False):
        self.id, self.name, self.content, self.mime, self.modified = file_id, name, content, mime, modified
        self.duration_ms, self.width, self.height = duration_ms, width, height
        self.can_download, self.checksum, self.trashed = can_download, checksum, trashed
        self.corrupt = None  # bytes of the same length to send instead of the real ones: damage on the way

    def metadata(self):
        data = {"id": self.id, "name": self.name, "mimeType": self.mime, "size": str(len(self.content)), "modifiedTime": self.modified,
                "trashed": self.trashed, "capabilities": {"canDownload": self.can_download}, "ownedByMe": True}
        if self.checksum:
            data["md5Checksum"] = hashlib.md5(self.content).hexdigest()
        if self.duration_ms is not None:
            data["videoMediaMetadata"] = {"durationMillis": str(self.duration_ms), "width": self.width, "height": self.height}
        return data


def random_bytes(size, seed=1):
    return random.Random(seed).randbytes(size)


def drive_error(status, reason, message, api_status=""):
    return status, {"error": {"code": status, "message": message, "errors": [{"reason": reason, "message": message}], "status": api_status}}


def check_video_metadata(meta):
    """The limits from Google's YouTube Data API description, as the real service would refuse them: a ``(status, body)`` error or None."""
    snippet = meta.get("snippet") if isinstance(meta, dict) else None
    status = meta.get("status") if isinstance(meta, dict) else None
    if not isinstance(snippet, dict) or not isinstance(status, dict):
        return drive_error(400, "invalidVideoMetadata", "Both snippet and status are needed.", "INVALID_ARGUMENT")
    title, description, tags = snippet.get("title", ""), snippet.get("description", ""), snippet.get("tags", [])
    if not title or len(title) > 100 or "<" in title or ">" in title:
        return drive_error(400, "invalidTitle", "The request metadata specifies an invalid or empty video title.", "INVALID_ARGUMENT")
    if len(description) > 5000 or "<" in description or ">" in description:
        return drive_error(400, "invalidDescription", "The request metadata specifies an invalid video description.", "INVALID_ARGUMENT")
    # a tag with a space counts as wrapped in quotation marks (two more), and each separator between tags counts one
    counted = sum(len(t) + (2 if " " in t else 0) for t in tags) + max(len(tags) - 1, 0)
    if not isinstance(tags, list) or counted > 500 or any(len(t) > 100 for t in tags):
        return drive_error(400, "invalidTags", "The request metadata specifies invalid video keywords.", "INVALID_ARGUMENT")
    if status.get("privacyStatus") not in ("private", "unlisted", "public"):
        return drive_error(400, "invalidVideoMetadata", "privacyStatus has to be sent, and be private, unlisted or public.", "INVALID_ARGUMENT")
    return None


class _Handler(BaseHTTPRequestHandler):
    server_version = "FakeGoogle"

    def log_message(self, *args):
        pass

    # -- helpers --------------------------------------------------------------------------------------------------------------------

    def _record(self, body=None):
        parsed = urlparse(self.path)
        entry = {"method": self.command, "path": parsed.path, "query": {k: v for k, v in parse_qs(parsed.query).items()},
                 "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body}
        with self.server.lock:
            self.server.requests.append(entry)
        return entry

    def _send(self, status, body, extra=None):
        data = json.dumps(body).encode() if not isinstance(body, bytes) else body
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _bearer_ok(self, entry, scope=None):
        """The token is current (else 401) and, when a call needs one, carries that permission (else 403, as with Google)."""
        token = entry["headers"].get("authorization", "")
        if token.startswith("Bearer ") and token[7:] in self.server.valid_access:
            if scope is None or scope in self.server.access_scopes.get(token[7:], DRIVE_READONLY).split():
                return True
            self._send(*drive_error(403, "insufficientPermissions", "Request had insufficient authentication scopes.", "PERMISSION_DENIED"))
            return False
        self._send(*drive_error(401, "authError", "Invalid Credentials", "UNAUTHENTICATED"))
        return False

    def _queued(self, name, key=None):
        queue = self.server.queues.get(name, {})
        items = queue.get(key) if key is not None else queue.get(None)
        return items.pop(0) if items else None

    # -- the sign-in endpoints ------------------------------------------------------------------------------------------------------

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        if urlparse(self.path).path == YOUTUBE_START:
            return self._youtube_start(self._record(raw.decode("utf-8", "replace")), raw)
        form = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
        entry = self._record(form)
        s = self.server
        if entry["path"] == "/revoke":
            with s.lock:
                known = form.get("token") in s.refresh_tokens
                s.refresh_tokens.discard(form.get("token"))
            return self._send(200, {}) if known else self._send(400, {"error": "invalid_token", "error_description": "Token expired or revoked"})
        if entry["path"] != "/token":
            return self._send(404, {})
        forced = self._queued("token")
        if forced:
            return self._send(*forced)
        if form.get("client_id") != s.client_id or form.get("client_secret") != s.client_secret:
            return self._send(401, {"error": "invalid_client", "error_description": "The OAuth client was not found."})
        grant = form.get("grant_type")
        if grant == "authorization_code":
            with s.lock:
                issued = s.codes.pop(form.get("code", ""), None)  # a code works once
            if issued is None:
                return self._send(400, {"error": "invalid_grant", "error_description": "Bad Request"})
            verifier = form.get("code_verifier", "")
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            if challenge != issued["challenge"] or form.get("redirect_uri") != issued["redirect_uri"]:
                return self._send(400, {"error": "invalid_grant", "error_description": "Bad Request"})
            scope = s.granted_scope or issued["scope"]
            access = s.new_access_token(scope)
            reply = {"access_token": access, "expires_in": 3599, "scope": scope, "token_type": "Bearer"}
            if not s.omit_refresh:
                reply["refresh_token"] = "refresh-" + access
                s.refresh_tokens.add(reply["refresh_token"])
                s.refresh_scopes[reply["refresh_token"]] = scope
            return self._send(200, reply)
        if grant == "refresh_token":
            if form.get("refresh_token") not in s.refresh_tokens:
                return self._send(400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
            scope = s.granted_scope or s.refresh_scopes.get(form.get("refresh_token"), DRIVE_READONLY)
            return self._send(200, {"access_token": s.new_access_token(scope), "expires_in": 3599, "scope": scope, "token_type": "Bearer"})
        return self._send(400, {"error": "unsupported_grant_type"})

    # -- the YouTube upload ---------------------------------------------------------------------------------------------------------

    def _youtube_start(self, entry, raw):
        """``videos.insert`` with ``uploadType=resumable``: check the details and hand back where the pieces go."""
        s = self.server
        forced = self._queued("start")
        if forced:
            return self._send(*forced)
        if not self._bearer_ok(entry, YOUTUBE_UPLOAD):
            return
        query, headers = entry["query"], entry["headers"]
        parts = (query.get("part") or [""])[0].split(",")
        if query.get("uploadType") != ["resumable"] or "snippet" not in parts or "status" not in parts:
            return self._send(*drive_error(400, "badRequest", "uploadType=resumable and part=snippet,status are needed.", "INVALID_ARGUMENT"))
        if not headers.get("content-type", "").startswith("application/json") or not headers.get("x-upload-content-type", "").startswith("video/"):
            return self._send(*drive_error(400, "badRequest", "Wrong Content-Type.", "INVALID_ARGUMENT"))
        try:
            total = int(headers.get("x-upload-content-length", ""))
            meta = json.loads(raw)
        except ValueError:
            return self._send(*drive_error(400, "badRequest", "Bad request.", "INVALID_ARGUMENT"))
        problem = check_video_metadata(meta)
        if problem:
            return self._send(*problem)
        with s.lock:
            upload_id = f"upload-{len(s.uploads) + 1}"
            s.uploads[upload_id] = {"total": total, "meta": meta, "data": b"", "video": None, "notify": query.get("notifySubscribers")}
        where = s.location_override or f"{s.base}{YOUTUBE_PIECES}?uploadType=resumable&part=snippet,status&upload_id={upload_id}"
        return self._send(200, b"", {"Location": where})

    def _progress(self, upload):
        """The answer to a piece or to the question "how much do you have?": the video when all of it is in, else a 308 and the Range."""
        s = self.server
        have = len(upload["data"])
        if have >= upload["total"]:
            with s.lock:
                if upload["video"] is None:
                    meta = upload["meta"]
                    video_id = f"vid{len(s.videos) + 1:08d}"
                    privacy = s.force_privacy or meta["status"]["privacyStatus"]
                    s.videos.append({"id": video_id, "snippet": meta["snippet"], "privacy": privacy, "data": upload["data"], "notify": upload["notify"]})
                    upload["video"] = {"kind": "youtube#video", "id": video_id, "snippet": meta["snippet"],
                                       "status": {"privacyStatus": privacy, "uploadStatus": "uploaded"}}
            return self._send(200, upload["video"])
        return self._send(308, b"", {"Range": f"bytes=0-{have - 1}"} if have else {})  # no Range header at all when nothing is held

    def _put(self, entry, body):
        s = self.server
        upload = s.uploads.get((entry["query"].get("upload_id") or [""])[0])
        if entry["path"] != YOUTUBE_PIECES or upload is None:
            return self._send(*drive_error(404, "notFound", "Not Found", "NOT_FOUND"))
        if not self._bearer_ok(entry, YOUTUBE_UPLOAD):
            return
        action = self._queued("piece") or {}
        if action.get("forget"):
            s.uploads.clear()  # the upload expired on Google's side: it will not be found again
        if action.get("drop") == "before":
            self.close_connection = True  # the connection ends and the piece never arrived
            return
        if "status" in action:
            return self._send(*drive_error(action["status"], action.get("reason", "backendError"), action.get("message", "Something went wrong."), "INTERNAL"))
        match = re.fullmatch(r"bytes (?:(\d+)-(\d+)|\*)/(\d+)", entry["headers"].get("content-range", ""))
        if not match or int(match.group(3)) != upload["total"]:
            return self._send(*drive_error(400, "badRequest", "Invalid Content-Range.", "INVALID_ARGUMENT"))
        if match.group(1) is None:  # a question, with no body
            return self._progress(upload) if not body else self._send(*drive_error(400, "badRequest", "A question has no body.", "INVALID_ARGUMENT"))
        start, end = int(match.group(1)), int(match.group(2))
        if end - start + 1 != len(body):
            return self._send(*drive_error(400, "badRequest", "The Content-Range does not match the body.", "INVALID_ARGUMENT"))
        if end + 1 != upload["total"] and len(body) % PIECE_UNIT:
            return self._send(*drive_error(400, "badRequest", "Every piece but the last has to be a multiple of 256 KiB.", "INVALID_ARGUMENT"))
        if start != len(upload["data"]):  # out of step with what is held: say where things stand, and keep nothing
            return self._progress(upload)
        keep = action.get("keep")
        upload["data"] += body if keep is None else body[:keep]
        if action.get("drop") == "after":
            self.close_connection = True  # the piece arrived and the answer never did
            return
        return self._progress(upload)

    def do_PUT(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._put(self._record(len(body)), body)

    # -- the Drive API ----------------------------------------------------------------------------------------------------------------

    def do_GET(self):  # noqa: N802
        entry = self._record()
        s = self.server
        parts = [unquote(p) for p in entry["path"].split("/") if p]  # drive / v3 / files / <id>
        if parts[:1] == ["download"] and len(parts) == 2 and parts[1] in s.files:  # a signed address: no sign-in needed, as with Google's
            return self._media(s.files[parts[1]], entry)
        if parts[:2] != ["drive", "v3"]:
            return self._send(404, {})
        if not self._bearer_ok(entry):
            return
        if parts[2:] == ["about"]:
            return self._send(200, {"user": {"emailAddress": s.email}})
        if parts[2:] == ["files"]:
            return self._list(entry)
        if len(parts) == 4 and parts[2] == "files":
            return self._file(parts[3], entry)
        return self._send(404, {})

    def _list(self, entry):
        s = self.server
        forced = self._queued("list")
        if forced:
            return self._send(*forced)
        q = entry["query"].get("q", [""])[0]
        if s.reject_contains and "mimeType contains" in q:
            return self._send(*drive_error(400, "invalidQuery", "Invalid Value", "INVALID_ARGUMENT"))
        needle = ""
        if "name contains '" in q:
            raw = q.split("name contains '", 1)[1]
            end = 0
            while end < len(raw) and not (raw[end] == "'" and (end == 0 or raw[end - 1] != "\\")):
                end += 1
            needle = raw[:end].replace("\\'", "'").replace("\\\\", "\\").lower()
        types = ["video/"] if "mimeType contains 'video/'" in q else [t for t in s.known_types if f"mimeType = '{t}'" in q]
        matching = [f for f in s.files.values() if not f.trashed and any(f.mime.startswith(t) for t in types) and needle in f.name.lower()]
        matching.sort(key=lambda f: f.modified, reverse=True)
        size = int(entry["query"].get("pageSize", ["100"])[0])
        start = int(entry["query"].get("pageToken", ["0"])[0] or 0)
        page = matching[start:start + size]
        body = {"files": [f.metadata() for f in page]}
        if start + size < len(matching):
            body["nextPageToken"] = str(start + size)
        return self._send(200, body)

    def _file(self, file_id, entry):
        s = self.server
        item = s.files.get(file_id)
        if item is None:
            return self._send(*drive_error(404, "notFound", f"File not found: {file_id}.", "NOT_FOUND"))
        if entry["query"].get("alt", [""])[0] != "media":
            return self._send(200, item.metadata())
        forced = self._queued("media", file_id)
        if forced:
            return self._send(*forced)
        if s.redirect_media_to:
            target, s.redirect_media_to = s.redirect_media_to, None
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return self._media(item, entry)

    def _media(self, item, entry):
        s = self.server
        content = item.corrupt if item.corrupt is not None else item.content
        wanted = entry["headers"].get("range", "")
        start, status = 0, 200
        if wanted.startswith("bytes=") and not s.ignore_range:
            start = int(wanted[6:].split("-")[0])
            if start >= len(content):
                return self._send(416, {}, {"Content-Range": f"bytes */{len(content)}"})
            status = 206
        body = content[start:]
        cut = s.cut_after.get(item.id, [])
        limit = cut.pop(0) if cut else None
        self.send_response(status)
        self.send_header("Content-Type", item.mime)
        if s.chunked:  # no length up front, the body comes in pieces: a cut-off then shows up as a broken piece, not a short body
            self.send_header("Transfer-Encoding", "chunked")
        else:
            self.send_header("Content-Length", str(len(body)))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{len(content) - 1}/{len(content)}")
        self.end_headers()
        try:
            sent = body if limit is None else body[:limit]
            if s.chunked:
                for at in range(0, len(sent), 65536):
                    piece = sent[at:at + 65536]
                    self.wfile.write(b"%x\r\n" % len(piece) + piece + b"\r\n")
                if limit is None:
                    self.wfile.write(b"0\r\n\r\n")
                else:
                    self.wfile.write(b"ffff\r\n" + sent[-10:])  # the start of one more piece that never finishes
            else:
                self.wfile.write(sent)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        if limit is not None:
            self.close_connection = True  # the connection ends before the body does


class FakeGoogle(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.lock = threading.Lock()
        self.requests = []
        self.client_id = "test-client-123.apps.googleusercontent.com"
        self.client_secret = "test-secret-456"
        self.email = "streamer@example.com"
        self.codes = {}
        self.refresh_tokens = set()
        self.valid_access = set()
        self.files = {}
        self.queues = {}
        self.known_types = ["video/mp4", "video/quicktime", "video/x-matroska", "video/webm"]
        self.granted_scope = None
        self.refresh_scopes = {}  # what each refresh token was granted
        self.access_scopes = {}  # what each access token was granted
        self.uploads = {}  # YouTube uploads that were started, by the id in the address of their pieces
        self.videos = []  # YouTube videos that were completed
        self.force_privacy = None  # YouTube answers with this privacy whatever was asked for
        self.location_override = None  # YouTube hands back this address for the pieces instead of its own
        self.omit_refresh = False
        self.reject_contains = False
        self.ignore_range = False
        self.chunked = False
        self.redirect_media_to = None
        self.cut_after = {}
        self._count = 0
        threading.Thread(target=self.serve_forever, daemon=True).start()

    # -- addresses ---------------------------------------------------------------------------------------------------------------------
    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_port}"

    @property
    def api(self):
        return self.base + "/drive/v3"

    # -- what a test sets up -----------------------------------------------------------------------------------------------------------
    def new_access_token(self, scope=DRIVE_READONLY):
        with self.lock:
            self._count += 1
            token = f"access-{self._count}"
            self.valid_access.add(token)
            self.access_scopes[token] = scope
        return token

    def issue_code(self, sign_in_address):
        """The person approved on Google's page: a one-use code for the challenge and return address in the sign-in address."""
        query = {k: v[0] for k, v in parse_qs(urlparse(sign_in_address).query).items()}
        code = f"code-{len(self.codes) + 1}-{random.Random().randrange(10**9)}"
        with self.lock:
            self.codes[code] = {"challenge": query["code_challenge"], "redirect_uri": query["redirect_uri"], "scope": query.get("scope", DRIVE_READONLY)}
        return code

    def add_file(self, file_id, name, content, **kwargs):
        self.files[file_id] = FakeFile(file_id, name, content, **kwargs)
        return self.files[file_id]

    def expire_access_tokens(self):
        with self.lock:
            self.valid_access.clear()

    def queue(self, name, item, key=None):
        self.queues.setdefault(name, {}).setdefault(key, []).append(item)

    # -- what a test looks at ----------------------------------------------------------------------------------------------------------
    def calls(self, path, method=None):
        return [r for r in self.requests if r["path"] == path and (method is None or r["method"] == method)]

    def media_calls(self):
        return [r for r in self.requests if r["query"].get("alt") == ["media"]]
