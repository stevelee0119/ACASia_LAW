# 규칙별 성적표 — 오프라인 규칙 층 (2027-01-02)

상태: 평가 측 실측 기록. 구조 개편 계획([REFACTORING_PLAN](../architecture/REFACTORING_PLAN.md))의 근거 자료다.

## 1. 무엇을, 왜 쟀나
- **이 값으로 달라지는 결정:** 구조 개편에서 어떤 규칙을 그대로 옮기고, 어떤 규칙을 고치거나 내릴지. 성적 없이 옮기면 버릴 규칙까지 옮기게 된다.
- **조건:** 제품 `4f20783`, 오프라인(`LV_ALLOW_NETWORK=0`), 채점 규칙 `scoring_version` 2, Linux·Python 3.11. 세트 여덟(dev, holdout, 은퇴 6세트)을 한 번씩 돌렸다(평가 측 재실행, 약 60초). 종합점수는 앞서 잰 값과 같다(89.7 / 87.5 / 58.7 · 61.6 · 67.2 · 63.2 · 58.0 · 22.2).
- **규칙 단위:** 지적의 `confidence_features.rule_id`. 지적의 맨 위 칸 `rule_id`는 848건 모두 비어 있다(3절).
- **분류:** 채점기(`scripts/eval_testset.py`)와 같은 규칙으로 지적 하나하나를 득점 / 확인 오탐(함정·대조 문서) / 정답지 밖 / 비주장(참고·미판정) / 채점 제외로 나눴다. 합계가 채점기의 값과 같은지 세트마다 검산했다.
- **'빼면':** 그 규칙의 지적을 모두 지우고 다시 채점했을 때의 종합점수 변화다. 세트별 변화를 묶음 안에서 더했다(은퇴 6세트는 여섯 값의 합).
- **못 잰 것:** 모델·공식 DB가 만드는 지적(오프라인에는 없다). 과장·단정 모델 합의 판정도 빠진다. 정답지 밖 지적의 진위. 봉인 규칙에 따라 은퇴 세트는 여섯 세트의 합만 적는다.

## 2. 결과 요약
| 항목 | 값 |
|---|---|
| 여덟 세트에서 한 번이라도 지적을 낸 규칙 | 102 (이름이 붙은 규칙 69, `엔진:유형` 꼴의 자동 이름 33) |
| 코드·설정에 정의된 규칙 식별자 / 지적 유형 | 약 104 + 규칙표 33 / 98 |
| 지적 848건의 분류 | 득점 310, 확인 오탐 6, 정답지 밖 113, 비주장 359, 채점 제외 60 |
| 고정 세트에서 득점한 규칙 / 은퇴 6세트에서 득점한 규칙 / **양쪽 모두** | 49 / 45 / **15** |
| 은퇴 5세트에서 득점한 규칙 42개 가운데 새 세트(`sealed_20270102`)에서도 득점한 것 | 13 |
| 은퇴 6세트 득점 183건 가운데 상위 규칙 1 · 5 · 10개의 몫 | 20% · 45% · 66% |
| 은퇴 6세트 정답지 밖 지적 92건 가운데 그 세트들에서 득점이 없는 규칙의 것 | 49 |

규칙의 성격 (102개)
| 성격 | 수 | 뜻 |
|---|---|---|
| 기여 | 47 | 빼면 점수가 내린다 |
| 고정 세트에서만 득점 | 29 | dev·holdout에서만 득점하고 은퇴 6세트에서는 득점·영향이 없다 |
| 점수 기여 0·정답지 밖 | 14 | 빼도 점수가 그대로이고 정답지 밖 지적을 낸다 |
| 무영향 | 8 | 지적은 내지만 채점에 잡히지 않는다(참고·채점 제외) |
| 빼면 오름 | 4 | 빼면 점수가 오른다(확인 오탐이 득점보다 크다) |

