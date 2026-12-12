# RAG 대조 사고 수준·모델 확인 실측 계획 (2026-12-12, 사용자 승인 "운영 측정으로 진행")

- **사용자 원문**: "… AI API 사용 비용을 최소화하면서 상대적으로 우수한 성능을 발휘할 수 있는 대안도 모색해 주면 좋겠어. … 각 모델을 실제 실측해보고 정확한 데이터를 기초로 판단하여야 하고"(2026-12-12), "운영 측정으로 진행해"(2026-12-12)
- **개선 등급**: 비용 '추정 개선', 품질 '미확인'(AGENT_ROLES 2.1). 그래서 구현 전에 확인 실측을 한다.
- **단가**(공식 표, 캐시 2026-11-03, https://platform.claude.com/docs/en/about-claude/pricing):
  - Sonnet 5.5 $2/$10, 캐시 읽기 $0.10
  - Haiku 5.5 $0.10/$0.50(프롬프트 10만 토큰 이하)
- **선행요건**:
  1. TK-258이 운영에 배포됨(측정 손잡이). 현재 미충족이다.
  2. 처리 대기 작업이 없음. 두 변수는 실행 설정 스냅샷에 들어가므로, 바꾸면 대기 작업이 `EXECUTION_SETTINGS_CHANGED`로 다시 시도된다.
  3. 기존 운영 설정 유지: `LV_LLM_PROMPT_CACHING=1`. `LV_ANTHROPIC_REVIEW_MODEL`은 미설정(Haiku 실측 뒤 제거 권고)인지 먼저 확인한다.

## 1. 왜 이 측정인가
- RAG 두 단계가 실행 비용의 약 95%다(0.31.0 기준, [rag_cost_analysis_20261128.md](rag_cost_analysis_20261128.md)). 캐시 적용 뒤 RAG 비용은 실행당 $0.92다(0.31.1).
- 출력 토큰이 RAG 비용의 약 42%다. 그런데 Anthropic 호출은 사고 수준을 지정하지 않아 공급자 기본값(Sonnet effort `high` + 적응형 사고)으로 돈다. 출력에 사고 토큰이 얼마나 섞였는지는 원장에 없다(**미측정**).
- Haiku 5.5 실측(2026-11-28)은 출력 잘림과 새 CONTRADICTS로 기각됐다. 잘림은 사고 토큰 때문일 수 있지만 미검증이다. 새 CONTRADICTS는 잘림과 별개의 위험 신호다.

## 2. 측정 조건 (같은 판·같은 입력·같은 채점)
- 입력: case9(`tests/fixtures/case9_state_compensation_google_docs.pdf`, SHA-256 `f79abba4…`), MASKED·STANDARD, 운영 Drive 참고자료 폴더 그대로.
- 각 조건 3회. 조건 사이에 Render 환경변수만 바꾼다.

| 조건 | Render 환경변수 | 확인할 가설 |
|---|---|---|
| S0 기준 | 두 변수 미설정 | 같은 판의 Sonnet 기준(이전 판 수치와 섞지 않는다) |
| S1 | `LV_ANTHROPIC_RAG_THINKING=between_tools` | Sonnet에서 사고를 끄면 출력·비용이 얼마나 줄고 품질이 유지되는가 |
| S2 | `LV_ANTHROPIC_RAG_EFFORT=low` | 사고를 남기되 깊이만 낮추면 어떤가(S1이 품질 미달일 때의 대안) |
| H1 | `LV_ANTHROPIC_REVIEW_MODEL=claude-haiku-5-5` + `LV_ANTHROPIC_RAG_THINKING=disabled` | Haiku 잘림이 사고 토큰 때문이었는가, 새 CONTRADICTS가 남는가 |

- H1 동안에는 다른 Anthropic 검토 단계도 Haiku로 돈다(사고 설정은 RAG 단계에만 적용). 그래서 측정 시간대를 따로 잡고, 끝나면 두 변수를 지운다.
- 예상 비용(원장 기준, 추정): S0·S1·S2 회당 약 $0.6~1.0, H1 회당 약 $0.1~0.2. 12회 합계 약 $8~11.

## 3. 비교 항목과 판정 기준
| 항목 | 기준 |
|---|---|
| 표준 / RAG 명세 / 건강 | 23/23 · 5/5 · 6/6(3회 모두) |
| 호출 실패(`OUTPUT_TRUNCATED`·HTTP 400 포함) | 0 |
| Drive 미대조 자료(83개 중) | 0 |
| 강한 관계 짝(`SUPPORTS`·`CONTRADICTS`) 일치 | S0 3회 공통 짝 대비 8/10 이상(Sonnet끼리 재현 9/10 수준) |
| S0 어느 회차에도 없는 새 `CONTRADICTS` | 0 |
| 근거 대조 탈락(원문에 없는 인용) | S0 이하 |
| RAG 비용(원장 REPORTED)·호출당 출력 토큰·지연 | 기록. 비용은 S0 대비 비율로 적는다 |

- **판정**:
  - 품질 기준을 모두 충족한 조건 가운데 RAG 비용이 가장 낮은 것을 권고한다. 운영 기본값을 바꾸는 것은 Render 설정만으로 된다(코드 변경 없음).
  - H1이 충족하면 RAG 단계만 Haiku로 배정하는 별도 티켓을 낸다(지금의 `LV_ANTHROPIC_REVIEW_MODEL`은 다른 단계까지 바꾸므로 그대로 운영에 쓰지 않는다).
  - 어느 조건도 충족하지 못하면 S0(현행)을 유지하고, Gemini 4 Hydrogen 측정 여부를 사용자에게 묻는다(공급자 순서 변경 코드가 먼저 필요하다).
- **측정하지 못하는 것**: 실무 법률 정확도 전반(EVALUATION_V2 미측정 항목), case9 밖 서면에서의 일반화. 결과를 적을 때 함께 밝힌다.

## 4. 기록
- 결과는 `rag_effort_measurement_20261212.md`(측정일에 맞춰 이름 조정)에 조건별 표로 적고, DAILY_TREND·HISTORY에 한 줄씩 남긴다.
- 측정 프로젝트는 끝나면 휴지통으로 옮긴다(purge 0).

Agent: evaluator
