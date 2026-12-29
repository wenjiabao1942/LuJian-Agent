"""所有写操作仅作用于临时数据库，不请求外部服务。"""
import gzip
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from wsgiref.simple_server import make_server

import requests

import collector
from api_server import TrafficAPI
from traffic_db import TrafficDB, timestamp


class CollectorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = TrafficDB(self.root / "test.sqlite3")
        self.db.initialize()
        server = make_server("127.0.0.1", 0, TrafficAPI(self.db, "test-token"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.enterContext(patch.object(collector, "OUTPUT_DIR", self.root))
        self.enterContext(patch.object(collector, "INGEST_URL",
                                        f"http://127.0.0.1:{server.server_port}/api/ingest"))
        self.enterContext(patch.dict(os.environ, {"TRAFFIC_WRITE_TOKEN": "test-token",
            "AMAP_KEY_1": "first", "AMAP_KEY_2": "second", "AMAP_KEY_3": "third"}))
        self.road = dict(name="东川路", direction="从星乐路到汇江路", lcodes="0012,034",
                         polyline="121.4100,31.020;121.4200,31.021", status="1", angle="123")
        self.data = dict(status="1", infocode="10000", info="OK",
                         trafficinfo={"roads": [self.road, dict(self.road, direction="反向", speed="21")]})

    def collect(self):
        with patch.object(collector, "request_with_key_failover", return_value=(self.data, 2)):
            collector.collect_once()
        archive = next(self.root.glob("data-*/*.json"))
        return json.loads(archive.read_text(encoding="utf-8"))

    def test_retry_identity_and_idempotence(self):
        snapshot = self.collect()
        self.assertEqual(snapshot["response"], self.data)
        self.assertEqual(snapshot["key_index"], 2)
        self.assertTrue(snapshot["query_time"].endswith("+08:00"))
        with patch.dict(os.environ, {"TRAFFIC_WRITE_TOKEN": "wrong"}):
            self.assertFalse(collector.write_pending_snapshots(time.monotonic()+60))
        self.assertEqual(self.db.stats()["source_snapshots"], 0)
        # 模拟服务已提交但回执丢失，待写队列再次提交同一份快照。
        result = collector.submit_snapshot(snapshot)
        self.assertEqual((result["status"], result["roads"]), ("imported", 2))
        self.assertTrue(collector.write_pending_snapshots(time.monotonic()+60))
        self.assertEqual(self.db.ingest_snapshot(snapshot)["status"], "skipped")
        self.assertEqual(self.db.stats()["observations"], 2)
        self.assertEqual(self.db.stats()["roads"], 2)
        with self.db.transaction() as c:
            raw, = c.execute("SELECT raw_gzip FROM source_snapshots").fetchone()
            self.assertEqual(json.loads(gzip.decompress(raw)), snapshot)
            row = c.execute("""SELECT name,direction,lcodes,polyline,queried_at,speed_kmh
                               FROM observations JOIN roads USING (road_id) WHERE source_row=0""").fetchone()
            self.assertEqual(tuple(row), tuple(self.road[k] for k in ("name","direction","lcodes","polyline"))
                             + (timestamp(snapshot["query_time"]), None))

    def test_api_failure_retains_queue(self):
        self.collect()
        with patch.object(collector.local_api, "post", side_effect=requests.Timeout):
            self.assertFalse(collector.write_pending_snapshots(time.monotonic()+60))
        self.assertTrue(collector.write_pending_snapshots(time.monotonic()+60))
        self.assertEqual(self.db.stats()["source_snapshots"], 1)

    def test_key_switching(self):
        with patch.object(collector.session, "get") as get, patch.object(collector.time, "sleep"):
            failure = requests.Response()
            failure.status_code = 200
            failure._content = b'{"status":"0","infocode":"10003"}'
            success = requests.Response()
            success.status_code = 200
            success._content = json.dumps(self.data).encode()
            get.side_effect = [requests.Timeout, failure, success]
            self.assertEqual(collector.request_with_key_failover(collector.RECTANGLE), (self.data, 3))
            self.assertEqual([c.kwargs["params"]["key"] for c in get.call_args_list],
                             ["first", "second", "third"])
        with patch.object(collector.session, "get", return_value=success) as get:
            self.assertEqual(collector.request_with_key_failover(collector.RECTANGLE)[1], 1)
            self.assertEqual(get.call_count, 1)

    def test_day_mode_requires_three_distinct_keys(self):
        with patch.object(collector, "load_config"):
            collector.check_config(False)
            with patch.dict(os.environ, {"AMAP_KEY_2": "first", "AMAP_KEY_3": ""}):
                collector.check_config(True)
                with self.assertRaises(RuntimeError):
                    collector.check_config(False)

    def test_schedule_includes_time_spent_collecting(self):
        with patch.object(collector, "collect_once") as collect, \
             patch.object(collector, "write_pending_snapshots") as flush, \
             patch.object(collector.logging, "FileHandler"), \
             patch.object(collector.logging, "basicConfig"), \
             patch.object(collector.time, "monotonic", side_effect=[100, 107]), \
             patch.object(collector.time, "sleep", side_effect=KeyboardInterrupt) as sleep:
            with self.assertRaises(KeyboardInterrupt):
                collector.main()
            collect.assert_called_once()
            flush.assert_called_once_with(deadline=400)
            sleep.assert_called_once_with(293)


if __name__ == "__main__":
    unittest.main()
