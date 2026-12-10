"""发布成效对照（旧版/新版嘉宾名单选用率）的验收测试。

覆盖任务说明中的全部硬要求：

* 1023/1022 次查到人选的查询、两边各一次选用时，增减不再被舍入误差写成 0；
  增减按比例保留六位小数（用未舍入比率之差再舍入）。
* 同一次查询选用两位嘉宾只计一次选用（按查询去重）。
* 两班查询量与选用次数成倍放大、各自比例不变时，增减文本相同。
* 交班时旧版有一笔未回话查询；报告同时给出临时决定与可翻转投影。
* 四人各连续查 12 批，p95 等待 ≤ 120ms；读取期间迟到旧版选用送达、
  值班台同键重试两次，旧版恰好多一次选用，新版不变。
* 每次查阅看到的次数、增减与决定来自同一快照且彼此自洽。
* 回话齐后最终决定按全部实绩变为停排。
"""

import http.client
import json
import math
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock, Thread

from app import effectiveness, observability
from app.access import Actor
from app.domain.contracts import POLICY
from app.http_api import create_server
from tests.support import CatalogCase, PUBLISHER, VIEWER

VIEW_TOKEN = "acceptance-viewer-token-0123456789abcd"
EDIT_TOKEN = "acceptance-editor-token-0123456789abcd"
PUB_TOKEN = "acceptance-publisher-token-0123456789abcd"


def coherent_report(report):
    """Return a list of consistency problems for one snapshot report."""
    problems = []
    old, new = report["old"], report["new"]
    expected_text = effectiveness.delta_text(
        old["selected_queries"], old["queries_found"],
        new["selected_queries"], new["queries_found"])
    if report["comparison"]["delta_text"] != expected_text:
        problems.append("comparison delta text does not match its counts")
    if report["delta_text"] != expected_text:
        problems.append("top-level delta text does not match its counts")
    delta = effectiveness.exact_delta(old["selected_queries"], old["queries_found"],
                                      new["selected_queries"], new["queries_found"])
    expected_action = effectiveness.decision_action(delta)
    if report["decision"]["action"] != expected_action:
        problems.append("decision action does not match the snapshot delta sign")
    if report["decision"]["delta_text"] != expected_text:
        problems.append("decision delta does not match the snapshot delta")
    # 决定状态必须与未回话笔数一致。
    expected_state = "provisional" if report["pending_count"] else "final"
    if report["decision"]["state"] != expected_state:
        problems.append("decision state disagrees with pending count")
    # 分子不得超过分母，且三类查询状态之和等于查到人选的查询数。
    for version in (old, new):
        if version["selected_queries"] > version["queries_found"]:
            problems.append("selected queries exceed found queries")
        if (version["selected_queries"] + version["abandoned_queries"]
                + version["open_queries"]) != version["queries_found"]:
            problems.append("query status partition does not sum to queries_found")
    return problems


