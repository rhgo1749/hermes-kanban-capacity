"""집계 워터마크 — "여기까지 이미 집계했다"는 눈금의 단일 소유자.

세 어댑터(슬래시 커맨드, 툴 핸들러, 대시보드 라우터)가 이 표면을 통과한다. 예전에는
같은 파일을 두 읽기가 서로 다른 규율로 해석했고 — 한쪽은 `isinstance(since, int)`라
JSON `true`를 에폭 1로 통과시켰고 다른 쪽은 부울을 명시적으로 배제했다 — 그리고
"전체 퍼지만 리셋" 규칙이 세 호출부에 갈라져 있었다. 경로는 여기서만 조립하고,
검증 규율은 여기서만 정하며, 리셋 판정은 여기서만 판단한다.

도메인 용어는 GLOSSARY.md의 "워터마크(집계 기준선)"를 따른다. 저장 키 문자열은
폐기된 플러그인 ID에서 물려받은 데이터 정체성이며(2026-11-29 단일 플러그인 병합),
이름이 아니라 값이다 — 호출부가 경로를 알 필요가 없게 하는 것이 목적이다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

_BASELINE_PARTS = ("plugin-data", "kanban-usage")
_BASELINE_NAME = "usage-baseline.json"


def _baseline_file(home: Path) -> Path:
    """워터마크 파일 경로 — 이 리포에서 이 문자열을 조립하는 유일한 지점."""
    return home.joinpath(*_BASELINE_PARTS, _BASELINE_NAME)


def read(home: Path) -> dict[str, Any]:
    """{"since", "set_at"}을 돌려준다.

    파일이 없거나, 읽기/파싱이 실패하거나, `since`가 양의 정수가 아니면
    since=None(전체 이력)이다. 조용한 부분 추정은 금지 — 대시보드의 "미관측은
    0이 아니다" 불변식과 같은 축이고, 손상된 값을 반으로 잘라 읽으면 남은
    집계가 가려진다.

    검증은 `type(since) is int`다: 부울은 정수의 서브클래스라 isinstance가
    통과시키고(True > 0도 참), 그러면 워터마크가 에폭 1초로 새어 들어온다. 같은
    규율을 리포의 토큰 버킷 가격 경로(`_exact_tokens`)가 이미 주석으로 선언하고
    있다 — 여기서도 같은 문법을 쓴다.
    """
    path = _baseline_file(home)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"since": None, "set_at": None}
    if not isinstance(data, dict):
        return {"since": None, "set_at": None}
    since = data.get("since")
    set_at = data.get("set_at")
    return {
        "since": since if type(since) is int and since > 0 else None,
        "set_at": set_at if isinstance(set_at, str) else None,
    }


def store(home: Path, since: int) -> None:
    """워터마크를 `since`(에폭 초)로 옮긴다.

    **전체 퍼지만** 호출한다 — 부분 퍼지는 글로벌 창을 움직여 살아남은 보드/프로필을
    리포트에서 가려버린다. 정수가 아니면 거부한다(조용한 변환은 망가진 값을 파일에
    박는다). 읽기와 같은 규율: `type(x) is int`.
    """
    if type(since) is not int or since <= 0:
        raise ValueError("watermark must be a positive epoch second (int)")
    path = _baseline_file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"since": since, "set_at": datetime.now().isoformat(timespec="seconds")}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def should_reset(scope: Mapping[str, Any], result: Mapping[str, Any]) -> bool:
    """전체 퍼지 리셋 여부를 순수하게 판정한다 — 저장은 호출부가 명시적으로 한다.

    조건식은 여기 한 곳이다(예전엔 세 호출부에 복제돼 있었다): 스코프 네 값이 모두
    비어 있고(= 전체) 커밋 결과에 errors가 없을 때만 True. 실패한 커밋은 리셋하면
    안 된다 — 살아남은 task_runs가 새 하한 아래로 내려가 리포트에서 사라진다. 부분
    퍼지(스코프 중 하나라도 있음)도 PRESERVE한다.

    인자는 dict 두 개로 고정한다: 호출부는 자기 스코프를 {"board", "profile",
    "since", "until"}로 조립해 넘긴다 — 세 어댑터가 각자 다른 형태로 부르던 것을
    한 표면으로 모은 것이라, 판정이 무엇을 받았는지가 테스트 가능한 계약이 된다.
    """
    return (
        scope.get("board") is None
        and scope.get("profile") is None
        and scope.get("since") is None
        and scope.get("until") is None
        and not result.get("errors")
    )
