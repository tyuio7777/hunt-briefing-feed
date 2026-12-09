import base64
from pathlib import Path
import hashlib
import json
import unittest
from unittest.mock import patch

import publish as P


class PointerTests(unittest.TestCase):
    def test_hash_must_match_name(self):
        pointer = dict(schema_version=1, asset="feed-"+"1"*64+".json", sha256="2"*64, updated_at="2026-12-09T00:00:00Z")
        with patch.object(P, "lookup", return_value={"content":base64.b64encode(json.dumps(pointer).encode()), "sha":"abc"}):
            with self.assertRaises(ValueError): P.read_pointer()

    def test_readback_required(self):
        with patch.object(P, "gh", return_value=b"wrong bytes"):
            with self.assertRaises(ValueError):
                P.read_asset({"size": 11, "id": 42, "state":"uploaded"}, hashlib.sha256(b"right bytes").hexdigest())

    def test_tag_collision(self):
        with patch.object(P, "lookup", return_value={"name":"unrelated", "tag_name":P.TAG}):
            with self.assertRaises(ValueError): P.release()

    def check_publish(self, conflict):
        feed = {"schema_version":1,"updated_at":"2026-12-09T00:00:00Z",
                "channels":[{"checked_at":"2026-12-09T00:00:00Z"}],"videos":[]}
        old = {"schema_version":1,"updated_at":"2026-12-08T00:00:00Z","channels":[],"videos":[]}
        oldraw = json.dumps(old).encode()
        oldsum = hashlib.sha256(oldraw).hexdigest()
        oldname = f"feed-{oldsum}.json"
        raw_assets = {101:oldraw}
        inventory = {oldname:{"id":101,"state":"uploaded","size":len(oldraw),"created_at":"2025-01-01T00:00:00Z"}}
        pointers = [{"schema_version":1,"asset":oldname,"sha256":oldsum,"updated_at":old["updated_at"]}]
        events = []
        def mock_gh(*args, data=None):
            if args[:2] == ("release","upload"):
                path = Path(args[3])
                raw_assets[102] = path.read_bytes()
                inventory[path.name] = {"id":102,"size":len(raw_assets[102]),"state":"uploaded",
                                        "created_at":"2026-12-09T00:00:00Z"}
                events.append("upload")
            elif "-H" in args:
                aid = int(args[-1].rsplit("/",1)[1])
                events.append(f"verify-{aid}")
                return raw_assets[aid]
            elif "PUT" in args:
                doc = json.loads(data)
                self.assertEqual(doc["sha"], "observed-blob")
                events.append("switch")
                if conflict: raise RuntimeError("HTTP 409")
                pointers.append(json.loads(base64.b64decode(doc["content"])))
            elif "DELETE" in args:
                self.assertEqual(args[-1].rsplit("/",1)[1],"101")
                events.append("cleanup")
            else: self.fail(str(args))
        with patch.object(P,"read_pointer",side_effect=lambda:(pointers[-1],"observed-blob")), \
             patch.object(P,"release",return_value={"id":7}),patch.object(P,"assets",return_value=inventory), \
             patch.object(P,"load_config",return_value=[]),patch.object(P,"catalog_proofs",return_value=(set(),set())), \
             patch.object(P,"build",return_value=(feed,[])),patch.object(P,"gh",side_effect=mock_gh):
            if conflict:
                with self.assertRaisesRegex(RuntimeError,"409"): P.publish()
                self.assertEqual(len(pointers),1)
            else:
                self.assertEqual(P.publish(),0)
                self.assertEqual(pointers[-1]["sha256"],hashlib.sha256(raw_assets[102]).hexdigest())
        self.assertEqual(events,["verify-101","upload","verify-102","switch"]+([] if conflict else ["cleanup"]))

    def test_asset_verified_before_conditional_switch(self):
        self.check_publish(False)

    def test_concurrent_manifest_update_preserves_old_asset(self):
        self.check_publish(True)

    def test_initial_source_error_is_no_write(self):
        with patch.object(P, "read_pointer", return_value=(None,None)), patch.object(P, "release", return_value=None), \
             patch.object(P, "load_config", return_value=[]), patch.object(P,"catalog_proofs",return_value=(set(),set())), \
             patch.object(P,"build",return_value=({"channels":[],"videos":[]},["quota"])), patch.object(P,"gh") as remote:
            with self.assertRaises(RuntimeError): P.publish()
            remote.assert_not_called()


if __name__ == "__main__":
    unittest.main()