class RateMathTests(CatalogCase):
    def test_handover_delta_is_six_decimals_and_not_zero(self):
        # 任务给定的初始实绩：旧 1/1023，新 1/1022。
        self.assertEqual(effectiveness.delta_text(1, 1023, 1, 1022), "0.000001")
        self.assertEqual(effectiveness.delta_value(1, 1023, 1, 1022), 0.000001)
        self.assertEqual(effectiveness.delta_sign(
            effectiveness.exact_delta(1, 1023, 1, 1022)), "increase")
        # 旧实现的错误做法：两个比率先各自保留六位再相减。
        buggy = round(1 / 1022, 6) - round(1 / 1023, 6)
        self.assertEqual(buggy, 0.0)

    def test_late_selection_flips_delta_to_minus_000977(self):
        # 迟到的旧版选用送达后：旧 2/1023，新 1/1022。
        self.assertEqual(effectiveness.delta_text(2, 1023, 1, 1022), "-0.000977")
        self.assertEqual(effectiveness.delta_value(2, 1023, 1, 1022), -0.000977)
        delta = effectiveness.exact_delta(2, 1023, 1, 1022)
        self.assertEqual(effectiveness.decision_action(delta), "stop")
        self.assertEqual(effectiveness.decision_action(
            effectiveness.exact_delta(1, 1023, 1, 1022)), "trial")

    def test_scale_invariance_when_ratios_unchanged(self):
        multipliers = [(1, 1), (2, 2), (3, 3), (7, 7), (100, 100), (2, 3), (5, 2)]
        for old_factor, new_factor in multipliers:
            self.assertEqual(
                effectiveness.delta_text(old_factor * 1, old_factor * 1023,
                                         new_factor * 1, new_factor * 1022),
                "0.000001", msg=(old_factor, new_factor))
            self.assertEqual(
                effectiveness.delta_text(old_factor * 2, old_factor * 1023,
                                         new_factor * 1, new_factor * 1022),
                "-0.000977", msg=("late", old_factor, new_factor))
        # 完全持平（任意成倍）都是 0.000000 -> 停排。
        self.assertEqual(effectiveness.delta_text(5, 100, 3, 60), "0.000000")
        self.assertEqual(effectiveness.decision_action(
            effectiveness.exact_delta(5, 100, 3, 60)), "stop")

    def test_two_guests_in_one_query_counts_once(self):
        with self.catalog.store.transaction(write=True) as db:
            effectiveness.ensure_version(db, "old", "上一版名单", role="previous", ordinal=0)
            effectiveness.ensure_version(db, "new", "新版名单", role="current", ordinal=1)
            for i in range(9):
                effectiveness.register_query(db, "old", f"old-abd-{i}", candidates=2,
                                             status="abandoned")
            effectiveness.register_query(db, "old", "old-multi", candidates=3, status="open")
            effectiveness.record_reply(db, {
                "version": "old", "query_id": "old-multi", "event": "selected",
                "guests": ["guest-alpha", "guest-beta"]}, actor="tester")
            for i in range(9):
                effectiveness.register_query(db, "new", f"new-abd-{i}", candidates=2,
                                             status="abandoned")
            effectiveness.register_query(db, "new", "new-single", candidates=3, status="open")
            effectiveness.record_reply(db, {
                "version": "new", "query_id": "new-single", "event": "selected",
                "guest_id": "guest-gamma"}, actor="tester")

        report = self.catalog.effectiveness_report()
        old, new = report["old"], report["new"]
        self.assertEqual(old["queries_found"], 10)
        self.assertEqual(old["selected_queries"], 1)  # 两位嘉宾也只算一次选用
        self.assertEqual(old["selected_guest_choices"], 2)
        self.assertEqual(new["selected_queries"], 1)
        self.assertEqual(new["selected_guest_choices"], 1)
        # 两边比例同为 1/10 -> 增减为零 -> 停排。
        self.assertEqual(report["delta_text"], "0.000000")
        self.assertEqual(report["decision"]["action"], "stop")
        self.assertEqual(coherent_report(report), [])


class HandoverReportTests(CatalogCase):
    def setUp(self):
        super().setUp()
        self.report = self.catalog.seed_effectiveness()

    def test_handover_counts_match_the_shift_record(self):
        old, new = self.report["old"], self.report["new"]
        self.assertEqual(old["code"], "old")
        self.assertEqual(old["queries_found"], 1023)
        self.assertEqual(old["selected_queries"], 1)
        self.assertEqual(old["abandoned_queries"], 1021)
        self.assertEqual(old["open_queries"], 1)
        self.assertEqual(old["replied_queries"], 1022)
        self.assertEqual(old["selected_guest_choices"], 1)
        self.assertEqual(new["queries_found"], 1022)
        self.assertEqual(new["selected_queries"], 1)
        self.assertEqual(new["abandoned_queries"], 1021)
        self.assertEqual(new["open_queries"], 0)
        self.assertEqual(new["selected_guest_choices"], 1)

    def test_fixed_delta_and_provisional_decision_with_flip(self):
        report = self.report
        self.assertEqual(report["delta_text"], "0.000001")
        self.assertEqual(report["comparison"]["delta_text"], "0.000001")
        self.assertEqual(report["delta_sign"], "increase")
        decision = report["decision"]
        # 按规则，已确认口径下新版微增 -> 试排，但决定是临时的。
        self.assertEqual(decision["action"], "trial")
        self.assertTrue(decision["should_trial"])
        self.assertEqual(decision["state"], "provisional")
        self.assertTrue(decision["provisional"])
        self.assertTrue(decision["flip_risk"])
        self.assertEqual(decision["pending_count"], 1)
        pending = decision["pending_replies"][0]
        self.assertEqual((pending["version"], pending["query_id"]),
                         ("old", "old-open-0001"))
        flip = decision["flip"]
        selected_projection = flip["if_all_pending_selected"]
        abandoned_projection = flip["if_all_pending_abandoned"]
        self.assertEqual((selected_projection["delta_text"], selected_projection["action"]),
                         ("-0.000977", "stop"))
        self.assertEqual((abandoned_projection["delta_text"], abandoned_projection["action"]),
                         ("0.000001", "trial"))
        item = flip["pending_replies"][0]
        self.assertTrue(item["would_flip"])
        self.assertEqual(coherent_report(report), [])

    def test_seed_is_idempotent(self):
        again = self.catalog.seed_effectiveness()
        self.assertEqual(again["state_revision"], self.report["state_revision"])
        self.assertEqual(again["old"]["queries_found"], 1023)
        with self.catalog.store.transaction() as db:
            count = db.execute("SELECT COUNT(*) FROM effect_queries").fetchone()[0]
        self.assertEqual(count, 2045)


