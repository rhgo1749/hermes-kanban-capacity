"""집계 워터마크의 인터페이스 계약 — watermark.py가 단일 소유자다.

세 어댑터(슬래시 커맨드/툴/대시보드 라우터)가 통과하는 표면만 여기서 단정한다:
읽기 규율(손상이나 비정수면 전체 이력), 쓰기 거부(조용한 변환 금지), 그리고
전체-퍼지 리셋 판정의 순수성. 조건식·경로·검증 규율이 한 곳에 모인 것이 이 계약의
전제이며, 저장 위치(단일 플러그인 데이터 채널)는 엔진 경계 테스트가 Pin한다.

로드 관례는 다른 테스트 파일과 동일하다: conftest가 루트를 평범한 수집 디렉터리로
유지하므로 형제 모듈은 경로로 explicit ROAD한다(공식 로더의 import 방식과 같은 길).
"""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, REPO / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


watermark = _load("capacity_watermark_test", "watermark.py")

FULL_SCOPE = {"board": None, "profile": None, "since": None, "until": None}


class ReadContractTests(unittest.TestCase):
    """읽기 규율: 손상·없음·비정수는 전부 전체 이력(None)이다 — 부분 추정은 금지."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_raw(self, text: str) -> None:
        target = watermark._baseline_file(self.home)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def test_absent_file_reads_full_history(self):
        self.assertEqual(watermark.read(self.home), {"since": None, "set_at": None})

    def test_malformed_json_reads_absent_not_partial_guess(self):
        self._write_raw("{corrupt")
        self.assertIsNone(watermark.read(self.home)["since"])

    def test_non_object_document_reads_absent(self):
        self._write_raw("[1, 2]")
        self.assertEqual(watermark.read(self.home), {"since": None, "set_at": None})

    def test_numeric_string_is_not_a_watermark(self):
        # 와이어 포맷은 정수다 — 문자열 숫자를 받아들면 규율이 사라진다.
        self._write_raw(json.dumps({"since": "1765000000", "set_at": "2026-12-12T00:00:00"}))
        self.assertIsNone(watermark.read(self.home)["since"])

    def test_boolean_watermark_never_becomes_epoch_one(self):
        # 회귀 Pin: isinstance(since, int)는 부울을 통과시키고 True > 0도 참이라서
        # 워터마크가 에폭 1초(1970년)로 새어 들어왔다. type(x) is int가 이 구멍을
        # 구조적으로 막는다 — 리포의 토큰 버킷 가격 규율과 같은 문법.
        self._write_raw('{"since": true, "set_at": "2026-12-12T00:00:00"}')
        read = watermark.read(self.home)
        self.assertIsNone(read["since"])
        self.assertEqual(read["set_at"], "2026-12-12T00:00:00")

    def test_positive_epoch_round_trips(self):
        watermark.store(self.home, 1765000000)
        read = watermark.read(self.home)
        self.assertEqual(read["since"], 1765000000)
        self.assertIsInstance(read["set_at"], str)


class WriteContractTests(unittest.TestCase):
    """쓰기 규율: 양의 정수만 받고, 전부는 전체 퍼지만이 호출한다."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_store_creates_the_parent_channel(self):
        watermark.store(self.home, 42)
        target = watermark._baseline_file(self.home)
        self.assertTrue(target.is_file())
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["since"], 42)

    def test_non_positive_and_non_integer_are_refused_not_coerced(self):
        # 조용한 변환은 망가진 값을 파일에 박는다 — 부울도 정수로 취급되지 않는다.
        for bad in (True, False, "1765000000", 0, -5, None, 1.5):
            with self.assertRaises(ValueError, msg=f"store({bad!r}) must be refused"):
                watermark.store(self.home, bad)
        self.assertFalse(watermark._baseline_file(self.home).exists())


class ResetVerdictTests(unittest.TestCase):
    """판정 규율: 스코프가 비고 커밋에 errors가 없을 때만 True — 저장은 호출부가 한다."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_full_scope_without_errors_resets(self):
        self.assertTrue(watermark.should_reset(FULL_SCOPE, {"errors": []}))
        self.assertTrue(watermark.should_reset(FULL_SCOPE, {}))

    def test_any_scope_preserves_the_watermark(self):
        # 부분 퍼지가 글로벌 창을 움직이면 살아남은 보드/프로필이 리포트에서 가려진다.
        for key in ("board", "profile", "since", "until"):
            scope = {**FULL_SCOPE, key: "something"}
            self.assertFalse(watermark.should_reset(scope, {"errors": []}), key)

    def test_failed_commit_preserves_the_watermark(self):
        # 살아남은 task_runs가 새 하한 아래로 내려가 리포트에서 사라진다.
        scope = {**FULL_SCOPE, "board": None}
        self.assertFalse(watermark.should_reset(FULL_SCOPE, {"errors": ["b1: boom"]}))

    def test_verdict_is_pure_and_writes_nothing(self):
        watermark.should_reset(FULL_SCOPE, {"errors": []})
        self.assertFalse(watermark._baseline_file(self.home).exists())


if __name__ == "__main__":
    unittest.main()
