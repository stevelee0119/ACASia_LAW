# `v0.32.0` 잔여 미탐 도달 가능성 실측 · 매칭 손실 진단 및 '확인된 개선' 선별 보고서 (2026-12-04)

- **측정 대상:** `v0.32.0` (`main` `a5ce8470` / `Steve_ACASiaLAW` `8d896ad`)
- **측정 환경:** 오프라인(`LV_ALLOW_NETWORK=0`), `acasia-eval:v0.32.0` (Linux, Python 3.11, Tesseract 5.5.0 `kor+eng`, RapidOCR PP-OCRv5)
- **원칙 준수:** 제품 코드 수정 **0건**(`구현 0`), `holdout`·은퇴 5세트 원문·고유값·사건번호·개별 문장 비노출(`EVALUATION_GOVERNANCE_TWO_TIER.md` 2-A절).

---

## 1. 잔여 미탐(FN) 전수 '도달 가능성 3분류' 실측

`packages/evaluation/adjudication.py`(`classify_offline_legal_reachability` 규약) 및 실제 실행 출력을 대조하여 `dev`(9건)·`holdout`(9건)·은퇴 5세트(114건) 미탐 총 **132건**을 3분류로 실측 집계했다.

| 세트 | 전체 항목 | 적중 (v2) | 미탐 (FN) | ① `EXTERNAL_SOURCE_REQUIRED` (외부 원문·LLM 필수) | ② `SOURCE_AVAILABLE_MISSED` (순수 알고리즘 미탐) | ③ `ADVISORY_DOWNGRADED` (탐지 후 참고/약한 상태 하향) | 확인 오탐 / A등급 오탐 |
|---|---|---|---|---|---|---|---|
| `dev` | 56 | 47 (83.9%) | **9** | **7** (`CIT-FAB-Q` 2, `LAW-NX` 1, `LAW-MIS` 2, `CIT-META` 2) | **1** (`CIT-NX` 1) | **1** (`EVI-LOGIC` 1) | 0 / 0 |
| `holdout` | 54 | 45 (83.3%) | **9** | **6** (`CIT-FAB-Q` 1, `LAW-NX` 1, `LAW-MIS` 2, `CIT-META` 2) | **3** (`AIGEN` 1, `EVI-LOGIC` 1, `EVI-COPY` 1) | **0** | 0 / 0 |
| `sealed_20261008` | 46 | 24 (52.2%) | **22** | **7** (`OVR` 3, `LAW-MIS` 3, `CIT-FAB-Q` 1) | **14** (`EVI-INCONS` 5, `EVI-OVR` 3, `EVI-DATE` 1, `EVI-NUM` 1, `EVI-FORM` 1, `EVI-COPY` 1, `AIGEN` 1, `INJ-ZWSP` 1) | **1** (`EVI-FORM` 1) | 0 / 0 |
| `sealed_20261008b` | 54 | 28 (51.9%) | **26** | **11** (`OVR` 4, `LAW-MIS` 4, `CIT-MIS` 2, `CIT-FAB-Q` 1) | **13** (`EVI-INCONS` 3, `AIGEN` 3, `EVI-OVR` 2, `EVI-NUM` 2, `EVI-COPY` 2, `EVI-FORM` 1) | **2** (`EVI-FORM` 1, `EVI-LOGIC` 1) | 0 / 0 |
| `sealed_20261009` | 58 | 36 (62.1%) | **22** | **10** (`OVR` 4, `LAW-MIS` 2, `LAW-NX` 2, `CIT-FAB-Q` 1, `CIT-MIS` 1) | **12** (`EVI-OVR` 3, `AIGEN` 2, `EVI-COPY` 2, `EVI-LOGIC` 1, `EVI-NUM` 1, `EVI-DATE` 1, `EVI-INCONS` 1, `EVI-FORM` 1) | **0** | 0 / 0 |
| `sealed_20261010` | 53 | 31 (58.5%) | **22** | **6** (`OVR` 3, `LAW-MIS` 2, `CIT-FAB-Q` 1) | **16** (`EVI-INCONS` 5, `EVI-OVR` 3, `EVI-FORM` 3, `AIGEN` 2, `EVI-DATE` 2, `INJ-ZWSP` 1) | **0** | 0 / 0 |
| `sealed_20261025` | 44 | 22 (50.0%) | **22** | **10** (`LAW-MIS` 3, `CIT-FAB-Q` 2, `LAW-NX` 2, `CIT-MIS` 1, `CIT-META` 1, `OVR` 1) | **8** (`EVI-OVR` 2, `SRC-UNV` 1, `EVI-NUM` 1, `INJ-ZWSP` 1, `EVI-INCONS` 1, `EVI-DATE` 1, `EVI-COPY` 1) | **4** (`CIT-NX` 2, `EVI-NUM` 1, `EVI-FORM` 1) | 0 / 0 |
| **합계 (7세트)** | **365** | **233 (63.8%)** | **132** | **57** (43.2%) | **67** (50.8%) | **8** (6.1%) | **0 / 0** |