class LateReplyIdempotencyTests(CatalogCase):
    def setUp(self):
        super().setUp()
        self.catalog.seed_effectiveness()
        self.payload = effectiveness.late_old_selection_payload()

    def test_same_key_retries_share_receipt_and_add_one_selection(self):
        receipts = [
            self.catalog.deliver_effectiveness_reply(VIEWER, self.payload,
                                                     key="late-old-selection-key")
            for _ in range(3)  # 送达一次 + 没收到确认重试两次
        ]
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual(receipts[1], receipts[2])
        self.assertEqual(receipts[0]["selected_queries"], 2)
        report = self.catalog.effectiveness_report()
        self.assertEqual(report["old"]["selected_queries"], 2)
        self.assertEqual(report["old"]["selected_guest_choices"], 2)
        self.assertEqual(report["old"]["open_queries"], 0)
        self.assertEqual(report["new"]["selected_queries"], 1)  # 新版保持原数
        self.assertEqual(report["delta_text"], "-0.000977")
        self.assertEqual(report["decision"]["action"], "stop")
        self.assertEqual(report["decision"]["state"], "final")
        self.assertFalse(report["flip_risk"])
        # 同键重放只记一条审计事件。
        actions = [event["action"] for event in self.catalog.events(PUBLISHER)]
        self.assertEqual(actions.count("effectiveness-reply"), 1)

    def test_distinct_key_and_keyless_retries_are_still_deduplicated(self):
        for attempt in range(3):
            payload = dict(self.payload, delivery_key=f"desk-retry-{attempt}")
            result = self.catalog.deliver_effectiveness_reply(VIEWER, payload, key=None)
            self.assertEqual(result["selected_queries"], 2)
        report = self.catalog.effectiveness_report()
        self.assertEqual(report["old"]["selected_queries"], 2)
        self.assertEqual(report["old"]["selected_guest_choices"], 2)
        self.assertEqual(report["new"]["selected_queries"], 1)

    def test_concurrent_same_key_retries_share_one_business_change(self):
        workers = 3
        gate = Barrier(workers)

        def deliver(_):
            gate.wait(timeout=5)
            return self.catalog.deliver_effectiveness_reply(
                VIEWER, self.payload, key="concurrent-late-key")

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(deliver, range(workers)))
        self.assertEqual(results, [results[0]] * workers)
        report = self.catalog.effectiveness_report()
        self.assertEqual(report["old"]["selected_queries"], 2)
        self.assertEqual(report["new"]["selected_queries"], 1)
        actions = [event["action"] for event in self.catalog.events(PUBLISHER)]
        self.assertEqual(actions.count("effectiveness-reply"), 1)

    def test_reused_key_with_different_content_is_conflict(self):
        from app.errors import Conflict
        self.catalog.deliver_effectiveness_reply(VIEWER, self.payload, key="shared-key")
        with self.assertRaises(Conflict):
            self.catalog.deliver_effectiveness_reply(
                VIEWER, {"version": "new", "query_id": "new-confirmed-0001",
                         "event": "abandoned"}, key="shared-key")


