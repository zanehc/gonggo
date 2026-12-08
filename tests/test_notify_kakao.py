# -*- coding: utf-8 -*-
"""notify_kakao.py 시험. 실제 카카오톡 대신 가짜 전송기를 쓴다.

    python3 -m unittest discover -s tests
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import notify_kakao as nk  # noqa: E402

NOON = dt.datetime(2026, 12, 8, 13, 0, tzinfo=nk.KST)


def item(iid, cat="zh", due="2026-12-20", title="중국어 강사 모집", org="나주OO초등학교", reg="2026-12-08"):
    return dict(id=iid, src="교육청", region="나주", title=title, subject="", org=org, reg=reg,
                due=due, url=f"https://www.jge.go.kr/jgemain/na/ntt/selectNttInfo.do?mi=2102&bbsId=1103&nttSn={iid}",
                cat=cat, lic=False)


class FakeKmsg:
    def __init__(self, fail_ready=False, fail_send=False):
        self.sent, self.fail_ready, self.fail_send = [], fail_ready, fail_send

    def ready(self):
        if self.fail_ready:
            raise RuntimeError("카카오톡 꺼짐")

    def send(self, message):
        if self.fail_send:
            raise subprocess.CalledProcessError(1, "kmsg", stderr="window not found")
        self.sent.append(message)


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.data = d / "data.js"
        self.cfg = nk.Config({"KAKAO_ROOM_NAME": "HC", "GONGGO_NOTIFY_STATE": str(d / "state.json")})

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, items):
        payload = dict(updated="2026-12-08 12:40", errors=[], items=items)
        self.data.write_text("window.DATA = " + json.dumps(payload, ensure_ascii=False) + ";\n", encoding="utf-8")

    def run_once(self, kmsg, now=NOON):
        return nk.run(self.cfg, str(self.data), kmsg, now=now)

    def state(self):
        return json.loads(self.cfg.state_path.read_text(encoding="utf-8"))

    def test_first_run_sets_baseline_without_sending(self):
        self.write([item("jge-1"), item("jge-2")])
        k = FakeKmsg()
        self.assertEqual(self.run_once(k), 0)
        self.assertEqual(k.sent, [])
        self.assertEqual(set(self.state()["seen"]), {"jge-1", "jge-2"})

    def test_sends_only_new_postings_once(self):
        self.write([item("jge-1")])
        self.run_once(FakeKmsg())
        self.write([item("jge-2", title="다문화 이중언어 강사 모집"), item("jge-1")])
        k = FakeKmsg()
        self.assertEqual(self.run_once(k), 0)
        self.assertEqual(len(k.sent), 1)
        msg = k.sent[0]
        self.assertIn("새 공고 1건", msg)
        self.assertIn("다문화 이중언어 강사 모집", msg)
        self.assertIn("나주OO초등학교", msg)
        self.assertIn("마감 12/20", msg)
        self.assertIn("www.jge.go.kr/jgemain/na/ntt/selectNttInfo.do?mi=2102&bbsId=1103&nttSn=jge-2", msg)
        self.assertIn("zanehc.github.io/gonggo/", msg)
        self.assertNotIn("jge-1", msg)
        k2 = FakeKmsg()
        self.run_once(k2)
        self.assertEqual(k2.sent, [])

    def test_no_new_postings_sends_nothing(self):
        self.write([item("jge-1")])
        self.run_once(FakeKmsg())
        k = FakeKmsg()
        self.assertEqual(self.run_once(k), 0)
        self.assertEqual(k.sent, [])

    def test_skips_other_category_and_expired(self):
        self.write([])
        self.run_once(FakeKmsg())
        self.write([item("city-1", cat="etc", title="청소근로자 채용"), item("jge-3", due="2026-12-01"),
                    item("jge-4", reg="2026-11-20", title="오래된 중국어 공고"),
                    item("fam-1", cat="after", due="", title="방과후 강사 모집", org="나주시가족센터")])
        k = FakeKmsg()
        self.run_once(k)
        self.assertEqual(len(k.sent), 1)
        self.assertIn("방과후 강사 모집", k.sent[0])
        self.assertIn("마감일 미기재", k.sent[0])
        self.assertNotIn("청소근로자", k.sent[0])
        self.assertNotIn("오래된", k.sent[0])
        self.assertEqual(set(self.state()["seen"]), {"city-1", "jge-3", "jge-4", "fam-1"})

    def test_kakao_not_ready_retries_next_time(self):
        self.write([])
        self.run_once(FakeKmsg())
        self.write([item("jge-5")])
        self.assertEqual(self.run_once(FakeKmsg(fail_ready=True)), 1)
        self.assertNotIn("jge-5", self.state()["seen"])
        k = FakeKmsg()
        self.run_once(k)
        self.assertEqual(len(k.sent), 1)

    def test_failed_send_is_not_repeated(self):
        self.write([])
        self.run_once(FakeKmsg())
        self.write([item("jge-6")])
        self.assertEqual(self.run_once(FakeKmsg(fail_send=True)), 1)
        k = FakeKmsg()
        self.run_once(k)
        self.assertEqual(k.sent, [])

    def test_interrupted_send_is_not_repeated(self):
        self.write([])
        self.run_once(FakeKmsg())
        st = self.state()
        st["attempting"] = ["jge-7"]
        self.cfg.state_path.write_text(json.dumps(st), encoding="utf-8")
        self.write([item("jge-7")])
        k = FakeKmsg()
        self.run_once(k)
        self.assertEqual(k.sent, [])

    def test_quiet_hours_defer(self):
        self.write([])
        self.run_once(FakeKmsg())
        self.write([item("jge-8")])
        k = FakeKmsg()
        self.run_once(k, now=NOON.replace(hour=23))
        self.assertEqual(k.sent, [])
        self.run_once(k)
        self.assertEqual(len(k.sent), 1)

    def test_many_postings_split_into_messages(self):
        self.write([])
        self.run_once(FakeKmsg())
        self.write([item(f"jge-{i}") for i in range(12)])
        k = FakeKmsg()
        self.run_once(k)
        self.assertEqual(len(k.sent), 3)
        self.assertIn("새 공고 12건 (1/3)", k.sent[0])

    def test_parse_quiet(self):
        self.assertTrue(nk.in_quiet((22, 7), 23))
        self.assertTrue(nk.in_quiet((22, 7), 3))
        self.assertFalse(nk.in_quiet((22, 7), 7))
        self.assertIsNone(nk.parse_quiet("off"))

    def test_blocked_room_refused(self):
        cfg = nk.Config({"KAKAO_ROOM_NAME": "테스트", "KMSG_BIN": "/bin/echo"})
        with self.assertRaises(RuntimeError):
            cfg.require_kakao()
        with self.assertRaises(RuntimeError):
            nk.Kmsg(cfg).send("x")              # kmsg 를 부르기 전에 막힌다
        with self.assertRaises(RuntimeError):
            nk.write_room(Path(self.tmp.name) / "x.env", "테스트")
        extra = nk.Config({"KAKAO_ROOM_NAME": "다른방", "KMSG_BIN": "/bin/echo", "GONGGO_BLOCKED_ROOMS": "다른방"})
        with self.assertRaises(RuntimeError):
            extra.require_kakao()
        nk.Config({"KAKAO_ROOM_NAME": "HC", "KMSG_BIN": "/bin/echo"}).require_kakao()

    def test_test_message_keeps_state(self):
        self.write([item("city-1", cat="etc"), item("fam-1", cat="after", due="", title="방과후 강사 모집")])
        msg = nk.test_message(self.cfg, nk.load_data(str(self.data)))
        self.assertIn("알림 시험", msg)
        self.assertIn("방과후 강사 모집", msg)
        self.assertNotIn("새 공고 1건", msg)
        self.assertFalse(self.cfg.state_path.exists())

    def test_env_file(self):
        env = Path(self.tmp.name) / "x.env"
        env.write_text("# 주석\nGONGGO_TEST_ROOM='친구 방'\n", encoding="utf-8")
        nk.load_env_file(env)
        self.assertEqual(os.environ.pop("GONGGO_TEST_ROOM"), "친구 방")


if __name__ == "__main__":
    unittest.main()
