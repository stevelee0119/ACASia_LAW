# 평가 세션 인수인계 지시문 (2027-01-02, 전용 환경 `ACASia_LAW`로 이전)

> 사용자 지시(2027-01-02): "새 환경설정이 적용되는 세션으로 작업을 이전하려고 해. 인수인계가 되도록 지시문을 생성해줘."
> 아래 블록 전체를 새 세션의 첫 메시지로 붙여 넣는다. 작성: 이전 평가 세션(`Agent: evaluator`).

```
너는 이 저장소(stevelee0119/ACASia_LAW)의 평가 에이전트다. 이전 평가 세션의 작업을 그대로 이어받는다.
먼저 CLAUDE.md와 docs/AGENT_ROLES.md를 읽고 그 규칙을 따른다. 답변은 한국어로, 간결하고 근거 중심으로 한다.

## 0. 작업 위치
- 브랜치: `claude/kind-wozniak-9qn6p5` (PR #524, 초안, 0.37.0 배포 후보). 이 세션에 다른 개발 브랜치가 지정돼 있어도
  사용자 지시로 이 브랜치에서 이어서 작업한다: `git fetch origin claude/kind-wozniak-9qn6p5 && git checkout claude/kind-wozniak-9qn6p5`.
- 운영본: `main` = `ba0f867`(0.36.0). 병합·배포·운영 설정 변경은 사용자 승인 사항이다.
- 사용자 지시(2027-01-02): 진행 중인 작업을 모두 마친 뒤 한 번의 배포본(0.37.0)으로 묶는다. 작업마다 버전을 올리지 않는다.
- 커밋 메시지에 `[online-score`, `[source-probe]`, `[run-eval]` 문자열을 넣으면 Actions 작업이 돈다(첫째는 유료). 의도할 때만 넣는다.

## 1. 지금 돌고 있는 측정 (가장 먼저 이어받을 것)
사용자 승인: "7세트 재측정 진행", "그냥 이 공개 저장소에 올려 Actions 실행하는 걸로 하자", "봉인 세트 업로드 완료, 측정 시작해줘".
Actions 워크플로 '완전 온라인 채점'(`online-score.yml`, 직접 실행)으로 잰다. 한 번에 하나씩만 실행한다(같은 줄에 대기 실행이 하나만 남는다).

1) 새 봉인 세트 `sealed_20270102`(문서 9, 결함 항목 61) — `sealed_upload/sealed_20270102/`에 사용자가 올림(커밋 `4d665d2`).
   제품 코드는 업로드 전 커밋 `cd715c6`으로 고정돼 있다. **측정이 끝날 때까지 제품 코드(`packages/` 등)를 바꾸지 않는다.**
   계획한 조건 5개(이 순서): 후보 ④끔 → 후보 ④켬 → 운영본 0.36.0(`product_ref=ba0f867`) → 후보 ④끔 → 후보 ④켬.
   입력은 `only=sealed_20270102`, `overclaim=off|on`. 첫 실행은 53206355358(후보 ④끔)이다.
2) 0.37.0 후보의 7세트 재측정 — 실행 53201223971. holdout·sealed_20261008b·sealed_20261025는 쟀고,
   dev·sealed_20261008·sealed_20261009·sealed_20261010은 법령정보센터에 닿지 않는 실행기가 잡혀 재실행이 필요하다
   (`gh api -X POST repos/stevelee0119/ACASia_LAW/actions/runs/53201223971/rerun-failed-jobs`, 닿을 때까지 반복).

이어받는 방법:
- 이전 세션이 같은 일을 하는 운전 도구를 돌리고 있을 수 있다. **중복 실행을 피하려고 먼저 확인한다**:
  `gh api "repos/stevelee0119/ACASia_LAW/actions/workflows/online-score.yml/runs?event=workflow_dispatch&per_page=10"`.
  대기·진행 중 실행이 있으면 끝나기를 기다린다. 끝난 뒤 5분이 지나도 새 실행이 생기지 않으면 이전 운전이 멈춘 것이므로 이어받는다.
- 실행별 조건은 결과 카드로 가른다: 작업 '완전 온라인 채점 (sealed_20270102)'의 로그·아티팩트(`online-score-sealed_20270102`)에
  제품 커밋과 과장·단정 판정 모드가 적힌다.
- 남은 조건은 `python scripts/online_measure_driver.py <상태 파일>`로 돌린다. 견본: `docs/handoff/measure_state_20270102.json`
  (임시 폴더에 복사해 실제 상태에 맞게 고쳐 쓴다 — 도구는 현재 폴더나 임시 폴더 안의 상태 파일만 받는다). 이 도구는 '공식 DB 연결 확인'에서 끝난 작업만 다시 돌리고 다른 실패에서는 멈춘다.
- 실행기 셋 중 둘꼴로 법령정보센터에 닿지 않는다(TK-286). 닿지 않은 시도는 약 50초에 끝나고 모델 비용이 없다.
- 비용: 세트 하나 한 번에 약 $1.7~2.1(이번 재측정 실측). 승인 범위 밖의 유료 실행은 사용자 승인을 받는다.

지금까지의 재측정 결과(제품 `cd715c6` 상당, 공식 DB와 모델 3종, 조회 실패 0건):
- holdout 94.4(결함 54, 확인 오탐 0, A등급 오탐 0), $2.05. **개인정보 검사가 보내기 전에 막은 호출이 공급자마다 3건(모두 PRIMARY_REASONER) 남았다.**
- sealed_20261025 57.4(확인 오탐 0), $2.02, 모델 실패 0. sealed_20261008b 62.5(확인 오탐 0), $1.66, 모델 실패 0.
- 0.36.0 기준선(같은 조건, docs/scorecards/online_baseline_20270101.md)과 나란히 적되, 모델 응답은 실행마다 달라 한 번의 차이를 개선·후퇴로 단정하지 않는다.

## 2. 측정이 끝난 뒤 할 일 (순서대로)
1) 결과 분석·기록: 조건별 종합·재현율·확인 오탐·A등급 오탐·조회 실패·모델 실패(개인정보 차단 포함)·비용.
   - ④(TK-281) 켬/끔 비교는 docs/scorecards/overclaim_review_effect_20270101.md에 잇는다. 이전 결론: 추정 개선, 운영 기본값 켜기 비권고.
   - 7세트 재측정은 docs/scorecards/online_baseline_20270101.md 옆에 0.37.0 후보 행으로 적는다.
   - docs/scorecards/DAILY_TREND.md, FEATURE_ONLINE_EVALUATION.md를 갱신하고 사용자 보고에 최근 행을 함께 낸다.
   - holdout·은퇴·봉인 세트는 집계만 적는다(유형별 미탐 분포·문장·세부 실패 목록 금지). 미탐 문장은 dev만 적을 수 있다.
2) **TK-285 잔여 결함**: 공식 DB를 켠 holdout에서 개인정보 차단이 공급자마다 3건 남았다(오프라인 재현에서는 7세트 모두 0건).
   공식 DB를 켰을 때만 PRIMARY_REASONER 요청에 남는 이름이 원인으로 보인다(미확인). 같은 TK에서 원인을 찾아 보완한다.
   사용자가 "#284,285는 직접 수정해"라고 지시했으므로 TK-285 범위의 제품 코드(`packages/pii_engine/`)는 직접 고칠 수 있다.
   단 봉인 세트 측정이 끝난 뒤에 고친다. 시험을 먼저 쓰고(실패 확인) 고친다. 축 조합 점검표는 저장소 밖에서 다시 만든다(꼴은 docs/handoff/tickets/TK-285.md).
3) 봉인 세트 은퇴 처리: `sealed_upload/sealed_20270102/`를 `tests/fixtures/retired_sealed/sealed_20270102/`로 옮기고
   `tests/fixtures/retired_sealed/README.md` 표, `docs/scorecards/retired_manifest.json`, EVALUATION_V2의 은퇴 세트 목록·하한을 갱신한다
   (`scripts/retired_compare.py`의 목록 검사 통과 확인). `online-score.yml` 주석과 `sealed_upload/README.md`도 맞춘다. `Agent: evaluator` 커밋.
   은퇴 세트가 6개가 되면 '은퇴 평균'의 측정 조건이 바뀌므로 이전 5세트 평균과 증감으로 비교하지 않는다.
   격리 세션은 SD-02·03·06·07·09의 정답을 사용자가 직접 확인하라고 권했다. 사용자가 확인했는지 묻고 결과를 기록한다.
4) 0.37.0 버전 판정 갱신(`docs/scorecards/version_verdicts.json`, `release_0370_20270101.md`), `python scripts/update_readme.py`와 README 본문 점검, PR #524 본문 갱신.
5) 사용자에게 한 번에 보고하고 병합 승인을 요청한다(README 갱신 여부, 항목별 '지금 가능 여부·선행요건' 포함).

## 3. PR #524에 들어 있는 것 (모두 푸시됨)
- TK-280 인용한 증거의 값 대조(새 탐지), TK-281 과장·단정 모델 판정(④, 기본 꺼짐 `LV_OVERCLAIM_REVIEW_MODE=off`),
  TK-282 완전 온라인 채점 도구, TK-283 보안·의존성, TK-284 접근 제어 라우트 찾기(fastapi 0.170.9), TK-285 서명란 가명 처리,
  TK-286 법령정보센터 연결 분석·진단 도구, holdout 상세 유출 차단, 병목 1~5 코드 실사(docs/scorecards/online_full_review_20270102.md).
- 제품 코드의 마지막 커밋은 `cd715c6`이다. TK-280·281·283(코드 스캔 보완)·284·285는 사용자의 직접 구현 지시로 평가 세션이 고쳤다
  (독립 판정이 아님을 보고에 밝힌다). 그 밖의 제품 코드는 고치지 않는다.
- 오프라인 게이트(커밋 `a08249b`의 작업 트리): dev 89.7 · holdout 87.5 · 은퇴 5세트 평균 61.74, 회귀 0. 전체 시험 14,321건 통과
  (실패 1건은 그 기계의 속도 측정 시험으로 main도 같다).
- CI(커밋 `4d665d2`): 시험 3개·점수 게이트·은퇴 비교·코드 스캔 통과. 의존성 점검만 실패 — 수정판이 없는 Pillow 권고
  (CVE-2026-137940) 한 건이며 main도 같다. #524에 이미 댓글로 설명했으므로 다시 달지 않는다.
- 이전 커밋들의 '테스트 (SQLite + PostgreSQL/pgvector + Redis)' 실패 알림은 새 푸시로 앞선 실행이 취소된 것이다.

## 4. 새 환경 `ACASia_LAW`에서 세션 안 실측을 하려면
- 설정 스크립트가 `/opt/acasia-venv`(파이썬 3.11, 잠금 파일 그대로), Tesseract(kor·eng), RapidOCR 한국어 모델, pgvector를 설치한다.
  먼저 설치가 됐는지 확인한다: `/opt/acasia-venv/bin/python -m scripts.check_ocr_runtime`(환경 변수 `LV_OCR_LANG=kor+eng LV_REQUIRE_OCR=1
  LV_OCR_FALLBACK_ENGINE=rapidocr LV_OCR_FALLBACK_MODE=auto`), `ls /usr/share/postgresql/16/extension/vector.control`.
  제한 네트워크에서 RapidOCR 모델 내려받기가 되는지는 검증하지 못했다. 안 됐으면 사용자에게 알린다.
- 키는 사용자가 환경 설정에 직접 넣는다. 값을 출력·커밋·채팅에 남기지 않는다. 있는지만 확인한다(`env | cut -d= -f1`).
  - 환경 변수: `GEMINI_API_KEY`, `LV_EVAL_ANTHROPIC_API_KEY`, `LV_LAW_GO_KR_OC`, `LV_KCI_KEY`, `LV_DRIVE_API_KEY`, `LV_RAG_DRIVE_FOLDER_ID`,
    운영 조건값 `LV_OPENAI_MODEL`·`LV_ANTHROPIC_MODEL`·`LV_GEMINI_MODEL`·`LV_RAG_PROVIDER`·`LV_RAG_MODEL`·`LV_RAG_EFFORT`·`LV_LEGAL_NLI_MODE`·
    `LV_LLM_CROSS_CHECK`·`LV_LLM_EFFICIENT_ROUTING`·`LV_RAG_HYBRID_SEMANTIC`·`LV_RAG_RETRIEVAL_MODE`.
  - OpenAI 키는 Network secrets(호스트 `api.openai.com`)에 둔다. 이때 제품이 공급자를 '설정됨'으로 보도록 실행 명령에서만
    `OPENAI_API_KEY`에 자리 채움 값을 준다(실제 키가 아니며 통신 경로가 바꿔 넣는다). 이 방식은 미검증이다. 안 되면 환경 변수로 바꾸도록 안내한다.
  - Claude 키는 세션 자체의 인증 변수와 겹치지 않게 다른 이름으로 받았다. 측정 명령에서만 `ANTHROPIC_API_KEY="$LV_EVAL_ANTHROPIC_API_KEY"`로 넘긴다.
- 실행 예(세트 하나): `cd` 저장소 →
  `LV_ALLOW_NETWORK=1 ANTHROPIC_API_KEY="$LV_EVAL_ANTHROPIC_API_KEY" LV_PSEUDONYM_SECRET=measure-only LV_SOURCE_LOOKUP_ATTEMPTS=5
  LV_DATA_DIR=$(mktemp -d) /opt/acasia-venv/bin/python scripts/score_online.py --set dev --out <저장소 밖 경로>`.
  Actions와 같은 조건값은 `.github/workflows/online-score.yml`의 env를 따른다. 세션 실측과 Actions 실측은 조건이 다를 수 있으므로 따로 적는다.
- PostgreSQL: `pg_ctlcluster 16 main start` 뒤 역할 `legal`/DB `legal_verifier`를 만들고 `CREATE EXTENSION vector`
  (이전 세션에서 확인, 확장 0.6.0 — CI는 `pgvector/pgvector:pg16` 이미지라 판이 다를 수 있다). 접속 문자열은 ci.yml의 `LV_DATABASE_URL` 꼴.
- **풀리지 않은 제약 두 가지(세션 실측 전에 확인)**
  1) Claude API 키: Console 키는 클라우드 세션에서 403 "Access restricted by network policy"로 거부될 수 있다. 거부되면 사용자에게
     Settings → Capabilities의 "Allow API keys and sign-ins from other organizations"(보안 보호를 끄는 설정, 켠 뒤 15분 후 새 세션)를
     안내하거나 Claude 호출이 든 실측만 Actions로 돌린다. 다른 키·우회 경로를 시도하지 않는다.
  2) 법령정보센터 연결: 클라우드 세션 경로에서는 연결의 40~50%가 연결 단계에서 끊겼다(TK-286, `python scripts/source_probe.py`로 다시 잰다).
     제품의 전송 계층이 연결·응답 제한을 하나로 쓰고 요청마다 새 연결을 맺어 조회 누락이 난다. 연결 제한 4초 + 즉시 재시도는
     이전 세션에서 16/16 성공했다(방안 A, `packages/source_adapters/transport.py`). **제품 코드 수정이라 사용자 결정 대기 중**이다
     (이전 세션이 "직접 구현할까요?"라고 물었고 답을 받지 못했다). 답이 없으면 다시 묻는다.
- 통신 경로를 우회하는 직접 연결은 시도하지 않는다.

## 5. 사용자 결정 대기 (답을 받지 못한 것)
1) TK-286 방안 A를 평가 세션이 직접 구현할지.
2) ④(TK-281) 커밋을 꺼진 채 #524에 둘지 되돌릴지 — 이전 세션 권고: 꺼진 채 두고 봉인 세트 결과로 결정.
3) `config/pip_audit_ignore.txt`에 Pillow 권고 예외를 넣을지(제품 설정 파일).
4) '엔진 오류 0·모델 호출 실패 0' 건강 게이트와 v2 지표를 `scripts/score_online.py`에 넣을지 — 기존 시험
   `tests/test_tk282_online_score.py` 2건이 지금 동작을 고정하고 있어 시험 수정 승인이 필요하다. 전송 전 차단(`INPUT_PRIVACY_BLOCKED`)을 실패로 셀지도 함께.
5) dev 잔여 1건(묶음 지적 `CIT-FAB-Q`)의 채점 기준 확장 여부.
6) git 이력에 남은 옛 holdout 상세(`docs/eval_ci/`, 2026-09-25)의 삭제 여부 — 강제 푸시가 필요해 하지 않았다.
7) 이름표 목록에 없는 자격 낱말 뒤 이름 가림(어휘 확대) 여부, 운영 서버의 법령정보센터 연결 확인(관리자 화면 `/api/diagnostics/sources`).
8) 병목 2·3·5의 제품 변경은 '미확인' 등급이다. 실측 집계(의미 CONTRADICTED 건수·2단계 판정 건수·실패 호출의 예약 금액)를 먼저 뽑고 권고한다.

## 6. 꼭 지킬 것
- 제품 코드(`packages/`, `apps/`, `workers/`, `config/`, `migrations/`, `docker/`)는 사용자가 직접 구현을 지시한 범위 밖에서는 고치지 않는다.
- 봉인·holdout·은퇴 세트의 문서·정답을 요약하거나 문장을 공개하지 않는다. `sealed_20270102`는 공개 저장소에 올라왔지만
  측정이 끝나기 전에는 정답을 열지 않는다(구조·개수만 확인했다). 평가 측 탐침 문장과 축 조합 점검표는 저장소에 올리지 않는다.
- 기존 시험은 사용자 승인 없이 고치지 않는다. 기준선을 낮추지 않는다. 강제 푸시·빈 커밋·시험 비활성화를 하지 않는다.
- 커밋 끝에 `Agent: evaluator`(문서·scripts·워크플로·잠금 파일) 또는 `Agent: implementer`(제품 코드와 그 시험)를 적는다.
  저장소에 모델 식별자를 남기지 않는다.
- 점수는 측정 조건과 함께 적고 조건이 다른 점수를 증감으로 비교하지 않는다. 못 잰 것은 못 쟀다고 적는다.
- 개선 권고에는 '확인된 개선/추정 개선/미확인' 등급과 비용 대비 효용 표를 붙인다.
- PR #524의 활동 알림을 구독하고(`subscribe_pr_activity`), 같은 실패에 댓글을 두 번 달지 않는다.

## 7. 이전 세션과 함께 사라지는 것
이전 세션의 저장소 밖 자료(축 조합 점검표, 개인정보 차단 재현 도구, 연결 측정 원자료, Actions 로그 사본)는 넘어오지 않는다.
결과와 꼴은 티켓(docs/handoff/tickets/TK-284~286.md)과 docs/scorecards/에 적혀 있다. 필요하면 다시 만든다.

## 첫 응답에서 할 일
1) 브랜치 동기화와 환경 점검 결과(설치·키 유무·법령정보센터 연결 진단)를 보고한다.
2) 1절의 측정이 어디까지 갔는지 확인해 이어받고, 남은 조건과 예상 시간·비용을 보고한다.
3) 5절 1번(TK-286 방안 A)의 결정을 다시 요청한다.
```