class ConcurrentReadLoadTests(CatalogCase):
    def test_four_readers_twelve_batches_p95_and_coherent_snapshots(self):
        self.catalog.seed_effectiveness()
        payload = effectiveness.late_old_selection_payload()
        readers = 4
        batches = 12
        total = readers * batches
        latencies = []
        reports = []
        lock = Lock()
        receipts = None

        def one_read(_):
            began = time.perf_counter()
            report = self.catalog.effectiveness_report(VIEWER)
            elapsed = time.perf_counter() - began
            with lock:
                latencies.append(elapsed)
                reports.append(report)
            return report

        # 四个人各连续查 12 批：每批 4 个查阅并发，批间汇合。
        with ThreadPoolExecutor(max_workers=readers) as pool:
            for batch in range(batches):
                if batch == 6:
                    # 前 6 批（24 次查阅）看到交班快照；此时迟到的旧版选用
                    # 记录送达，值班台没收到确认又用同一键重试两次。
                    receipts = [
                        self.catalog.deliver_effectiveness_reply(
                            VIEWER, payload, key="load-late-selection-key")
                        for _ in range(3)
                    ]
                list(pool.map(one_read, range(readers)))

        self.assertEqual(len(latencies), total)
        p95_rank = math.ceil(0.95 * total)  # 48 个样本取第 46 小
        p95 = sorted(latencies)[p95_rank - 1]
        self.assertLessEqual(p95, 0.120, msg=f"p95 latency {p95*1000:.2f}ms exceeds 120ms")

        for report in reports:
            self.assertEqual(coherent_report(report), [])

        before = [r for r in reports if r["old"]["selected_queries"] == 1]
        after = [r for r in reports if r["old"]["selected_queries"] == 2]
        self.assertEqual(len(before), 24)  # 前 6 批
        self.assertEqual(len(after), 24)   # 后 6 批
        for report in before:
            self.assertEqual(report["delta_text"], "0.000001")
            self.assertEqual(report["decision"]["action"], "trial")
            self.assertEqual(report["decision"]["state"], "provisional")
        for report in after:
            self.assertEqual(report["delta_text"], "-0.000977")
            self.assertEqual(report["decision"]["action"], "stop")
            self.assertEqual(report["decision"]["state"], "final")

        self.assertEqual(receipts[0], receipts[1])
        final = self.catalog.effectiveness_report(VIEWER)
        self.assertEqual(final["old"]["selected_queries"], 2)
        self.assertEqual(final["new"]["selected_queries"], 1)
        self.assertEqual(final["decision"]["action"], "stop")
        self.assertEqual(coherent_report(final), [])

    def test_true_overlap_never_returns_a_torn_snapshot(self):
        # 写入与查阅真正并发交错时，每份报告仍必须自洽，且最终只多一次选用。
        self.catalog.seed_effectiveness()
        payload = effectiveness.late_old_selection_payload()
        latencies, reports = [], []
        lock = Lock()
        stop = Event()

        def reader():
            while not stop.is_set():
                began = time.perf_counter()
                report = self.catalog.effectiveness_report(VIEWER)
                elapsed = time.perf_counter() - began
                with lock:
                    latencies.append(elapsed)
                    reports.append(report)

        threads = [Thread(target=reader, daemon=True) for _ in range(4)]
        for thread in threads:
            thread.start()
        try:
            time.sleep(0.02)
            for _ in range(3):
                self.catalog.deliver_effectiveness_reply(
                    VIEWER, payload, key="overlap-late-key")
            time.sleep(0.05)
        finally:
            stop.set()
            for thread in threads:
                thread.join(5)

        self.assertGreater(len(reports), 48)
        p95 = sorted(latencies)[math.ceil(0.95 * len(latencies)) - 1]
        self.assertLessEqual(p95, 0.120, msg=f"overlap p95 {p95*1000:.2f}ms")
        for report in reports:
            self.assertEqual(coherent_report(report), [])
        final = self.catalog.effectiveness_report()
        self.assertEqual((final["old"]["selected_queries"], final["new"]["selected_queries"]),
                         (2, 1))