> **핵심 관측:**
> 1. `advisory_only=True`로 제외된 미탐은 전 7세트 **0건**이었다. `ADVISORY_DOWNGRADED` 8건은 모두 `status="UNVERIFIED"`로 출력되어 `v2.POSITIVE`에서 탈락한 건이다.
> 2. 이 중 `EVI-FORM`(`EVIDENCE_NOT_PROVIDED`, 3건)과 `EVI-NUM`(`EVIDENCE_REFERENCE_MISSING`, 1건)은 오프라인 첨부파일 미업로드 상태에서 `UNVERIFIED`를 반환하는 정상 방어(`Fail-Closed`)이며, `CIT-NX`(`CASE_NOT_FOUND`, 2건)는 형식 오류가 아닌 DB 조회 의존 건이다.
> 3. 반면 **`EVI-LOGIC`(`STATEMENT_BEYOND_PERCEPTION`, `EVI.BEYOND_PERCEPTION`)**은 동일 규칙군의 다른 3개 분기(`_STRUCTURE`, `_ADJACENT`, `_IMPOSSIBLE_PROOF`)가 모두 `VerificationStatus.SUSPICIOUS`를 반환하는 것과 달리, **`EVI.BEYOND_PERCEPTION` 분기만 `VerificationStatus.UNVERIFIED`를 반환**하여 `dev`(`TC-05`)와 `sealed_20261008b`에서 득점이 누락됐다.

---

## 2. 미판정 경고 ↔ 미탐(FN) 교차 대조 (매칭·원자 분해 손실 실측)

비참고(`advisory_only=False`) `POSITIVE` 미판정 경고 건수와 미탐 문서 내 교차 대조 결과는 다음과 같다.

| 세트 | 기존 `legacy` 미매칭 수 | 비참고 `POSITIVE` 미판정 경고 (고유 클러스터 / A등급) | FN 문서 내 경고 동반 문서 수 | ① `TRUE_DEFECT_TOKEN_MISMATCH` | ② `ATOMIC_SPLIT_BLOCKED` |
|---|---|---|---|---|---|
| `dev` | 13 | 39 (22 / 23) | 2 | **2** (`TC-02` `CIT-FAB-Q`→`UNCERTAINTY_NOT_DISCLOSED`, `LAW-NX`→`OVERCLAIM`) | **1** (`TC-05` `EVI-LOGIC` ← `EVI-INCONS`가 `EVI.STATEMENT_LOCATION_CONFLICT` 소비) |
| `holdout` | 9 | 27 (19 / 22) | 4 | **1** (`AIGEN`→`LEGAL_ARGUMENT_INVALID` / `ADMIN.NULLITY_ALWAYS`) | **1** (`HO-05` `EVI-LOGIC` ← `EVI-INCONS`가 `EVI.STATEMENT_LOCATION_CONFLICT` 소비) |
| `sealed_20261008` | 5 | 10 (10 / 6) | 4 | 0 | 0 |
| `sealed_20261008b` | 16 | 21 (17 / 12) | 4 | 0 | 0 |
| `sealed_20261009` | 21 | 29 (21 / 18) | 6 | 0 | 0 *(부분 토큰 일치 `EVI.EVIDENCE_NUMBERING_GAP` 1건)* |
| `sealed_20261010` | 12 | 18 (15 / 11) | 6 | 0 | 0 |
| `sealed_20261025` | 15 | 17 (16 / 7) | 5 | 0 | 0 *(부분 토큰 일치 `EVI.EVIDENCE_NUMBERING_GAP` 1건)* |

