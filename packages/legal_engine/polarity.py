"""주장 극성·조건절 읽기 — `packages.document_facts.polarity`로 옮겼다. 이 이름은 옛 import를 위한 다른 이름이다.

같은 모듈 객체를 가리키므로 어느 이름으로 들여와도 같은 것을 본다(한쪽 이름으로 바꿔 끼운 것이 다른 쪽에도 보인다).
새 코드는 `packages.document_facts.polarity`에서 들여온다.
"""
import sys

from packages.document_facts import polarity as _moved

sys.modules[__name__] = _moved