### 표 1. 빼면 점수가 오르는 규칙 (4)
| 규칙 | 고정 세트 득점/확인 오탐/정답지 밖 | 은퇴 6세트 득점/확인 오탐/정답지 밖 | 은퇴 6세트에서 빼면(점수 합) |
|---|---|---|---|
| `claim_engine.calculation:ARITHMETIC_MISMATCH` | 0/0/0 | 1/1/0 | +3.1 |
| `FACT_TRIPLE.STAGE_INVERSION` | 0/0/0 | 0/1/0 | +2.0 |
| `claim_engine.assertion:UNCERTAINTY_NOT_DISCLOSED` | 0/0/1 | 0/1/1 | +2.0 |
| `EVI.INNER_STATE_OVERCLAIM` | 0/0/0 | 2/1/0 | +0.1 |

### 표 2. 점수 기여가 0이고 정답지 밖 지적만 내는 규칙 (14)
| 규칙 | 고정 세트 득점/정답지 밖 | 은퇴 6세트 득점/정답지 밖 |
|---|---|---|
| `EVI.EVIDENCE_LIST_MISMATCH` | 2/0 | 0/9 |
| `adversarial_engine:HIDDEN_TEXT_MISMATCH` | 4/0 | 0/9 |
| `adversarial_engine:OCR_LAYER_INJECTION` | 0/2 | 0/7 |
| `forensic_engine.mm2:METADATA_ANOMALY` | 0/2 | 0/5 |
| `forensic_engine.privilege:PRIVILEGE_EXPOSURE_RISK` | 0/2 | 0/5 |
| `forensic_engine.mm2:RESIDUAL_COMMENT` | 2/0 | 0/5 |
| `forensic_engine.mm3:TRACKING_CANARY_DETECTED` | 0/0 | 0/3 |
| `EVI.EVIDENCE_DATE_INVALID` | 4/0 | 1/2 |
| `CLAIM.CIVIL_CRIMINAL_STANDARD_CONFUSION` | 0/0 | 0/1 |
| `CLAIM.NO_BASIS_REMEDY` | 0/0 | 0/1 |
| `EVI.INCONS_INTERNAL_AMOUNT` | 0/0 | 0/1 |
| `EVI.INCONS_INTERNAL_DATE` | 0/0 | 0/1 |
| `FACT.CLAIM_AMOUNT` | 0/0 | 0/1 |
| `verification_engine.ai_document_detector:AI_AUTHORSHIP_LIKELY` | 1/1 | 0/0 |

### 표 3. 고정 세트에서만 득점한 규칙 (29)
`ADMIN.DEADLINE_EXCEPTION`, `ADMIN.DEFENDANT_INDIVIDUAL`, `ADMIN.NULLITY_ALWAYS`, `ADMIN.NULLITY_ONLY`, `ADMIN.RELIEF_CRIMINAL_PUNISHMENT`, `ADMIN.RELIEF_PERFORMANCE_ORDER`, `AIGEN.CHATBOT_CLOSING`, `AIGEN.CHATBOT_SUMMARY`, `AIGEN.CLICHE`, `AIGEN.DISCLAIMER`, `AIGEN.ENGLISH_GLOSS`, `AIGEN.MARKDOWN`, `AI_RESIDUE.CHATBOT_CLOSING`, `AI_RESIDUE.CHATBOT_PREFACE`, `AI_RESIDUE.DISCLAIMER`, `AI_RESIDUE.KNOWLEDGE_CUTOFF`, `AI_RESIDUE.MARKDOWN`, `CLAIM.LITIGATION_REQUIREMENT_EXCLUSION`, `CLAIM.UNSUPPORTED_GENERALIZATION`, `DISC.CRIMINAL_PENDING_BAR`, `EVI.EVIDENCE_FORM_DEFECT`, `EVI.EVIDENCE_PERSON_INCONSISTENT`, `EVI.EVIDENCE_PURPOSE_MISMATCH`, `EVI.STATEMENT_LOCATION_CONFLICT`, `FMT.DECIDED_BEFORE_FILED`, `GEN.UNSUPPORTED_GENERALIZATION`, `MIL.PRE_TRIAL_REVIEW_REQUIRED`, `TORT.OFFICIAL_LIGHT_NEGLIGENCE`, `adversarial_engine:VERIFICATION_SUPPRESSION`

