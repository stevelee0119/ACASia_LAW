"""장소 진술 — 머무름 술어, 한정 표지, 장소 진술 자료.

`claim_engine.internal_inconsistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Tuple

# 머무름 술어 정규식 (조건 3: 어간 및 활용형 포괄)
_STAY_PREDICATE_RE = re.compile(
    r"(?:"
    r"있(?:었[고으며다]?|고|으며|으나|다|는)?|"
    r"머물(?:렀[고으며다]?|러|며|고|다|는)?|"
    r"체류(?:하[여였고며면자나다]?|한|하는)?|"
    r"근무(?:하[여였고며면자나다]?|한|하는)?|"
    r"거주(?:하[여였고며면자나다]?|한|하는)?|"
    r"상주(?:하[여였고며면자나다]?|한|하는)?|"
    r"체재(?:하[여였고며면자나다]?|한|하는)?|"
    r"투숙(?:하[여였고며면자나다]?|한|하는)?"
    r")"
)

# 장소 한정 표지
_EXCLUSIVE_LIMITER_RE = re.compile(r"(?:오직|단독으로|오로지|에만|만\s*(?:있|머물|체류|근무|상주)|내내|줄곧|하루\s*종일)")


@dataclass
class _LocationStatement:
    subject: str
    time_window: Tuple[int, int, int]
    location: str
    is_exclusive: bool
    sentence: str
    page: int
