# [설계 메모] TK-257: 지각 범위 초과 단정(`EVI.BEYOND_PERCEPTION`) 판정 상태 일관성 및 유보·전언 가드 보완

- **작성일**: 2026-12-04
- **작성자**: `Agent: implementer`
- **관련 티켓**: `TK-257` (`P1`, `EVI-LOGIC` / `STATEMENT_BEYOND_PERCEPTION`)

## 1. 배경 및 문제 현상
`packages/claim_engine/evidence_consistency.py`의 `check_statements()`가 생성하는 `FindingType.STATEMENT_BEYOND_PERCEPTION`(`EVI-LOGIC`) 규칙군 4개 분기 중:
- `EVI.BEYOND_PERCEPTION_STRUCTURE`
- `EVI.BEYOND_PERCEPTION_ADJACENT`
- `EVI.BEYOND_PERCEPTION_IMPOSSIBLE_PROOF`
위 3개 분기는 모두 `VerificationStatus.SUSPICIOUS`(`EvidenceGrade.C`, `Severity.MEDIUM`)를 반환하는 반면, 동일 문장 내 지각 불능·부재 전제와 확실성·지각 단정이 공존하는 기본 분기(`EVI.BEYOND_PERCEPTION`)만 `VerificationStatus.UNVERIFIED`를 반환하여 일관성이 깨져 있고 `v2` 확정·의심 결함 집계에서 누락되고 있다.

## 2. 일반화 설계 및 `Fail-Closed` 방어 가드
1. **상태 일원화 (`UNVERIFIED` → `SUSPICIOUS`):**
   - `EVI.BEYOND_PERCEPTION` 분기의 판정 상태를 동일 규칙군 타 분기와 동일하게 `VerificationStatus.SUSPICIOUS`(`EvidenceGrade.C`, `Severity.MEDIUM`, `human_review=True`)로 일원화한다.
2. **정당한 유보·부정 서술 배제 (`Fail-Closed` 유지):**
   - 동일 문장 앞절에 지각 불능 표현(`보지 못하였으므로`, `현장에 없었기에` 등)이 있더라도, 뒷절의 확실성·지각 어휘가 부정되거나 유보 어미와 결합된 경우(`확실하다고 단정할 수 없다`, `분명하지 않다`, `틀림없다고 볼 수 없다`, `목격하였다고 인정하기 어렵다`, 문미 `단정/특정/판단/확인/확정/인정할 수 없다`)에는 단정 진술이 아니므로 경고를 생성하지 않는다.
   - 이때 한국어 일반 용언(`부정할 수 없다`, `면할 수 없다`)을 유보로 오판하지 않도록 유보 어간을 명시하거나 인용 조사(`다고/라고`) 결합 시에만 `볼/할/말할 수 없다`를 매칭한다.
3. **상대방 주장 전언·탄핵 문맥 배제:**
   - 공용 `_detect_author_party()` 및 `_is_opponent_claim()`(작성 당사자 주어는 보존하고 상대 당사자 주어+주장/진술/항변 술어 및 `다고 주장하나/진술하지만`, `주장에 따르면/의하면` 전언 구문만 배제)을 연결하여, 상대방 진술의 지각 모순을 지적·반박하는 서면 문장을 작성자의 결함으로 오탐하지 않도록 방어한다.

## 3. 시험 및 회귀 점검 계획
- **신규 일반화 단위 시험 (`tests/unit/test_tk257_beyond_perception_status.py`):**
  - 양성 4건(시각·청각 제한+확실성 단정, 부재 전제+확실성 단정, 미목격 전제+확정 단정, 작성 당사자 3인칭 자기 주장 문맥) → `STATEMENT_BEYOND_PERCEPTION` 및 `VerificationStatus.SUSPICIOUS` 검증.
  - 대조군 4건(정당한 유보 `단정할 수 없다`, 확실성 직접 부정 `분명하지 않다`, 상대방 전언 반박 `주장하나`, 상대방 전언 인용 `주장에 따르면`) → 오탐 `0건` 검증.
- **기존 단위 시험 동기화:**
  - 구 `UNVERIFIED` 상태를 고정 검사하던 `tests/test_tk76_perception_structure.py`(2건) 및 `tests/unit/test_tk221_offline_detection.py`(1건)의 상태 기대값을 `SUSPICIOUS`로 갱신한다(함수명·`assert` 수 유지).
- **정적 게이트 점검:** `check_test_edits.py`, `check_protected_paths.py`, `check_case_literals.py`, `check_hardcoding_diff.py`, `check_train_phrase_overlap.py --eval-sets` 전수 통과 확인.
