"""문서 사실 묶음 — 규칙들이 함께 읽는 문서 읽기 부품을 두는 층.

층의 자리(docs/architecture/REFACTORING_PLAN.md 3.1): `common`·`document_engine`·`korean_nlp` 위,
규칙 패키지(`claim_engine`·`legal_engine`) 아래. 규칙 패키지끼리 서로를 부르던 까닭이 이 부품들이었다.

여기에는 지적을 내지 않는 읽기 부품만 둔다. 규칙(지적을 만드는 코드)을 부르지 않는다.
"""
