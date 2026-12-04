# Phase 3 설계 메모: 오프라인 법령·사건번호 구조 불변식(방안 4) 및 `AIGEN` 이종 다중 구조 신호 교차 승격(방안 6)

- **작성**: `Agent: implementer` (2026-12-03)
- **대상 범위**: 방안 4(`citation_format.py`, `statute_ranges.py`, `verifier.py`, `statutory_exclusion.py`), 방안 6(`authorship.py`, `ai_document_detector.py`)

## 1. 방안 4 — 오프라인 법령·사건번호 구조 불변식 (`CIT-META` · `LAW-NX` · `OVR`)
- **`CIT-META` (`citation_format.py`)**:
  1. **법원 개원 연도 이전 사건번호/선고일 (`FMT.BEFORE_COURT_ESTABLISHED`)**: 헌법재판소/`헌*`(1988 미만), 특허법원/`허`(1998 미만), 행정법원/`구합·구단`(1998 미만), 서울회생법원(2017 미만), 일반 대한민국 법원 4자리 연도(1948 미만).
  2. **심급·전문법원–사건부호 비호환 (`FMT.COURT_CODE_MISMATCH`)**: `고등법원`에 1심 전용 부호(`가합·가단·가소·고합·고단·고정·고약·구합·구단·드합·드단·차·차전`) 금지; `지방법원`에 고등법원 전속 항소심 부호(`누`) 금지(지방법원 합의부 관할 `나·노·라·로·르`는 적법 유지); `행정법원`/`특허법원`에 형사·민사 부호 금지; 하급법원에 `전원합의체` 표기 금지(`FMT.EN_BANC_COURT_MISMATCH`).
  3. **재판종류(`명령`) 비호환 (`FMT.TRIAL_KIND_MISMATCH`)**: `차·차전·고약·고약전`에 `판결` 금지; 본안 판결 부호에 `명령` 결합 금지.
  4. **서면 말미 작성일 이후 미래 선고일 (`FMT.DECIDED_AFTER_DOCUMENT_DATE`)**: `reference_dates.document_date`(최초 날짜)가 아닌 서면 말미 서명·날인 직전 단독 작성일(`filing_date`)이 존재하고 공식 DB 미확인(`not confirmed`)일 때만 판정(`test_0290` 호환).
- **`LAW-NX` (`statute_ranges.py`, `verifier.py`)**:
  1. `STATUTE_MAX_ARTICLES`에 공인 기본법·주요 특례법(약관규제법 34, 하도급법 35, 공정거래법 130, 전자상거래법 45, 정보통신망법 76, 특정경제범죄법 14, 폭력행위처벌법 10, 성폭력처벌법 52, 교통사고처리특례법 6, 특가법 16, 신탁법 147, 어음법 87, 수표법 76, 가등기담보법 18, 집합건물법 66, 부동산실명법 15 등) 추가 (`시행령`/`시행규칙`은 `test_tk233` 준수로 제외).
  2. `verifier.py:1000`에서 `_clear_range_exceeded`일 때 `verdict.status = VerificationStatus.CONTRADICTED`로 격상하고, `resolver is None` / 네트워크 오류 시에도 결정론적 조문 상한 초과 검사를 생략하지 않음.
- **`OVR` (`statutory_exclusion.py`)**:
  - 편면적 강행규정(주택임대차보호법 제10조·상가건물임대차보호법 제15조·이자제한법 최고이자율 초과·약관규제법 면책조항 등 임차인/소비자/약자 불리 특약 효력 주장) 배제 규칙 추가.

## 2. 방안 6 — `AIGEN` 이종 다중 구조 신호 교차 승격
- `authorship.py:28` `GENERATOR_METADATA_RE`를 `ai_provenance.py` `AI_TOOL_RE` 수준(`gpt-3.5|gpt-4o|o1|o3|perplexity|wrtn|뤼튼|deepseek|grok|clova|hyperclova`)으로 동기화.
- `ai_document_detector.py`에서 구조적 신호를 5개 이종 군집(`G1 대화형틀`, `G2 출처/메타`, `G3 마크다운구조`, `G4 미완성플레이스홀더`, `G5 가공인용`)으로 분류하고, **`PURE_STYLE`(`CLICHE`, `ENGLISH_GLOSS`, `CHATBOT_SUMMARY`)만으로는 절대 승격하지 않으며**, **서로 다른 이종 군집 2개 이상(총 구조 범주 수 ≥ 2 필수, `test_tk234` Ctrl 2 및 `test_tk230`·`test_v4_ai_residue` 완전 호환)** 동시 출현 시 `AI_AUTHORSHIP_LIKELY`(`SUSPICIOUS`, `advisory_only=False`)로 교차 승격한다.
