# RAG 대조 모델 비교 운영 실측 계획 (2026-12-12)

- **사용자 원문**:
  - "비용/효율 판단을 임의로 추정하지 말고 프로그램 운영 평가를 통해 실측해서 정확한 데이터에 기초해서 분석하고 최적의 방안을 제안해. 그리고 모델 변경에 따른 영향을 정확하게 평가하기 위해 effort는 모두 medium 기준으로 설정해서 평가하고, 사고 토큰은 제한하지 않은 상태로 설정해서 모든 모델을 공정한 기준에서 평가해. haiku, sonnet도 정확하게 실행결과에 따라 품질을 평가할 수 있도록 해줘."(2026-12-12)
  - 측정 모델: Sonnet 5.5·Haiku 5.5·gpt-6.2-sol·gemini-4-hydrogen·gpt-6-luna·gemini-3.8-flash(2026-12-12 선택)
- **원칙**: 비용·품질 판단은 이 측정의 원장(REPORTED)·채점 결과로만 한다. 추정값은 쓰지 않는다.
- **선행요건**: TK-258 배포(측정 손잡이). 처리 대기 작업이 없을 때 환경변수를 바꾼다(실행 설정 스냅샷이 바뀌면 대기 작업은 `EXECUTION_SETTINGS_CHANGED`로 다시 시도된다).

## 1. 고정 조건 (모든 모델 같음)
- 입력: case9(`tests/fixtures/case9_state_compensation_google_docs.pdf`, SHA-256 `f79abba4…`), MASKED·STANDARD, 운영 Drive 참고자료 폴더 그대로, 같은 배포 SHA.
- 공통 Render 환경변수:

| 변수 | 값 | 이유 |
|---|---|---|
| `LV_RAG_EFFORT` | `medium` | 사용자 지시: 모든 모델 effort medium |
| `LV_RAG_ANTHROPIC_THINKING` | `adaptive` | 사고를 끄지 않는다 |
| `LV_RAG_UNLIMITED_OUTPUT` / `LV_LLM_MAX_OUTPUT_TOKENS` | `1` / `128000` | 출력 한도 미적용(2026-12-12 사용자 지시 "측정 중에는 사고 수준을 낮추지 않고 출력 한도가 적용되지 않도록 해"). OpenAI·Gemini는 한도 값을 보내지 않아 모델 최대치, Anthropic은 필수 값이라 모델 최대 출력 128,000을 보낸다. 전역 상한은 예산 예약이 막지 않게 같은 값으로 올린다. 비교 측정에서는 사고 수준을 낮추거나 빼는 재시도를 하지 않는다 |
| `LV_RAG_LLM_TIMEOUT_SECONDS` | `1800` | 긴 사고가 대기 시간 초과로 끊기지 않게 한다 |
| `LV_RAG_UNIFORM_PROFILE` | `1` | ~~모든 공급자에 같은 한국어 법률 검토 지시문~~ **정정(2026-12-12 측정 중): 적용하지 않음.** 운영 `korean_law_review_profile=False`라 어느 공급자도 한국어 지시문을 받지 않아 효과가 없고, 운영과 같은 조건을 유지하려고 켜지 않았다. [결과 4절](rag_model_measurement_20261212.md) |
| `LV_RAG_CLAIM_BUDGET_SECONDS` / `LV_RAG_CLAIM_BUDGET_USD` | `1800` / `20` | 주장 대조 단계 예산(240초·$1)이 모델 속도·단가 차이로 대조 범위를 다르게 자르지 않게 한다 |

- 각 모델 3회. 모델 사이에는 `LV_RAG_PROVIDER`·`LV_RAG_MODEL`만 바꾼다.

| 조건 | `LV_RAG_PROVIDER` | `LV_RAG_MODEL` |
|---|---|---|
| R0 현행 참조(공통 변수도 미설정) | — | — |
| M1 | anthropic | claude-sonnet-5-5 |
| M2 | anthropic | claude-haiku-5-5 |
| M3 | openai | gpt-6.2-sol |
| M4 | gemini | gemini-4-hydrogen |
| M5 | openai | gpt-6-luna |
| M6 | gemini | gemini-3.8-flash |

- R0는 지금 운영 설정의 품질·비용을 같은 배포에서 다시 재는 참조다. M1~M6 사이 비교가 판정의 중심이다.
- 측정이 끝나면 위 변수를 모두 지워 현행 설정으로 되돌린다.

## 2. 측정 항목 (실행 결과에서만 산출)
| 항목 | 출처 |
|---|---|
| 표준 / RAG 명세 / 건강 | `score_report.py` + `case9_state_compensation_online.json` · `pipeline_health_online.json` · `case9_state_compensation_health_online.json` |
| RAG 호출 수·실패(사유별)·대체 공급자로 넘어간 호출 | 보고서 `model_executions`(단계·공급자·모델·오류) |
| Drive 미대조 자료 수, 주장 대조 중단 사유 | RAG 검토 결과(`unreviewed_drive_sources`, `claim_coverage.budget`) |
| 관찰 수·관계 분포(SUPPORTS·CONTRADICTS·CONTEXT 등) | RAG 관찰 |
| 강한 관계 짝 일치 | (참고자료, 관계) 짝. 기준은 M1 3회 공통 짝, 모델 내 재현성도 함께 적는다 |
| 기준에 없는 새 CONTRADICTS | M1 어느 회차에도 없는 (참고자료, CONTRADICTS) |
| 근거 대조 탈락 | 원문 인용 검사에서 탈락한 관찰 수 |
| RAG 비용 | 원장 REPORTED 합계(입력·캐시·출력 토큰 × `config/pricing.json` 단가). 실행 총비용도 함께 |
| 지연 | RAG 호출 평균·최대 지연, 실행 전체 소요 시간 |

## 3. 판정
- **품질 하한**(모두 충족해야 후보): 표준 23/23 · RAG 5/5 · 건강 6/6(3회 모두), RAG 호출 실패 0, 미대조 자료 0, 새 CONTRADICTS 0, 강한 관계 짝 일치 8/10 이상.
- 하한을 충족한 모델 가운데 RAG 비용 실측치가 가장 낮은 모델을 권고한다. 비용 차이가 3회 변동폭 안이면 품질 지표가 나은 쪽을 권고한다.
- 권고 모델을 운영에 쓰려면 RAG 단계 모델 배정을 정식 설정으로 옮기는 후속 작업이 필요하다(지금 변수는 측정용). 그 범위는 결과와 함께 사용자에게 묻는다.
- **측정하지 못하는 것**: 실무 법률 정확도 전반(EVALUATION_V2 미측정 항목), case9 밖 서면에서의 일반화. 결과에 함께 적는다.

## 4. 기록
- 결과: `rag_model_measurement_20261212.md`(측정일에 맞춰 이름 조정), DAILY_TREND·HISTORY 한 줄씩.
- 측정 프로젝트는 끝나면 휴지통으로 옮긴다(purge 0).

Agent: evaluator
