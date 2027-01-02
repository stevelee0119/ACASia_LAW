"""문서 속 지시문 구간을 뺀 글 — `packages.document_engine.sanitized_input`으로 옮겼다. 이 이름은 옛 import를 위한 다른 이름이다.

같은 모듈 객체를 가리키므로 어느 이름으로 들여와도 같은 것을 본다.
새 코드는 `packages.document_engine.sanitized_input`에서 들여온다.
"""
import sys

from packages.document_engine import sanitized_input as _moved

sys.modules[__name__] = _moved
