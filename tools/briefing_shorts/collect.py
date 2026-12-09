"""Build the app feed from publisher-provided Shorts links and public YouTube Data API metadata."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

UTC = dt.timezone.utc
TTL = dt.timedelta(days=7)
REFRESH = dt.timedelta(hours=20)
ID = re.compile(r"[A-Za-z0-9_-]{11}")
SOURCES = {
    "Personal": ("UCCiKARVi99iDAYbuSP29s9g", "@croissant79"),
    "Official": ("UCd-9pZ4Vcmsjw5TsPKWrigw", "@huntshowdown"),
}
HUNT = re.compile(r"hunt[\s:#_-]*showdown|헌트[\s:：_-]*쇼다운", re.I)
ATOM = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
FIELDS = "items(id,snippet(channelId,channelTitle,title,description,tags,publishedAt,liveBroadcastContent,thumbnails),status(privacyStatus,uploadStatus,embeddable,madeForKids),contentDetails(duration,regionRestriction,contentRating),liveStreamingDetails)"

class SourceError(Exception):
    pass


def stamp(date):
    return date.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def instant(value):
    if not isinstance(value, str):
        raise ValueError("missing date")
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("date lacks offset")
    return t.astimezone(UTC)


def recent(value, now, period):
    try:
        return dt.timedelta(0) <= now - instant(value) < period
    except ValueError:
        return False


def get(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "HuntBriefing-Shorts/1.0", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=18) as resp:
            data = resp.read(2_000_001)
        if len(data) > 2_000_000:
            raise SourceError("source response too large")
        return data
    except urllib.error.HTTPError as err:
        raise SourceError(f"source HTTP {err.code}") from None
    except (OSError, ValueError) as err:
        raise SourceError(f"source unavailable ({type(err).__name__})") from None


def api(method, **params):
    key = os.environ.get("WEB_DATA_API_KEY")
    if not key:
        raise SourceError("WEB_DATA_API_KEY is missing")
    url = f"https://www.googleapis.com/youtube/v3/{method}?" + urllib.parse.urlencode(params)
    try:
        response = json.loads(get(url, {"X-Goog-Api-Key": key}))
    except (ValueError, UnicodeError):
        raise SourceError("invalid YouTube JSON") from None
    if not isinstance(response, dict) or not isinstance(response.get("items"), list):
        raise SourceError("incomplete YouTube API response")
    return response


def verify_handle(ch):
    rows = api("channels", part="id", forHandle=ch["channel_handle"], fields="items(id)")["items"]
    if [r.get("id") for r in rows] != [ch["channel_id"]]:
        raise SourceError("channel handle does not match pinned channel ID")


def atom_candidates(ch, playlist):
    channel = ch["channel_id"]
    pid = "UUSH" + channel[2:]
    query = {"playlist_id": pid} if playlist else {"channel_id": channel}
    data = get("https://www.youtube.com/feeds/videos.xml?" + urllib.parse.urlencode(query))
    try:
        feed = ET.fromstring(data)
    except ET.ParseError:
        raise SourceError("invalid YouTube Atom response") from None
    if feed.tag != "{" + ATOM["a"] + "}feed":
        raise SourceError("unexpected YouTube Atom response")
    source_id = feed.findtext("yt:channelId", "", ATOM)
    if source_id not in {channel, channel[2:]}:
        raise SourceError("unexpected Atom channel")
    if playlist and feed.findtext("yt:playlistId", "", ATOM) != pid:
        raise SourceError("unexpected Atom playlist")
    result = set()
    entries = feed.findall("a:entry", ATOM)
    for entry in entries:
        video = entry.findtext("yt:videoId", "", ATOM)
        if not ID.fullmatch(video) or entry.findtext("yt:channelId", "", ATOM) != channel:
            continue
        shorts_url = f"https://www.youtube.com/shorts/{video}"
        if any(link.get("rel") == "alternate" and link.get("href") == shorts_url for link in entry.findall("a:link", ATOM)):
            result.add(video)
    if playlist and entries and not result:
        raise SourceError("shorts playlist has no explicit Shorts links")
    return result, len(entries)


def discover(ch):
    try:
        ids, count = atom_candidates(ch, True)
        return ids, count >= 15, True
    except SourceError:
        ids, _ = atom_candidates(ch, False)
        return ids, False, False


def load_config(path):
    config = json.loads(path.read_bytes())
    if config.get("schema_version") != 1:
        raise ValueError("invalid config schema")
    channels = config["channels"]
    if len(channels) != 2 or {ch["source_type"] for ch in channels} != SOURCES.keys():
        raise ValueError("both channels required")
    for ch in channels:
        if (ch["channel_id"], ch["channel_handle"]) != SOURCES[ch["source_type"]]:
            raise ValueError("channel identity mismatch")
        if type(ch["limit"]) is not int or not 0 <= ch["limit"] <= 6:
            raise ValueError("channel limit must be 0..6")
    if sum(ch["limit"] for ch in channels) > 6:
        raise ValueError("maximum feed size is six")
    return channels


def catalog_proofs(path, now):
    # Ordinary VOD entries do not prove Shorts classification. Apply operator withdrawals immediately.
    if not path.exists():
        return set(), set()
    catalog = json.loads(path.read_bytes())
    if catalog["channelId"] != SOURCES["Official"][0]:
        return set(), set()
    if not isinstance(catalog["withdrawn"], list) or not all(isinstance(i, str) for i in catalog["withdrawn"]):
        raise ValueError("invalid official withdrawal list")
    ids = set()
    for entry in catalog["videos"]:
        vid = entry.get("videoId", "")
        if (ID.fullmatch(vid) and entry.get("channelId") == catalog["channelId"] and
                entry.get("url") == f"https://www.youtube.com/shorts/{vid}" and
                recent(entry.get("metadataCheckedAt"), now, TTL) and
                entry.get("public") is True and entry.get("vod") is True and entry.get("embeddable") is True):
            ids.add(vid)
    return ids, set(catalog["withdrawn"])


def verified_video(item, ch, now):
    sn = item.get("snippet", {})
    status = item.get("status", {})
    details = item.get("contentDetails", {})
    vid = item.get("id", "")
    if not ID.fullmatch(vid) or sn.get("channelId") != ch["channel_id"]:
        return None
    if status.get("privacyStatus") != "public" or status.get("uploadStatus") != "processed" or status.get("embeddable") is not True:
        return None
    if status.get("madeForKids") is not False or sn.get("liveBroadcastContent") != "none" or "liveStreamingDetails" in item:
        return None
    limits = details.get("regionRestriction", {})
    if "KR" in limits.get("blocked", []) or ("allowed" in limits and "KR" not in limits["allowed"]):
        return None
    if details.get("contentRating", {}).get("ytRating") == "ytAgeRestricted":
        return None
    title = sn.get("title", "")
    name = sn.get("channelTitle", "")
    if not title.strip() or not name.strip():
        return None
    if ch["source_type"] == "Personal":
        topic = " ".join([title, sn.get("description", ""), *sn.get("tags", [])])
        if not HUNT.search(topic):
            return None
    duration = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", details.get("duration", ""))
    if not duration:
        return None
    h, m, s = (int(n or 0) for n in duration.groups())
    seconds = 3600 * h + 60 * m + s
    if not seconds:
        return None
    try:
        published = instant(sn.get("publishedAt"))
    except ValueError:
        return None
    if published > now:
        return None
    thumbs = sn.get("thumbnails", {})
    thumbnail = None
    for key in ("high", "medium", "standard", "default"):
        url = thumbs.get(key, {}).get("url", "")
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme == "https" and parsed.netloc in {"i.ytimg.com", "i1.ytimg.com", "i2.ytimg.com", "i3.ytimg.com", "i4.ytimg.com"}
                and parsed.path.startswith((f"/vi/{vid}/", f"/vi_webp/{vid}/"))):
            thumbnail = url
            break
    if not thumbnail:
        return None
    return dict(video_id=vid, channel_id=ch["channel_id"], channel_name=name,
                channel_handle=ch["channel_handle"], source_type=ch["source_type"], title=title,
                published_at=stamp(published), thumbnail_url=thumbnail,
                shorts_url=f"https://www.youtube.com/shorts/{vid}", duration_seconds=seconds,
                embeddable=True, made_for_kids=False, updated_at=stamp(now))


def video_rows(ids, ch, now, excluded):
    ordered = sorted(ids - excluded)
    rows = []
    for start in range(0, len(ordered), 50):
        batch = ordered[start:start + 50]
        response = api("videos", part="snippet,status,contentDetails,liveStreamingDetails", fields=FIELDS, id=",".join(batch))
        for item in response["items"]:
            if item.get("id") in batch:
                record = verified_video(item, ch, now)
                if record:
                    rows.append(record)
    return rows


def select(rows, limit):
    dedup = {r["video_id"]: r for r in rows}
    return sorted(dedup.values(), key=lambda r: (r["published_at"], r["video_id"]), reverse=True)[:limit]


def deep_candidates(ch):
    # API playlist membership from the same publisher Shorts collection already confirmed via Atom.
    # Only needed if the newest 15 entries do not supply this channel's quota.
    playlist = "UUSH" + ch["channel_id"][2:]
    token = ""
    seen = set()
    while token not in seen:
        seen.add(token)
        args = dict(part="contentDetails", fields="nextPageToken,items(contentDetails/videoId)",
                    playlistId=playlist, maxResults=50)
        if token:
            args["pageToken"] = token
        page = api("playlistItems", **args)
        yield {v for item in page["items"] if ID.fullmatch(v := item.get("contentDetails", {}).get("videoId", ""))}
        token = page.get("nextPageToken", "")
        if not token:
            break
        if len(seen) == 5:
            raise SourceError("shorts backfill budget reached")


def same_values(row, old):
    return {k: v for k, v in row.items() if k != "updated_at"} == {k: v for k, v in old.items() if k != "updated_at"}


def build(channels, old, official, withdrawn, now):
    old_channels = {c["channel_id"]: c for c in old.get("channels", [])}
    channel_rows, videos, errors = [], [], []
    for ch in channels:
        cid = ch["channel_id"]
        excluded = withdrawn if ch["source_type"] == "Official" else set()
        prior_channel = old_channels.get(cid, {})
        previous = {r["video_id"]: r for r in old.get("videos", []) if r["channel_id"] == cid
                    and r["video_id"] not in excluded and recent(r.get("updated_at"), now, TTL)}
        try:
            if not ch["limit"]:
                rows = []
            else:
                if not recent(prior_channel.get("checked_at"), now, TTL):
                    verify_handle(ch)
                try:
                    ids, full_window, shorts_playlist = discover(ch)
                except SourceError as discovery_error:
                    if previous:
                        # A live videos.list can still remove withdrawn/private videos on an Atom outage.
                        available = video_rows(set(previous), ch, now, excluded)
                        previous = {r["video_id"]: {**r, "updated_at": previous[r["video_id"]]["updated_at"]}
                                    for r in available}
                    raise discovery_error
                if ch["source_type"] == "Official":
                    ids |= official
                # A generic fallback feed can rotate earlier Shorts out of its 15 mixed entries.
                # Do not extend classification lifetime of IDs whose current proof is out of view.
                fallback_ids = set(previous) - ids if not shorts_playlist else set()
                rows = video_rows(ids | fallback_ids, ch, now, excluded)
                for row in rows:
                    if row["video_id"] in fallback_ids:
                        row["updated_at"] = previous[row["video_id"]]["updated_at"]
                if full_window and len(rows) < ch["limit"]:
                    try:
                        for page in deep_candidates(ch):
                            unseen = page - ids
                            rows.extend(video_rows(unseen, ch, now, excluded))
                            ids |= page
                            if len(rows) >= ch["limit"]:
                                break
                    except SourceError as err:
                        errors.append(f"{cid} backfill: {err}")
                        remaining = set(previous) - ids
                        for row in video_rows(remaining, ch, now, excluded):
                            row["updated_at"] = previous[row["video_id"]]["updated_at"]
                            rows.append(row)
            rows = select(rows, ch["limit"])
            meta = {**ch, "checked_at": stamp(now)}
            if all(meta.get(k) == prior_channel.get(k) for k in ch) and recent(prior_channel.get("checked_at"), now, REFRESH):
                meta["checked_at"] = prior_channel["checked_at"]
            for row in rows:
                before = previous.get(row["video_id"])
                if before and same_values(row, before) and recent(before["updated_at"], now, REFRESH):
                    row["updated_at"] = before["updated_at"]
        except SourceError as err:
            errors.append(f"{cid}: {err}")
            rows = select(previous.values(), ch["limit"])
            meta = {**ch, "checked_at": prior_channel.get("checked_at")}
        channel_rows.append(meta)
        videos.extend(rows)
    result = dict(schema_version=1, updated_at=stamp(now), channels=channel_rows, videos=videos)
    if old.get("channels") == channel_rows and old.get("videos") == videos:
        result["updated_at"] = old["updated_at"]
    return result, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("shorts/config.json"))
    parser.add_argument("--catalog", type=Path, default=Path("channel/youtube/catalog.json"))
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    old = json.loads(args.previous.read_bytes()) if args.previous.exists() else {}
    if old and old.get("schema_version") != 1:
        raise ValueError("invalid previous feed")
    now = dt.datetime.now(UTC)
    result, errors = build(load_config(args.config), old, *catalog_proofs(args.catalog, now), now)
    for err in errors:
        print(f"::warning::{err}", file=sys.stderr)
    if not old and not any(c["checked_at"] for c in result["channels"]):
        print("No independently verified channel; withholding initial feed.", file=sys.stderr)
        return 2
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print("Verified or retained", len(result["videos"]), "videos;", len(errors), "source errors")
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
