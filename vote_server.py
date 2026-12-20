"""Deprecated local fallback. The review pages no longer call this server.

Cloud-ready vote server for the Bones to Stone review page.

Serves /api/image-likes and /api/poll. One like or poll vote per client IP.
Behind a cloud proxy, the client IP is taken from X-Forwarded-For, then
X-Real-IP, then the direct connection. Those headers can be forged unless
the host proxy overwrites them.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
from pathlib import Path

from flask import Flask, Response, abort, jsonify, request, send_from_directory

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("VOTE_DATA_DIR", str(ROOT)))
LIKES_PATH = DATA / "image-likes.json"
POLL_PATH = DATA / "poll-votes.json"

ALLOWED_IMAGES = {
    "main-menu-current.png",
    "camp-invitation.jpg",
    "menu-bg-gathering-01.jpg",
    "skull-menu-campfire-01.jpg",
    "skull-menu-campfire-02.jpg",
    "skull-menu-campfire-03.jpg",
    "anim-forest-clearing.jpg",
    "rabbit-escape-left.gif",
    "rabbit-escape-right.gif",
    "rabbit-escape-facings.gif",
    "caveman-grumpy.gif",
    "bear-cub-peek.gif",
}

POLL_CHOICES = {
    "cartoon": "Looney Tunes-inspired 2D cartoon, lean muscle, family-friendly comedy",
    "grounded": "Realistic grounded tribal illustration",
    "painterly": "Painterly fantasy",
}

HIDDEN = {
    "image-likes.json",
    "poll-votes.json",
    "vote_server.py",
    "serve_review.py",
    "vote-secret.local",
}


def load_secret() -> str:
    key = os.environ.get("SECRET_KEY", "").strip()
    if key:
        return key
    key = secrets.token_urlsafe(32)
    print("SECRET_KEY was not set. Generated a new key for this run:", flush=True)
    print(key, flush=True)
    return key


SECRET_KEY = load_secret()
LOCK = threading.Lock()
app = Flask(__name__)


def write_allowed() -> bool:
    given = request.headers.get("X-Secret-Key", "")
    return hmac.compare_digest(given, SECRET_KEY)


def client_ip() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    real_ip = request.headers.get("X-Real-IP", "").strip()
    if real_ip:
        return real_ip
    return request.remote_addr or "unknown"


def read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def like_view(data: dict, ip: str) -> dict:
    images = {}
    for name in sorted(ALLOWED_IMAGES):
        entry = data.get(name) if isinstance(data.get(name), dict) else {}
        ips = entry.get("ips") if isinstance(entry.get("ips"), list) else []
        images[name] = {"count": int(entry.get("count") or 0), "liked": ip in ips}
    return {"images": images}


def poll_view(data: dict, ip: str) -> dict:
    votes = data.get("votes") if isinstance(data.get("votes"), dict) else {}
    counts = {choice: 0 for choice in POLL_CHOICES}
    chosen = None
    for voter, choice in votes.items():
        if choice in counts:
            counts[choice] += 1
        if voter == ip and choice in POLL_CHOICES:
            chosen = choice
    return {"choices": POLL_CHOICES, "counts": counts, "voted": chosen}


@app.after_request
def add_cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Secret-Key"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, OPTIONS"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/api/image-likes", methods=["GET", "POST", "PUT", "OPTIONS"])
def image_likes():
    if request.method == "OPTIONS":
        return ("", 204)
    ip = client_ip()
    with LOCK:
        data = read_json(LIKES_PATH)
        if request.method == "GET":
            return jsonify(like_view(data, ip))
        if not write_allowed():
            return jsonify({"error": "missing or wrong secret key"}), 401
        payload = request.get_json(silent=True) or {}
        image = str(payload.get("image") or "")
        if image not in ALLOWED_IMAGES:
            return jsonify({"error": "unknown image"}), 400
        entry = data.get(image) if isinstance(data.get(image), dict) else {"count": 0, "ips": []}
        ips = entry.get("ips") if isinstance(entry.get("ips"), list) else []
        if ip in ips:
            return jsonify({"image": image, "count": int(entry.get("count") or 0), "liked": True, "accepted": False})
        ips.append(ip)
        count = int(entry.get("count") or 0) + 1
        data[image] = {"count": count, "ips": ips}
        write_json(LIKES_PATH, data)
        return jsonify({"image": image, "count": count, "liked": True, "accepted": True})


@app.route("/api/poll", methods=["GET", "POST", "PUT", "OPTIONS"])
def poll():
    if request.method == "OPTIONS":
        return ("", 204)
    ip = client_ip()
    with LOCK:
        data = read_json(POLL_PATH)
        if not isinstance(data.get("votes"), dict):
            data = {"votes": {}}
        if request.method == "GET":
            return jsonify(poll_view(data, ip))
        if not write_allowed():
            return jsonify({"error": "missing or wrong secret key"}), 401
        payload = request.get_json(silent=True) or {}
        choice = str(payload.get("choice") or "")
        if choice not in POLL_CHOICES:
            return jsonify({"error": "unknown choice"}), 400
        if ip in data["votes"]:
            view = poll_view(data, ip)
            view["accepted"] = False
            return jsonify(view)
        data["votes"][ip] = choice
        write_json(POLL_PATH, data)
        view = poll_view(data, ip)
        view["accepted"] = True
        return jsonify(view)


def vote_option(payload: dict) -> str:
    for key in ("option", "choice", "artwork"):
        value = payload.get(key)
        if value:
            return str(value)
    return ""


@app.route("/api/vote", methods=["GET", "POST", "OPTIONS"])
def vote():
    if request.method == "OPTIONS":
        return ("", 204)
    ip = client_ip()
    with LOCK:
        data = read_json(POLL_PATH)
        if not isinstance(data.get("votes"), dict):
            data = {"votes": {}}
        if request.method == "GET":
            return jsonify(poll_view(data, ip))
        payload = request.get_json(silent=True) or {}
        option = vote_option(payload)
        if option not in POLL_CHOICES:
            return jsonify({"error": "unknown option"}), 400
        if ip in data["votes"]:
            view = poll_view(data, ip)
            view["accepted"] = False
            return jsonify(view)
        data["votes"][ip] = option
        write_json(POLL_PATH, data)
        view = poll_view(data, ip)
        view["accepted"] = True
        return jsonify(view)


@app.get("/health")
def health():
    return jsonify({"ok": True})


@app.get("/")
def root():
    return send_from_directory(ROOT, "review-v2.html")


@app.get("/vote-config.js")
def vote_config():
    body = (
        "// Injected by vote_server.py from SECRET_KEY. Do not save this response into the repo.\n"
        "window.VOTE_API_BASE = \"\";\n"
        "window.VOTE_SECRET_KEY = " + json.dumps(SECRET_KEY) + ";\n"
    )
    return Response(body, mimetype="application/javascript")


@app.get("/<path:name>")
def static_file(name):
    leaf = Path(name).name
    if leaf in HIDDEN or ".." in Path(name).parts:
        abort(404)
    target = (ROOT / name).resolve()
    if ROOT.resolve() not in target.parents or not target.is_file():
        abort(404)
    return send_from_directory(ROOT, name)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8780"))
    host = os.environ.get("HOST", "127.0.0.1")
    app.run(host=host, port=port)
