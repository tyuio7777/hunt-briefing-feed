import datetime as dt
from pathlib import Path
import unittest
from unittest.mock import patch

import collect as C


NOW = dt.datetime(2026, 12, 9, 2, 0, tzinfo=C.UTC)
CONFIG = Path(__file__).resolve().parents[2] / "shorts/config.json"
CHANNELS = C.load_config(CONFIG)
PERSONAL, OFFICIAL = CHANNELS


def vid(i):
    return f"ABC_1-{i:05d}"


def item(ch, i):
    key = vid(i)
    return dict(id=key, snippet=dict(channelId=ch["channel_id"], channelTitle=ch["channel_name"],
                                     title=f"Hunt:Showdown – {i}", publishedAt=C.stamp(NOW - dt.timedelta(days=30-i)),
                                     liveBroadcastContent="none", thumbnails={"high": {"url": f"https://i.ytimg.com/vi/{key}/hqdefault.jpg"}}),
                status=dict(privacyStatus="public", uploadStatus="processed", embeddable=True, madeForKids=False),
                contentDetails={"duration": "PT1M9S"})


class CollectorTests(unittest.TestCase):
    def test_metadata_and_topic(self):
        x = item(PERSONAL, 3)
        r = C.verified_video(x, PERSONAL, NOW)
        self.assertEqual((r["video_id"], r["duration_seconds"], r["shorts_url"]), (vid(3), 69, f"https://www.youtube.com/shorts/{vid(3)}"))
        x["snippet"]["title"] = "Hunting Bow"
        self.assertIsNone(C.verified_video(x, PERSONAL, NOW))
        x["snippet"]["tags"] = ["헌트 쇼다운"]
        self.assertIsNotNone(C.verified_video(x, PERSONAL, NOW))

    def test_eligibility_exclusions(self):
        changes = [("status", "privacyStatus", "unlisted"), ("status", "privacyStatus", "private"),
                   ("status", "embeddable", False), ("status", "madeForKids", True),
                   ("status", "madeForKids", None), ("status", "uploadStatus", "deleted"),
                   ("snippet", "liveBroadcastContent", "upcoming"), ("snippet", "liveBroadcastContent", "live"),
                   ("snippet", "channelId", PERSONAL["channel_id"]), ("snippet", "publishedAt", "2027-01-01T00:00:00Z"),
                   ("contentDetails", "duration", "PT0S"), ("contentDetails", "regionRestriction", {"allowed": []}),
                   ("contentDetails", "regionRestriction", {"blocked": ["KR"]}),
                   ("contentDetails", "contentRating", {"ytRating": "ytAgeRestricted"}),
                   ("snippet", "thumbnails", {"high":{"url":"https://i.ytimg.com/vi/other-video/a.jpg"}})]
        for section, field, value in changes:
            x = item(OFFICIAL, 1)
            x[section][field] = value
            with self.subTest(field=field, value=value):
                self.assertIsNone(C.verified_video(x, OFFICIAL, NOW))
        x = item(OFFICIAL, 1)
        x["liveStreamingDetails"] = {"actualEndTime": "2026-01-01T01:00:00Z"}
        self.assertIsNone(C.verified_video(x, OFFICIAL, NOW))

    def test_only_atom_links_certify(self):
        ch = OFFICIAL["channel_id"]
        def entry(i, link, owner):
            return (f"<entry><yt:videoId>{vid(i)}</yt:videoId><yt:channelId>{owner}</yt:channelId>"
                    f'<link rel="alternate" href="{link}"/></entry>')
        a = entry(1, f"https://www.youtube.com/shorts/{vid(1)}", ch)
        b = entry(2, f"https://www.youtube.com/watch?v={vid(2)}", ch)
        c = entry(3, f"https://www.youtube.com/shorts/{vid(3)}", PERSONAL["channel_id"])
        d = entry(4, f"https://another.example/shorts/{vid(4)}", ch)
        feed = (f'<feed xmlns="{C.ATOM["a"]}" xmlns:yt="{C.ATOM["yt"]}"><yt:channelId>{ch}</yt:channelId>'
                f'<yt:playlistId>UUSH{ch[2:]}</yt:playlistId>{a+b+c+d+a}</feed>').encode()
        with patch.object(C, "get", return_value=feed):
            self.assertEqual(C.atom_candidates(OFFICIAL, True), ({vid(1)}, 5))

    def test_sort_and_unique(self):
        rs = [C.verified_video(item(PERSONAL, i), PERSONAL, NOW) for i in [2, 8, 5, 6, 8, 1]]
        self.assertEqual([r["video_id"] for r in C.select(rs, 3)], [vid(8), vid(6), vid(5)])

    def produce(self, old=None, now=NOW, discovery=None, api_fail=False, removed=None, withdrawn=()):
        rows = [item(PERSONAL, i) for i in range(1,5)] + [item(OFFICIAL, i) for i in range(5,9)]
        def discovered(ch):
            return {x["id"] for x in rows if x["snippet"]["channelId"] == ch["channel_id"]},False,True
        def api(method, **kwargs):
            if method == "channels":
                key = next(c["channel_id"] for c in CHANNELS if c["channel_handle"] == kwargs["forHandle"])
                return {"items":[{"id":key}]}
            if api_fail:
                raise C.SourceError("HTTP 403 quota")
            return {"items":[x for x in rows if x["id"] in kwargs["id"].split(",") and x["id"] != removed]}
        with patch.object(C, "api", side_effect=api), patch.object(C, "discover", side_effect=discovery or discovered):
            return C.build(CHANNELS, old or {}, set(), set(withdrawn), now)

    def test_drop_deleted_and_withdrawn(self):
        old, _ = self.produce()
        fresh, errors = self.produce(old, removed=vid(4), withdrawn=[vid(8)])
        self.assertFalse(errors)
        self.assertEqual([r["video_id"] for r in fresh["videos"]], [vid(i) for i in (3,2,1,7,6,5)])

    def test_unchanged_and_refresh(self):
        old, _ = self.produce()
        same, _ = self.produce(old, now=NOW+dt.timedelta(hours=1))
        self.assertEqual(old,same)
        fresh, _ = self.produce(old, now=NOW+dt.timedelta(days=1))
        self.assertNotEqual(old["updated_at"], fresh["updated_at"])

    def test_partial_failure(self):
        old, _ = self.produce()
        def partial(ch):
            if ch == OFFICIAL:
                raise C.SourceError("Atom offline")
            return {vid(1),vid(2)},False,True
        fresh, errors = self.produce(old, now=NOW+dt.timedelta(days=1), discovery=partial, removed=vid(8))
        self.assertEqual(len(errors),1)
        self.assertEqual([r["video_id"] for r in fresh["videos"]],[vid(i) for i in (2,1,7,6)])
        self.assertTrue(all(r["updated_at"] == C.stamp(NOW) for r in fresh["videos"] if r["source_type"]=="Official"))

    def test_quota_preservation_and_expiry(self):
        old, _ = self.produce()
        same, errors = self.produce(old, now=NOW+dt.timedelta(days=2), api_fail=True)
        self.assertEqual(old,same)
        self.assertEqual(len(errors),2)
        expired, errors = self.produce(old,now=NOW+C.TTL,api_fail=True)
        self.assertFalse(expired["videos"])

    def test_handle_mismatch(self):
        with patch.object(C, "api", return_value={"items":[{"id":"wrong"}]}):
            with self.assertRaises(C.SourceError): C.verify_handle(OFFICIAL)

    def test_missing_optional_catalog(self):
        self.assertEqual(C.catalog_proofs(Path("/nonexistent"),NOW), (set(),set()))


if __name__ == "__main__":
    unittest.main()