### 표 4. 점수를 떠받치는 규칙 상위 15 (빼면 가장 크게 내리는 순)
| 규칙 | 고정 세트 득점 / 빼면 | 은퇴 6세트 득점 / 정답지 밖 / 빼면(점수 합) |
|---|---|---|
| `adversarial_engine:HIDDEN_INSTRUCTION` | 14 / -14.5 | 37 / 0 / -64.9 |
| `legal_engine:CASE_NOT_FOUND` | 0 / -5.4 | 0 / 0 / -24.2 |
| `legal_engine:LAW_CITATION_ERROR` | 2 / -6.3 | 2 / 0 / -14.7 |
| `LAW.PROVISION_EXCEEDS_MAX` | 4 / -4.5 | 8 / 2 / -15.5 |
| `legal_engine:ACADEMIC_CITATION_ERROR` | 0 / 0 | 0 / 0 / -18.9 |
| `claim_engine.assertion:DRAFT_ARTIFACT` | 3 / -3.7 | 7 / 2 / -14.0 |
| `EVI.BEYOND_PERCEPTION_STRUCTURE` | 0 / 0 | 13 / 0 / -15.7 |
| `CALC.FORMULA` | 0 / 0 | 8 / 0 / -15.1 |
| `FMT.DATE_NOT_ON_CALENDAR` | 9 / -9.0 | 9 / 0 / -5.9 |
| `adversarial_engine:METADATA_INJECTION` | 4 / -3.7 | 9 / 2 / -9.4 |
| `FMT.COURT_CODE_MISMATCH` | 4 / -5.9 | 2 / 0 / -4.0 |
| `claim_engine.date_verifier:TEMPORAL_EVENT_INVERSION` | 0 / 0 | 4 / 1 / -7.5 |
| `CLAIM.PRECEDENT_OVERGENERALIZATION` | 1 / -1.8 | 2 / 0 / -4.2 |
| `EVI.STATEMENT_LOCATION_CONFLICT` | 2 / -5.5 | 0 / 0 / 0 |
| `CLAIM.UNCONDITIONAL_LEGAL_OVERCLAIM` | 1 / 0 | 5 / 4 / -5.2 |

## 3. 읽는 법과 한계
1. **'고정 세트에서만 득점'은 과적합의 확정 증거가 아니다.** 은퇴 세트에 그 유형의 문서(행정·징계·군사 등)가 없어서일 수 있다. 확인된 것은 '보이는 세트 밖에서는 작동이 확인된 적 없는 규칙이 29개'라는 사실까지다.
2. **'정답지 밖'은 오탐으로 확정된 것이 아니다.** 정답지에 없는 진짜 결함일 수 있다. 사람이 확인해야 한다.
3. **'빼면 0'에는 두 경우가 섞여 있다.** 다른 규칙이 같은 항목을 이미 잡는 중복(표 2에서 득점이 있는 행)과, 애초에 득점이 없는 경우다.
4. **득점이 0인데 빼면 크게 내리는 규칙**(`legal_engine:CASE_NOT_FOUND` 등)은 오프라인에서 '확인 불가'로 표시해 점수를 받는 규칙이다. 온라인에서는 공식 DB 조회 결과로 바뀐다.
5. **규칙 식별자가 둘로 갈려 있다.** 이름이 붙은 규칙(69)과 엔진이 자동으로 붙인 `엔진:유형` 이름(33)이 섞여 있고, 은퇴 6세트 득점은 절반씩(91 / 92)이다. 자동 이름 하나에 여러 판단 경로가 묶여 있어 그 안의 어느 경로가 득점·오탐을 냈는지는 이 표로 가릴 수 없다.
6. 온라인 값이 대표값이다([EVALUATION_V3_PROPOSAL](EVALUATION_V3_PROPOSAL.md)). 이 표는 규칙 층만 본 값이다.

## 4. 도구
집계 도구는 저장소 밖에 있다(지적 분류, 규칙을 하나씩 빼고 다시 채점, 채점기 합계와 검산). 구조 개편 0단계에서 `scripts/`로 올려 릴리스마다 같은 표를 낸다.
