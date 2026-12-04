# Phase 2 설계 메모: 관형절/지시어 연결·`EVI-LOGIC`/`EVI-OVR`(방안 3) · OCR 문맥 정규화(방안 5) · `TK-256` 원용 반박 귀속

- **작성**: `Agent: implementer` (2026-12-03)
- **대상 범위**: 방안 3(`date_verifier`, `fact_triples`, `evidence_consistency`, `clause_normalizer`), 방안 5(`ocr.py`, `reading_text.py`, `citation_extractor.py`, `provision_form.py`, `date_verifier.py`), TK-256(#476: `verifier.py`, `source_review.py`, `argument_validity_verifier.py`)

## 1. 방안 3 — 관형절·지시어 사건 연결 및 `EVI-LOGIC`·`EVI-OVR` 일반화
- **관형절·인과 역전**: `date_verifier.py` `CLAUSE_DELIMITER_RE`에 피동 관형형(`체결된|약정된|작성된|발송된|통지된|송달된|부과된|발령된|접수된|개최된`)을 추가하고, `EVENT_ORDER_RULES["체결"]`에 `"신청"`(청구·소제기)을 추가하며 `_CAUSAL_NP_WITH_DATE_RE`에 `에 기하여|에 터잡아|에 의거하여|에 기초하여|을 전제로` 및 괄호 약칭 허용을 반영한다.
- **문단 간 지시어 연결**: `fact_triples.py`에서 괄호 약칭 정의(`매매계약(이하 '이 사건 계약')`)와 지시어(`이 사건 N`·`위 N`)를 `AUTHOR` 진술 한정으로 선행 사건에 바인딩하고 `_CAUSAL_PAIRS`에 `CONTRACT→PAY/DELIVER/SUBMIT`, `OCCUR→SUBMIT`, `DISPOSE→SUBMIT`를 추가한다(`OPPONENT` 전언 및 `HYPOTHETICAL` 가정절 배제).
- **`EVI-LOGIC`**: 일반 서면의 명백한 감각 차단(시각/청각 차단, 무음 CCTV 대화 직접 청취, 사후 도착/발생 전 퇴장 후 직접 목격, 의식불명 중 직접 행위)을 `STATEMENT_BEYOND_PERCEPTION`(`SUSPICIOUS`, `B`/`C`)으로 검출한다.
- **`EVI-OVR`**: `EVIDENCE_KIND_CATEGORIES`에 `내부품의`(품의서·기안문·지출결의서·내부보고서·업무일지)를 추가하고, `진술확인`·`내부품의`·`견적계획` 단독 원용에 대한 대외적 도달/송달 완료, 공적 처분/등기 완료, 금융거래 이체 완료 단정을 차단한다. 단, 기존 시험(`test_evidence_overreach.py` S1·S2)에 따라 자기 측 `일방통지`(내용증명·최고서)의 도달 서술은 오탐 방지를 위해 제외하며, `진단상태`/`진술확인`은 `C`등급 상한을 유지한다.

## 2. 방안 5 — OCR 유래 블록 한정 문맥 글리프 정규화
- `ocr.py`에 길이 불변 1:1 문맥 치환 함수 `normalize_ocr_legal_tokens()`를 신설한다(날짜·등록 사건부호 기반 사건번호·`제N조/항/호` 닫힌 틀만 치환, 일반 영문/식별자 불변).
- **`Block.text` 원문은 절대 덮어쓰지 않고**(`test_v5_ocr_dates.py` 불변식 보존), `source_layer == "ocr_layer"` 또는 `ocr_pages` 블록의 분석 뷰(`reading_text.py` `normalize_ocr_tokens=True`, `citation_extractor.py`, `provision_form.py`, `date_verifier.py`)에만 적용한다.

## 3. TK-256 (#476) — 원용 반박 문맥 `LEGAL_ARGUMENT_INVALID` 오탐 해소
- `verifier.py`에서 `quoted_text` 유무와 무관하게 `assess_reported_quote_attribution(citation.context)`를 기록하고, `source_review.py` `_compare_asserted_content` 및 `argument_validity_verifier.py`에서 `REPORTED_OPPONENT_QUOTE` 또는 `is_reported_opponent_quote`(`adopted_by_author=False`)인 경우 `LEGAL_ARGUMENT_INVALID` 확정(`HIGH`/`B`, `MEDIUM`/`C`) 발화를 차단해 참고/하향 처리한다(N2·N4 유지).

## 4. 시험 계획
- 규칙별 독립 합성 양성 3건+ 및 대조군 3건+ 단위 시험(`tests/unit/test_phase2_evi_ocr_tk256.py`), 기존 `test_tk240_quote_attribution.py`, `test_evidence_overreach.py`, `test_v5_ocr_dates.py`, `test_evi_incons_internal.py` 등 전체 회귀 0 및 `scorecard.py` 오탐 0 확인.
