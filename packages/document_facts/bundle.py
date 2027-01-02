"""묶음에 공통인 글 — 한 사건 묶음의 여러 문서에 두루 나오는 문장.

같은 문장이 두 문서에 있으면 한쪽이 다른 쪽을 옮겼다고 볼 단서가 된다. 그러나 그 문장이 묶음의 여러 문서에 두루
있으면(양식 글·머리말·맺음말·묶음 공통 안내문) 특정한 두 문서 사이의 흔적이 아니다.

'목소리'는 글쓴 쪽이다. 같은 쪽이 쓴 문서들(대리인의 소장·준비서면·증거설명서, 진술·확인 문서들)은 하나로 센다.
대리인이 진술서 여러 통을 같은 문장으로 써 준 경우가 '두루 나오는 글'로 빠지지 않게 하려는 것이다.
그 밖의 문서는 저마다 한 목소리다.
"""
from __future__ import annotations

from typing import Callable, Iterable

# 진술 쪽·대리인 쪽·바탕이 된 문서 하나까지(셋)는 옮겨 쓴 관계가 성립하는 자리다. 넷부터 두루 나오는 글로 본다.
COMMON_VOICES = 4


def voices_holding(holders: Iterable[str], voice_of: Callable[[str], str]) -> int:
    """그 문장이 나오는 문서들의 목소리 수."""
    return len({voice_of(document_id) for document_id in holders})


def common_to_bundle(holders: Iterable[str], voice_of: Callable[[str], str]) -> bool:
    """그 문장이 묶음에 두루 나오는 글인가."""
    return voices_holding(holders, voice_of) >= COMMON_VOICES