class HttpComparisonTests(CatalogCase):
    def setUp(self):
        super().setUp()
        tokens = {VIEW_TOKEN: VIEWER,
                  EDIT_TOKEN: Actor("http-editor", "editor"),
                  PUB_TOKEN: PUBLISHER}
        self.server = create_server(("127.0.0.1", 0), self.catalog, tokens)
        self.thread = Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.catalog.seed_effectiveness()

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, method, path, token=VIEW_TOKEN, body=None, key=None):
        headers = {"Authorization": f"Bearer {token}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if key:
            headers["Idempotency-Key"] = key
        client = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            client.request(method, path, json.dumps(body) if body is not None else None, headers)
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def test_http_four_readers_twelve_batches_with_late_reply(self):
        payload = effectiveness.late_old_selection_payload()
        latencies, reports = [], []
        lock = Lock()

        def one_read(_):
            began = time.perf_counter()
            status, report = self.request("GET", "/v1/comparison")
            elapsed = time.perf_counter() - began
            self.assertEqual(status, 200)
            with lock:
                latencies.append(elapsed)
                reports.append(report)

        with ThreadPoolExecutor(max_workers=4) as pool:
            for batch in range(12):
                if batch == 6:
                    for _ in range(3):  # 迟到记录 + 两次重试，同幂等键
                        status, receipt = self.request(
                            "POST", "/v1/effectiveness/reply", body=payload,
                            key="http-load-late-key")
                        self.assertEqual(status, 200)
                        self.assertEqual(receipt["selected_queries"], 2)
                list(pool.map(one_read, range(4)))

        self.assertEqual(len(latencies), 48)
        p95 = sorted(latencies)[math.ceil(0.95 * 48) - 1]
        self.assertLessEqual(p95, 0.120, msg=f"HTTP p95 {p95*1000:.2f}ms")
        before = [r for r in reports if r["old"]["selected_queries"] == 1]
        after = [r for r in reports if r["old"]["selected_queries"] == 2]
        self.assertEqual(len(before), 24)
        self.assertEqual(len(after), 24)
        for report in reports:
            self.assertEqual(coherent_report(report), [])
        final_status, final = self.request("GET", "/v1/effectiveness")
        self.assertEqual(final_status, 200)
        self.assertEqual((final["old"]["selected_queries"], final["new"]["selected_queries"]),
                         (2, 1))
        self.assertEqual(final["decision"]["action"], "stop")

    def test_report_requires_authentication(self):
        client = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            client.request("GET", "/v1/comparison")
            response = client.getresponse()
            self.assertEqual(response.status, 401)
            response.read()
        finally:
            client.close()


class CliComparisonTests(CatalogCase):
    def run_cli(self, *args, input_json=None):
        return subprocess.run(
            [sys.executable, "-m", "app", "--db", str(self.database), *args],
            input=json.dumps(input_json) if input_json is not None else None,
            capture_output=True, text=True, timeout=15)

    def test_cli_compare_seed_reply_and_retry(self):
        result = self.run_cli("--role", "viewer", "--actor", "night-lead",
                              "compare", "--seed-handover")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["delta_text"], "0.000001")
        self.assertEqual(report["decision"]["action"], "trial")
        self.assertEqual(report["old"]["open_queries"], 1)

        payload = effectiveness.late_old_selection_payload()
        import tempfile
        from pathlib import Path
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         dir=str(self.database.parent)) as handle:
            json.dump(payload, handle)
            input_path = handle.name
        try:
            for _ in range(3):  # 送达一次 + 重试两次，复用同一幂等键
                result = self.run_cli("--role", "viewer", "--actor", "duty-desk",
                                      "effectiveness-reply", input_path,
                                      "--key", "cli-late-key")
                self.assertEqual(result.returncode, 0, result.stderr)
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt["selected_queries"], 2)
        finally:
            Path(input_path).unlink(missing_ok=True)

        result = self.run_cli("effectiveness")
        self.assertEqual(result.returncode, 0, result.stderr)
        final = json.loads(result.stdout)
        self.assertEqual((final["old"]["selected_queries"], final["new"]["selected_queries"]),
                         (2, 1))
        self.assertEqual(final["delta_text"], "-0.000977")
        self.assertEqual(final["decision"]["state"], "final")


class ObservabilityDeltaFixTests(CatalogCase):
    """现有 measurements 对照存在同样的“先舍入再相减”缺陷，验证已修复。"""

    def _bulk_impressions(self, db, generation, count):
        rows = [(f"imp-{generation}-{i}", "bulk-actor", generation,
                 json.dumps([f"guest-{generation}-{i}"])) for i in range(count)]
        db.executemany("INSERT INTO impressions(id,actor,generation,ids) VALUES (?,?,?,?)", rows)
        db.execute("INSERT INTO responses(impression,item,event) VALUES (?,?,?)",
                   (f"imp-{generation}-0", f"guest-{generation}-0", "selected"))

    def test_measurements_delta_uses_full_precision_rates(self):
        old_generation = self.seed()
        staged = self.edit("stage", {"policy": {**POLICY, "test_effectiveness_fix": True}},
                           "stage-effectiveness")
        new_generation = self.edit(
            "publish", {"revision": staged["revision"], "expected_generation": old_generation},
            "publish-effectiveness")["generation"]
        with self.catalog.store.transaction(write=True) as db:
            self._bulk_impressions(db, old_generation, 1023)
            self._bulk_impressions(db, new_generation, 1022)

        measured = self.catalog.measurements(PUBLISHER, new_generation)
        self.assertEqual(measured["nonempty_impressions"], 1022)
        self.assertEqual(measured["previous"]["nonempty_impressions"], 1023)
        self.assertEqual(measured["event_impression_rates"]["selected"], 0.000978)
        self.assertEqual(measured["delta"]["event_impression_rates"]["selected"], 1e-06)
        # 旧的错误口径（两个已舍入比率相减）仍保留在展示字段中以便对照。
        self.assertEqual(measured["delta"]["event_impression_rate_display"]["selected"], 0.0)
        self.assertEqual(observability._rate_delta(1, 1022, 1, 1023), 1e-06)