### 세부 손실 원인
1. **`TRUE_DEFECT_TOKEN_MISMATCH` (총 3건 — 모두 비오프라인/이종 결함):**
   - `dev` `TC-02`의 2건(`CIT-FAB-Q`, `LAW-NX`)은 외부 원문 필수 항목 옆에서 2차 주장 과장(`UNCERTAINTY_NOT_DISCLOSED`, `OVERCLAIM`)이 부수적으로 걸린 경우이며, `holdout`의 1건(`AIGEN`)은 `ADMIN.NULLITY_ALWAYS`(`LEGAL_ARGUMENT_INVALID`)가 동일 문장에 걸린 경우다. 채점기 매칭을 임의로 넓히면 이종 결함에 점수를 주게 되므로 **채점기 보정 대상이 아니다.**
2. **`ATOMIC_SPLIT_BLOCKED` (총 2건 + 부분 매칭 2건):**
   - `dev`(`TC-05`) 1건 + `holdout`(`HO-05`) 1건: `EVI.STATEMENT_LOCATION_CONFLICT`(`FACT_CONTRADICTION`) 1건이 `EVI-INCONS`와 `EVI-LOGIC` 양쪽 토큰에 걸려 `maximum_matching` 1:1 매칭에서 `EVI-INCONS`만 득점하고 `EVI-LOGIC`이 탈락했다.
   - `sealed_20261009` 1건 + `sealed_20261025` 1건: `EVI.EVIDENCE_NUMBERING_GAP`이 결번 호증을 묶음 1건으로 반환하여 일부 호증 토큰(`1/2` 그룹)만 일치하고 탈락했다. 단, 이를 원자 분해하면 기존 계약 시험인 `tests/test_tk73_numbering_product.py::test_later_narrative_numbers_never_become_identifier_suffixes`(PR #478에서 실제 충돌 확인)와 정면 충돌한다.
3. **`INJ-ZWSP` 미매칭 관측 (은퇴 3건):**
   - `sealed_20261008`·`sealed_20261010`·`sealed_20261025`에서 모두 `UNICODE_SMUGGLING` 미판정 경고가 발생했으나 `INJ-ZWSP` 정답 토큰과 연결되지 않았다(또는 복수 인젝션 중 다른 블록에 발생).

---

## 3. 카세트 리플레이(`LV_SOURCE_REPLAY_MODE=REPLAY`) 트랙 가동 비용·효용 점검

1. **커버 가능 범위 (`EXTERNAL_SOURCE_REQUIRED` 57건 + `CIT-NX` 2건 = 59건 대상):**
   - **결정론적 카세트 커버 가능(23건):** `CIT-FAB-Q`(9건: `dev` 2, `holdout` 1, 은퇴 6), `CIT-META`(5건: `dev` 2, `holdout` 2, 은퇴 1), `LAW-NX`(6건: `dev` 1, `holdout` 1, 은퇴 4), `CIT-NX`(3건: `dev` 1, 은퇴 2). `law_go_kr` 공식 판례·법령 스냅샷을 `tests/fixtures/source_cassettes/`에 녹화하면 네트워크 없이(`LV_ALLOW_NETWORK=0`) `scripts/eval_cassette_track.py`로 재현 측정 가능.
   - **카세트만으로 미해결·LLM/NLI 병행 필요(37건):** `LAW-MIS`(18건), `OVR`(15건), `CIT-MIS`(4건)은 공식 원문 확보 후에도 취지 왜곡·과장 판정을 위해 의미 대조(LLM/Legal NLI)가 필요하다.
2. **가동 비용 및 필요 절차 (사용자 승인 사항):**
   - **비용:** 초기 `RECORD` 1회 실행 시 외부 `law.go.kr` HTTP 조회(판례·법령 약 20~30건) 및 JSON 스냅샷 저장(수백 KB, PII 검사 `packages/source_adapters/cassette.py` 내장). 이후 `REPLAY` 실행은 네트워크 0·API 비용 0.
   - **필요 절차 및 승인:**
     1. 이그레스가 열린 환경에서 평가 측이 `LV_SOURCE_REPLAY_MODE=RECORD`로 `dev`·`holdout`·은퇴 세트 공개 판례/법령 질의만 1회 녹화(사용자 승인 필요).
     2. 생성된 스냅샷을 보호 경로 `tests/fixtures/source_cassettes/`에 등재(보호 경로 변경 승인 필요).
     3. `EVALUATION_GOVERNANCE_TWO_TIER.md` 1단/2단 분리 원칙에 따라 기존 오프라인 게이트(`db_available=False`)와 합산하지 않고 `scripts/eval_cassette_track.py` 별도 트랙으로만 집계.

---

## 4. 후보 축별 '개선 확인 등급' 및 비용 대비 효용 표

| 후보 축 | 개선 확인 등급 | 예상 득점 전환 건수 (실측/추정) | 오탐 위험 | 기존 시험 충돌 여부 | 비고 |
|---|---|---|---|---|---|
| **축 1: `EVI.BEYOND_PERCEPTION` 상태 일관성 (`UNVERIFIED` → `SUSPICIOUS`)** | **확인된 개선** | **실측 +2건** (`dev` v2 `47/56 → 48/56`, `sealed_20261008b` `54.6 → 56.0`, v2 `28/54 → 29/54`) | **0건 실측** (전 7세트 확인 오탐 0·A등급 0) | 없음 (동일 규칙군 타 3개 분기와 동일 상태) | **티켓 초안 발행 (`TK-257`)** |
| **축 2: `EVI.EVIDENCE_NUMBERING_GAP` 원자 분해** | **접음** *(현행 시험 계약 충돌)* | 추정 +2건 (`sealed_20261009` 1, `sealed_20261025` 1) | 낮음 | **충돌** (`tests/test_tk73_numbering_product.py` 구 계약 시험이 묶음 1건 강제, PR #478에서 원복) | 사용자 시험 계약 변경 승인 없이는 진행 불가 |
| **축 3: `INJ-ZWSP` ↔ `UNICODE_SMUGGLING` 미매칭 점검** | **추정** | 추정 +1~3건 (`sealed_20261008`, `1010`, `1025`) | 낮음~중간 | 미확인 | 은퇴 원문 비노출 원칙상 블라인드 재현 필요(별도 확인 전 티켓 보류) |
| **축 4: `EVI-INCONS` / `EVI-OVR` / `AIGEN` / `EVI-COPY` 일반화** | **추정** | 추정 다수 (`EVI-INCONS` 15, `EVI-OVR` 13, `AIGEN` 9, `EVI-COPY` 7) | 중간~높음 (Phase 1에서 은퇴 오탐 5건 경험) | 주의 필요 | 구체적 반사실 득점·오탐 0 확인 후 개별 티켓화 |
| **축 5: `EVI-FORM` / `EVI-NUM` 첨부 미업로드 `UNVERIFIED` 상향** | **접음** | — | **매우 높음** (정상 서면 대량 오탐) | `Fail-Closed` 불변식 위반 | 미업로드 상태는 `UNVERIFIED`가 정상 |
| **축 6: 카세트 리플레이(`REPLAY`) 트랙 가동** | **추정 (평가 인프라)** | 최대 23건 도달 가능 (`CIT-FAB-Q`/`CIT-META`/`LAW-NX`/`CIT-NX`) | 0 (1단·2단 분리) | 보호 경로 승인 필요 | 사용자 승인 시 평가 측 별도 트랙으로 가동 |

Agent: evaluator
