"""Publish hash-addressed release assets, then switch the single main-branch pointer by SHA."""
import base64
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from collect import TTL, UTC, build, catalog_proofs, instant, load_config

REPO = "tyuio7777/hunt-briefing-feed"
TAG = "briefing-shorts"
RELEASE_TITLE = "Briefing Shorts feed"
PREFIX = f"repos/{REPO}"
POINTER = f"{PREFIX}/contents/shorts/latest.json"
ASSET = re.compile(r"feed-([a-f0-9]{64})\.json")


def gh(*args, data=None, optional=False):
    proc = subprocess.run(["gh", *args], input=data, capture_output=True)
    if proc.returncode:
        if optional and b"HTTP 404" in proc.stderr:
            return None
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip() or "GitHub operation failed")
    return proc.stdout


def lookup(endpoint):
    result = gh("api", endpoint, optional=True)
    return json.loads(result) if result is not None else None


def read_pointer():
    doc = lookup(POINTER + "?ref=main")
    if doc is None:
        return None, None
    p = json.loads(base64.b64decode(doc["content"]))
    name = ASSET.fullmatch(p["asset"])
    if p.get("schema_version") != 1 or not name or name[1] != p.get("sha256"):
        raise ValueError("unexpected shorts/latest.json format")
    instant(p["updated_at"])
    return p, doc["sha"]


def release():
    info = lookup(f"{PREFIX}/releases/tags/{TAG}")
    if info and (info["name"] != RELEASE_TITLE or info["tag_name"] != TAG or not info["prerelease"] or info["draft"]):
        raise ValueError("the requested release tag is occupied by another release")
    return info


def assets(release_id):
    pages = json.loads(gh("api", "--paginate", "--slurp", f"{PREFIX}/releases/{release_id}/assets?per_page=100"))
    return {row["name"]: row for page in pages for row in page}


def read_asset(asset, hash_value):
    if asset["size"] > 96 * 1024 or asset["state"] != "uploaded":
        raise ValueError("invalid feed asset")
    raw = gh("api", "-H", "Accept: application/octet-stream", f"{PREFIX}/releases/assets/{asset['id']}")
    if hashlib.sha256(raw).hexdigest() != hash_value:
        raise ValueError("release asset SHA-256 mismatch")
    return raw


def publish():
    pointer, sha = read_pointer()
    info = release()
    inventory = assets(info["id"]) if info else {}
    previous = {}
    if pointer:
        previous = json.loads(read_asset(inventory[pointer["asset"]], pointer["sha256"]))
        if previous.get("schema_version") != 1:
            raise ValueError("invalid existing feed")
    now = dt.datetime.now(UTC)
    channels = load_config(Path("shorts/config.json"))
    result, errors = build(channels, previous, *catalog_proofs(Path("channel/youtube/catalog.json"), now), now)
    for error in errors:
        print(f"::warning::{error}", file=sys.stderr)
    if not previous and not any(ch["checked_at"] for ch in result["channels"]):
        raise RuntimeError("No verified source for initial deployment; no changes published")
    raw = (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    digest = hashlib.sha256(raw).hexdigest()
    file_name = f"feed-{digest}.json"
    if info is None:
        gh("release", "create", TAG, "--repo", REPO, "--target", "main", "--prerelease", "--latest=false",
           "--title", RELEASE_TITLE, "--notes", "Hash-addressed metadata used by Hunt Briefing Shorts.")
        info = release()
        inventory = assets(info["id"])
    if file_name not in inventory:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, file_name)
            path.write_bytes(raw)
            gh("release", "upload", TAG, str(path), "--repo", REPO)
        inventory = assets(info["id"])
    next_pointer = {"schema_version": 1, "asset": file_name, "sha256": digest, "updated_at": result["updated_at"]}
    if next_pointer != pointer:
        read_asset(inventory[file_name], digest)
        content = (json.dumps(next_pointer, indent=2) + "\n").encode()
        update = {"message": "Refresh verified Briefing Shorts feed", "branch": "main",
                  "content": base64.b64encode(content).decode()}
        if sha:
            update["sha"] = sha
        gh("api", "--method", "PUT", POINTER, "--input", "-", data=json.dumps(update).encode())
    current, _ = read_pointer()
    if current != next_pointer:
        raise RuntimeError("Concurrent manifest update; postponing asset cleanup")
    # The old pointer may reach clients from GitHub's raw CDN. Keep its asset available for a grace period.
    for name, asset in inventory.items():
        if name != current["asset"] and ASSET.fullmatch(name) and now - instant(asset["created_at"]) > TTL:
            gh("api", "--method", "DELETE", f"{PREFIX}/releases/assets/{asset['id']}")
    print(f"Verified {len(result['videos'])} feed entries; active asset {file_name}.")
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(publish())
