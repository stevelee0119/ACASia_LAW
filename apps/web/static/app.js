"use strict";
const $ = (id) => document.getElementById(id);
const state = {
  projects: [],
  project: null,
  documents: [],
  run: null,
  result: {},
  findings: [],
  selected: new Set(),
  generation: 0,
  timer: null,
  pollError: null,
  progressSeen: null,
  editing: null,
  creationKey: null,
  viewing: null,
  page: 1,
  pages: [],
  uploadBatch: null
};
const labels = {
  LOCAL_ONLY: "외부 AI 전송 안 함",
  MASKED: "개인정보 가림 후 전송",
  ORIGINAL: "원문 전송 허용",
  UNSPECIFIED: "미지정",
  OWN: "우리 측",
  OPPONENT: "상대방",
  COURT: "법원",
  THIRD_PARTY: "제3자",
  CRITICAL: "매우 높음",
  HIGH: "높음",
  MEDIUM: "보통",
  LOW: "낮음",
  INFO: "참고",
  NEEDS_REVIEW: "확인 전",
  ACCEPTED: "지적 수용",
  FALSE_POSITIVE: "오탐",
  RESOLVED: "조치 완료",
  VERIFIED: "확인됨",
  PARTIALLY_VERIFIED: "일부 확인",
  UNVERIFIED: "확인 불가",
  CONTRADICTED: "불일치",
  PENDING: "미실행",
  SKIPPED: "미실행",
  COMPLETED: "검증 완료",
  PARTIAL_COMPLETED: "일부 미확인",
  FAILED: "실행 실패",
  QUEUED: "대기 중",
  RUNNING: "검증 중",
  CANCELLED: "취소됨"
};
const label = (value) => labels[value] || value || "미지정";
// V1.0.0 6-2·6-3·7-1·7-2·D6: 화면에 영문 코드를 그대로 쓰지 않는다.
Object.assign(labels, {CITATION:"인용",FACT:"사실관계",TEMPORAL:"적용 시점",REFERENCE:"참고문헌",NOT_ASSESSED:"평가 안 함",NOT_CHECKED:"대조 안 함",NOT_MENTIONED:"참고자료 언급 없음",PENDING_REVIEW:"참고자료 지지 미확정",OFFICIAL_NOT_FOUND:"공식 DB 미확인",OFFICIAL_CONFIRMED:"공식 원문 확인",UNVERIFIED_SCOPE:"미확인 범위",NOT_IN_REFERENCE:"표준판례 목록에 없음",IN_REFERENCE:"표준판례 목록에 있음"});

// V1.0.0: 코드 → 한글 표는 서버 하나(packages/common/display_text.py)가 기준이다. /api/finding-categories의
// names(결과 유형 97종)·code_words(의도·분류·신호·행 상태·참고문헌 처리 코드)·field_words(소문자 식별자)를 쓴다.
// Word·PDF 보고서도 같은 표로 바꾸므로 화면과 보고서의 말이 같다. 표를 받기 전에는 코드를 그대로 둔다.
const displayTables = () => (typeof state !== "undefined" && state.findingCategories && !state.findingCategories.error) ? state.findingCategories : {};

const CREDENTIAL_MODES = {service_account: "서비스 계정", api_key: "API 키", injected: "주입된 인증", none: "없음"};
// 조회 시각(ISO)을 한국 시각 'YYYY-MM-DD HH:MM'으로 보인다. 읽을 수 없으면 원래 값.
function koreanTime(value) {
  const d = new Date(value);
  if (!value || Number.isNaN(d.getTime())) return value || "미확인";
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-CA", {timeZone: "Asia/Seoul", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false}).formatToParts(d).map(p => [p.type, p.value]));
  return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}`;
}
const refWord = code => displayTables().code_words?.[code] || friendlyText(code || "");
// 엔진 문장 속 소문자 식별자(검사 층·필드 이름)를 화면에서 한글로 바꾼다. 층 이름은 LAYER_NAMES와 같다.

Object.assign(labels, {PARSING:"문서 읽는 중",ADVERSARIAL_SCANNING:"검증 방해 문구 검사",EXTRACTING:"본문 추출 중",PII_PROCESSING:"개인정보 처리 중",VERIFYING:"인용 확인 중",CROSS_CHECKING:"자료 대조 중",AGGREGATING:"결과 정리 중",NOT_FOUND:"출처에서 미확인",SUSPICIOUS:"확인 필요",ERROR:"처리 오류"});
// 괄호 속 코드 '(XXX_YYY)'와 바로 앞 공백을 지운다. 앞 공백을 정규식에 넣으면('\s*\(') '(' 없는 긴 공백에서
// 길이의 제곱 시간이 든다(서버 display_text._drop_paren_codes와 같은 규칙).
function dropParenCodes(text) {
  let out = "", last = 0;
  for (const match of text.matchAll(/\(([A-Z][A-Z0-9]*_[A-Z0-9_]+)\)/g)) {
    out += text.slice(last, match.index).trimEnd();
    last = match.index + match[0].length;
  }
  return out + text.slice(last);
}
function friendlyText(value) {
  let text = String(value || "");
  text = text.replaceAll("Creator와 Producer가", "작성 프로그램과 PDF 생성 프로그램이")
    .replaceAll("UNVERIFIED로", "미확인 상태로");
  text = dropParenCodes(text.replace(/\[RAG참고자료\]\s*/g, ""));
  const tables = displayTables();
  const names = tables.names || {}, codeWords = tables.code_words || {}, fieldWords = tables.field_words || {};
  text = text.replace(/\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b/g, code => names[code] || codeWords[code] || labels[code] || code);
  text = text.replace(/\bfinding\.confidence\b|\b[a-z]+_[a-z_]+\b/g, word => fieldWords[word] || word);
  // TK-155 보완 3: 문장 단위 치환 표는 서버(display_text.PHRASES)가 준다. 받지 못했을 때만 아래 기본 표를 쓴다.
  for (const [technical, simple] of tables.phrases || [["UNVERIFIED","확인하지 못함"],["Source","출처"],["Creator","작성 프로그램"],["Producer","PDF 생성 프로그램"],["Author","작성자"],["QUARANTINED","안전 검토 필요"],["UNCERTAIN","판단 유보"],["Python 계산엔진으로 검산한 결정론적 결과이다.","계산식에 따라 자동 검산한 결과입니다."]]) {
    // 영문 낱말은 다른 코드의 일부(예: REFERENCE_QUARANTINED)를 바꾸지 않도록 앞뒤가 영문·숫자·밑줄이 아닐 때만 바꾼다.
    text = /^[A-Za-z]+$/.test(technical)
      ? text.replace(new RegExp(`(?<![A-Za-z0-9_])${technical}(?![A-Za-z0-9_])`, "g"), simple)
      : text.replaceAll(technical, simple);
  }
  return text;
}
const terminal = (run) => run && ["COMPLETED", "PARTIAL_COMPLETED", "FAILED", "CANCELLED"].includes(run.state);
const icons = () => window.lucide?.createIcons();

function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = String(text);
  if (cls) el.className = cls;
  return el;
}

function empty(parent, message) {
  parent.replaceChildren(node("p", message, "empty-small"));
}

// 알림은 popover(최상위 층)로 띄운다. 모달 대화상자가 열려 있으면 일반 요소는 대화상자 뒤에 가려져
// 휴지통의 '영구 삭제' 실패 사유처럼 대화상자 안에서 난 오류가 보이지 않았다.
function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.hidden = false;
  if (el.showPopover) {
    try { if (el.matches(":popover-open")) el.hidePopover(); el.showPopover(); } catch (error) { /* 미지원 브라우저는 일반 표시 */ }
  }
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => {
    el.hidden = true;
    try { if (el.matches(":popover-open")) el.hidePopover(); } catch (error) { /* 무시 */ }
  }, 6500);
}

// 클립보드 복사 실패 시 직접 텍스트를 선택하여 복사할 수 있는 대화상자 표시 (TK-94)
function showCopyFallbackDialog(text) {
  let dlg = $("copyFallbackDialog");
  if (!dlg) {
    dlg = node("dialog", null, "copy-fallback-dialog");
    dlg.id = "copyFallbackDialog";
    const header = node("div", null, "dialog-heading");
    header.append(node("h3", "프롬프트 직접 복사"));
    const closeBtn = node("button", "닫기", "icon");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => dlg.close());
    header.append(closeBtn);

    const desc = node("p", "클립보드 자동 복사에 실패했습니다. 아래 텍스트를 전체 선택(Ctrl+A) 후 복사(Ctrl+C)하여 사용해 주세요.", "muted small");
    const ta = node("textarea", null, "copy-fallback-textarea");
    ta.id = "copyFallbackTextarea";
    ta.rows = 12;
    ta.readOnly = true;

    const footer = node("div", null, "dialog-footer");
    const selBtn = button("전체 선택", () => {
      ta.select();
      ta.focus();
    }, "secondary");
    const okBtn = button("닫기", () => dlg.close(), "primary");
    footer.append(selBtn, okBtn);

    dlg.append(header, desc, ta, footer);
    document.body.appendChild(dlg);
  }
  const textarea = $("copyFallbackTextarea");
  if (textarea) textarea.value = text;
  dlg.showModal();
  if (textarea) {
    textarea.select();
    textarea.focus();
  }
}

// 텍스트 클립보드 복사 헬퍼 (TK-94)
async function copyToClipboard(text, successMessage = "클립보드에 복사되었습니다.") {
  let copied = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      copied = true;
    }
  } catch (e) {
    copied = false;
  }
  if (!copied) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      copied = Boolean(document.execCommand("copy"));
      document.body.removeChild(ta);
    } catch (err) {
      copied = false;
    }
  }
  if (copied) {
    toast(successMessage);
  } else {
    showCopyFallbackDialog(text);
  }
}

// 서면 내 출처 미확인 판례·법령 필터링 함수 (TK-94)
// 대상 필터: official_status가 OFFICIAL_NOT_FOUND 또는 UNVERIFIED_SCOPE인 항목만 엄격히 수집 (공식 확인 항목 배제)
function filterUnverifiedAuthorities(items) {
  if (!Array.isArray(items)) return [];
  return items.filter(it => 
    Boolean(it && it.cited_authority) && (
      it.official_status === "OFFICIAL_NOT_FOUND" ||
      it.official_status === "UNVERIFIED_SCOPE"
    )
  );
}

// 인용 식별자 내 허용 요소(판례: 법원·선고일·사건번호·종국구분·전원합의체 / 법령: 법령명·조항호·시점표기)만 추출 (TK-94)
// 지우는 방식 대신 허용 목록 화이트리스트 추출을 적용하여 당사자 성명, 괄호/대괄호 부기 등 불필요한 개인정보를 완전히 배제한다.
// 법령명은 조문 바로 앞 최소 접미 어절(끝 1~4어절, 조사로 끝나는 어절·당사자 표기·인명 제외)만 추출하며,
// 추출에 실패하거나 개인 식별 정보만 있는 경우 조문만 반환하거나 '식별자 확인 불가'를 반환한다.
function maskAuthorityIdentifier(rawAuth) {
  if (!rawAuth) return "식별자 확인 불가";
  const text = String(rawAuth).trim();
  if (!text) return "식별자 확인 불가";

  // 조문 바로 앞 텍스트(또는 단독 법령 텍스트)에서 최소 접미 어절(끝 1~4어절, 조사로 끝나는 어절·당사자 표기·인명 제외)만 법령명으로 추출
  function extractMinimalLawName(rawPrefix) {
    if (!rawPrefix) return "";
    // 1) '홍길동(원고)' 형태 및 일반 괄호·대괄호 부기 제거, 앞뒤 구분자 정리
    const cleaned = rawPrefix
      .replace(/[가-힣]{2,4}\s*[(（【\[][^)\]）】]*(?:원고|피고|신청인|피신청인|채권자|채무자|고소인|피의자|피고인|당사자)[^)\]）】]*[)）】\]]/g, " ")
      .replace(/[(（【\[].*?[)）】\]]/g, " ")
      .replace(/^[\s|―—\-/:,.;]+|[\s|―—\-/:,.;]+$/g, "")
      .trim();
    if (!cleaned) return "";

    const allTokens = cleaned.split(/\s+/).filter(Boolean);
    if (allTokens.length === 0) return "";

    // 당사자·역할·소송서술 배제 어절
    const roleOrStopWordRe = /^(?:원고|피고|신청인|피신청인|채권자|채무자|고소인|피고소인|피의자|피고인|상대방|당사자|소송대리인|대리인|변호사|법무법인|작성자|진술인|참고인|증인|피해자|본인|측|주장|인용|적용|위반|근거|관련|사건|내용|판례|법원|재판부)(?:측|들)?$/;
    // 조사·어미로 끝나는 어절 배제
    const particleEndingRe = /(?:의|이|가|은|는|을|를|에서|에게|께|한테|으로|로|와|과|도|만|부터|까지|라|라는|다는|하는|한|된|인|할|던|따른|의한|관하여|대하여|대한)$/;
    // 법령 종별 접미사
    const lawSuffixRe = /(?:법|법률|시행령|시행규칙|령|규칙|조례|규정|정관|약관|지침|기준|세칙)$/;
    // 법령이 아닌 일반 '-법/-령' 단어 배제
    const nonLawWordRe = /^(?:방법|불법|위법|적법|합법|사법|입법|수법|기법|해법|문법|화법|선법|비법|요령|명령|발령|수령|고령|연령|대통령|소장)$/;
    // 앞에 수식 명사 어절을 가질 수 있는 복합 법령 후행 어절
    const compoundLawTailRe = /^(?:보호법|보장법|기본법|특별법|특례법|관리법|촉진법|처벌법|규제법|절차법|사업법|진흥법|지원법|예방법|보험법|거래법|보상법|임대차보호법|손해배상보장법|관계조정법|가중처벌법|이용촉진법)$/;
    // 복합 법령의 선행 법률·제도 도메인 어근
    const legalDomainRootRe = /(?:정보|건물|주택|배상|비밀|생활|소비|환경|안전|보건|재해|통신|범죄|폭력|금융|규제|거래|유통|부동산|국토|도시|위생|건강|보험|보상|산업|공정|보호|보장|관리|소유|이용|촉진|처벌|특례|지원|진흥|사업|개발|시설|물품|용역|하도급|가맹|전자|자동차|철도|항공|해양|수산|농업|임업|축산|교육|문화|예술|체육|과학|기술|에너지|원자력|폐기물|수도|하수도|하천|도로|항만|공항|건축|건설|소방|재난|응급|의료|약사|식품|마약|감염|검역|특허|실용|디자인|상표|저작|영업|부정경쟁|채무|회생|파산|중재|조정|공탁|등기|가족|호적|민사|형사|가사|행정|헌법|군사|국가|지방|공공|공익|공무원|군인|경찰|검찰|법원|변호사|법무사|세무사|회계사|노무사|근로|고용|노동|퇴직|연금|기초|장애|아동|청소년|여성|노인|보훈|유공자|개인|위치|신용|자본|증권|신탁|여신|은행|상호|새마을|협동조합|상가|임대차|약관|할부|방문|집합)/;

    // 1. 차단 대상 어절(비한글, 당사자 표기, 당사자 뒤 인명, 조사/어미로 끝나는 어절) 표시
    const isBlockedToken = new Array(allTokens.length).fill(false);
    for (let i = 0; i < allTokens.length; i++) {
      const tok = allTokens[i];
      if (!/^[가-힣0-9·]+$/.test(tok)) {
        isBlockedToken[i] = true;
        continue;
      }
      const isNextGwanHan = i + 1 < allTokens.length && allTokens[i + 1] === "관한";
      const isEndedWithE = tok.endsWith("에") && !isNextGwanHan;
      if (roleOrStopWordRe.test(tok) || particleEndingRe.test(tok) || isEndedWithE) {
        isBlockedToken[i] = true;
        // 당사자 역할어 바로 뒤에 오는 2~4자 한글(인명)도 함께 차단
        if (roleOrStopWordRe.test(tok) && i + 1 < allTokens.length) {
          const nextTok = allTokens[i + 1];
          if (/^[가-힣]{2,4}$/.test(nextTok) && !lawSuffixRe.test(nextTok)) {
            isBlockedToken[i + 1] = true;
          }
        }
      }
    }

    // 2. 조문 바로 앞 마지막 어절 검사
    const lastIdx = allTokens.length - 1;
    const lastTok = allTokens[lastIdx];
    if (
      isBlockedToken[lastIdx] ||
      lastTok.length < 2 ||
      !lawSuffixRe.test(lastTok) ||
      nonLawWordRe.test(lastTok)
    ) {
      return "";
    }

    // 3. 최소 접미 어절 수집 (끝 1~4어절)
    const collected = [lastTok];
    let cursor = lastIdx;

    // (a) 하위 규범 종별어(시행령, 시행규칙 등)인 경우 바로 앞 본법 어절 결합
    if (/^(?:시행령|시행규칙|규칙|조례|규정|정관|약관|지침|기준|세칙)$/.test(lastTok) && cursor - 1 >= 0) {
      const prevTok = allTokens[cursor - 1];
      if (!isBlockedToken[cursor - 1] && /(?:법|법률)$/.test(prevTok) && !nonLawWordRe.test(prevTok)) {
        collected.unshift(prevTok);
        cursor -= 1;
      }
    }

    const headTok = collected[0];

    // (b) '~에 관한 법률/특례법/규칙/규정' 꼴 (끝 1~4어절)
    if (/(?:법률|법|규칙|규정|지침)$/.test(headTok) && cursor - 1 >= 0 && allTokens[cursor - 1] === "관한") {
      collected.unshift("관한");
      cursor -= 1;
      if (cursor - 1 >= 0 && /^(?:[가-힣0-9·]+에|등에)$/.test(allTokens[cursor - 1])) {
        const eTok = allTokens[cursor - 1];
        if (!/^(?:원고|피고|신청인|피신청인|채권자|채무자|고소인|피의자|피고인|상대방|당사자)에$/.test(eTok)) {
          collected.unshift(eTok);
          cursor -= 1;
          while (collected.length < 4 && cursor - 1 >= 0) {
            const prevTok = allTokens[cursor - 1];
            if (prevTok === "및" || (!isBlockedToken[cursor - 1] && legalDomainRootRe.test(prevTok))) {
              collected.unshift(prevTok);
              cursor -= 1;
            } else {
              break;
            }
          }
          if (collected[0] === "및") collected.shift();
        }
      }
    }
    // (c) 복합 법령 후행 어절(보호법, 보장법, 임대차보호법 등) 또는 '및' 결합 법령인 경우 앞의 법률 도메인 어절 결합 (끝 1~4어절)
    else if (compoundLawTailRe.test(headTok) || (cursor - 1 >= 0 && allTokens[cursor - 1] === "및")) {
      while (collected.length < 4 && cursor - 1 >= 0) {
        const prevTok = allTokens[cursor - 1];
        if (prevTok === "및" || (!isBlockedToken[cursor - 1] && legalDomainRootRe.test(prevTok))) {
          collected.unshift(prevTok);
          cursor -= 1;
        } else {
          break;
        }
      }
      if (collected[0] === "및") collected.shift();
    }

    return collected.join(" ");
  }

  // 괄호·대괄호 부기를 제거한 본체 텍스트
  const textWithoutBrackets = text.replace(/[(（【\[].*?[)）】\]]/g, " ").trim();

  // 1. 법령 조항 우선 검사 (본체에 제X조가 포함된 경우 명백한 법령)
  const articleMatch = textWithoutBrackets.match(/제\s*\d+\s*조(?:의\s*\d+)?(?:\s*제\s*\d+\s*항)?(?:\s*제\s*\d+\s*호)?(?:\s*제\s*[가-힣]\s*목)?/);
  if (articleMatch) {
    const parts = [];
    const prefix = textWithoutBrackets.slice(0, articleMatch.index).trim();
    const lawName = extractMinimalLawName(prefix);
    if (lawName) {
      parts.push(lawName);
    }
    parts.push(articleMatch[0].replace(/\s+/g, " ").trim());
    // 법령 시점 표기 추출 (괄호 안 개정/시행/신설/폐지 등 유지)
    const temporalMatch = text.match(/\([^)]*?(?:개정|시행|신설|폐지|효력|적용)[^)]*?\)/);
    if (temporalMatch) {
      parts.push(temporalMatch[0].trim());
    }
    return parts.join(" ");
  }

  // 2. 판례 요소 검사 (법원, 선고/결정일, 사건번호, 전원합의체, 판결/결정 종국구분)
  // 사건번호는 괄호로 둘러싸인 형태((2021다12345))도 보존하도록 매칭
  const caseNoMatch = text.match(/(?:\(?\b\d{2,4}\s*(?:가합|가단|가소|나|다|라|마|그|바|사|고합|고단|고정|노|도|로|모|구|구합|구단|누|두|루|무|드|르|므|브|스|허|후|카|타|헌가|헌나|헌다|헌라|헌마|헌바|헌사|헌아|초)\s*\d+\b\)?)|\b\d{2,4}\s*[가-힣]{1,4}\s*\d+\b/);
  const courtMatch = text.match(/(?:대법원|헌법재판소|(?:서울|수원|부산|대구|대전|광주|인천|울산|춘천|청주|전주|제주|의정부|창원)(?:고등|지방|가정|행정|회생)?법원|(?:고등|지방|가정|행정|회생)법원)/);
  const verdictTypeMatch = text.match(/(?:판결|결정|명령|심판)/);

  if (caseNoMatch || (courtMatch && verdictTypeMatch)) {
    const parts = [];
    if (courtMatch) parts.push(courtMatch[0]);
    // 선고/결정일자 추출 (예: 2020. 12. 24. 선고)
    const dateMatch = text.match(/\d{4}\s*[.년]\s*\d{1,2}\s*[.월]\s*\d{1,2}\s*[.일]?\s*(?:선고|결정|자)?/);
    if (dateMatch && (!caseNoMatch || !caseNoMatch[0].includes(dateMatch[0]))) {
      parts.push(dateMatch[0].trim());
    }
    // 전원합의체 추출
    if (/전원합의체/.test(text)) parts.push("전원합의체");
    // 사건번호
    if (caseNoMatch) parts.push(caseNoMatch[0].trim());
    // 종국구분 (판결/결정 등)
    if (verdictTypeMatch && !parts.some(p => p.includes(verdictTypeMatch[0]))) {
      parts.push(verdictTypeMatch[0]);
    }
    if (parts.length > 0) return parts.join(" ");
  }

  // 3. 조항 없는 단독 법령명 검사 (예: '상가건물 임대차보호법')
  const standaloneLawName = extractMinimalLawName(text);
  if (standaloneLawName) {
    const parts = [standaloneLawName];
    const temporalMatch = text.match(/\([^)]*?(?:개정|시행|신설|폐지|효력|적용)[^)]*?\)/);
    if (temporalMatch) {
      parts.push(temporalMatch[0].trim());
    }
    return parts.join(" ");
  }

  return "식별자 확인 불가";
}

// 서면 내 출처 미확인 판례·법령 전체에 대한 엘박스/법률 AI 일괄 검증 프롬프트 생성 (TK-94)
// 법령·판례의 실재 여부 검증용이므로 본문 문맥(claim_text) 및 당사자 개인정보는 일체 배제하고 인용 식별자만 포함하며,
// externalAiPolicy가 MASKED인 경우 인용 식별자 속 괄호 부기 및 인명도 실질 제거/마스킹한다.
function buildExternalAiPromptForUnverifiedAuthorities(items, incidentDate = "", externalAiPolicy = "MASKED", prefix = "A") {
  const dateStr = incidentDate || "미지정 (소송 진행 시점 기준)";
  let itemsListText = "";

  items.forEach((it, idx) => {
    // 본문 문맥이나 당사자 개인정보는 일체 배제하고 인용 표기(사건번호, 법령명/조문)만 목록화하되,
    // MASKED 정책 시 식별자 내 괄호 부기 및 개인정보를 실질적으로 가림 처리한다.
    const rawAuth = String(it.cited_authority || "").trim();
    const auth = externalAiPolicy === "MASKED" ? maskAuthorityIdentifier(rawAuth) : rawAuth;
    if (auth) {
      itemsListText += `${prefix}${idx + 1}. ${auth}\n`;
    }
  });

  return `[역할]
당신은 대한민국 법률 및 판례 검증 전문 AI입니다.
아래 소송 서면에서 인용되었으나 공식 DB에서 출처가 확인되지 않은 [판례·법령 목록 ${items.length}건]에 대해 실재 여부와 판결요지/조문 내용을 정밀 검증해 주세요.

[기준 시점]
- ${dateStr}

[검증 대상 판례·법령 목록 (${items.length}건 - 인용 식별자)]
${itemsListText}
[검증 요청 사항]
위 각 판례/법령 항목에 대해 다음 내용을 일목요연하게 표 및 요약으로 답변해 주세요:
1. 실재 여부: 실제 존재하는 판례/법령인가? (대법원/하급심 여부, 정확한 사건번호, 선고일자)
2. 판시사항/조문 내용: 해당 판례의 공식 판결요지(판시사항) 또는 해당 법령 조항의 핵심 규정 내용
3. 판례 대체/보강: 위 사건번호가 존재하지 않는다고 확인된 경우에만, 동일한 쟁점을 다룬 실제 대법원 판례를 아래 엄격성 규칙 6번에 따라 제시

[엄격성 규칙 — 반드시 지킬 것]
1. 판례·법령은 귀하가 지금 조회한 데이터베이스에서 원문을 직접 확인한 것만 인용하십시오. 기억이나 추론으로 사건번호·선고일·조문을 만들지 마십시오.
2. 인용할 때마다 법원명·선고일·사건번호(법령은 법령명·조문·시행일)를 모두 적으십시오. 하나라도 확인하지 못했으면 그 인용을 쓰지 말고 '확인 불가'라고 적으십시오.
3. 큰따옴표("…")는 원문을 글자 그대로 옮긴 문장에만 쓰십시오. 요약·의역은 따옴표 없이 '요지'로 쓰십시오.
4. 판례 문장을 옮길 때는 다수의견·별개의견·반대의견 가운데 어디에 있는 문장인지 적으십시오.
5. '부존재'는 귀하의 데이터베이스에서 검색해 찾지 못한 경우에만 쓰고 검색한 방법(사건번호 검색, 키워드 등)을 함께 적으십시오. 수록 범위 밖이라 확인할 수 없으면 '불명'으로 적으십시오.
6. 대체·보강 판례는 1~4번을 모두 지킨 판례만 최대 2건 제시하십시오. 조건을 지킬 수 없으면 제시하지 말고 '해당 없음'이라고 적으십시오.
7. 확인한 사실과 귀하의 법적 의견을 문단으로 나누어 쓰십시오.

[답변 형식]
- 종합 검증 결과 요약 표 (번호 | 인용 식별자 | 실재 여부 | 공식 판결요지/조문 핵심 | 비고)
- 각 항목별 상세 확인 내용

[결과 블록 — 답변 맨 끝에 반드시 아래 형식 그대로]
첫 줄에 사용한 AI 모델 또는 서비스 이름(예: 모델: 엘박스, 모델: Gemini 2.5 Pro)을 적고, 이어서 항목마다 한 줄씩 위 목록 번호(${prefix}1, ${prefix}2 …)를 그대로 쓰고 칸은 | 로 나눕니다.
<<<ACAS_RESULT
모델: 사용한 AI 모델 또는 서비스명
${prefix}1 | 판정: 확인/부존재/불일치/불명 | 근거: 사건번호·선고일 또는 법령·조문(확인 방법) | 요지: 한두 문장
ACAS_RESULT>>>`;
}

// 2026-10-25 사용자 요구: 엘박스 등 외부 AI 답변을 다시 붙여넣어 표에 반영한다.
// 번호(A1·B1)와 고정 결과 블록으로 답변을 행에 연결한다.
const EXTERNAL_ANSWER_OPEN = "<<<ACAS_RESULT", EXTERNAL_ANSWER_CLOSE = "ACAS_RESULT>>>";
function externalAnswerFormat(prefix) {
  return `
[결과 블록 — 답변 맨 끝에 반드시 아래 형식 그대로]
첫 줄에 사용한 AI 모델 또는 서비스 이름(예: 모델: 엘박스, 모델: Gemini 2.5 Pro)을 적고, 이어서 항목마다 한 줄씩 위 목록 번호(${prefix}1, ${prefix}2 …)를 그대로 쓰고 칸은 | 로 나눕니다.
${EXTERNAL_ANSWER_OPEN}
모델: 사용한 AI 모델 또는 서비스명
${prefix}1 | 판정: 확인/부존재/불일치/불명 | 근거: 사건번호·선고일 또는 법령·조문(확인 방법) | 요지: 한두 문장
${EXTERNAL_ANSWER_CLOSE}`;
}
function cleanExternalModelName(raw) {
  return String(raw || "")
    .replace(/^[*`\s"'「『]+|[*`\s"'」』]+$/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 100);
}
function parseExternalAnswers(text) {
  const raw = String(text || "");
  const start = raw.lastIndexOf(EXTERNAL_ANSWER_OPEN), end = raw.lastIndexOf(EXTERNAL_ANSWER_CLOSE);
  const body = start >= 0 && end > start ? raw.slice(start + EXTERNAL_ANSWER_OPEN.length, end) : raw;
  const answers = new Map();
  let defaultModel = "";
  for (const line of body.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const modelLine = trimmed.match(/^(?:모델명?|AI\s*모델|서비스명?|MODEL)\s*[:：]\s*(.+)$/i);
    if (modelLine && !/^[|*\s]*[AB]\d{1,3}\b/i.test(trimmed)) {
      const parsedModel = cleanExternalModelName(modelLine[1]);
      if (parsedModel && !parsedModel.includes("사용한 AI 모델")) defaultModel = parsedModel;
      continue;
    }
    const cells = line.replace(/^\s*\|/, "").split(/[|｜]/).map(c => c.trim());
    const code = (cells[0] || "").replace(/[*`\s.]/g, "").toUpperCase();
    if (!/^[AB]\d{1,3}$/.test(code)) continue;
    const answer = {code, model_name: "", verdict: "", basis: "", summary: ""};
    for (const cell of cells.slice(1)) {
      const m = cell.match(/^(모델명?|모델|판정|근거|요지)\s*[:：]\s*(.*)$/i);
      if (m) {
        const key = m[1].toLowerCase();
        if (key === "모델" || key === "모델명") answer.model_name = cleanExternalModelName(m[2]);
        else answer[{판정: "verdict", 근거: "basis", 요지: "summary"}[m[1]]] = m[2].slice(0, 1000);
      } else if (cell) {
        answer.summary = [answer.summary, cell].filter(Boolean).join(" ").slice(0, 1000);
      }
    }
    if (answer.verdict || answer.basis || answer.summary) answers.set(code, answer);
  }
  return [...answers.values()].map(a => ({...a, model_name: a.model_name || defaultModel}));
}
function externalStoreKey(projectId = state.project?.id, runId = state.run?.id) { return `acas.externalAi.${projectId || "none"}.${runId || "none"}`; }
function loadExternalStore(projectId, runId) {
  try { return JSON.parse(localStorage.getItem(externalStoreKey(projectId, runId)) || "{}") || {}; } catch (e) { return {}; }
}
// TK-129: 보고서 생성 요청에 함께 보낼, 표에 반영한 답변 목록.
// 답변-행 연결을 코드가 아니라 원래 항목 ID에 고정한다. item_id가 없는 이전 버전 구형 답변은 안전한 원래 항목 확인이 불가하므로 제외한다.
function externalAnswersForReport(projectId, runId) {
  const store = loadExternalStore(projectId, runId);
  return Object.entries(store.answers || {})
    .filter(([code, a]) => {
      const boundItemId = store.codes?.[code];
      // item_id가 없는 이전 버전 답변은 보고서 전송에서 완전히 제외
      return Boolean(a.item_id && boundItemId && a.item_id === boundItemId);
    })
    .map(([code, a]) => ({
      code, item_id: a.item_id, model_name: a.model_name || "",
      verdict: a.verdict || "", basis: a.basis || "", summary: a.summary || "", applied_at: a.applied_at || ""}));
}
function writeLocalExternalStore(store, projectId = state.project?.id, runId = state.run?.id) {
  try { localStorage.setItem(externalStoreKey(projectId, runId), JSON.stringify(store)); } catch (e) { toast("이 브라우저에 답변을 저장하지 못했습니다. 화면을 새로 고치면 사라집니다."); }
}
// 서버 저장이 확인되지 않은 상태. 로컬 개정 번호(rev)와 직렬화 동기화 큐로 단일 상태 소유자를 보장하고,
// 실제 PUT 실패 시에만 unsynced 표식을 남겨 새로고침 뒤에도 로컬 변경이 구 서버 스냅샷에 덮이지 않게 한다.
let externalStoreSyncFailed = false;
let externalStoreUnsynced = null;
let externalStoreRevCounter = 0;
let externalStoreSyncQueue = Promise.resolve();
function bumpExternalStoreRev(store) {
  const current = Number(store?.rev) || 0;
  externalStoreRevCounter = Math.max(externalStoreRevCounter, current) + 1;
  if (store && typeof store === "object") store.rev = externalStoreRevCounter;
  return externalStoreRevCounter;
}
function cleanExternalAnswersMap(answers) {
  const cleanAnswers = {};
  for (const [code, ans] of Object.entries(answers || {})) {
    if (!ans || !ans.item_id) continue;
    cleanAnswers[code] = {
      code,
      item_id: String(ans.item_id),
      model_name: String(ans.model_name || ""),
      verdict: String(ans.verdict || ""),
      basis: String(ans.basis || ""),
      summary: String(ans.summary || ""),
      applied_at: String(ans.applied_at || ""),
    };
  }
  return cleanAnswers;
}
function externalAnswerSnapshotsEqual(a, b) {
  const aMap = cleanExternalAnswersMap(a);
  const bMap = cleanExternalAnswersMap(b);
  const aKeys = Object.keys(aMap).sort();
  const bKeys = Object.keys(bMap).sort();
  if (aKeys.length !== bKeys.length) return false;
  for (let i = 0; i < aKeys.length; i += 1) {
    const k = aKeys[i];
    if (k !== bKeys[i]) return false;
    const av = aMap[k];
    const bv = bMap[k];
    if (av.item_id !== bv.item_id
      || av.verdict !== bv.verdict
      || av.basis !== bv.basis
      || av.summary !== bv.summary
      || av.model_name !== bv.model_name) {
      return false;
    }
  }
  return true;
}
function externalCodeSnapshotsEqual(a, b) {
  const aMap = a && typeof a === "object" ? a : {};
  const bMap = b && typeof b === "object" ? b : {};
  const aKeys = Object.keys(aMap).sort();
  const bKeys = Object.keys(bMap).sort();
  if (aKeys.length !== bKeys.length) return false;
  for (let i = 0; i < aKeys.length; i += 1) {
    const k = aKeys[i];
    if (k !== bKeys[i] || String(aMap[k] || "") !== String(bMap[k] || "")) return false;
  }
  return true;
}
function isExternalStoreUnsynced(projectId = state.project?.id, runId = state.run?.id) {
  const local = loadExternalStore(projectId, runId);
  return Boolean(externalStoreSyncFailed || local.unsynced);
}
async function persistExternalStoreToServer(store, projectId = state.project?.id, runId = state.run?.id, options = {}) {
  // 프로젝트/실행이 없는 화면(로컬 전용 경로)은 서버 저장 대상이 아니므로 실패로 보지 않는다.
  if (!projectId || !runId) return {synced: false, reason: "no-run"};
  const cleanAnswers = cleanExternalAnswersMap(store?.answers);
  const allowEmpty = Boolean(options?.allowEmpty || store?.allowEmptySync);
  // 답변이 한 번도 없던 프롬프트 번호 전용 스냅샷은 서버 판본(saved=true)으로 승격하지 않는다.
  // 단, 코드 재할당 등으로 기존 답변이 삭제되어 빈 객체가 된 경우(allowEmpty)에는 서버 판본도 비운다.
  if (!Object.keys(cleanAnswers).length && !allowEmpty) return {synced: false, reason: "empty-answers"};
  const targetRev = Number(store?.rev) || bumpExternalStoreRev(store);
  const payloadCodes = {...(store?.codes || {})};
  const task = externalStoreSyncQueue.then(async () => {
    try {
      await api(`/projects/${projectId}/runs/${runId}/external-ai-answers`, {
        method: "PUT",
        interactiveAuth: false,
        body: {codes: payloadCodes, answers: cleanAnswers},
      });
      const latest = loadExternalStore(projectId, runId);
      const latestRev = Number(latest?.rev) || 0;
      // 비행 중 더 새로운 로컬 개정(rev > targetRev)이 이미 기록된 경우 과거 스냅샷으로 덮어쓰지 않는다(CAS).
      if (latestRev <= targetRev) {
        externalStoreSyncFailed = false;
        externalStoreUnsynced = null;
        if (latest && (latest.unsynced || latest.pendingSync || latest.allowEmptySync)) {
          const cleaned = {...latest};
          delete cleaned.unsynced;
          delete cleaned.pendingSync;
          delete cleaned.allowEmptySync;
          writeLocalExternalStore(cleaned, projectId, runId);
        }
      }
      return {synced: true};
    } catch (e) {
      // 오프라인·서버 오류에서는 최신 개정이 아직 targetRev일 때만 로컬 저장소에 미동기화 표식(unsynced: true)을 남겨
      // 새로고침 뒤에도 구 서버 스냅샷이 로컬 답변을 덮어쓰지 못하게 한다.
      const latest = loadExternalStore(projectId, runId);
      const latestRev = Number(latest?.rev) || 0;
      if (latestRev <= targetRev) {
        externalStoreSyncFailed = true;
        const base = (latest && Object.keys(latest).length) ? latest : store;
        const unsyncedStore = {
          ...base,
          codes: base?.codes || payloadCodes,
          answers: base?.answers || cleanAnswers,
          rev: targetRev,
          unsynced: true,
        };
        delete unsyncedStore.pendingSync;
        if (allowEmpty) unsyncedStore.allowEmptySync = true;
        externalStoreUnsynced = unsyncedStore;
        writeLocalExternalStore(unsyncedStore, projectId, runId);
      }
      return {synced: false, reason: "error", error: e};
    }
  });
  externalStoreSyncQueue = task.catch(() => {});
  return task;
}
async function retryExternalStoreSync() {
  const current = loadExternalStore();
  const target = (current && Object.keys(current.answers || {}).length) || current?.allowEmptySync
    ? current
    : (externalStoreUnsynced || current);
  const res = await persistExternalStoreToServer(target);
  toast(res && res.synced
    ? "외부 AI 답변을 서버에 저장했습니다."
    : "아직 서버에 저장하지 못했습니다. 이 브라우저에만 저장되어 있습니다.");
  renderFindings();
}
function externalSyncStatusNode() {
  if (!isExternalStoreUnsynced()) return null;
  const wrap = node("span", null, "external-sync-warning warning-text");
  wrap.append(
    node("span", "⚠ 서버 저장 실패 — 이 브라우저에만 저장됨"),
    button("서버에 다시 저장", () => retryExternalStoreSync(), "external-sync-retry-btn"),
  );
  return wrap;
}
async function loadExternalAnswersFromServer(projectId, runId, options = {}) {
  const local = loadExternalStore(projectId, runId);
  if (Number(local?.rev) > externalStoreRevCounter) {
    externalStoreRevCounter = Number(local.rev);
  }
  if (!projectId || !runId) {
    externalStoreSyncFailed = Boolean(local && local.unsynced);
    externalStoreUnsynced = externalStoreSyncFailed ? local : null;
    return;
  }
  let res = null;
  try {
    res = await api(`/projects/${projectId}/runs/${runId}/external-ai-answers`, {
      ...options,
      interactiveAuth: false,
    });
  } catch (e) {
    /* 조회 실패 시 기존 브라우저 저장소 값을 그대로 둔다. */
    if (local && local.unsynced) {
      externalStoreSyncFailed = true;
      externalStoreUnsynced = local;
    }
    return;
  }
  const hasSavedServer = Boolean(res && typeof res === "object" && !Array.isArray(res) && res.saved);
  const serverCodes = hasSavedServer && res.codes && typeof res.codes === "object" ? res.codes : {};
  const serverAnswers = hasSavedServer && res.answers && typeof res.answers === "object" ? res.answers : {};
  const serverMatchesLocalAnswers = hasSavedServer && externalAnswerSnapshotsEqual(local?.answers, serverAnswers);
  const serverMatchesLocalAll = serverMatchesLocalAnswers && externalCodeSnapshotsEqual(local?.codes, serverCodes);

  // 1) 이전 PUT이 실패해 unsynced 표식이 남은 경우:
  //    서버에 이미 동일한 답변 스냅샷이 반영되어 있으면 표식을 해제하고, 아니면 로컬 최신본과 경고를 보존한다.
  if (local && local.unsynced) {
    if (serverMatchesLocalAnswers) {
      externalStoreSyncFailed = false;
      externalStoreUnsynced = null;
      const cleaned = {...local, codes: {...serverCodes, ...(local.codes || {})}, answers: local.answers || {}};
      delete cleaned.unsynced;
      delete cleaned.pendingSync;
      delete cleaned.allowEmptySync;
      writeLocalExternalStore(cleaned, projectId, runId);
      return;
    }
    externalStoreSyncFailed = true;
    externalStoreUnsynced = local;
    return;
  }

  // 2) PUT 비행 중 새로고침되어 pendingSync 표식이 남은 경우:
  //    서버에 이미 반영되었으면 표식만 정리하고, 아직 반영 전이면 중단된 PUT을 재전송해 완결한다.
  if (local && local.pendingSync) {
    if (serverMatchesLocalAll) {
      externalStoreSyncFailed = false;
      externalStoreUnsynced = null;
      const cleaned = {...local};
      delete cleaned.pendingSync;
      delete cleaned.allowEmptySync;
      writeLocalExternalStore(cleaned, projectId, runId);
      return;
    }
    await persistExternalStoreToServer(local, projectId, runId, {allowEmpty: Boolean(local.allowEmptySync)});
    return;
  }

  // 3) 로컬 미동기화/비행 중 변경이 없는 정상 상태: 서버 저장본(saved=true)을 로컬에 반영한다.
  externalStoreSyncFailed = false;
  externalStoreUnsynced = null;
  if (!hasSavedServer) return;
  const nextStore = {
    codes: serverCodes,
    answers: serverAnswers,
    rev: Math.max(Number(local?.rev) || 0, externalStoreRevCounter) + 1,
  };
  externalStoreRevCounter = nextStore.rev;
  writeLocalExternalStore(nextStore, projectId, runId);
}
function saveExternalStore(store) {
  bumpExternalStoreRev(store);
  const hasAnswers = Object.keys(store.answers || {}).length > 0;
  if (hasAnswers) store.pendingSync = true;
  writeLocalExternalStore(store);
  if (hasAnswers) {
    void persistExternalStoreToServer(store);
  }
}
function rememberPromptCodes(prefix, items) {
  const store = loadExternalStore();
  store.codes = {...(store.codes || {})};
  store.answers = {...(store.answers || {})};
  let removedAnswer = false;
  for (const key of Object.keys(store.codes)) if (key.startsWith(prefix)) delete store.codes[key];
  items.forEach((item, index) => {
    const code = `${prefix}${index + 1}`;
    store.codes[code] = item.item_id;
    // 코드가 다른 항목에 재할당된 경우 또는 item_id가 없는 구형 답변인 경우 기존 답변을 삭제하여 오염을 방지한다.
    if (store.answers[code] && (!store.answers[code].item_id || store.answers[code].item_id !== item.item_id)) {
      delete store.answers[code];
      removedAnswer = true;
    }
  });
  for (const key of Object.keys(store.answers)) {
    if (key.startsWith(prefix) && (!store.codes[key] || !store.answers[key]?.item_id || store.answers[key].item_id !== store.codes[key])) {
      delete store.answers[key];
      removedAnswer = true;
    }
  }
  bumpExternalStoreRev(store);
  if (removedAnswer) {
    // 기존 답변이 코드 재할당으로 삭제된 경우(남은 답변이 0건이어도) 서버 판본에도 즉시 반영해
    // 새로고침이나 다른 문맥에서 삭제된 구 답변이 되살아나지 않게 한다.
    store.pendingSync = true;
    store.allowEmptySync = true;
    writeLocalExternalStore(store);
    void persistExternalStoreToServer(store, state.project?.id, state.run?.id, {allowEmpty: true});
    return;
  }
  // 답변 삭제 없이 프롬프트 번호만 생성할 때는 로컬에만 기록해 답변 없는 스냅샷이 서버 판본(saved=true)이 되지 않게 한다.
  writeLocalExternalStore(store);
}
function applyStoredExternalAnswers(items) {
  const store = loadExternalStore();
  // 원래 항목 ID(item_id)가 명시되어 있고 현재 코드 매핑과 일치하는 유효한 답변만 표에 연결
  const byItem = new Map();
  let legacySkipped = false;
  for (const [code, answer] of Object.entries(store.answers || {})) {
    const boundItemId = store.codes?.[code];
    if (!answer.item_id) {
      // item_id가 없는 이전 버전 답변은 안전한 원래 항목을 확인할 수 없으므로 표에 자동 연결하지 않음
      legacySkipped = true;
      continue;
    }
    if (boundItemId && answer.item_id === boundItemId) {
      byItem.set(boundItemId, {...answer, code, item_id: boundItemId});
    }
  }
  for (const item of items) if (byItem.has(item.item_id)) item.external_ai_answer = byItem.get(item.item_id);
  if (legacySkipped && !window.__legacy_answer_notified) {
    window.__legacy_answer_notified = true;
    toast("이전 버전에서 저장된 외부 AI 답변은 원래 항목 ID가 없어 표에 반영되지 않습니다. '외부 AI 답변 붙여넣기'로 다시 적용하세요.");
  }
}
function externalAnswerBlock(answer) {
  const box = node("div", null, "external-ai-answer");
  const modelName = cleanExternalModelName(answer.model_name);
  box.append(node("strong", modelName ? `${modelName} 답변 ${answer.code}` : `외부 AI 답변 ${answer.code}`));
  if (answer.verdict) box.append(node("p", `판정: ${answer.verdict}`));
  if (answer.basis) box.append(node("p", `근거: ${answer.basis}`));
  if (answer.summary) box.append(node("p", `요지: ${answer.summary}`));
  return box;
}
function openExternalAnswerImport(prefix, rowsByCode) {
  const modelInput = workflowUI.field("model_name", "사용한 외부 AI 모델명 (선택)", "", "text");
  modelInput.classList.add("full");
  const modelEl = modelInput.querySelector("input");
  if (modelEl) modelEl.placeholder = "예: 엘박스, Gemini 2.5 Pro (결과 블록의 '모델:' 줄이 있으면 자동 반영)";
  const input = workflowUI.field("answer", "엘박스 등 외부 AI 답변 전문", "", "textarea");
  input.classList.add("full");
  input.querySelector("textarea").rows = 12;
  const hint = node("p", `프롬프트 끝의 결과 블록(${EXTERNAL_ANSWER_OPEN} … ${EXTERNAL_ANSWER_CLOSE})을 읽어 ${prefix}1, ${prefix}2 … 번호의 행에 붙입니다. 새로 반영하면 기존 ${prefix} 답변은 대체됩니다.`, "muted full");
  workflowUI.modal("외부 AI 답변 붙여넣기", [hint, modelInput, input], async values => {
    const manualModel = cleanExternalModelName(values.model_name);
    const parsed = parseExternalAnswers(values.answer)
      .filter(a => a.code.startsWith(prefix))
      .map(a => ({...a, model_name: manualModel || a.model_name || ""}));
    if (!parsed.length) throw new Error(`결과 블록에서 ${prefix} 번호 항목을 찾지 못했습니다. 프롬프트의 결과 블록 형식으로 다시 요청하세요.`);
    const matched = parsed.filter(a => rowsByCode.has(a.code));
    const missing = parsed.filter(a => !rowsByCode.has(a.code)).map(a => a.code);
    setTimeout(() => previewExternalAnswers(matched, missing, rowsByCode, prefix), 0);
  }, true);
}
function previewExternalAnswers(answers, missing, rowsByCode, prefix = "") {
  const effectivePrefix = prefix || (answers[0]?.code?.[0] || "");
  const list = node("div", null, "full external-answer-preview");
  for (const a of answers) {
    const row = rowsByCode.get(a.code);
    const card = node("div", null, "external-answer-preview-item");
    const prefixLabel = a.model_name ? `[${a.model_name}] ` : "";
    card.append(node("strong", `${prefixLabel}${a.code} → ${row.cited_authority || friendlyText(row.claim_text || "") || row.item_id}`),
      node("p", [a.verdict && `판정: ${a.verdict}`, a.basis && `근거: ${a.basis}`, a.summary && `요지: ${a.summary}`].filter(Boolean).join(" · ")));
    list.append(card);
  }
  if (missing.length) list.append(node("p", `표에 없는 번호라 반영하지 않음: ${missing.join(", ")} (프롬프트를 만든 뒤 표가 바뀌었을 수 있습니다)`, "warning-text"));
  if (!answers.length) list.append(node("p", "반영할 항목이 없습니다.", "muted"));
  const view = workflowUI.modal(`표에 반영할 답변 ${answers.length}건 확인`, [list], async () => {
    const store = loadExternalStore();
    const nextAnswers = {};
    for (const [key, value] of Object.entries(store.answers || {})) {
      if (!effectivePrefix || !key.startsWith(effectivePrefix)) {
        nextAnswers[key] = value;
      }
    }
    const appliedAt = new Date().toLocaleString("ko-KR");
    for (const a of answers) {
      const row = rowsByCode.get(a.code);
      // 답변 저장 시 원래 item_id를 함께 보존하여 코드 재할당 시 오염을 방지한다.
      nextAnswers[a.code] = {...a, item_id: row?.item_id || a.item_id || "", applied_at: appliedAt};
    }
    store.answers = nextAnswers;
    delete store.unsynced;
    delete store.allowEmptySync;
    store.pendingSync = true;
    bumpExternalStoreRev(store);
    writeLocalExternalStore(store);
    const sync = await persistExternalStoreToServer(store);
    renderFindings();
    toast(sync && sync.reason === "error"
      ? `외부 AI 답변 ${answers.length}건을 표에 반영했습니다. 다만 서버 저장에 실패해 이 브라우저에만 저장되었습니다.`
      : `외부 AI 답변 ${answers.length}건을 표에 반영했습니다.`);
  }, true);
  view.submit.textContent = "표에 반영";
  if (!answers.length) view.submit.hidden = true;
}
function externalAnswerButton(prefix, items) {
  const b = button("📥 외부 AI 답변 붙여넣기", () => {
    const store = loadExternalStore(), rowsByCode = new Map();
    for (const [code, itemId] of Object.entries(store.codes || {})) {
      const item = code.startsWith(prefix) && items.find(i => i.item_id === itemId);
      if (item) rowsByCode.set(code, item);
    }
    if (!rowsByCode.size) { toast("먼저 이 표의 '엘박스/AI 검증 프롬프트 만들기'로 번호가 붙은 프롬프트를 만드세요."); return; }
    openExternalAnswerImport(prefix, rowsByCode);
  }, "external-ai-import-btn");
  b.title = "엘박스 등에서 받은 답변을 붙여넣어 번호별로 표의 행에 반영합니다.";
  return b;
}
function buildExternalAiPromptForLegalClaims(entries, incidentDate = "") {
  const list = entries.map(e => `${e.code}. ${e.authority ? `[인용] ${e.authority}\n    ` : ""}[주장] ${e.claim}`).join("\n");
  return `[역할]
당신은 대한민국 법률 및 판례 검증 전문 AI입니다.
아래는 소송 서면에서 법리상 무리하거나 판례 취지와 맞지 않을 수 있다고 표시된 [주장 ${entries.length}건]입니다. 각 주장이 인용한 판례·법령의 취지에 비추어 성립하는지 검토해 주세요.

※ 개인정보는 프로젝트 정책에 따라 가림 처리되었습니다.

[기준 시점]
- ${incidentDate || "미지정 (소송 진행 시점 기준)"}

[검토 대상 주장 목록]
${list}

[검토 요청 사항]
1. 인용한 판례·법령의 실제 판시사항·조문 취지
2. 주장이 그 취지와 부합하는지, 사실관계 차이로 적용이 어려운지
3. 주장을 뒷받침하거나 반박하는 실제 대법원 판례(아래 엄격성 규칙 6번에 따라 제시)

[엄격성 규칙 — 반드시 지킬 것]
1. 판례·법령은 귀하가 지금 조회한 데이터베이스에서 원문을 직접 확인한 것만 인용하십시오. 기억이나 추론으로 사건번호·선고일·조문을 만들지 마십시오.
2. 인용할 때마다 법원명·선고일·사건번호(법령은 법령명·조문·시행일)를 모두 적으십시오. 하나라도 확인하지 못했으면 그 인용을 쓰지 말고 '확인 불가'라고 적으십시오.
3. 큰따옴표("…")는 원문을 글자 그대로 옮긴 문장에만 쓰십시오. 요약·의역은 따옴표 없이 '요지'로 쓰십시오.
4. 판례 문장을 옮길 때는 다수의견·별개의견·반대의견 가운데 어디에 있는 문장인지 적으십시오.
5. '부존재'는 귀하의 데이터베이스에서 검색해 찾지 못한 경우에만 쓰고 검색한 방법(사건번호 검색, 키워드 등)을 함께 적으십시오. 수록 범위 밖이라 확인할 수 없으면 '불명'으로 적으십시오.
6. 대체·보강 판례는 1~4번을 모두 지킨 판례만 최대 2건 제시하십시오. 조건을 지킬 수 없으면 제시하지 말고 '해당 없음'이라고 적으십시오.
7. 확인한 사실과 귀하의 법적 의견을 문단으로 나누어 쓰십시오.
${externalAnswerFormat("B")}`;
}

async function api(path, options = {}) {
  const authVersion = operationsUI.authVersion?.() || 0;
  const {interactiveAuth = true, ...request} = options;
  const headers = {
    ...options.headers
  };
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(options.body);
  }
  const requestOptions = {
    ...request,
    body: options.body,
    headers,
    credentials: "same-origin"
  };
  let {response, data} = await send(path, requestOptions);
  if (response.status === 401) {
    if ((operationsUI.authVersion?.() || 0) !== authVersion) {
      ({response, data} = await send(path, requestOptions));
    } else if (interactiveAuth) {
      await operationsUI.authenticate();
      ({response, data} = await send(path, requestOptions));
    }
  }
  if (!response.ok) throw requestError(
    typeof data?.detail === "string" ? data.detail : data?.detail?.message || `서버가 요청을 처리하지 못했습니다 (HTTP ${response.status}).`,
    response.status === 401 ? "AUTH_REQUIRED" : data?.detail?.code || "HTTP_ERROR", {
      status: response.status,
      requestId: response.headers.get("X-Request-ID") || data?.detail?.request_id,
      uncertain: response.status >= 500 || response.status === 408
    });
  return data;
}

function requestError(message, code, details = {}) {
  return Object.assign(new Error(message), {code, ...details});
}

// 서버가 응답하지 못한 경우와 서버가 오류를 돌려준 경우를 구분한다.
// 브라우저는 전자를 "Failed to fetch" 한 줄로만 알려 주므로, 그대로 보여 주면
// 무엇을 확인해야 하는지 알 수 없다.
const API_TIMEOUT_MS = 180000;

async function send(path, requestOptions) {
  const {timeoutMs = API_TIMEOUT_MS, ...fetchOptions} = requestOptions;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`/api${path}`, {...fetchOptions, signal: controller.signal});
    const data = response.status === 204 ? null : await response.json().catch(error => {
      if (controller.signal.aborted) throw error;
      if (response.ok) throw requestError("서버의 응답 내용을 확인하지 못했습니다. 등록 내역을 다시 확인하세요.", "INVALID_RESPONSE", {
        status: response.status, requestId: response.headers.get("X-Request-ID"), uncertain: true
      });
      return null;
    });
    return {response, data};
  } catch (error) {
    if (typeof error.code === "string") throw error;
    if (error?.name === "AbortError") {
      throw requestError(`서버가 ${Math.round(timeoutMs / 1000)}초 안에 응답하지 않았습니다. 처리 여부를 다시 확인하세요.`, "TIMEOUT", {uncertain: true});
    }
    throw requestError(navigator.onLine === false
      ? "기기가 인터넷에 연결되어 있지 않습니다. 연결 후 등록 내역을 확인하세요."
      : "서버와 연결되지 않았거나 응답이 끊겼습니다. 잠시 후 처리 여부를 확인하세요.", "NETWORK_ERROR", {uncertain: true});
  } finally {
    clearTimeout(timer);
  }
}

function action(fn) {
  return async (event) => {
    try {
      await fn(event);
    } catch (error) {
      toast(error.message);
    }
  };
}

function button(text, click, cls) {
  const el = node("button", text, cls);
  el.type = "button";
  el.addEventListener("click", action(click));
  return el;
}

function iconButton(icon, title, click) {
  const el = button(null, click, "icon");
  el.title = title;
  el.setAttribute("aria-label", title);
  const image = node("i");
  image.dataset.lucide = icon;
  el.append(image);
  return el;
}

function safeLink(url, text) {
  try {
    const target = new URL(url, location.origin);
    if (!["http:", "https:"].includes(target.protocol)) return node("span", text);
    const a = node("a", text);
    a.href = target.href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  } catch {
    return node("span", text);
  }
}

function dateText(value) {
  return value ? new Date(/(Z|[+-]\d{2}:\d{2})$/i.test(value) ? value : `${value}Z`).toLocaleString("ko-KR") : "";
}

// TK-171 보완 M1: 표의 머리 칸 이름을 각 칸의 data-label로 붙인다. 좁은 화면에서는 CSS가 행을 카드로, 칸 이름을 소제목으로 보인다.
function labelTableCells(tableId) {
  const table = $(tableId);
  if (!table) return;
  const names = [...table.querySelectorAll("thead th")].map(th => th.textContent.trim());
  for (const row of table.querySelectorAll("tbody tr")) {
    [...row.children].forEach((cell, i) => { if (names[i] && !cell.dataset.label) cell.dataset.label = names[i]; });
  }
}

// TK-171 보완 S1: 넓은 화면(701px 이상)에서는 같은 메뉴 단추로 사이드바를 접고 편다. 좁은 화면에서는 서랍을 연다.
const SIDEBAR_KEY = "acas-sidebar-collapsed";
function narrowScreen() { return window.matchMedia("(max-width: 700px)").matches; }
function syncSidebarToggle() {
  const btn = $("menuButton"), ws = document.querySelector(".workspace");
  if (!btn || !ws) return;
  const expanded = narrowScreen() ? $("sidebar").classList.contains("open") : !ws.classList.contains("sidebar-collapsed");
  btn.setAttribute("aria-expanded", String(expanded));
  btn.setAttribute("aria-label", narrowScreen() ? "프로젝트 목록" : expanded ? "사이드바 접기" : "사이드바 펼치기");
  btn.title = btn.getAttribute("aria-label");
}

function syncMobileBottomNav(activeKey) {
  const nav = $("mobileBottomNav");
  if (!nav) return;
  const mapped = ["ai-verification", "review", "legal-claims"].includes(activeKey) ? "review" : activeKey;
  nav.querySelectorAll("[data-mobile-nav]").forEach(btn => {
    const isCurrent = btn.dataset.mobileNav === mapped;
    btn.classList.toggle("active", isCurrent);
    btn.setAttribute("aria-current", isCurrent ? "page" : "false");
  });
}

function switchTab(tab) {
  document.querySelectorAll("[data-tab]").forEach(el => {
    el.classList.toggle("active", el.dataset.tab === tab);
    el.setAttribute("aria-current", el.dataset.tab === tab ? "page" : "false");
  });
  document.querySelectorAll("[data-panel]").forEach(el => el.hidden = el.dataset.panel !== tab);
  const overview = $("templateAOverview");
  if (overview) overview.hidden = tab !== "documents";
  const overviewBtn = $("overviewToggleBtn");
  if (overviewBtn) overviewBtn.classList.toggle("active", tab === "documents");
  syncMobileBottomNav(tab);
  if (tab === "legal-claims" || tab === "review") renderFindings();
}
async function loadProjects(options = {}) {
  state.projects = await api("/projects", { cache: "no-store", ...options });
  renderProjects();
  updateSidebarHeader();
}

async function updateSidebarHeader() {
  try {
    const me = await api("/auth/me", {interactiveAuth:false});
    const sideTitleEl = document.querySelector("#sidebar .side-title h2");
    if (sideTitleEl && me && me.email) {
      const affil = me.affiliation || "종합행정학교 법무교육단";
      const name = me.display_name || me.email.split("@")[0];
      const msgRow = node("span", null, "user-proj-msg");
      const badge = node("span", null, "user-proj-icon");
      badge.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="3" x2="21" y1="22" y2="22"/><line x1="6" x2="6" y1="18" y2="11"/><line x1="10" x2="10" y1="18" y2="11"/><line x1="14" x2="14" y1="18" y2="11"/><line x1="18" x2="18" y1="18" y2="11"/><polygon points="12 2 20 7 4 7"/><line x1="2" x2="22" y1="18" y2="18"/></svg>';
      msgRow.append(badge, node("span", `${name}님의 프로젝트`));
      sideTitleEl.replaceChildren(
        node("span", affil, "user-affil"),
        msgRow
      );
    }
  } catch (e) {
    // 로컬 환경 또는 미인증 시 무시
  }
}

function renderProjects() {
  const tools = document.querySelector("#sidebar .sidebar-tools");
  const head = $("sidebarSectionHead");
  if (tools && head && head.previousElementSibling !== tools) {
    head.before(tools);
  }
  const countEl = $("sidebarProjectCount");
  if (countEl) countEl.textContent = `(${state.projects.length})`;
  const query = $("projectSearch").value.toLowerCase();
  $("projectList").replaceChildren();
  for (const p of state.projects.filter(p => `${p.name} ${p.case_number||""}`.toLowerCase().includes(query))) {
    const b = button(p.name, () => openProject(p.id), p.id === state.project?.id ? "active" : "");
    b.dataset.projectId = p.id;
    if (p.id === state.opening) b.setAttribute("aria-busy", "true");
    b.append(node("small", [p.case_number, `자료 ${p.document_count}개`].filter(Boolean).join(" · ")));
    $("projectList").append(b);
  }
}
// 누른 즉시 어느 프로젝트를 여는 중인지 보여 준다. 서버 응답을 기다리는 동안
// 화면이 그대로면 클릭이 먹지 않은 것처럼 보인다.
function markOpening(id) {
  state.opening = id;
  for (const b of $("projectList").querySelectorAll("button[data-project-id]")) {
    if (b.dataset.projectId === id) b.setAttribute("aria-busy", "true");
    else b.removeAttribute("aria-busy");
  }
}

async function openProject(id) {
  clearTimeout(state.timer);
  const generation = ++state.generation;
  state.selected.clear();
  markOpening(id);
  let p, docs, runs;
  try {
    [p, docs, runs] = await Promise.all([
      api(`/projects/${id}`), api(`/projects/${id}/documents`), api(`/projects/${id}/runs?limit=1`)]);
  } catch (error) {
    if (generation === state.generation) markOpening(null);
    throw requestError(`프로젝트를 열지 못했습니다: ${error.message}`, error.code, {status: error.status});
  }
  if (generation !== state.generation) return;
  markOpening(null);
  state.project = p;
  document.dispatchEvent(new Event("acas-project-changed"));
  state.documents = docs;
  state.run = runs[0] || null;
  state.pollError = null;
  state.progressSeen = null;
  state.findings = [];
  state.result = {};
  $("sidebar").classList.remove("open");
  $("emptyState").hidden = true;
  $("projectView").hidden = false;
  localStorage.setItem("acas-project", id);
  renderProject();
  await loadResults(generation);
  await loadReports();
  if (state.run && !terminal(state.run)) pollRun(generation);
}

function renderProject() {
  const p = state.project;
  if (!p) return;
  $("projectTitle").textContent = p.name;
  const crumb = $("breadcrumbProjectName");
  if (crumb) crumb.textContent = p.name;
  const statusPill = $("projectStatusBadge");
  if (statusPill) {
    const busy = state.run && !terminal(state.run);
    const st = !state.run ? ["검증 대기", "idle"]
      : busy ? ["검증 진행 중", "running"]
      : state.run.state === "COMPLETED" ? ["검증 완료", "completed"]
      : state.run.state === "PARTIAL_COMPLETED" ? ["일부 미확인", "warning"]
      : [label(state.run.state), "danger"];
    statusPill.textContent = st[0];
    statusPill.className = `project-status-pill status-${st[1]}`;
  }
  const meta = [p.case_number, p.court, p.incident_date ? `적용법령 기준 ${p.incident_date}` : ""].filter(Boolean).join(" · ");
  $("projectMeta").textContent = meta;
  $("projectMeta").hidden = !meta;
  $("policyLabel").textContent = label(p.external_ai_policy);
  $("staleNotice").hidden = !state.run || state.run.input_snapshot?.scope_revision === p.scope_revision;
  const busy = state.run && !terminal(state.run);
  const progressIssue = state.run && state.pollError?.runId === state.run.id;
  $("verifyBtn").disabled = !!busy || !!state.uploadBatch?.busy || !state.documents.some(d => d.included_in_verification);
  $("reverify").disabled = $("verifyBtn").disabled;
  $("progress").hidden = !busy && !progressIssue;
  if (busy || progressIssue) {
    const percent = Math.round(state.run.progress * (state.run.progress <= 1 ? 100 : 1));
    $("progressText").textContent = state.run.stage_message || label(state.run.state);
    $("progressPercent").textContent = `${percent}%`;
    $("progressBar").value = percent;
    renderProgressNotice();
  }
  renderProjects();
  renderDocuments();
  renderUploadStatus();
  renderSummary();
  renderTimeline();
  operationsUI.renderJobControls();
  decorateJobControls();
  projectTools.renderControls();
  syncPrivacyAck();
  $("reportScope").textContent = state.run ? `${dateText(state.run.started_at)} · 자료 ${state.run.document_ids.length}개 · ${label(state.run.state)}${$("staleNotice").hidden?"":" · 변경 전 자료 기준"}` : "검증 결과가 없습니다.";
  // 보고서 생성은 상단 버튼 하나로 한다(보고서 탭은 내려받기 목록만 보여 준다).
  const reportReady = ["COMPLETED","PARTIAL_COMPLETED"].includes(state.run?.state);
  $("reportBtn").disabled = !reportReady;
  $("reportBtn").title = reportReady ? "완료된 검증 결과로 검토 보고서를 생성합니다" : "검증이 끝나면 보고서를 생성할 수 있습니다";
}

function decorateJobControls() {
  const jc = $("jobControls");
  if (!jc) return;
  const activeTab = document.querySelector(".tabs button.active")?.dataset?.tab || "documents";
  const overviewBtn = button("프로젝트 개요", () => {
    const overview = $("templateAOverview");
    if (overview) overview.hidden = false;
    switchTab("documents");
    window.scrollTo({top: 0, behavior: "smooth"});
  }, `subnav-overview-btn${activeTab === "documents" ? " active" : ""}`);
  overviewBtn.id = "overviewToggleBtn";
  const homeIcon = node("i");
  homeIcon.dataset.lucide = "home";
  overviewBtn.prepend(homeIcon);
  for (const btn of jc.querySelectorAll("button")) {
    const txt = btn.textContent.trim();
    if (txt === "검증 이력" && !btn.querySelector("i, svg")) {
      const ic = node("i"); ic.dataset.lucide = "clock"; btn.prepend(ic);
    } else if (txt === "작업 기록" && !btn.querySelector("i, svg")) {
      const ic = node("i"); ic.dataset.lucide = "list-filter"; btn.prepend(ic);
    }
  }
  jc.prepend(overviewBtn);
  icons();
}

// 업로드 개인정보 안내 설정 상태 (하드코딩 대체 문구 배제, API 동적 로드 전용)
let privacyNoticeConfig = {
  loaded: false,
  error: null,
  title: "",
  version: "",
  bullets: [],
  ack_label: "",
  report_header: "",
  ack_error_message: "",
};

function isPrivacyNoticeLoaded() {
  return !!(privacyNoticeConfig && privacyNoticeConfig.loaded && !privacyNoticeConfig.error);
}

function renderPrivacyNoticeElements() {
  const titleEl = $("privacyNoticeTitle");
  const verEl = $("privacyNoticeVersion");
  const ul = $("privacyNoticeBullets");
  const labelEl = $("privacyAckLabel");
  const fileInput = $("fileInput");
  const fileBtn = $("fileInputButton") || document.querySelector('label[for="fileInput"]');
  const reportTextEl = $("reportPrivacyNoticeText");

  if (!privacyNoticeConfig.loaded && !privacyNoticeConfig.error) {
    // 1) 안내를 불러오는 중인 상태
    if (titleEl) titleEl.textContent = "안내를 불러오는 중";
    if (verEl) verEl.textContent = "";
    if (ul) {
      const li = document.createElement("li");
      li.textContent = "안내를 불러오는 중...";
      ul.replaceChildren(li);
    }
    if (labelEl) labelEl.textContent = "안내를 불러오는 중...";
    if (fileInput) fileInput.disabled = true;
    if (fileBtn) fileBtn.setAttribute("aria-disabled", "true");
    return;
  }

  if (privacyNoticeConfig.error) {
    // 2) 안내 로드 실패 상태
    if (titleEl) titleEl.textContent = "안내 불러오기 실패";
    if (verEl) verEl.textContent = "";
    if (ul) {
      const li = document.createElement("li");
      li.textContent = privacyNoticeConfig.error;
      ul.replaceChildren(li);
    }
    if (labelEl) labelEl.textContent = "안내를 불러오지 못하여 업로드할 수 없습니다.";
    if (fileInput) fileInput.disabled = true;
    if (fileBtn) fileBtn.setAttribute("aria-disabled", "true");
    return;
  }

  // 3) 정상 로드 완료 상태
  if (titleEl) titleEl.textContent = privacyNoticeConfig.title || "제한적 개인정보 가림 기능 제공 안내";
  if (verEl && privacyNoticeConfig.version) {
    verEl.textContent = `(v${privacyNoticeConfig.version})`;
  }
  if (ul && privacyNoticeConfig.bullets) {
    ul.replaceChildren(...privacyNoticeConfig.bullets.map(text => {
      const li = document.createElement("li");
      li.textContent = text;
      return li;
    }));
  }
  if (labelEl && privacyNoticeConfig.ack_label) {
    labelEl.textContent = privacyNoticeConfig.ack_label;
  }
  if (fileInput) fileInput.disabled = !!state.uploadBatch?.busy;
  if (fileBtn) fileBtn.setAttribute("aria-disabled", String(!!state.uploadBatch?.busy));

  if (reportTextEl && privacyNoticeConfig.report_header) {
    reportTextEl.textContent = privacyNoticeConfig.report_header;
  }
}

async function loadPrivacyNotice() {
  // 개인정보 처리 안내문 로드 (401·404를 포함한 모든 응답 실패 시 정상적으로 오류 처리)
  try {
    const res = await fetch("/api/privacy-notice");
    if (!res.ok) {
      throw new Error(`서버 응답 오류(${res.status})`);
    }
    const data = await res.json();
    if (!data || !data.version) {
      throw new Error("안내 데이터 형식이 올바르지 않습니다.");
    }
    privacyNoticeConfig = {
      loaded: true,
      error: null,
      ...data,
    };
  } catch (e) {
    privacyNoticeConfig = {
      loaded: false,
      error: "개인정보 처리 안내를 불러오지 못했습니다. 새로고침 후 다시 시도해 주세요.",
      title: "",
      version: "",
      bullets: [],
      ack_label: "",
      report_header: "",
      ack_error_message: "",
    };
  }
  renderPrivacyNoticeElements();
}

let pendingUploadFiles = [];

function getPrivacyAck(projectId) {
  if (!projectId) return false;
  return sessionStorage.getItem(`privacy_ack_${projectId}`) === "true";
}

function setPrivacyAck(projectId, value) {
  if (!projectId) return;
  sessionStorage.setItem(`privacy_ack_${projectId}`, value ? "true" : "false");
  const el = $("privacyAck");
  if (el) el.checked = !!value;
}

function syncPrivacyAck() {
  const p = state.project;
  const ack = getPrivacyAck(p?.id);
  const el = $("privacyAck");
  if (el) el.checked = ack;
  const errEl = $("privacyAckError");
  if (errEl) {
    errEl.hidden = true;
    errEl.textContent = "";
  }
}

function openPrivacyDialog(forUpload = true) {
  if (!isPrivacyNoticeLoaded()) {
    const msg = privacyNoticeConfig?.error || "개인정보 처리 안내를 불러오는 중입니다. 잠시 후 다시 시도해 주세요.";
    toast(msg);
    return false;
  }
  const dialog = $("privacyDialog");
  if (!dialog) return false;
  const p = state.project;
  const ack = getPrivacyAck(p?.id);
  const cb = $("privacyAck");
  if (cb) cb.checked = ack;
  const errEl = $("privacyAckError");
  if (errEl) {
    errEl.hidden = true;
    errEl.textContent = "";
  }
  const confirmBtn = $("privacyConfirmBtn");
  if (confirmBtn) {
    confirmBtn.textContent = forUpload ? "확인 후 업로드" : "확인";
  }
  dialog.showModal();
  if (cb && !ack) {
    cb.focus();
  }
  return true;
}

function handlePrivacyConfirm() {
  if (!isPrivacyNoticeLoaded()) {
    const msg = privacyNoticeConfig?.error || "개인정보 처리 안내를 불러오는 중입니다. 잠시 후 다시 시도해 주세요.";
    toast(msg);
    return;
  }
  const cb = $("privacyAck");
  if (!cb?.checked) {
    const msg = privacyNoticeConfig.ack_error_message || "연락처, 주민등록번호 이외의 개인정보가 미포함되었거나 직접 가림 처리하였음을 확인해야 업로드할 수 있습니다.";
    const errEl = $("privacyAckError");
    if (errEl) {
      errEl.textContent = msg;
      errEl.hidden = false;
    }
    cb?.focus();
    toast(msg);
    return;
  }
  const p = state.project;
  setPrivacyAck(p?.id, true);
  const errEl = $("privacyAckError");
  if (errEl) {
    errEl.hidden = true;
    errEl.textContent = "";
  }
  const filesToUpload = pendingUploadFiles;
  pendingUploadFiles = [];
  $("privacyDialog")?.close();
  if (filesToUpload && filesToUpload.length > 0) {
    upload(filesToUpload);
  }
}


const TEMPLATE_A_SVGS = {
  layers: `<svg viewBox="0 0 28 28" fill="none" aria-hidden="true"><path d="M14 3.5L25 9.2L14 14.9L3 9.2L14 3.5Z" fill="#a7f3d0" stroke="#0d9488" stroke-width="1.8" stroke-linejoin="round"/><path d="M3 14L14 19.7L25 14" stroke="#0d9488" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/><path d="M3 18.8L14 24.5L25 18.8" stroke="#0f766e" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  people: `<svg viewBox="0 0 28 28" fill="none" aria-hidden="true"><circle cx="10.5" cy="9.5" r="4" fill="#fde68a" stroke="#d97706" stroke-width="1.8"/><path d="M3.5 22.5C3.5 18.9 6.6 16.2 10.5 16.2C14.4 16.2 17.5 18.9 17.5 22.5" fill="#fef3c7" stroke="#d97706" stroke-width="1.8" stroke-linecap="round"/><circle cx="18.8" cy="10.5" r="3.2" fill="#fed7aa" stroke="#ea580c" stroke-width="1.7"/><path d="M18.5 16.5C21.7 16.7 24.3 19 24.5 22.2" stroke="#ea580c" stroke-width="1.7" stroke-linecap="round"/></svg>`,
  shield: `<svg viewBox="0 0 28 28" fill="none" aria-hidden="true"><path d="M14 3.2L22.5 6.8V13.6C22.5 19.1 18.8 23.4 14 25C9.2 23.4 5.5 19.1 5.5 13.6V6.8L14 3.2Z" fill="#ccfbf1" stroke="#0d9488" stroke-width="1.8" stroke-linejoin="round"/><path d="M10.3 14.1L12.9 16.7L18.1 11.5" stroke="#0f766e" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  aiChip: `<svg viewBox="0 0 32 32" fill="none" aria-hidden="true"><g stroke="#6366f1" stroke-width="1.8" stroke-linecap="round"><line x1="11" y1="2.5" x2="11" y2="6.5"/><line x1="16" y1="2.5" x2="16" y2="6.5"/><line x1="21" y1="2.5" x2="21" y2="6.5"/><line x1="11" y1="25.5" x2="11" y2="29.5"/><line x1="16" y1="25.5" x2="16" y2="29.5"/><line x1="21" y1="25.5" x2="21" y2="29.5"/><line x1="2.5" y1="11" x2="6.5" y2="11"/><line x1="2.5" y1="16" x2="6.5" y2="16"/><line x1="2.5" y1="21" x2="6.5" y2="21"/><line x1="25.5" y1="11" x2="29.5" y2="11"/><line x1="25.5" y1="16" x2="29.5" y2="16"/><line x1="25.5" y1="21" x2="29.5" y2="21"/></g><rect x="6.5" y="6.5" width="19" height="19" rx="4" fill="#e0e7ff" stroke="#4f46e5" stroke-width="1.8"/><rect x="9.5" y="9.5" width="13" height="13" rx="2.2" fill="#ffffff" stroke="#818cf8" stroke-width="1.2" stroke-dasharray="2 1.5"/><text x="16" y="18.6" text-anchor="middle" fill="#4338ca" font-size="8.2" font-weight="800" font-family="Pretendard, sans-serif">AI</text></svg>`,
  calendar: `<svg viewBox="0 0 28 28" fill="none" aria-hidden="true"><rect x="4" y="6" width="20" height="18" rx="3.2" fill="#ccfbf1" stroke="#0d9488" stroke-width="1.8"/><path d="M4 11.2H24" stroke="#0d9488" stroke-width="1.8"/><path d="M9.5 3.8V7.6M18.5 3.8V7.6" stroke="#0f766e" stroke-width="1.8" stroke-linecap="round"/><rect x="8.2" y="14.5" width="3.2" height="3.2" rx="0.8" fill="#0f766e"/><rect x="12.8" y="14.5" width="3.2" height="3.2" rx="0.8" fill="#0d9488"/><rect x="17.4" y="14.5" width="3.2" height="3.2" rx="0.8" fill="#0d9488"/></svg>`,
  warningTriangle: `<svg viewBox="0 0 44 44" fill="none" aria-hidden="true"><defs><linearGradient id="warnGrad" x1="22" y1="4" x2="22" y2="39" gradientUnits="userSpaceOnUse"><stop offset="0%" stop-color="#fde047"/><stop offset="55%" stop-color="#f59e0b"/><stop offset="100%" stop-color="#d97706"/></linearGradient></defs><path d="M20.1 6.8C20.9 5.3 23.1 5.3 23.9 6.8L39.6 34.8C40.4 36.2 39.4 38 37.7 38H6.3C4.6 38 3.6 36.2 4.4 34.8L20.1 6.8Z" fill="url(#warnGrad)" stroke="#92400e" stroke-width="2"/><path d="M22 15.5V25.5" stroke="#451a03" stroke-width="3" stroke-linecap="round"/><circle cx="22" cy="31.2" r="1.9" fill="#451a03"/></svg>`,
};

function svgEl(markup, cls = "kpi-svg-icon") {
  const wrap = node("div", null, cls);
  wrap.innerHTML = markup;
  return wrap;
}

function renderSummary() {
  $("summary").replaceChildren();
  let aiStatus = "미분석";
  let fakeCaseCount = 0, unconfirmedCount = 0;
  const docs = state.result?.documents || [];
  for (const d of docs) {
    if (d.ai_detector_result?.verdict === "AI_FULL_GENERATION_LIKELY") {
      aiStatus = "AI 전체 작성 의심";
    } else if (d.ai_detector_result?.verdict === "AI_PARTIAL_GENERATION" && aiStatus !== "AI 전체 작성 의심") {
      aiStatus = "일부 AI 작성";
    } else if (d.ai_detector_result?.verdict === "HUMAN_AUTHORED_LIKELY" && aiStatus === "미분석") {
      aiStatus = "인간 작성 유력";
    }
    // 확인하지 못한 인용과 성립 불가한 인용을 한 숫자에 섞지 않는다.
    // 공식 DB 확인 완료 판례는 미확인 카운트에 포함하지 않는다.
    for (const row of d.ai_hallucination_table || []) {
      if (row.basis === "FABRICATION_SUSPECTED") fakeCaseCount += 1;
      else if (row.basis !== "OFFICIAL_CONFIRMED") unconfirmedCount += 1;
    }
  }
  if (aiStatus === "미분석" && state.findings.some(f => f.type === "AI_FULL_GENERATION_SUSPECTED")) {
    aiStatus = "AI 전체 작성 의심";
  }

  const sourceCount = fakeCaseCount + unconfirmedCount;
  const legalCount = state.reviewTierCounts ? state.reviewTierCounts[3] : null;
  const totalDocs = state.documents.length || state.project?.document_count || 0;
  const includedDocs = state.documents.length ? state.documents.filter(d => d.included_in_verification).length : totalDocs;

  // 1열(좌측): 검토 자료 현황 카드 (#overviewScopeCard)
  const scopeCard = $("overviewScopeCard");
  if (scopeCard) {
    scopeCard.replaceChildren();
    scopeCard.append(
      svgEl(TEMPLATE_A_SVGS.layers, "metric-icon-box icon-mint"),
      (() => {
        const body = node("div", null, "metric-content");
        body.append(
          node("span", "검토 대상 자료", "scope-card-title"),
          node("strong", `${includedDocs} / ${totalDocs}`, "scope-card-value"),
          node("small", `검토 포함 ${includedDocs}건 · 제외 ${totalDocs - includedDocs}건`, "metric-hint")
        );
        return body;
      })()
    );
    scopeCard.onclick = () => switchTab("documents");
  }

  // 2~5열(#summary): 하단 탭 순서(AI 작성·보안 진단 → 출처 미확인 인용 → 법률적으로 무리한 주장 → Time Table)와 일치시킨다.
  const aiHintState = !state.run ? "대기" : state.run.state === "PARTIAL_COMPLETED" ? "일부 미확인" : "완료";
  const timelineCount = Array.isArray(state.run?.timeline) ? state.run.timeline.length : 0;
  const timelineCard = (() => {
    const runState = state.run?.state;
    if (!state.run) return ["—", "검증 후 집계"];
    if (runState === "COMPLETED") return ["완료", `사실관계 정리 총 ${timelineCount}건`];
    if (runState === "PARTIAL_COMPLETED") return ["일부 미확인", `사실관계 정리 ${timelineCount}건 (일부 미확인)`];
    if (runState === "FAILED" || runState === "CANCELLED") {
      return [label(runState), timelineCount > 0 ? `중단 전 추출 ${timelineCount}건` : "검증이 끝나지 않았습니다"];
    }
    if (runState === "QUEUED") return ["대기", "검증 대기 중"];
    return ["진행 중", timelineCount > 0 ? `${label(runState)} · 현재 ${timelineCount}건` : `${label(runState)} · 정리 중`];
  })();
  const metrics = [
    ["AI 작성·보안 진단", state.run ? aiStatus : "—", `판정 · ${aiHintState}`, "aiChip", "metric-indigo"],
    ["출처 미확인 인용", state.run ? `${sourceCount}건` : "—", !state.run ? "검증 후 집계" : fakeCaseCount ? `사건번호 형식 오류 ${fakeCaseCount}건 포함` : `공식 DB 미확인 ${unconfirmedCount}건`, "people", "metric-amber"],
    ["법률적으로 무리한 주장", state.run && legalCount != null ? `${legalCount}건` : "—", state.run && legalCount != null ? `법리 검토 대상 ${legalCount}건` : "검증 후 집계", "shield", "metric-sky"],
    ["Time Table", timelineCard[0], timelineCard[1], "calendar", "metric-teal"],
  ];
  const tabFor = {"AI 작성·보안 진단": "ai-verification", "출처 미확인 인용": "review", "법률적으로 무리한 주장": "legal-claims", "Time Table": "timeline"};
  for (const [title, value, note, iconKey, toneCls] of metrics) {
    const el = node("div", null, `metric metric-explain ${toneCls}`);
    const body = node("div", null, "metric-content");
    body.append(node("span", title), node("strong", value));
    if (note) {
      const hint = node("small", note, "metric-hint");
      if (iconKey === "aiChip") hint.classList.add("metric-hint-pill");
      body.append(hint);
    }
    el.append(svgEl(TEMPLATE_A_SVGS[iconKey], `metric-icon-box icon-${iconKey}`), body);
    el.setAttribute("role", "button");
    el.tabIndex = 0;
    el.setAttribute("aria-label", `${title} ${value} — 해당 탭으로 이동`);
    const go = () => switchTab(tabFor[title]);
    el.addEventListener("click", go);
    el.addEventListener("keydown", event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); go(); } });
    if (title === "법률적으로 무리한 주장") el.id = "metricLegalClaims";
    $("summary").append(el);
  }
  // 완료가 아닐 때만 실행 상태를 한 줄로 알린다(V1.0.0 D2). 진행 중은 진행 막대가 따로 보인다.
  if (state.run && ["PARTIAL_COMPLETED", "FAILED", "CANCELLED"].includes(state.run.state)) {
    const line = node("p", null, "run-status-line");
    // TK-264: 아래 '확인하지 못한 범위' 카드와 같은 기준으로 센다(적용성 판단만 남은 인용은 세지 않는다).
    const unverifiedItemsCount = (state.run.unverified_items || []).filter(item => isTrulyUnverified(item)).length;
    line.append(node("strong", `${label(state.run.state)}: `),
      document.createTextNode(state.run.state === "PARTIAL_COMPLETED" ? `${unverifiedItemsCount}건을 확인하지 못했습니다. ` : "검증이 끝나지 않았습니다. "));
    line.append(button("사유 보기", action(explainRunStatus), "link-button small"));
    $("summary").append(line);
  }
  renderTemplateAOverview({aiStatus, fakeCaseCount, unconfirmedCount, sourceCount, legalCount: legalCount ?? 0, includedDocs, totalDocs});
}

function renderTemplateAOverview(stats) {
  const root = $("templateAOverview");
  if (!root) return;
  root.replaceChildren();

  // 확인 사항 패널: 개요 폭 전체의 낮은 띠(왼쪽 제목, 오른쪽 사유 카드). 사용자 11-14 배치안 A.
  const midGrid = node("div", null, "overview-mid-grid");

  // 좌측 경고 패널
  const warnCard = node("article", null, "overview-warning-card");
  const reasons = [];
  // TK-171 보완 D4: 사유마다 그 지표의 값만 쓴다(출처 미확인 인용 · 자동 확인 미완료 · 법률적으로 무리한 주장을 섞지 않는다).
  if (state.run && stats.sourceCount > 0) {
    reasons.push({
      title: `공식 원문으로 확인하지 못한 인용 ${stats.sourceCount}건`,
      desc: "인용된 법령·판례 가운데 공식 DB에서 원문을 확인하지 못한 항목입니다. 존재하지 않는다는 뜻은 아닙니다.",
      tab: "review",
    });
  }
  // TK-264: 적용성 판단만 남은 인용은 '자동 확인을 끝내지 못한 항목'으로 세지 않는다.
  const unverifiedCount = state.run ? (state.run.unverified_items || []).filter(item => isTrulyUnverified(item)).length : 0;
  if (unverifiedCount > 0) {
    reasons.push({
      title: `자동 확인을 끝내지 못한 항목 ${unverifiedCount}건`,
      desc: "조회 실패·범위 밖 등으로 자동 검증이 끝나지 않은 항목입니다. 사유는 검증 결과에서 확인합니다.",
      tab: "review",
    });
  }
  if (state.run && stats.legalCount > 0) {
    reasons.push({
      title: `법률적으로 무리한 주장 ${stats.legalCount}건`,
      desc: "판례·법령 취지와 맞지 않거나 참고자료와 모순되는 주장입니다. 위법 판단이 아니라 검토 대상입니다.",
      tab: "legal-claims",
    });
  }
  const needsReview = reasons.length > 0;
  if (!reasons.length) {
    reasons.push(
      {
        title: state.run ? "출처 및 판례·법령 원문 대조 확인" : `검토 대상 자료 ${stats.includedDocs}건 검증 대기`,
        desc: state.run ? "검증 결과 탭에서 세부 판례·법령 인용 내역과 원문 대조 결과를 확인하세요." : "우측 상단의 ‘검증 시작’ 버튼을 눌러 자동 검증과 전문가 검토 항목을 생성하십시오.",
        tab: "review",
      },
      {
        title: "법률적 주장 타당성 및 AI 작성·보안 진단",
        desc: "문서 내 법리 전개 타당성과 AI 작성 가능성·보안 진단 결과를 함께 검토할 수 있습니다.",
        tab: "legal-claims",
      }
    );
  }

  const warnHead = node("div", null, "overview-warning-head");
  const warnTitleBox = node("div", null, "overview-warning-titlebox");
  const headline = needsReview
    ? `확인이 필요한 사항 ${reasons.length}가지`
    : "검토 안내 — 주요 확인 항목";
  warnTitleBox.append(
    node("h3", headline),
    node("p", needsReview ? "자동 검증에서 찾은 문제와 확인하지 못한 항목입니다. 눌러서 내용을 보세요."
      : state.run ? "자동 검증에서 따로 표시할 사항이 없습니다. 세부 결과는 각 탭에서 확인합니다."
      : "아직 검증하지 않았습니다. 검증을 시작하면 확인이 필요한 사항이 여기에 모입니다.")
  );
  warnHead.append(svgEl(TEMPLATE_A_SVGS.warningTriangle, "overview-warn-icon"), warnTitleBox);

  const warnBody = node("div", null, "overview-warning-body");
  const reasonList = node("div", null, "overview-reason-list");
  reasons.slice(0, 3).forEach((r, idx) => {
    const item = node("div", null, "overview-reason-item");
    item.setAttribute("role", "button");
    item.tabIndex = 0;
    const num = node("span", String(idx + 1), "overview-reason-num");
    const txt = node("div", null, "overview-reason-text");
    txt.append(node("strong", r.title), node("p", r.desc));
    item.append(num, txt);
    item.onclick = () => switchTab(r.tab);
    item.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); switchTab(r.tab); } };
    reasonList.append(item);
  });
  warnBody.append(reasonList);
  warnCard.append(warnHead, warnBody);

  // 사용자 11-14: 최근 작업 활동·핵심 기능 바로가기는 현재 화면에 없는 기능·배치라 넣지 않는다(확인 사항 패널만).
  midGrid.append(warnCard);

  root.append(midGrid);
  icons();
}

// 제9.2장. 차단 사유와 확인 사유를 상태값과 함께 보여준다.
// 상태값만 있으면 무엇을 고쳐야 하는지 알 수 없다.
// V1.0.0 D3: 배포 판정(배포가능 상태·차단 사유·검증위험 지수)은 화면에 표시하지 않는다(결과 JSON에는 남는다).

const PROVIDER_NAMES = {openai: "OpenAI", anthropic: "Anthropic", gemini: "Gemini"};

// 모델 ID를 사람이 읽는 이름으로. 보고서(model_opinions.py)와 같은 규칙이다. 모르는 형식은 ID 그대로.
function modelDisplayName(model) {
  const id = String(model || "");
  let m = id.match(/^claude-(opus|sonnet|haiku)-(\d+)(?:-(\d))?(?:-\d{8})?$/);
  if (m) return `Claude ${m[1][0].toUpperCase()}${m[1].slice(1)} ${m[2]}${m[3] ? "." + m[3] : ""}`;
  m = id.match(/^gemini-([\d.]+)-(flash|pro)(-lite)?(-preview)?$/);
  if (m) return `Gemini ${m[1]} ${m[2][0].toUpperCase()}${m[2].slice(1)}${m[3] ? " Lite" : ""}${m[4] ? " Preview" : ""}`;
  m = id.match(/^gpt-([\d.]+)(?:-([a-z]+))?$/);
  if (m) return `GPT-${m[1]}${m[2] ? " " + m[2][0].toUpperCase() + m[2].slice(1) : ""}`;
  return id;
}

function modelTitle(provider, model) {
  const head = PROVIDER_NAMES[provider] || provider;
  return model ? `${head} · ${modelDisplayName(model)}` : head;
}

function authorshipVerdict(verdict) {
  return {
    AI_FULL_GENERATION_LIKELY: ["AI 전체 작성 가능성 높음", "badge CRITICAL"],
    AI_PARTIAL_GENERATION: ["일부 AI 작성 가능성", "badge HIGH"],
    HUMAN_AUTHORED_LIKELY: ["판단 보류 · 사람 작성 근거 미확인", "badge INFO"]
  }[verdict] || ["판단 보류", "badge INFO"];
}

const MODEL_FAILURE_KOREAN = [
  { match: /MASKING_PII_DETECTED|PII_INPUT_BLOCKED/, text: "개인정보 비식별 확인 단계에서 가려지지 않은 식별 정보 가능성이 탐지되어 외부 AI 전송을 차단했습니다." },
  { match: /REQUEST_WIRING_CONTRACT|INPUT_CONTRACT_VIOLATION/, text: "외부 AI 입력 형식 검증 기준을 충족하지 못해 전송을 보류했습니다." },
  { match: /STATIC_PROMPT_FALSE_POSITIVE/, text: "시스템 프롬프트 보호 점검 중 오탐이 발생해 전송을 보류했습니다." },
  { match: /INSPECTION_EXCEPTION/, text: "개인정보 보호 점검 중 오류가 발생해 안전을 위해 외부 AI 전송을 차단했습니다." },
  { match: /INPUT_PRIVACY_BLOCKED/, text: "개인정보 보호 입력 점검을 통과하지 못해 외부 AI 전송을 차단했습니다." },
  { match: /PROVIDER_POLICY_BLOCKED/, text: "프로젝트 또는 기관의 외부 AI 이용 정책에 따라 호출이 제한되었습니다." },
  { match: /PROVIDER_TIMEOUT/, text: "AI 모델 응답 시간이 초과되어 이번 교차검증에 참여하지 못했습니다." },
  { match: /PROVIDER_EXCEPTION/, text: "AI 모델 호출 중 통신 오류가 발생해 이번 교차검증에 참여하지 못했습니다." },
  { match: /EMPTY_RESPONSE/, text: "AI 모델이 빈 응답을 반환해 판정에 반영하지 못했습니다." },
  { match: /\bHTTP\s*429\b/i, text: "AI 서비스 호출 한도를 일시적으로 초과해 응답하지 못했습니다." },
];

function humanizeModelFailureReason(why) {
  const raw = String(why || "").trim();
  if (!raw) return "AI 모델이 응답하지 못해 이번 교차검증에 참여하지 못했습니다.";
  for (const rule of MODEL_FAILURE_KOREAN) {
    if (rule.match.test(raw)) return rule.text;
  }
  const cleaned = friendlyText(raw).replace(/\b[A-Z][A-Z0-9_]{3,}\b/g, code => labels[code] || "내부 점검 항목");
  return cleaned;
}

// 교차검증에 참여한 모델마다 결론·점수·설명을 모두 보인다. 응답하지 못한 모델은 사유와 함께 둔다.
function modelOpinions(opinions, failures, failureModels = {}) {
  const box = node("div", null, "model-opinions");
  // TK-264: 응답 수는 아래 블록 수로 보인다. 불참이 있을 때만 적는다.
  box.append(node("h4", `모델별 판정${failures.length ? ` · ${failures.length}개 불참` : ""}`));
  // 넓은 화면에서는 모델 블록을 가로로 나란히 둔다.
  const grid = node("div", null, "model-opinions-list");
  box.append(grid);
  for (const o of opinions) {
    const [verdictLabel, badgeClass] = authorshipVerdict(o.verdict);
    const block = node("div", null, "model-opinion");
    const head = node("div", null, "model-opinion-head");
    head.append(node("strong", modelTitle(o.provider, o.model)), node("span", verdictLabel, badgeClass),
                // TK-264: 모델명은 제목에 이미 있으므로 점수만 적는다.
                node("small", `${Math.round((o.score || 0) * 100)}%`, "muted model-score"));
    block.append(head);
    if (o.admissibility_note || o.verdict === "HUMAN_AUTHORED_LIKELY") {
      block.append(node("p", o.admissibility_note || "문체와 AI 흔적 부재만으로 사람 작성이라고 확인할 수 없습니다. 아래는 모델의 원래 설명입니다.", "muted"));
    }
    const list = node("ul", null, "reason-list");
    for (const r of o.reasons || []) list.append(node("li", r));
    if (!(o.reasons || []).length) list.append(node("li", "설명 없음", "muted"));
    block.append(list);
    grid.append(block);
  }
  // V1.0.0 D4: 판별은 두 모델에 묻고 엇갈릴 때만 세 번째에 묻는다. 부르지 않은 모델은 사유를 적는다.
  const asked = new Set([...opinions.map(o => o.provider), ...failures.map(([p]) => p)]);
  if (opinions.length >= 2 && !asked.has("gemini")) {
    const agreed = new Set(opinions.map(o => o.verdict)).size === 1;
    box.append(node("p", agreed ? "두 모델의 판정이 같아 세 번째 모델(Gemini)에는 묻지 않았습니다." : "세 번째 모델(Gemini)은 이번 실행에서 호출하지 않았습니다.", "muted model-skip-note"));
  }
  for (const [provider, why] of failures) {
    const block = node("div", null, "model-opinion model-opinion-failed");
    const head = node("div", null, "model-opinion-head");
    head.append(node("strong", modelTitle(provider, failureModels[provider])), node("span", "응답 없음", "badge INFO"));
    block.append(head, node("p", humanizeModelFailureReason(why), "muted"));
    grid.append(block);
  }
  return box;
}

const LAYER_NAMES = {visible_text: "본문", ocr_layer: "OCR 인식 글자", hidden_text: "숨김 글자", metadata: "문서 속성(메타데이터)",
                     annotation: "주석", comment: "메모", form_field: "입력란", image_alt: "이미지 설명",
                     // V1.0.0 D6: 스캐너가 실제로 내는 층 이름(scanner.scanned_paths) 중 한글 이름이 없던 것
                     encoded_text: "인코딩된 문자열", outline: "북마크(개요)", text: "본문", actual_text: "대체 글자",
                     form_fields: "입력란", attachment: "첨부 파일", embedded_files: "내장 파일", image_ocr: "이미지 OCR",
                     independent_ocr: "독립 OCR", page_labels: "쪽 번호 표시"};
const RISK_NAMES = {CRITICAL: "매우 높음", HIGH: "높음", MEDIUM: "보통", LOW: "낮음", NONE: "없음"};
const INJECTION_CHECKS = ["본문·숨김 글자의 지시형 문구(AI에게 판단을 바꾸라는 명령)", "문서 속성(메타데이터)의 지시문",
  "보이지 않는 문자", "부호로 바꿔 감춘 문자열", "화면 글자와 내부 글자 층의 불일치", "이미지 속 글자의 지시문"];

// 프롬프트 인젝션 판정 근거: 무엇을 검사했고, 무엇이 나왔고, 왜 그 결론인지 문서별로 보인다.
function injectionCard(docs, hasQuarantine, findings) {
  const card = node("div", null, "summary-card summary-card-wide");
  card.append(node("h3", "프롬프트 인젝션 속임수 검증"));
  if (!state.run || !docs.length) {
    card.append(node("p", state.run ? "검증 완료 후 결과를 표시합니다." : "미실행", "muted"));
    return card;
  }
  card.append(hasQuarantine
    ? node("p", "프롬프트 인젝션 속임수 검증: AI 판단 왜곡 지시문이 탐지되어 지시문 구간만 AI 입력·참고자료 자동 등록에서 격리하고, 나머지 본문 내용 검토는 정상 수행했습니다.", "danger-text")
    : node("p", "정상 · AI의 판단을 바꾸려는 숨은 지시문이 없습니다.", "safe-text"));
  // TK-264: 판정 근거는 접어 두고, 탐지·격리가 있을 때만 펼쳐 보인다.
  const anyFound = hasQuarantine || docs.some(d => (d.findings || []).some(f => f.engine === "adversarial_engine"));
  const basis = node("details", null, "injection-basis more");
  basis.open = anyFound;
  basis.append(node("summary", "무엇을 검사했나요"));
  basis.append(node("h4", "판정 근거"));
  basis.append(node("p", `검사 항목: ${INJECTION_CHECKS.join(" · ")}. 격리 기준: 기계 지시문 중 심각도 높음 이상이 1건이라도 있으면 지시문 구간을 격리하고 나머지 본문만 검토합니다.`, "muted"));
  for (const d of docs) {
    const adversarial = d.engine_data?.adversarial || {};
    const found = (d.findings || []).filter(f => f.engine === "adversarial_engine");
    const block = node("div", null, "injection-doc");
    const layers = (adversarial.scanned_layers || []).map(l => LAYER_NAMES[l] || l).join(", ") || "기록 없음";
    block.append(node("strong", d.filename || "문서"),
      node("p", `검사한 층: ${layers} · 탐지 후보 ${found.length}건 · 위험도 ${RISK_NAMES[adversarial.adversarial_risk] || adversarial.adversarial_risk || "기록 없음"} · ${d.quarantined ? "지시문 구간 격리됨 (본문 검토 진행)" : "격리 안 함"}`));
    if (found.length) {
      const list = node("ul", null, "reason-list");
      for (const f of found) {
        const where = f.page ? `${f.page}면 · ` : "";
        list.append(node("li", `${where}${friendlyText(f.title || label(f.type))} (심각도 ${label(f.severity)}) — ${friendlyText(f.detail || "")}`));
      }
      block.append(list);
    } else {
      block.append(node("p", "위 항목 어디에서도 지시형 문구나 감춘 문자열이 발견되지 않았습니다.", "muted"));
    }
    basis.append(block);
  }
  card.append(basis);

  // P1: 프롬프트 인젝션(INJECTION_DEFENSE) 범주의 finding 목록도 카드가 하나씩 보여준다
  const injFindings = (findings || state.findings || []).filter(isInjectionDefenseFinding);
  if (injFindings.length > 0) {
    card.append(node("h4", "프롬프트 인젝션 탐지 세부 항목"));
    const list = node("ul", null, "security-finding-list injection-finding-list");
    for (const f of injFindings) {
      const item = node("li", null, "security-finding-item");
      const titleBtn = button(null, () => openFinding(f), "link-button");
      titleBtn.append(
        node("span", label(f.severity), `badge ${f.severity}`),
        node("strong", ` ${friendlyText(f.title)}`)
      );
      item.append(titleBtn, node("small", friendlyText(f.detail), "muted"));
      list.append(item);
    }
    card.append(list);
  }
  return card;
}

function renderHallucinationSummary(rows) {
  const summary = $("hallucinationSummary");
  if (!summary) return;
  if (!state.run) { summary.textContent = "미실행"; summary.className = "muted"; return; }
  if (!rows.length) {
    summary.textContent = "공식 소스에서 확인되지 않는 판례가 발견되지 않았습니다.";
    summary.className = "safe-text";
    return;
  }
  const count = basis => rows.filter(r => (r.basis || "UNCONFIRMED") === basis).length;
  const parts = [
    ["성립할 수 없는 사건번호", count("FABRICATION_SUSPECTED")],
    ["판례 취지 왜곡", count("CONTRADICTION")],
    ["사실관계 및 적용 차이", count("DISTINGUISHABLE")],
    ["인용 내용 불일치", count("CONTENT_MISMATCH")],
    ["공식 DB 미확인", count("UNCONFIRMED")],
    ["공식 DB 확인 완료", count("OFFICIAL_CONFIRMED")]
  ].filter(([, n]) => n).map(([name, n]) => `${name} ${n}건`);
  const problemCount = rows.filter(r => r.basis !== "OFFICIAL_CONFIRMED").length;
  if (problemCount > 0) {
    summary.textContent = `검토할 인용·주장은 총 ${rows.length}건입니다(${parts.join(", ")}).` +
      (count("UNCONFIRMED") ? " 공식 DB 미확인은 없는 판례·결정이라는 뜻이 아니므로 원문으로 확인해 주세요." : "");
    summary.className = "warning-text";

  } else {
    summary.textContent = `인용한 판례·근거가 공식 DB와 일치합니다(${parts.join(", ")}).`;
    summary.className = "safe-text";
  }
}

function referenceSection(docs) {
  const library = state.result?.run_manifest?.reference_library;
  if (!library) return null;
  const section = node("section", null, "detail-section reference-section");
  if (library.status === "DISABLED") {
    if (!library.health) return null;
    const keys = library.health.credentials_configured || {};
    section.append(node("h3", "주요 참고문헌 검토 결과"), node("p", `비활성 · 폴더 설정 없음(${library.health.disabled_reason || "설정 없음"}) · 인증 설정 ${keys.api_key ? "API 키 있음" : keys.service_account_file ? "서비스 계정 있음" : "없음"}`, "muted"));
    return section;
  }
  const statuses = {READY: "동기화 완료", PARTIAL: "부분 처리·제한 있음", UNAVAILABLE: "연결·조회 실패",
    ADVISORY_REVIEWED: "근거 인용 대조 · AI 참고 의견", NO_MATCH: "관련 근거 미검색",
    REVIEWED_NO_ADVICE: "AI 대조 응답 완료 · 추가 의견 없음(적법성 확인 아님)",
    NOT_RELEVANT: "관련 자료 없음 · Drive 자료 미활용",
    INCOMPLETE_COVERAGE: "관련 자료 검토 범위 미완결",
    RETRIEVED_ONLY: "검색 완료 · AI 대조 미실행", UNVERIFIED: "대조 미완료", SKIPPED: "대조 제외"};
  const completenessLabel = library.read_completeness === "READY_WITH_UNREADABLE" ? " (읽을 수 있는 쪽 완독 · 확인된 미독 있음)" : "";
  // TK-264: 색인 수·동기화 상태를 한 문장으로 적는다. 정상(READY)이면 상태 낱말은 생략한다.
  const seen = library.files_seen || 0, indexed = library.files_indexed || 0;
  const readText = seen && indexed >= seen ? `${seen}건을 모두 읽었습니다` : `${seen}건 중 ${indexed}건을 읽었습니다`;
  const statusText = library.status === "READY" ? "" : `${statuses[library.status] || library.status} · `;
  section.append(node("h3", "주요 참고문헌 검토 결과"), node("p", `${statusText}${readText} · ${koreanTime(library.checked_at)} 기준`, "reference-read-line"));
  const unreadable = library.unreadable_summary;
  if (unreadable && unreadable.pages > 0) {
    const causeLabels = {
      OCR_UNAVAILABLE: "글자 인식 불가",
      OCR_LOW_QUALITY: "스캔 품질 낮음",
      BUDGET_EXHAUSTED: "처리 한도 초과",
      READ_TIMEOUT: "읽기 시간 초과",
      PARSE_FAILED: "파일 해석 실패",
      CONTENT_NO_TEXT: "글자 없는 쪽",
    };
    const parts = Object.entries(unreadable.by_cause || {})
      .filter(([, cnt]) => cnt > 0)
      .map(([k, cnt]) => `${causeLabels[k] || k} ${cnt}쪽`);
    const causeText = parts.length ? ` (${parts.join(", ")})` : "";
    section.append(node("p", `${unreadable.files}건의 ${unreadable.pages}쪽은 읽지 못했습니다${causeText}`, "warning-text"));
  }
  const health = library.health;
  // TK-264: 연결 기록은 문제가 있을 때만 보인다(정상일 때는 화면에 쓸모가 없다).
  if (health && (library.status !== "READY" || !health.listing_succeeded || health.http_errors > 0)) {
    section.append(node("p", `연결 점검 · 인증 ${CREDENTIAL_MODES[health.credential_mode] || health.credential_mode || "없음"} · 목록 조회 ${health.listing_succeeded ? "성공" : "실패"} · API 호출 ${health.http_calls}건(오류 ${health.http_errors}건) · 동기화 ${Math.round((health.sync_ms || 0) / 100) / 10}초`, "muted"));
  }
  if (library.duplicates?.length) {
    const details = bindReferenceDetails(node("details"), "duplicates");
    const bytes = library.duplicates.reduce((sum, g) => sum + (g.reclaimable_bytes || 0), 0);
    details.append(node("summary", `중복 사본 ${library.duplicates.length}묶음 · 삭제 시 ${Math.round(bytes / 1048576)}MB 절약 (내용 동일, 보존본 1개만 색인)`));
    for (const group of library.duplicates) {
      details.append(node("p", `보존: ${[group.keep.folder_path, group.keep.name].filter(Boolean).join("/")}`, "muted"));
      for (const copy of group.delete_candidates) {
        const link = node("a", `삭제 후보: ${[copy.folder_path, copy.name].filter(Boolean).join("/")}`);
        if (/^[A-Za-z0-9_-]{10,200}$/.test(copy.file_id || "")) {
          link.href = `https://drive.google.com/file/d/${copy.file_id}/view`;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
        }
        details.append(link);
      }
    }
    section.append(details);
  }
  const recordedIds = new Set((library.inventory || []).map(item => item.file_id).filter(Boolean));
  const generalIssues = (library.issues || []).filter(issue => !issue.file_id || !recordedIds.has(issue.file_id));
  if (generalIssues.length) {
    const details = bindReferenceDetails(node("details"), "general-issues");
    details.append(node("summary", `공통·기타 제한 ${generalIssues.length}건`));
    for (const issue of generalIssues) details.append(node("p", `${issue.name || issue.file_id || "Drive"}: ${friendlyText(issue.reason)}`));
    section.append(details);
  }
  if (library.inventory?.length) {
    // TK-264: 읽지 못한 쪽·제한이 있는 자료만 먼저 보이고, 문제없이 읽은 자료는 이름만 접어 둔다. 내부 상태 코드는 적지 않는다.
    const pageSummary = pages => pages.length > 4 ? `${pages.slice(0, 3).join(", ")}쪽 외 ${pages.length - 3}쪽` : `${pages.join(", ")}쪽`;
    const rows = library.inventory.slice(0, 100).map(item => {
      const reasons = [...new Set([item.reason, ...(library.issues || []).filter(i => i.file_id === item.file_id).map(i => i.reason)].filter(Boolean))]
        .map(friendlyText).filter(r => r && !/^[A-Z][A-Z0-9_]+$/.test(r));
      const missing = item.no_text_pages || [], excluded = item.excluded_pages || [];
      const limited = missing.length > 0 || excluded.length > 0 || (item.status && item.status !== "READY")
        || (item.pages && (item.read_pages || 0) + missing.length + excluded.length < item.pages);
      return {item, reasons, missing, excluded, limited, name: [item.folder_path, item.name].filter(Boolean).join("/")};
    });
    const limitedRows = rows.filter(r => r.limited), cleanRows = rows.filter(r => !r.limited);
    const details = bindReferenceDetails(node("details"), "inventory");
    details.append(node("summary", limitedRows.length ? `읽지 못한 쪽이 있는 자료 ${limitedRows.length}건` : `읽은 자료 ${cleanRows.length}건`));
    if (limitedRows.length) {
      const list = node("ul", null, "ref-list");
      for (const r of limitedRows) {
        const li = node("li");
        const count = r.missing.length ? `${r.item.pages || "?"}쪽 중 ${r.missing.length}쪽` : (r.item.status && r.item.status !== "READY" ? refWord(r.item.status) : "일부 제한");
        li.append(node("span", r.name, "ref-name"), node("span", count, "ref-count"));
        const notes = [];
        if (r.missing.length) notes.push(`읽지 못한 쪽: ${pageSummary(r.missing)}`);
        if (r.excluded.length) notes.push(`보안 제외 쪽: ${pageSummary(r.excluded)}`);
        if (r.reasons.length) notes.push(r.reasons.join(" · "));
        if (r.item.coverage_note) notes.push(r.item.coverage_note);
        if (notes.length) li.append(node("span", notes.join(" · "), "ref-pages"));
        // 쪽 번호 전체는 마우스를 올리면 보인다(결과 JSON에도 있다).
        if (r.missing.length || r.excluded.length) li.title = [r.missing.length ? `읽지 못한 쪽: ${r.missing.join(", ")}` : "", r.excluded.length ? `보안 제외 쪽: ${r.excluded.join(", ")}` : ""].filter(Boolean).join(" / ");
        list.append(li);
      }
      details.append(list);
    }
    section.append(details);
    if (cleanRows.length) {
      const names = node("p", cleanRows.map(r => r.name).join(" · "), "muted ref-clean");
      if (limitedRows.length) {
        const clean = bindReferenceDetails(node("details", null, "more"), "inventory-clean");
        clean.append(node("summary", `문제없이 읽은 자료 ${cleanRows.length}건`), names);
        section.append(clean);
      } else details.append(names);
    }
    if (library.inventory.length > 100) section.append(node("p", "100건을 넘는 자료의 기록은 결과 JSON에 있습니다.", "muted"));
  }
  for (let docIdx = 0; docIdx < docs.length; docIdx++) {
    const doc = docs[docIdx];
    const review = doc.engine_data?.rag;
    if (!review) continue;
    const details = bindReferenceDetails(node("details"), `doc:${doc.document_id || doc.id || doc.filename || docIdx}`);
    const isReviewFailed = review.status === "UNVERIFIED" || review.reason === "REFERENCE_REVIEW_FAILED";
    const statusLabel = isReviewFailed ? "대조 실패(미검토)" : (statuses[review.status] || review.status);
    details.append(node("summary", `${doc.filename}: ${statusLabel}`));
    if (isReviewFailed) {
      const errSuffix = review.error ? ` (${review.error})` : "";
      details.append(node("p", `참고자료 대조 자체가 실패했습니다 — 사유: ${friendlyText(review.reason || "REFERENCE_REVIEW_FAILED")}${errSuffix}`, "warning-text"));
      details.append(node("p", "미검토 범위: 이 문서의 Drive 참고자료 대조 전체가 완료되지 않았습니다('검토했으나 근거 없음'과 다름).", "warning-text"));
    }
    if (review.claim_coverage && typeof review.claim_coverage.eligible_claims === "number") {
      const c = review.claim_coverage;
      const pct = c.eligible_claims > 0 ? Math.round(((c.linked_claims || 0) / c.eligible_claims) * 100) : 0;
      details.append(node("p", `참고자료 대조율: 대조 대상 ${c.eligible_claims}건 중 ${c.linked_claims || 0}건 완료 (${pct}%)`, "coverage-text"));
    }
    if (review.reason) details.append(node("p", friendlyText(review.reason).replace(/:/g, " — "), "muted"));
    if (typeof review.model_response_accepted === "boolean") {
      details.append(node("p", `모델 호출 ${review.model_executed ? "있음" : "없음"} · 응답 채택 ${review.model_response_accepted ? "성공" : "미완료"} · 근거 확인 의견 ${(review.observations || []).length}건 · 제외 의견 ${(review.rejected_observations || []).length}건`, "muted"));
      if (review.model_executed && !review.review_completed) details.append(node("p", "일부 입력 또는 모델 응답의 검토가 완료되지 않았습니다.", "warning-text"));
    }
    if (review.document_truncated) details.append(node("p", "문서 앞부분 12,000자 기준 검색·대조", "warning-text"));
    const selection = review.selection;
    if (selection) {
      if (selection.coverage === "INCOMPLETE_COVERAGE") {
        details.append(node("p", "관련 후보 자료가 미처리 또는 일부만 읽힌 상태입니다. 관련 자료가 없다는 뜻이 아닙니다.", "warning-text"));
        details.append(node("p", `미처리 후보 ${(selection.unreviewed_candidates || []).length}건의 제한 사유는 위 자료별 처리 기록을 참조합니다.`, "muted"));
        for (const item of (selection.unreviewed_candidates || []).filter(i => !recordedIds.has(i.file_id)).slice(0, 50)) {
          details.append(node("p", `${[item.folder_path, item.name].filter(Boolean).join("/")} · ${refWord(item.status)} · ${friendlyText(item.reason)}`, "muted"));
        }
        details.append(node("p", "미처리 자료는 다음 분석에서 재확인합니다. 자동 백그라운드 작업은 예약되지 않았습니다.", "muted"));
      }
      details.append(node("p", `자료 선정: ${selection.decision === "USED" ? "관련 자료 사용" : "Drive 자료 미활용"} · 후보 ${selection.candidates_total || 0}개 중 ${selection.files_selected || 0}개 선정 (${friendlyText(selection.reason)})`, "muted"));
      for (const item of selection.priority_references || []) {
        details.append(node("p", `분야 표준판례집: ${item.title} · ${item.searched ? "개별 본문 검색 완료" : "개별 검색 미실행: " + (item.search_reason ? refWord(item.search_reason) : "기록 없음")} · ${item.selected ? "발췌 사용" : "발췌 미사용(관련성·발췌 한도 확인 필요)"}`, "muted"));
      }
      for (const candidate of (selection.candidates || []).slice(0, 5)) {
        details.append(node("p", `${candidate.selected ? "선정" : "제외"} · ${friendlyText([candidate.folder_path, candidate.title].filter(Boolean).join("/"))} · 본문 ${candidate.text_coverage} · 폴더·파일명 ${candidate.name_coverage} · 점수 ${candidate.file_score}`, "muted"));
      }
      if ((selection.candidates || []).length > 5) details.append(node("p", `나머지 ${selection.candidates.length - 5}개 후보는 결과 JSON에 기록되어 있습니다.`, "muted"));
    }
    for (const source of review.sources || []) {
      const link = node("a", `${source.source_id}: ${friendlyText(source.title)} · ${source.page_numbers_reliable === false ? "텍스트 구간 " + source.page + " (원본 쪽 미확인)" : source.page + "쪽"}`);
      if (/^[A-Za-z0-9_-]{10,200}$/.test(source.file_id || "")) {
        link.href = `https://drive.google.com/file/d/${source.file_id}/view`;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
      }
      details.append(link, node("p", `수정 ${koreanTime(source.modified_time)} · SHA-256 ${source.sha256}`, "muted"), node("blockquote", source.text));
    }
    for (const item of review.observations || []) {
      details.append(node("p", `문서: ${item.claim_quote}`), node("blockquote", `${item.source_id}: ${item.source_quote}`),
        node("p", `AI 참고 의견: ${friendlyText(item.explanation)}`));
    }
    for (const calc of review.contract_review?.calculations || []) {
      const values = calc.outputs || {};
      details.append(node("h4", "자료 기반 조건부 검산"),
        node("p", `${values.delay_days}일 × ${values.daily_penalty}원 = ${values.penalty}원`),
        node("p", calc.note, "muted"));
      if (!calc.stated_days_match) details.append(node("p", `기록의 ${calc.stated_days}일과 날짜 검산 결과가 다릅니다.`, "warning-text"));
    }
    if (review.input?.contract_version) details.append(node("p",
      `입력 범위: 본문·표 ${review.input.inspected_chars}자 · 길이 제한 제외 ${review.input.omitted_chars}자 · 기타 제외 블록 ${(review.input.excluded_segments || review.input.excluded_blocks || []).length}개`, "muted"));
    if (review.observation_limit_reached) details.append(node("p", "의견 5건 한도 도달 · 전체 주장 검토 완료 아님", "warning-text"));
    section.append(details);
  }
  return section;
}

// --- 지표 세부 설명 ---------------------------------------------------------
function explainDialog(title, children) {
  const root = node("div", null, "full metric-explainer");
  root.append(...children);
  const view = workflowUI.modal(title, [root], async () => {}, true);
  view.readOnly();
  return view;
}

function countBy(items, key) {
  const counts = new Map();
  for (const item of items) counts.set(key(item), (counts.get(key(item)) || 0) + 1);
  return [...counts.entries()].sort((a, b) => b[1] - a[1]);
}

function countList(entries) {
  const list = node("ul", null, "reason-list");
  for (const [name, n] of entries) list.append(node("li", `${name}: ${n}건`));
  return list;
}

// 확인하지 못한 항목의 유형·할 일. 서버(packages/common/unverified.py TYPES)와 같은 목록이다.
const UNVERIFIED_CAUSES = [
  ["notfound", "공개 DB 조회 범위에 없음", "공식 DB가 모든 재판·결정을 싣지는 않으므로 없는 근거라고 단정할 수 없습니다. 판결문·결정문 사본으로 실제 있는지 확인하세요."],
  ["number", "사건번호가 없거나 조회 경로가 없어 찾지 못함", "서면에 적힌 정보만으로는 공식 DB에서 찾을 수 없습니다. 사건번호·안건번호와 원문 제출을 요구하세요."],
  ["content", "인용 내용을 원문과 대조하지 못함", "근거가 있다는 것은 확인했습니다. 인용한 문구가 원문과 같은지 확인하세요."],
  ["date", "적용 기준일 미입력", "프로젝트 편집에서 적용법령 기준일(사건 발생일 등)을 입력한 뒤 다시 검증하세요."],
  ["effective", "사건 당시 시행되던 조문인지 확인하지 못함", "인용한 조문의 시행일이 사건 기준일 전인지 확인하세요."],
  ["connection", "외부 출처 연결 장애·시간 초과", "잠시 뒤 ‘다시 검증’을 누르세요. 반복되면 관리자에게 알리세요."],
  ["budget", "문서의 외부 조회 시간 한도 소진", "출처 장애가 아닙니다. 인용이 많은 서면은 나누어 검증하세요."],
  ["key", "출처 접속 키 미설정·권한 없음", "관리자가 해당 출처의 접속 키를 서버에 설정해야 합니다."],
  ["unsupported", "검증 경로가 없는 인용 유형", "해당 인용은 원문을 직접 확인하세요."],
  ["page", "스캔 쪽의 글자를 읽지 못함(OCR)", "원본 화질을 높이거나 글자가 들어 있는 PDF·DOCX로 다시 올리세요."],
  ["body", "문서 본문을 추출하지 못함", "암호·손상 여부를 확인하고 PDF·DOCX·HWPX 등 다른 형식으로 다시 올리세요."],
  ["engine", "검사 단계가 오류로 끝남", "‘다시 검증’을 누르세요. 반복되면 관리자에게 알리세요."],
  ["reference", "참고자료(Drive) 대조를 마치지 못함", "참고자료 대조는 보조 의견입니다. 공식 원문 확인 결과에는 영향이 없습니다."],
  ["extra", "관련 법조문·판례 변경 추가 조회를 마치지 못함", "인용 자체의 확인 결과에는 영향이 없습니다. 필요하면 다시 검증하세요."],
  ["other", "그 밖의 사유", "아래 기록에서 사유를 확인하세요."],
];

const UNVERIFIED_KINDS = {page: "page", document: "body", document_body: "body", engine: "engine", reference_review: "reference",
  reference_library: "reference", related_authority: "extra", precedent_change: "extra"};
function unverifiedCause(item) {
  const reason = String(item.reason || "");
  if (UNVERIFIED_KINDS[item.kind]) return UNVERIFIED_KINDS[item.kind];
  if (item.revision?.status === "UNKNOWN") return "connection";
  if (item.status === "SKIPPED" || /지원하지 않습니다/.test(reason)) return "unsupported";
  if (/OC가 없거나|키|권한|401|403/.test(reason.replace(/시도:.*/, ""))) return "key";
  if (item.source_lookup?.budget_exhausted) return "budget";
  if (item.source_lookup?.retryable || /재조회|시간 한도|시간 초과|보류|연결|응답을 확보하지 못|TIMEOUT|RATE_LIMITED|조회 불가\(/.test(reason)) return "connection";
  if (/기준일이 입력되지 않았다/.test(reason)) return "date";
  if (/정확한 안건·사건번호|사건번호를 식별하지 못|공식 조회 경로가 없다|별도 공식 API 대상/.test(reason)) return "number";
  if (/대조하지 않았다|원문 대조가 더 필요|인용 대조 불가|일부만 포함/.test(reason)) return "content";
  if (/시행 중이었는지|시행기간|조문별 시행일/.test(reason)) return "effective";
  if (/찾지 못|확인되지 않|확인하지 못했다 —|일치하는 기록|공식 기록이 없|미수록|미발견|NOT_FOUND|확인 불가/.test(reason)) return "notfound";
  return "other";
}

// 공식 원문으로 확인했고 남은 것이 사건 적용 판단뿐이면 미확인이 아니다. 모든 사건에서 사람이 정하는 일이라 따로 적지 않는다
// (2027-01-01 사용자 지시). 확인 상태는 status를 먼저 본다(옛 결과의 scope는 검토 기준일 묶음으로 덮여 있다).
const ONLY_APPLIES = /사건 적용|적용성|법률 적용 결론|부칙·경과조치|기준일·조문 시행일 또는 부분 시행 조건|사건 특정 기준일\(|내용이 개정됐다/;
function isTrulyUnverified(item) {
  if (item.revision?.status === "UNKNOWN") return true;
  if (item.kind === "applicability" || item.status === "VERIFIED") return false;
  if (item.status !== "PARTIALLY_VERIFIED" && (item.status || item.scope !== "PARTIAL")) return true;
  const notes = String(item.reason || "").replace(/\s*\(부칙 내용:[\s\S]*?\.\.\.\)/g, "").split(";").map(n => n.trim()).filter(Boolean);
  return !notes.every(n => ONLY_APPLIES.test(n));
}

function unverifiedTarget(item) {
  return String(item.raw_text || item.title || "").replace(/\s+/g, " ").trim() || (item.page ? `${item.page}쪽` : "");
}

// 유형마다 한 묶음: 이름·건수, 해당 대상(같은 대상은 한 번만 적고 횟수), 할 일. 조회 기록은 접어 둔다.
// 유형을 정하지 못한 항목은 사유가 곧 내용이므로 바로 보인다.
function unverifiedTypeList(items, records = true) {
  const root = node("div", null, "unverified-types");
  for (const [key, title, action] of UNVERIFIED_CAUSES) {
    const group = items.filter(item => unverifiedCause(item) === key);
    if (!group.length) continue;
    const block = node("section", null, "unverified-cause");
    const head = node("h4", `${title} `);
    head.append(node("span", `${group.length}건`, "unverified-count"));
    block.append(head);
    const targets = countBy(group.filter(unverifiedTarget), unverifiedTarget);
    if (targets.length) {
      const list = node("ul", null, "unverified-targets");
      for (const [name, n] of targets) {
        const row = node("li", friendlyText(name));
        if (n > 1) row.append(node("span", ` ${n}곳`, "unverified-times"));
        list.append(row);
      }
      block.append(list);
    }
    block.append(node("p", action, "unverified-action"));
    const reasons = [...new Set(group.map(item => item.reason).filter(Boolean))];
    if (key === "other") block.append(...reasons.map(reason => node("p", friendlyText(reason), "unverified-reason")));
    else if (records && reasons.length) {
      const more = node("details", null, "unverified-records"), lines = node("div");
      for (const reason of reasons) lines.append(node("p", friendlyText(reason)));
      more.append(node("summary", "조회 기록"), lines);
      block.append(more);
    }
    root.append(block);
  }
  return root;
}

// 사건 기준일 이후 '인용한 그 조문'의 내용이 바뀐 경우만. 법령의 다른 조문만 개정됐으면 나오지 않는다.
function revisedProvisions(items) {
  const changed = items.filter(item => item.revision?.status === "CHANGED");
  if (!changed.length) return null;
  const rows = countBy(changed, unverifiedTarget);
  const root = node("section", null, "revised-provisions");
  root.append(node("h3", `사건 이후 내용이 바뀐 조문 ${rows.length}개`),
    node("p", "사건 당시의 조문과 현행 조문의 내용이 다릅니다. 서면이 어느 쪽 내용을 근거로 들었는지 확인하세요.", "muted"));
  for (const [name, n] of rows) {
    const {revision} = changed.find(item => unverifiedTarget(item) === name);
    const row = node("details"), compare = node("div", null, "revision-compare");
    row.append(node("summary", `${name}${n > 1 ? ` · ${n}곳` : ""}`));
    for (const [title, when, text] of [["사건 당시", revision.then_effective_from, revision.then_text], ["현행", revision.now_effective_from, revision.now_text]]) {
      const side = node("div");
      side.append(node("strong", `${title} (${when || "시행일 미확인"} 시행)`), node("p", text || "-"));
      compare.append(side);
    }
    row.append(compare);
    root.append(row);
  }
  return root;
}

function explainRunStatus() {
  const run = state.run;
  const items = run?.unverified_items || [];
  const missing = items.filter(isTrulyUnverified);
  const children = [
    node("p", run.state === "PARTIAL_COMPLETED"
      ? "‘일부 미확인’은 검증 작업은 끝까지 진행되었지만, 일부 항목을 공식 원문으로 확인하지 못했다는 뜻입니다. " +
        "확인하지 못한 항목은 ‘문제 없음’이 아니라 ‘판단 보류’이므로 아래 유형별 안내에 따라 확인하세요."
      : `현재 상태는 ‘${label(run.state)}’입니다.`),
  ];
  if (missing.length) {
    children.push(node("h3", `확인하지 못한 항목 ${missing.length}건 — 원인별`), unverifiedTypeList(missing));
  } else if (run.state === "PARTIAL_COMPLETED") {
    children.push(node("p", "확인하지 못한 항목 기록은 없습니다. 실행 중 오류가 있었는지 아래를 확인하세요.", "muted"));
  }
  if ((run.errors || []).length) {
    children.push(node("h3", `실행 중 오류 ${run.errors.length}건`), countList(run.errors.map(e => [friendlyText(e), 1])));
  }
  const sources = run.unavailable_sources || state.result?.unavailable_sources || [];
  if (sources.length) {
    children.push(node("h3", "연결되지 않은 외부 출처"));
    const list = node("ul", null, "reason-list");
    // 이번 문서의 검증에 영향을 준 출처인지 함께 적는다. 영향이 없으면 결과를 낮춰 볼 이유가 없다.
    for (const source of sources) list.append(node("li", friendlyText(`${source.name}: ${label(source.status)}${source.note ? ` — ${source.note}` : ""}` +
      (source.impact_note ? ` (${source.impact_note})` : ""))));
    children.push(list);
  }
  const revised = revisedProvisions(items);
  if (revised) children.push(revised);
  const view = explainDialog(`진행 상태: ${label(run.state)}`, children);
  if (missing.some(item => ["connection", "date"].includes(unverifiedCause(item)))) {
    children[children.length - 1].after(button("다시 검증", async () => { view.dialog?.close?.();
      document.querySelectorAll("dialog[open]").forEach(d => d.close()); await verify(); }, "primary"));
  }
}

function filteredDocuments() {
  return state.documents.filter(d => $("scopeFilter").value === "all" || d.included_in_verification === ($("scopeFilter").value === "included"));
}

function renderDocuments() {
  const docs = filteredDocuments();
  $("documentRows").replaceChildren();
  $("scopeCount").textContent = `${state.documents.filter(d=>d.included_in_verification).length}개 포함 · ${state.documents.filter(d=>!d.included_in_verification).length}개 제외`;
  $("documentEmpty").hidden = docs.length > 0;
  $("documentEmpty").textContent = state.documents.length ? "조건에 맞는 자료가 없습니다." : "등록된 자료가 없습니다.";
  for (const d of docs) {
    const tr = node("tr");
    const check = node("input");
    check.type = "checkbox";
    check.checked = state.selected.has(d.id);
    check.setAttribute("aria-label", `${d.filename} 선택`);
    check.onchange = () => {
      if (check.checked) state.selected.add(d.id);
      else state.selected.delete(d.id);
      renderSelection();
    };
    const td = node("td", null, "doc-col-check");
    td.dataset.label = "선택";
    td.append(check);
    const file = node("td", null, "doc-col-file");
    file.dataset.label = "파일명";
    file.append(button(d.filename, () => openDocument(d), "file-name"), node("small", `${Math.max(1,Math.ceil(d.size_bytes/1024))} KB · ${d.document_kind||"문서"}${d.quarantined?" · 안전 검토 필요":""}`, "file-sub"));
    const evidence = node("td", null, "doc-col-evidence");
    evidence.dataset.label = "증거번호 / 제출자";
    evidence.append(node("div", d.evidence_number || "증거번호 미지정"), node("small", label(d.submitted_by), "file-sub"));
    const scope = node("td", null, "doc-col-scope");
    scope.dataset.label = "검토 범위";
    scope.append(node("span", d.included_in_verification ? "검토에 포함" : "검토에서 제외", `badge ${d.included_in_verification?"":"excluded"}`));
    if (d.exclusion_reason) {
      const reason = node("small", d.exclusion_reason, "file-sub");
      scope.append(reason);
    }
    const controls = node("td", null, "doc-col-actions");
    controls.dataset.label = "관리";
    const group = node("div", null, "actions");
    group.append(iconButton("pencil", "자료 정보 편집", () => editDocument(d)), iconButton(d.included_in_verification ? "circle-minus" : "circle-plus", d.included_in_verification ? "검토에서 제외" : "검토에 다시 포함", () => setScope([d.id], !d.included_in_verification)));
    controls.append(group);
    tr.append(td, file, evidence, scope, controls);
    $("documentRows").append(tr);
  }
  renderSelection();
  icons();
}

function renderSelection() {
  $("bulkActions").hidden = !state.selected.size;
  $("selectedCount").textContent = `${state.selected.size}개 선택`;
  const docs = filteredDocuments();
  $("selectAll").checked = docs.length > 0 && docs.every(d => state.selected.has(d.id));
  $("selectAll").indeterminate = docs.some(d => state.selected.has(d.id)) && !$("selectAll").checked;
}
async function refreshScope() {
  const id = state.project.id;
  const p = await api(`/projects/${id}`);
  const docs = await api(`/projects/${id}/documents`);
  if (state.project?.id !== id) return;
  state.project = p;
  state.documents = docs;
  await loadProjects();
  renderProject();
}
async function setScope(ids, included) {
  const projectId = state.project.id;
  let reason = "";
  if (!included) {
    reason = await ask("검토에서 제외", "원본은 보존되며 언제든 다시 포함할 수 있습니다.", true);
    if (reason === null) return;
  }
  await api(`/projects/${projectId}/document-scope`, {
    method: "PATCH",
    body: {
      document_ids: ids,
      included_in_verification: included,
      exclusion_reason: reason
    }
  });
  state.selected.clear();
  await refreshScope();
  toast(included ? "자료를 검토에 다시 포함했습니다." : "자료를 검토에서 제외했습니다. 원본은 보존됩니다.");
}
function ask(title, message, reasonInput = false) {
  return new Promise(resolve => {
    const dialog = node("dialog");
    dialog.id = "confirmationDialog";
    dialog.setAttribute("aria-label", title);
    const form = node("form");
    form.method = "dialog";
    form.append(node("h2", title), node("p", message));
    const input = node("textarea");
    if (reasonInput) {
      const field = node("label", "제외 사유 (선택)");
      input.rows = 3;
      input.maxLength = 2000;
      input.setAttribute("aria-label", "제외 사유");
      field.append(input);
      form.append(field);
    }
    const footer = node("div", null, "dialog-footer");
    footer.append(button("취소", () => dialog.close("cancel")));
    const submit = node("button", "확인", "primary");
    submit.type = "submit";
    footer.append(submit);
    form.append(footer);
    form.addEventListener("submit", event => { event.preventDefault(); dialog.close("confirm"); });
    dialog.append(form);
    dialog.addEventListener("close", () => { const result = dialog.returnValue === "confirm" ? input.value : null; dialog.remove(); resolve(result); }, {once: true});
    document.body.append(dialog);
    dialog.showModal();
  });
}

function renderUploadStatus() {
  let area = $("uploadStatus");
  if (!area) {
    area = node("section", null, "upload-status");
    area.id = "uploadStatus";
    area.setAttribute("aria-label", "파일 등록 상태");
    area.setAttribute("aria-live", "polite");
    $("dropArea").before(area);
  }
  const batch = state.uploadBatch;
  const isInputDisabled = !isPrivacyNoticeLoaded() || !!batch?.busy;
  $("fileInput").disabled = isInputDisabled;
  document.querySelector('label[for="fileInput"]')?.setAttribute("aria-disabled", String(isInputDisabled));
  area.hidden = !batch || batch.projectId !== state.project?.id;
  if (area.hidden) return;
  area.replaceChildren();
  const registered = batch.entries.filter(entry => entry.status === "REGISTERED").length;
  const heading = node("div", null, "upload-heading");
  heading.append(node("strong", `${batch.busy ? "파일 등록 중" : "파일 등록 결과"} · ${registered}/${batch.entries.length}개 확인`));
  if (!batch.busy && batch.entries.some(entry => entry.status === "UNCONFIRMED")) {
    heading.append(iconButton("refresh-cw", "등록 내역 다시 확인", async () => {
      await reconcileUploads(batch);
      if (state.project?.id === batch.projectId) await refreshScope();
      renderUploadStatus();
    }));
  }
  area.append(heading);
  const names = {WAITING: "대기", READING: "파일 읽는 중", SENDING: "전송 중", REGISTERED: "등록 완료", FAILED: "미등록", UNCONFIRMED: "등록 확인 필요"};
  for (const entry of batch.entries) {
    const row = node("div", null, "upload-result");
    row.append(node("span", entry.name, "upload-filename"), node("strong", names[entry.status], `upload-state ${entry.status.toLowerCase()}`));
    if (entry.error) {
      row.append(node("p", entry.error.message, "upload-message"));
      const technical = node("details", null, "upload-technical");
      const details = [entry.error.code, entry.error.status ? `HTTP ${entry.error.status}` : "", entry.error.requestId ? `문의 번호: ${entry.error.requestId}` : ""].filter(Boolean);
      technical.append(node("summary", "기술 정보"), node("p", details.join(" · ")));
      row.append(technical);
    }
    area.append(row);
  }
  if (batch.refreshError) area.append(node("p", `등록 내역 조회 실패: ${batch.refreshError}`, "error"));
  icons();
}

async function prepareUpload(file) {
  let bytes;
  try {
    bytes = await file.arrayBuffer();
    if (bytes.byteLength !== file.size) throw new Error("File changed");
  } catch (error) {
    throw requestError("기기에서 파일을 읽지 못했습니다. 파일을 기기에 내려받아 저장한 뒤 다시 선택하세요.", "FILE_READ_FAILED");
  }
  // A byte snapshot avoids re-reading a changed or unavailable cloud-backed file during fetch.
  const body = new Blob([bytes], {type: file.type || "application/octet-stream"});
  const sha256 = globalThis.crypto?.subtle
    ? Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), byte => byte.toString(16).padStart(2, "0")).join("")
    : null;
  return {body, sha256};
}

async function reconcileUploads(batch) {
  try {
    const documents = await api(`/projects/${batch.projectId}/documents`, {timeoutMs: 15000});
    for (const entry of batch.entries) {
      if (entry.status === "UNCONFIRMED" && entry.sha256 && documents.some(document => document.sha256 === entry.sha256)) {
        entry.status = "REGISTERED";
        entry.error = null;
      }
    }
    batch.refreshError = null;
  } catch (error) {
    batch.refreshError = error.message;
  }
  renderUploadStatus();
}

async function upload(files) {
  const id = state.project?.id;
  if (!id || !files.length) return;
  if (!getPrivacyAck(id)) {
    pendingUploadFiles = files;
    openPrivacyDialog(true);
    return;
  }
  if (state.uploadBatch?.busy) return toast("다른 파일의 등록이 진행 중입니다.");
  const batch = {projectId: id, busy: true, entries: files.map(file => ({name: file.name, status: "WAITING"}))};
  state.uploadBatch = batch;
  renderProject();
  try {
    for (const [index, file] of files.entries()) {
      const entry = batch.entries[index];
      try {
        entry.status = "READING";
        renderUploadStatus();
        const prepared = await prepareUpload(file);
        entry.sha256 = prepared.sha256;
        const form = new FormData();
        form.append("file", prepared.body, file.name);
        form.append("privacy_ack", "true");
        entry.status = "SENDING";
        renderUploadStatus();
        await api(`/projects/${id}/documents`, {method: "POST", body: form});
        entry.status = "REGISTERED";
      } catch (error) {
        entry.status = error.uncertain ? "UNCONFIRMED" : "FAILED";
        entry.error = error;
      }
      renderUploadStatus();
    }
    if (batch.entries.some(entry => entry.status === "UNCONFIRMED")) await reconcileUploads(batch);
    if (state.project?.id === id) {
      try { await refreshScope(); } catch (error) { batch.refreshError = error.message; }
    }
  } finally {
    batch.busy = false;
    $("fileInput").value = "";
    renderProject();
    const count = batch.entries.filter(entry => entry.status === "REGISTERED").length;
    toast(`${count}개 등록 확인${count < files.length ? " · 파일별 등록 상태를 확인하세요." : ""}`);
  }
}
async function editProject(isNew = false) {
  state.editing = isNew ? null : state.project.id;
  const data = isNew ? await api("/project-defaults") : state.project;
  state.creationKey = data.creation_key || null;
  const form = $("projectForm");
  form.reset();
  for (const field of ["name", "case_number", "court", "incident_date", "verification_profile", "external_ai_policy", "memo"]) form.elements[field].value = data[field] || "";
  for (const field of ["parties", "requested_issues"]) form.elements[field].value = (data[field] || []).join("\n");
  $("projectDialogTitle").textContent = isNew ? "새 프로젝트" : "프로젝트 편집";
  $("projectSubmit").textContent = isNew ? "생성" : "저장";
  $("projectError").textContent = "";
  $("projectDialog").showModal();
}
async function saveProject(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form));
  for (const key of ["case_number", "court", "incident_date"]) data[key] = data[key] || null;
  for (const key of ["parties", "requested_issues"]) data[key] = data[key].split("\n").map(s => s.trim()).filter(Boolean);
  if (data.external_ai_policy === "ORIGINAL" && (state.editing ? state.project?.external_ai_policy : null) !== "ORIGINAL") {
    if (await ask("원문 전송 허용", "개인정보와 비밀정보를 포함한 원문이 설정된 외부 AI로 전송될 수 있습니다.") === null) return;
  }
  if (!state.editing) data.creation_key = state.creationKey;
  $("projectSubmit").disabled = true;
  try {
    const p = await api(state.editing ? `/projects/${state.editing}` : "/projects", {
      method: state.editing ? "PATCH" : "POST",
      body: data
    });
    $("projectDialog").close();
    await loadProjects();
    await openProject(p.id);
  } catch (error) {
    $("projectError").textContent = error.message;
  } finally {
    $("projectSubmit").disabled = false;
  }
}

function editDocument(d) {
  state.editDocumentId = d.id;
  for (const field of ["evidence_number", "submitted_by", "document_kind", "submitted_on"]) $("documentForm").elements[field].value = d[field] || "";
  $("documentDialog").showModal();
}
async function verify() {
  const id = state.project.id;
  $("verifyBtn").disabled = true;
  try {
    state.run = await api(`/projects/${id}/verify`, {
      method: "POST",
      body: {}
    });
    state.findings = [];
    state.result = {};
    renderProject();
    renderFindings();
    if (terminal(state.run)) await loadResults(state.generation);
    else pollRun(state.generation);
    projectTools.refresh();
  } catch (error) {
    renderProject();
    throw error;
  }
}

function renderProgressNotice() {
  const run = state.run;
  if (!run) return;
  const signature = JSON.stringify([run.state, run.stage_message, run.progress]);
  if (state.progressSeen?.runId !== run.id || state.progressSeen.signature !== signature) {
    state.progressSeen = {runId: run.id, signature, at: Date.now()};
  }
  const seconds = Math.floor((Date.now() - state.progressSeen.at) / 1000);
  const error = state.pollError?.runId === run.id;
  const authRequired = error && state.pollError.authRequired;
  const unavailable = error && state.pollError.unavailable;
  const message = unavailable ? "이 검증에 접근할 수 없습니다. 프로젝트 삭제 또는 접근 권한 변경 여부를 확인하세요."
    : authRequired ? "로그인이 만료되어 결과 조회를 잠시 멈췄습니다. 다시 로그인하면 같은 검증의 진행 상태와 결과를 확인합니다."
    : error ? "서버 연결이 지연되어 진행 상태를 갱신하지 못했습니다. 자동으로 다시 연결 중입니다. 검증 작업이 중단된 것으로 확정된 것은 아닙니다."
    : seconds >= 60 ? `현재 단계의 진행 정보가 ${seconds}초 동안 변경되지 않았습니다. 서버 응답은 정상이며 작업 결과를 기다리고 있습니다. ` +
        "외부 법령·판례 조회 단계는 문서 한 건에 수 분이 걸릴 수 있습니다." : "";
  $("progressNotice").textContent = message;
  $("progressNotice").hidden = !message;
  if (unavailable) {
    $("progressNotice").append(button("프로젝트 목록", async () => {
      projectTools.clearProject(); await loadProjects();
      if (state.projects.length) await openProject(state.projects[0].id);
    }));
  }
  if (authRequired) {
    $("progress").hidden = false;
    const reason = state.pollError?.detail;
    if (reason && reason !== message) {
      $("progressNotice").append(node("span", `서버 안내: ${reason}`, "notice-reason"));
    }
    const login = button("다시 로그인", () => operationsUI.authenticate(), "resume-login");
    const icon = node("i"); icon.dataset.lucide = "log-in"; login.prepend(icon);
    $("progressNotice").append(login);
    icons();
  }
}

function resumeAuthenticatedRun() {
  if (state.pollError?.authRequired && state.pollError.runId === state.run?.id) {
    state.pollError = null;
    renderProgressNotice();
    pollRun(state.generation);
  }
}

const protectedRuns = new Map();
async function protectAnalysisSession(run) {
  if (!run || terminal(run)) return;
  const key = `${operationsUI.authVersion()}:${run.id}`;
  if (protectedRuns.has(key)) return;
  await api(`/verification-runs/${run.id}/session`, {method:"POST", timeoutMs:15000, interactiveAuth:false});
  protectedRuns.set(key, true);
}

const POLL_BASE_MS = 2000, POLL_MAX_MS = 20000;

// 연속 실패에 같은 간격으로 계속 두드리면, 서버가 느려진 바로 그 순간에
// 부하를 더한다. 실패가 이어지는 동안만 간격을 늘리고 성공하면 되돌린다.
function pollDelay() {
  const failures = state.pollFailures || 0;
  if (document.hidden) return 30000;
  return Math.min(POLL_MAX_MS, POLL_BASE_MS * 2 ** Math.min(failures, 4));
}

function pollRun(generation, delayMs = pollDelay()) {
  clearTimeout(state.timer);
  const runId = state.run?.id;
  if (!runId) return;
  state.timer = setTimeout(async () => {
    if (generation !== state.generation || state.run?.id !== runId) return;
    if (state.pollInFlight?.generation === generation && state.pollInFlight.runId === runId) return;
    const pending = {generation, runId};
    state.pollInFlight = pending;
    try {
      const run = await api(`/verification-runs/${runId}`, {timeoutMs: 15000, interactiveAuth: false});
      if (generation !== state.generation || state.run?.id !== runId) return;
      if (!run || run.id !== runId || typeof run.state !== "string") throw new Error("진행 상태 응답을 읽지 못했습니다");
      await protectAnalysisSession(run);
      if (generation !== state.generation || state.run?.id !== runId) return;
      state.pollError = null;
      state.pollFailures = 0;
      state.run = run;
      renderProject();
      if (terminal(run)) {
        await loadResults(generation, {interactiveAuth: false});
        toast(label(run.state));
      } else pollRun(generation);
    } catch (error) {
      if (generation !== state.generation || state.run?.id !== runId) return;
      const authRequired = error.status === 401 || error.code === "AUTH_REQUIRED";
      const unavailable = [403, 404].includes(error.status);
      // 서버가 알려준 사유를 함께 담는다. 화면이 고정 문구만 보여 주면 원인이
      // 쿠키 문제인지 만료인지 구분할 수 없고, 사용자도 무엇을 확인해야 할지
      // 알 수 없다. 특히 모바일에서는 개발자도구로 응답을 볼 수 없다.
      state.pollError = {runId, authRequired, unavailable, detail: error.message || ""};
      if (!authRequired && !unavailable) state.pollFailures = (state.pollFailures || 0) + 1;
      renderProject();
      if (!authRequired && !unavailable) pollRun(generation);
    } finally {
      if (state.pollInFlight === pending) state.pollInFlight = null;
    }
  }, delayMs);
}
async function loadResults(generation, options = {}) {
  if (!state.run) {
    renderFindings();
    return;
  }
  const result = await api(`/verification-runs/${state.run.id}/result`, options);
  const findings = await api(`/projects/${state.project.id}/findings?run_id=${state.run.id}`, options);
  // TK-155 보완 4: 표시 표(코드→한글)를 받은 뒤에 결과를 상태에 넣는다. 그 사이 탭 전환으로 다시 그려도 코드가 보이지 않는다.
  await loadFindingCategories(options);
  await loadExternalAnswersFromServer(state.project.id, state.run.id, options);
  if (generation !== state.generation) return;
  state.result = result;
  state.findings = findings;
  renderProject();
  renderFindings();
  renderAIVerification();
}

// F1 유형별 화면 배정: 서버 /api/finding-categories API 결과로 동적 분류 (배정표 이중 관리 금지)
async function loadFindingCategories(options = {}) {
  if (state.findingCategories && !state.findingCategories.error) {
    return state.findingCategories;
  }
  try {
    const data = await api("/finding-categories", { ...options, interactiveAuth: false });
    if (data && data.tabs && data.categories) {
      state.findingCategories = data;
      return state.findingCategories;
    }
  } catch (err) {
    console.warn("배정표 로드 실패, 기본값(전체 검토 항목 표시) 적용", err);
  }
  state.findingCategories = { error: true, categories: {}, tabs: {} };
  return state.findingCategories;
}

function isAISecurityFinding(f) {
  // 배정표 로드 실패 시 모든 항목을 '출처가 확인되지 않는 항목'에 표시
  if (!state.findingCategories || state.findingCategories.error) {
    return false;
  }
  const type = f.finding_type || f.type;
  return state.findingCategories.tabs?.[type] === "AI_SECURITY";
}

function isAIDiagnosisFinding(f) {
  if (!state.findingCategories || state.findingCategories.error) {
    return false;
  }
  const type = f.finding_type || f.type;
  return state.findingCategories.categories?.[type] === "AI_DIAGNOSIS";
}

function isInjectionDefenseFinding(f) {
  if (!state.findingCategories || state.findingCategories.error) {
    return false;
  }
  const type = f.finding_type || f.type;
  return state.findingCategories.categories?.[type] === "INJECTION_DEFENSE";
}

function isSecurityCardFinding(f) {
  if (!state.findingCategories || state.findingCategories.error) {
    return false;
  }
  const type = f.finding_type || f.type;
  return state.findingCategories.categories?.[type] === "SECURITY_CARD";
}

function securityCard(docs, findings) {
  const secFindings = (findings || []).filter(isSecurityCardFinding);
  const card = node("div", null, "summary-card summary-card-wide security-card");
  card.append(node("h3", "보안 및 파일 진단"));
  if (secFindings.length > 0) {
    const list = node("ul", null, "security-finding-list");
    for (const f of secFindings) {
      const item = node("li", null, "security-finding-item");
      const titleBtn = button(null, () => openFinding(f), "link-button");
      titleBtn.append(
        node("span", label(f.severity), `badge ${f.severity}`),
        node("strong", ` ${friendlyText(f.title)}`)
      );
      item.append(titleBtn, node("small", friendlyText(f.detail), "muted"));
      list.append(item);
    }
    card.append(list);
  } else {
    card.append(node("p", "정상 · 숨은 글자, 문서 속성 유출, 위·변조 흔적이 없습니다.", "safe-text"));
  }
  return card;
}

// TK-88: 3단 체계(AI 작성·보안 / 인용 오류·미확인 / 법률적 무리 주장) 분류
// 1순위: 결과 유형 (FindingType / rule_id)
// 2순위: 공식 조회 및 출처 상태 (basis / error_category / official_status)
// 3순위: 법리 검토 판정 문장 (validity_verdict)
// 표준 판정 문장 상수 (review_tiers.py 일치)
const VERDICT_INVALID_CASE_NUMBER = "근거 결여 (성립 불가한 사건번호)";
const VERDICT_OFFICIAL_NOT_FOUND = "공식 DB 미확인 (원문 확인 필요)";
const VERDICT_QUOTE_MODIFIED = "인용문 변형 (원문과 어절 차이)";
const VERDICT_CONTENT_MISMATCH = "인용 내용 불일치 (원문 대조 필요)";
const VERDICT_HOLDING_DISTORTION = "판례 취지 왜곡 (판시사항과 상반 / 부당)";
const VERDICT_FACT_DISTINGUISHABLE = "적용 차이 (사실관계 상이 / 전문가 검토 필요)";
const VERDICT_OFFICIAL_CONFIRMED = "공식 원문 일치 (사건 적용성 직접 검토 필요)";

// 2026-10-25 사용자 요구: 주요 참고문헌(RAG) 대조 결과는 하단 별도 절이 아니라 상단 표 행의 근거 자료로 쓴다.
// 연결 순서: ① 관찰의 claim_id → 문서 claims[].citation_ids → 행의 citation_id, ② 주장 인용문과 행 주장 문장의 포함 관계.
const REFERENCE_RELATIONS = {SUPPORTS:["부합", "SUCCESS"], CONTRADICTS:["불부합", "CRITICAL"], CONTEXT:["맥락 참고", "info"], INSUFFICIENT:["근거 부족", "muted"]};
const EXPLICIT_WHITESPACE_RE = /[\u0009-\u000D\u001C-\u0020\u00A0\u1680\u2000-\u200A\u2028\u2029\u202F\u205F\u3000\uFEFF]+/g;
function compactText(text) { return String(text || "").replace(EXPLICIT_WHITESPACE_RE, ""); }
function referenceTextLength(text) { return [...text].length; }
function referenceAuthorityText(text) { return compactText(text).replace(/[「」『』]/g, ""); }
function referenceIdentifier(citation) {
  const raw = referenceAuthorityText(citation.raw_text || citation.cited_authority);
  const caseText = referenceAuthorityText(citation.canonical_case_number || citation.case_number);
  const caseMatch = (caseText || raw).match(/(?<![0-9])([0-9]{4}[가-힣]{1,4}[0-9]+)(?![0-9])/);
  if (caseMatch) return ["case", caseMatch[1], ""];
  let law = referenceAuthorityText(citation.law_name);
  let article = referenceAuthorityText(citation.article);
  const parts = article.match(/^제?([0-9]+)조?(?:의([0-9]+))?$/);
  if (parts) {
    const sub = parts[2] || referenceAuthorityText(citation.sub);
    article = `제${parts[1]}조${sub ? `의${sub}` : ""}`;
  } else if (article && !article.startsWith("제")) article = `제${article}조`;
  for (const [field, suffix] of [["paragraph", "항"], ["item", "호"]]) {
    const part = referenceAuthorityText(citation[field]);
    if (part) article += part.startsWith("제") ? part : `제${part}${suffix}`;
  }
  if (!law) {
    const found = raw.match(/([가-힣A-Za-z·]+(?:법률|법|령|규정|규칙|조례|훈령|예규|고시|지침|요령|기준|수칙|세칙|내규))(제[0-9]+조(?:의[0-9]+)?(?:제[0-9]+항)?(?:제[0-9]+호)?)/);
    if (found) [law, article] = [found[1], found[2]];
  }
  return law && /^제[0-9]+조(?:의[0-9]+)?(?:제[0-9]+항)?(?:제[0-9]+호)?$/.test(article) ? ["law", law, article] : null;
}
function referenceIdentifierMatch(citation, excerpt) {
  const identifier = referenceIdentifier(citation);
  const text = referenceAuthorityText(excerpt);
  if (!identifier) return {full:false, proximate:false, conflict:false};
  const [kind, key, article] = identifier;
  if (kind === "case") {
    const cases = [...text.matchAll(/(?<![0-9])([0-9]{4}[가-힣]{1,4}[0-9]+)(?![0-9])/g)].map(m => m[1]);
    const conflict = cases.some(c => c !== key);
    const full = cases.includes(key) && !conflict;
    return {full, proximate:full, conflict};
  }
  const original = String(excerpt || "");
  const separator = "[\\u0009-\\u000D\\u001C-\\u0020\\u00A0\\u1680\\u2000-\\u200A\\u2028\\u2029\\u202F\\u205F\\u3000\\uFEFF「」『』]*";
  const alias = referenceAuthorityText(citation.attributes?.law_alias_candidate);
  // 종류명뿐인 행정규칙 이름(지침·훈령 등)은 다른 규칙 이름의 끝부분과 같아 특정 규칙으로 결속할 수 없다.
  const genericKey = ["훈령", "예규", "고시", "지침"].includes(key);
  const keys = (genericKey ? [] : [key]).concat(alias && alias !== key ? [alias] : []);
  const positions = [];
  for (const candidateKey of keys) {
    const escaped = [...candidateKey].map(c => c.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    const lawPattern = new RegExp("(?<![가-힣A-Za-z0-9])" + escaped.join(separator) + "(?:(?![가-힣A-Za-z0-9])|(?=제" + separator + "[0-9]))", "g");
    for (const m of original.matchAll(lawPattern)) {
      positions.push([referenceTextLength(referenceAuthorityText(original.slice(0, m.index))), referenceTextLength(candidateKey)]);
    }
  }
  // 조문 표기는 가장 길게 읽고, 뒤에 숫자가 이어지면 잘린 표기라 어느 조문과도 같지 않다(Python과 같은 규칙).
  const articles = [...text.matchAll(/제[0-9]+조(?:의[0-9]+)?(?:제[0-9]+항)?(?:제[0-9]+호)?/g)].map(m =>
    ({index:m.index, token:/[0-9]/.test(text.charAt(m.index + m[0].length)) ? null : m[0]}));
  const nearby = m => positions.some(([p, klen]) => Math.abs(referenceTextLength(text.slice(0, m.index)) - p - klen) <= 100);
  const conflict = articles.some(m => !referenceArticleCompatible(m.token, article) && nearby(m));
  const full = positions.length > 0 && articles.some(m => referenceArticleCompatible(m.token, article)) && !conflict;
  return {full, proximate:full && articles.some(m => referenceArticleCompatible(m.token, article) && nearby(m)), conflict};
}
// reference_binding.article_compatible과 같은 규칙: 같은 조(조의N 포함)이고 항·호가 어긋나지 않으면 같은 조문.
function referenceArticleCompatible(found, cited) {
  if (!found) return false;
  const base = token => token.match(/^제[0-9]+조(?:의[0-9]+)?/)[0];
  if (base(found) !== base(cited)) return false;
  const restFound = found.slice(base(found).length), restCited = cited.slice(base(cited).length);
  return restFound.startsWith(restCited) || restCited.startsWith(restFound);
}
function attachReferenceObservations(items, docs) {
  const unmatched = [];
  for (const d of docs) {
    const rag = d.engine_data?.rag;
    const observations = rag?.observations || [];
    if (!observations.length) continue;
    const sources = new Map((rag.sources || []).map(s => [s.source_id, s]));
    const claimCitations = new Map((d.claims || []).map(c => [c.claim_id, c.citation_ids || []]));
    const docItems = items.filter(i => i.doc === d);
    const citations = new Map((d.citations || []).map(c => [c.citation_id, c]));
    for (const item of docItems) item.reference_observations = [];
    observations.forEach((observation, observationIndex) => {
      const entry = {...observation, source:"google_drive", official:false, binding:false,
        notice:"참고문헌·구속력 없음, 공식 확인 아님", source_detail:sources.get(observation.source_id), observation_index:observationIndex};
      const citationIds = claimCitations.get(observation.claim_id) || [];
      let target = docItems.find(i => i.citation_id && citationIds.includes(i.citation_id));
      const quote = compactText(observation.claim_quote);
      if (!target) {
        const candidates = [], fallback = [];
        for (const item of docItems) {
          const match = referenceIdentifierMatch(citations.get(item.citation_id) || item, observation.source_quote);
          const claim = compactText(item.claim_text);
          if (match.proximate) candidates.push(item);
          else if (match.full && referenceTextLength(quote) >= 15 && referenceTextLength(claim) >= 15 && (claim.includes(quote) || quote.includes(claim))) fallback.push(item);
        }
        const selected = candidates.length ? candidates : fallback;
        if (selected.length === 1) target = selected[0];
      }
      if (target) (target.reference_observations ||= []).push(entry);
      else unmatched.push({doc: d, observation: entry, observation_index:observationIndex});
    });
    for (const item of docItems) {
      if (!item.reference_observations.length) continue;
      const supported = item.reference_observations.some(o => o.relationship === "SUPPORTS" &&
        referenceIdentifierMatch(citations.get(item.citation_id) || item, o.source_quote).full);
      if (item.reference_status !== "CONTRADICTED") item.reference_status = supported ? "SUPPORTED" : "PENDING_REVIEW";
    }
  }
  return unmatched;
}
function referenceObservationRow({doc, observation, observation_index}) {
  const contradicts = observation.relationship === "CONTRADICTS";
  return {
    doc, item_id: `${doc.id || doc.document_id}_REFERENCE_${observation.claim_id || 'O' + observation_index}`, kind: "REFERENCE",
    document_id: doc.id || doc.document_id, reference_library: true, claim_text: observation.claim_quote,
    reference_status: "PENDING_REVIEW",
    verdict_label: contradicts ? "참고문헌과 불부합" : "참고문헌 대조 의견", severity: contradicts ? "MEDIUM" : "INFO",
    finding_ids: [], reference_observations: [observation], tier: contradicts ? 3 : 2,
  };
}
function referenceObservationBlock(observations) {
  const box = node("div", null, "reference-observations");
  box.append(node("strong", "주요 참고문헌 대조"));
  for (const o of observations) {
    const [name, cls] = REFERENCE_RELATIONS[o.relationship] || [o.relationship || "대조 결과", "muted"];
    const line = node("p", null, "reference-observation");
    const source = o.source_detail || (typeof o.source === "object" ? o.source : null);
    const where = source ? `${source.title || o.source_id}${source.page ? ` · ${source.page_numbers_reliable === false ? "텍스트 구간 " + source.page : source.page + "쪽"}` : ""}` : (o.source_id || "참고자료");
    line.append(node("span", name, `badge ${cls} small`), document.createTextNode(` ${friendlyText(where)}`));
    box.append(line);
    const opinionKind = ["DETERMINISTIC_CITATION_COMPARISON", "DETERMINISTIC_PROVISION_COMPARISON"].includes(o.method) ? "규칙 대조 의견" : "AI 참고 의견";
    if (o.explanation) box.append(node("p", `${opinionKind}: ${friendlyText(o.explanation)}`, "small clamp"));
    if (o.source_quote) {
      const quote = node("details");
      quote.append(node("summary", "참고문헌 발췌"), node("blockquote", o.source_quote));
      box.append(quote);
    }
  }
  return box;
}
const referenceDetailsState = { contextKey: "", openKeys: new Set() };
function referenceDetailsContextKey() {
  const projectId = state.project?.id || "";
  const runId = state.run?.id || "";
  return projectId ? `${projectId}:${runId}` : "";
}
function syncReferenceDetailsContext() {
  const nextKey = referenceDetailsContextKey();
  if (nextKey !== referenceDetailsState.contextKey) {
    referenceDetailsState.contextKey = nextKey;
    referenceDetailsState.openKeys.clear();
  }
  return nextKey;
}
function captureReferenceDetailsState(container) {
  const prevKey = referenceDetailsState.contextKey;
  const nextKey = syncReferenceDetailsContext();
  if (!nextKey || nextKey !== prevKey || !container) return;
  for (const el of container.querySelectorAll("details[data-ref-detail-key]")) {
    const detailKey = el.dataset.refDetailKey;
    if (!detailKey) continue;
    if (el.open) referenceDetailsState.openKeys.add(detailKey);
    else referenceDetailsState.openKeys.delete(detailKey);
  }
}
function bindReferenceDetails(details, detailKey) {
  if (!details || !detailKey) return details;
  details.dataset.refDetailKey = detailKey;
  const key = syncReferenceDetailsContext();
  if (key && referenceDetailsState.openKeys.has(detailKey)) details.open = true;
  details.addEventListener("toggle", () => {
    const activeKey = referenceDetailsContextKey();
    if (!activeKey || activeKey !== referenceDetailsState.contextKey) return;
    if (details.open) referenceDetailsState.openKeys.add(detailKey);
    else referenceDetailsState.openKeys.delete(detailKey);
  });
  return details;
}
function referenceStatusLine(docs, unmatchedCount, withDetails = true) {
  const library = state.result?.run_manifest?.reference_library;
  if (!library) return null;
  const linked = docs.reduce((n, d) => n + (d.engine_data?.rag?.observations || []).length, 0) - unmatchedCount;
  const text = library.status === "DISABLED" ? "주요 참고문헌: 사용 안 함 · 표는 공식 DB 기준으로만 작성"
    : `주요 참고문헌 ${library.files_seen || 0}건 대조`
      + ((library.files_indexed || 0) < (library.files_seen || 0) ? ` · ${(library.files_seen || 0) - (library.files_indexed || 0)}건은 읽지 못함` : "")
      + (library.unreadable_summary?.pages > 0 ? ` · ${library.unreadable_summary.files}건의 ${library.unreadable_summary.pages}쪽은 읽지 못함` : "")
      + (linked > 0 ? ` · 표의 행에 반영한 의견 ${linked}건` : "")
      + (unmatchedCount ? ` · 별도 행으로 추가 ${unmatchedCount}건` : "");
  // TK-264: 같은 요약을 두 탭에 되풀이하지 않는다. 처리 기록은 '출처가 확인되지 않는 항목' 탭의 줄에서 펼친다.
  if (!withDetails) return null;
  const details = bindReferenceDetails(node("details", null, "reference-status-line"), "outer");
  details.append(node("summary", text));
  const full = referenceSection(docs);
  if (full) details.append(full);
  return details;
}

function classifyReviewItemTier(item, findingsMap) {
  // item에 서버가 계산한 tier 속성이 있으면 최우선 반영
  if (item.tier === 2 || item.tier === 3) return item.tier;

  const leadF = (item.finding_ids && item.finding_ids.length && findingsMap) ? findingsMap.get(item.finding_ids[0]) : null;
  const ruleId = String(item.rule_id || (leadF?.confidence_features || {}).rule_id || "");
  const findingType = String(item.finding_type || leadF?.type || "");
  const basis = String(item.basis || (leadF?.confidence_features || {}).basis || "");
  const errorCategory = String(item.error_category || (leadF?.confidence_features || {}).error_category || "");
  const officialStatus = String(item.official_status || "");
  const verdict = String(item.verdict_label || item.validity_verdict || "");
  const citedAuthority = String(item.cited_authority || "");
  const isCitation = Boolean(
    citedAuthority
    || item.citation_id
    || item.kind === "CITATION"
    || String(item.item_id || "").includes("CITATION")
  );

  // 1. 고유 3단 전용 규칙 (출처 여부 불문 3단)
  // 8번 행: 참고자료 모순 (TK-70)
  if (ruleId.includes("REFERENCE_CONTRADICTION") || verdict.includes("참고자료 모순")) return 3;
  // 9번 행: 가짜 판례·조문 기반 법률 주장 (AI_HALLUCINATED_CONTENT)
  if (findingType.includes("HALLUCINATED") || ruleId.includes("HALLUCINATED")) return 3;

  // 2. 인용 행(CITATION) 처리: basis와 판정 문장을 결과 유형보다 먼저 본다 (요구 2)
  if (isCitation) {
    // [표 1 3단 예외 항목 선제 판정]
    // 6번 행: 판례 취지 왜곡 (부당 원용) - 상수 완전 일치 우선
    if (verdict === VERDICT_HOLDING_DISTORTION || (verdict.includes("취지 왜곡") && verdict.includes("상반"))) return 3;
    // 7번 행: 적용 차이 (사실관계 상이)
    if (verdict === VERDICT_FACT_DISTINGUISHABLE || errorCategory === "APPLICATION_DIFFERENCE" || basis === "DISTINGUISHABLE" || verdict.includes("사실관계 상이")) return 3;

    // [표 1 2단 출처 오류/미확인 항목]
    // 1번 행: 성립 불가한 사건번호 (2단 고정)
    if (verdict === VERDICT_INVALID_CASE_NUMBER || basis === "FABRICATION_SUSPECTED" || verdict.includes("성립 불가")) return 2;
    // 2번 행: 공식 DB 미확인
    if (verdict === VERDICT_OFFICIAL_NOT_FOUND || basis === "UNCONFIRMED" || officialStatus === "OFFICIAL_NOT_FOUND" || officialStatus === "UNCONFIRMED" || verdict.includes("공식 DB 미확인") || verdict.includes("원문 확인 필요")) return 2;
    // 3번 행: 인용문 변형 / 내용 불일치
    if (verdict === VERDICT_QUOTE_MODIFIED || verdict === VERDICT_CONTENT_MISMATCH || errorCategory === "LEGAL_CITATION_ERROR" || verdict.includes("인용문 변형") || verdict.includes("인용 내용 불일치")) return 2;
    // 4번 행: 객관적 판시사항 왜곡 인용문
    if (findingType.includes("DISTORTION") || ruleId.includes("DISTORTION")) return 2;
    // 5번 행: 시적 적용 오류
    if (findingType.includes("TEMPORAL") || ruleId.includes("TEMPORAL")) return 2;
    // 10번 행: 공식 원문 일치
    if (verdict === VERDICT_OFFICIAL_CONFIRMED || basis === "OFFICIAL_CONFIRMED" || officialStatus === "OFFICIAL_CONFIRMED" || verdict.includes("공식 원문 일치")) return 2;
    // 기타 인용 검색 불일치
    if (["NOT_FOUND", "METADATA_MISMATCH", "CITATION_TEXT"].some(k => findingType.includes(k))) return 2;

    // 인용 행의 기본값은 2단 (출처 검증)
    return 2;
  }

  // 3. 비인용 행(사실관계 불일치, 일자 모순 등) 처리
  if (item.kind === "FACT" || findingType.includes("FACT") || findingType.includes("TIMELINE")) return 3;

  // 기본값: 3단
  return 3;
}

// TK-160·163: 주장 3분류 배지와 '원문 대조 보기'(서면 인용문 ↔ 공식 원문 구간, 어절 단위 표시).
const CLAIM_BADGE_CLASS = {SUPPORTED: "SUCCESS", CONTRADICTED: "CRITICAL", INSUFFICIENT: "MEDIUM"};
function claimVerdictBadge(verdict) {
  if (!verdict || !verdict.label) return null;
  const badge = node("span", verdict.label, `badge ${CLAIM_BADGE_CLASS[verdict.code] || "MEDIUM"} claim-verdict`);
  if (verdict.note) badge.title = verdict.note;
  return badge;
}
function compareTokens(tokens, side) {
  const line = node("p", null, `compare-text compare-${side}`);
  for (const [text, mark] of tokens || []) {
    const tag = mark === "removed" ? "del" : mark === "added" ? "ins" : mark === "changed" ? "mark" : "span";
    line.append(node(tag, text, mark === "same" ? null : `diff-${mark}`), document.createTextNode(" "));
  }
  return line;
}
const COMPARE_HUNK_LIMIT = 3;  // 칸에는 다른 곳 3곳까지만(사용자 요청 11-14: 핵심만 간략히, 전문은 따로)
function compareSnippet(tokens, side, lead, tail) {
  const line = compareTokens(tokens, side);
  if (lead) line.prepend(document.createTextNode("… "));
  if (tail) line.append(document.createTextNode("…"));
  return line;
}
function compareGrid(quotedLine, officialLine) {
  const grid = node("div", null, "compare-grid");
  const quoted = node("div", null, "compare-side");
  const official = node("div", null, "compare-side");
  quoted.append(node("strong", "서면 인용"), quotedLine);
  official.append(node("strong", "공식 원문"), officialLine);
  grid.append(quoted, official);
  return grid;
}
function sourceComparisonBlock(comparison) {
  if (!comparison) return null;
  const box = node("details", null, "source-compare");
  box.append(node("summary", `원문 대조 보기 · ${comparison.status_label || "판정 근거 확인 필요"}`));
  const meta = node("p", comparison.source_label || "공식 원문", "muted source-compare-meta");
  if (comparison.detail_link) {
    const link = node("a", "원문 열기");
    link.href = comparison.detail_link;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    meta.append(document.createTextNode(" · "), link);
  }
  box.append(meta);
  if (comparison.location_confidence === "OCR") {
    box.append(node("p", "스캔 문서에서 글자 인식으로 읽은 인용입니다. 위치와 글자를 원본에서 확인하세요.", "warning-text"));
  }
  const alignment = comparison.alignment;
  const full = node("details", null, "compare-full");
  full.append(node("summary", "전문 대조 보기"));
  if (alignment) {
    // 칸에는 다른 곳만 앞뒤 어절 조금과 함께 보인다. 전문은 접힌 '전문 대조 보기'와 '원문 열기'로 본다.
    const hunks = alignment.hunks || [];
    if (!hunks.length) box.append(node("p", "인용문이 공식 원문과 어절 단위로 같습니다.", "compare-same"));
    if (hunks.length) {
      // 머리글(서면 인용·공식 원문)은 한 번만 두고, 다른 곳마다 한 줄씩 나란히 보인다.
      const table = node("div", null, "compare-grid compare-hunks");
      table.append(node("strong", "서면 인용", "compare-head"), node("strong", "공식 원문", "compare-head"));
      for (const hunk of hunks.slice(0, COMPARE_HUNK_LIMIT)) {
        table.append(compareSnippet(hunk.quoted, "quoted", hunk.lead, hunk.tail),
                     compareSnippet(hunk.official, "official", hunk.lead, hunk.tail));
      }
      box.append(table);
    }
    if (hunks.length > COMPARE_HUNK_LIMIT) box.append(node("p", `외 ${hunks.length - COMPARE_HUNK_LIMIT}곳은 전문 대조에서 확인하세요.`, "muted"));
    full.append(compareGrid(compareTokens(alignment.quoted, "quoted"), compareTokens(alignment.official, "official")));
    if (alignment.truncated) full.append(node("p", "긴 인용이라 앞부분만 맞대어 보입니다.", "muted"));
  } else {
    const excerpt = comparison.official_excerpt || "";
    box.append(node("p", excerpt.length > 60 ? excerpt.slice(0, 60) + "…" : excerpt, "compare-text"));
    box.append(node("p", "서면에 직접 인용문이 없어 공식 원문 발췌만 보입니다.", "muted"));
    full.append(node("p", excerpt, "compare-text"));
  }
  box.append(full);
  if (comparison.summary) box.append(node("p", friendlyText(comparison.summary), "muted"));
  box.append(node("small", "빠짐은 취소선, 더해짐은 밑줄, 바뀜은 강조로 표시합니다. 어절 비교 결과이며 법적 의미의 차이는 직접 판단하세요.", "muted"));
  return box;
}

// TK-264: 판정 배지에는 결론만 적는다. 끝의 괄호 속 당부(원문 확인 필요·직접 검토 등)는 풍선말로 옮긴다.
function verdictBadge(text, cls) {
  const short = String(text).replace(/\s*\([^()]*\)\s*$/, "").trim() || String(text);
  const badge = node("span", short, cls);
  if (short !== text) badge.title = text;
  return badge;
}

// TK-264: 4열의 정형 문장만 짧게 적는다. 다른 사유는 그대로 두고, 줄인 문장의 전문은 풍선말에 남긴다.
function shortReason(text, confirmed) {
  const t = friendlyText(text);
  if (confirmed) return t.replace(/\s*\([^()]*직접 검토[^()]*\)\s*$/, "").trim() || t;
  if (/^공식 DB에서 찾지 못한 [^.]{1,40}근거로 삼고 있어, 원문을 확인하기 전까지 그 주장의 근거가 확정되지 않습니다\. [^.]{1,40}실재하지 않는다는 (의미|뜻)[은는] 아닙니다\.$/.test(t))
    return "공식 DB에서 찾지 못했습니다. 원문으로 확인해 주세요.";
  return t;
}

function renderReviewRow(item, tier, findingsMap) {
  const tr = node("tr");
  if (item.item_id) tr.id = `row_${item.item_id}`;

  // 1열: 위치
  const tdLoc = node("td");
  tdLoc.append(node("strong", item.doc?.filename || "문서"));
  const locText = item.location?.display || (item.location?.page ? `${item.location.page}쪽` : "");
  if (locText) {
    tdLoc.append(node("p", locText, "muted small"));
  }
  // TK-264: 쪽 보기 버튼과 배지는 한 묶음으로 두어 줄이 어긋나지 않게 한다.
  const locChips = node("div", null, "loc-chips");
  if (item.location?.page) {
    locChips.append(button(`${item.location.page}쪽 보기`, () => viewDocument(item.document_id, item.location.page), "link-button small"));
  }
  if (item.kind) {
    locChips.append(node("span", label(item.kind), "badge info small"));
  }
  // RAG / 참고문헌 표시 조건 (구속력 없음 / 대조 안 함 분별)
  const isRef = item.reference_library || (item.rule_id || "").includes("REFERENCE") || (item.finding_ids || []).some(fid => {
    const f = findingsMap?.get(fid);
    return f && ((f.confidence_features || {}).rule_id || "").includes("REFERENCE");
  });
  if (isRef) {
    locChips.append(node("span", "참고문헌", "badge warning small"));
  }
  if (item.reference_status === "NOT_CHECKED" || item.reference_status === "UNVERIFIED" || item.reference_status === "SKIPPED") {
    locChips.append(node("span", "대조 안 함", "badge muted small"));
  }
  if (item.reference_status === "PENDING_REVIEW") locChips.append(node("span", "참고자료 지지 미확정", "badge muted small"));
  if (locChips.childElementCount) tdLoc.append(locChips);

  // 2열: 문서 주장 및 인용 내용
  const tdClaim = node("td");
  if (item.cited_authority) {
    tdClaim.append(node("strong", item.cited_authority));
  }
  if (item.claim_text) {
    tdClaim.append(node("p", friendlyText(item.claim_text), "claim-text clamp"));
  }
  if (item.finding_ids && item.finding_ids.length > 0 && findingsMap) {
    const firstFinding = findingsMap.get(item.finding_ids[0]);
    if (firstFinding) {
      // TK-264: 제목은 같은 칸 위에 이미 있으므로 버튼에는 '상세 보기'만 적는다(전체 이름은 접근성 이름·풍선말).
      const detailBtn = button("상세 보기", () => openFinding(firstFinding), "link-button small");
      detailBtn.setAttribute("aria-label", `상세 보기: ${friendlyText(firstFinding.title)}`);
      detailBtn.title = friendlyText(firstFinding.title);
      tdClaim.append(detailBtn);
      const ruleId = (firstFinding.confidence_features || {}).rule_id;
      if (ruleId === "RAG.REFERENCE_CONTRADICTION") {
        const refDetails = node("details", null, "reference-contradiction-details");
        refDetails.append(node("summary", "참고자료 대조 전문 및 모델 의견 펼치기"));
        const feat = firstFinding.confidence_features || {};
        if (feat.claim_quote) {
          refDetails.append(node("p", `서면 주장 인용: ${feat.claim_quote}`, "small"));
        }
        if (feat.basis_quote) {
          refDetails.append(node("p", `참고자료 규정 원문: ${feat.basis_quote}`, "small"));
        }
        const modelOpinion = feat.model_opinion || firstFinding.detail;
        if (modelOpinion) {
          refDetails.append(node("p", `모델 의견: ${modelOpinion}`, "small"));
        }
        tdClaim.append(refDetails);
      }
    }
    if (item.finding_ids.length > 1) {
      const derived = node("details", null, "derived-findings");
      derived.append(node("summary", `같은 인용에서 파생된 항목 ${item.finding_ids.length - 1}건`));
      for (const fid of item.finding_ids.slice(1)) {
        const m = findingsMap.get(fid);
        if (m) {
          derived.append(button(`${label(m.severity)} · ${friendlyText(m.title)}`, () => openFinding(m), "link-button"));
        }
      }
      tdClaim.append(derived);
    }
  }

  // 상호 참조 앵커 (2단 <-> 3단)
  const verdictStr = String(item.verdict_label || item.validity_verdict || "");
  const hasDistortion = verdictStr.includes("왜곡") || (item.finding_ids || []).some(fid => {
    const f = findingsMap?.get(fid);
    const ft = String(f?.type || ""); return f && (ft.includes("DISTORTION") || ((f.confidence_features || {}).rule_id || "").includes("DISTORTION"));
  });
  const isHallucinatedOrInvalid = (item.finding_ids || []).some(fid => {
    const f = findingsMap?.get(fid);
    const ft = String(f?.type || ""); return f && (ft.includes("HALLUCINATED") || ft.includes("ARGUMENT_INVALID"));
  }) || verdictStr.includes("부당") || (item.basis || "").includes("FABRICATION");

  if (tier === 2 && hasDistortion) {
    tdClaim.append(button("법률적으로 무리한 주장 탭에서 확인 →", () => {
      switchTab("legal-claims");
      const target = $("tier3Table") || $(`row_${item.item_id}`);
      if (target) target.scrollIntoView({ behavior: "smooth" });
    }, "link-button small cross-ref-anchor"));
  } else if (tier === 3 && (isHallucinatedOrInvalid || hasDistortion)) {
    tdClaim.append(button("출처가 확인되지 않는 항목 탭에서 확인 →", () => {
      switchTab("review");
      const target = $("reviewTable") || $(`row_${item.item_id}`);
      if (target) target.scrollIntoView({ behavior: "smooth" });
    }, "link-button small cross-ref-anchor"));
  }

  // 3열: 근거 확인 결과 / 법리 검토 결과 및 근거
  const tdBasis = node("td");
  let verdictCls = "badge HIGH";
  if (item.official_status === "OFFICIAL_CONFIRMED" || item.verdict_label?.includes("일치")) {
    verdictCls = "badge SUCCESS";
  } else if (String(item.verdict_label).includes("부당") || String(item.verdict_label).includes("결여")) {
    verdictCls = "badge CRITICAL";
  }
  const badges = node("div", null, "review-verdict-badges");
  badges.append(
    node("span", label(item.severity), `badge ${item.severity}`),
    verdictBadge(friendlyText(item.verdict_label) || "확인 필요", `${verdictCls} validity-verdict`)
  );
  const claimBadge = claimVerdictBadge(item.claim_verdict);
  if (claimBadge) badges.append(claimBadge);
  tdBasis.append(badges);
  const leadF = (item.finding_ids && item.finding_ids.length && findingsMap) ? findingsMap.get(item.finding_ids[0]) : null;

  // V1.0.0 6-3·7-2: 판정 배지와 겹치는 상태 코드 줄은 쓰지 않는다. 설명 문장만 둔다.
  const basisText = item.ai_generation_basis ? friendlyText(item.ai_generation_basis) : "";
  if (basisText) {
    tdBasis.append(node("p", basisText, "basis-text clamp"));
  }
  // 261116 8·8-1: 3단(법률적으로 무리한 주장) 3열에는 정당한 계산 방식·액수 또는 정당한 법리 결론·근거를 직접 표시한다.
  if (tier === 3) {
    const rawConclusion = (
      item.reasoning_sections?.review ||
      item.legal_reasoning ||
      (leadF && leadF.detail && leadF.detail !== item.claim_text ? leadF.detail : "") ||
      ""
    ).trim();
    const conclusionText = rawConclusion ? friendlyText(rawConclusion) : "";
    const claimPlain = item.claim_text ? friendlyText(item.claim_text).trim() : "";
    if (conclusionText && conclusionText !== basisText && conclusionText !== claimPlain) {
      tdBasis.append(node("p", conclusionText, "basis-text legal-conclusion-basis clamp"));
    }
    const legalSources = (Array.isArray(item.evidence_sources) ? item.evidence_sources : [])
      .filter(s => s && !String(s).includes("구속력 없음"));
    if (legalSources.length) {
      tdBasis.append(node("p", `법적 근거: ${legalSources.slice(0, 3).map(s => friendlyText(s)).join(" · ")}`, "basis-text legal-basis-sources muted"));
    }
  }
  const comparisonBlock = sourceComparisonBlock(item.source_comparison);
  if (comparisonBlock) tdBasis.append(comparisonBlock);
  if (item.reference_case_match && item.reference_case_match !== "NOT_IN_REFERENCE") {
    tdBasis.append(node("p", `표준판례 사건정보: ${label(item.reference_case_match)}`, "basis-text"));
  }
  if (item.reference_observations?.length) tdBasis.append(referenceObservationBlock(item.reference_observations));
  if (item.external_ai_answer) tdBasis.append(externalAnswerBlock(item.external_ai_answer));
  if (item.context_review?.reason) {
    const review = item.context_review;
    const context = node("div", null, "citation-context-review");
    context.append(node("strong", "인용 취지·맥락 검토 (AI 참고 의견)"), node("p", friendlyText(review.reason) || "판단 유보"));
    for (const opinion of review.opinions || []) {
      const stage = {primary: "1차 검토", critic: "독립 교차검토", grounder: "근거 대조"}[opinion.stage] || opinion.stage;
      context.append(node("p", `${stage}: ${opinion.rationale}`));
      const evidence = node("details");
      evidence.append(node("summary", "공식 원문 근거"));
      for (const quote of opinion.evidence_quotes || []) evidence.append(node("blockquote", quote));
      context.append(evidence);
    }
    if (review.source_truncated) context.append(node("p", "공식 원문 일부 범위에 대한 의견입니다.", "muted"));
    context.append(node("small", "문구 일치, 법리 취지, 구체적 사안 적용은 별개이며 작성 주체 판정에는 사용하지 않습니다.", "muted"));
    tdBasis.append(context);
  }

  // 4열: 확인이 필요한 내용 요약 (TK-87)
  const tdSummary = node("td", null, "review-summary-cell");
  const summaryBox = node("div", null, "review-summary-box");

  // 1) 대상
  const targetText = item.cited_authority || (item.claim_text ? friendlyText(item.claim_text) : "") || (leadF ? friendlyText(leadF.title) : "");
  // TK-264: 사유·확인 사항이 따로 있으면, 2열에 이미 적힌 글과 같은 '확인 대상'은 되풀이하지 않는다.
  const hasOtherLine = !!((tier === 3 && item.counteraction) || item.reasoning_sections?.review || item.legal_reasoning || item.ai_generation_basis || leadF?.detail || item.verdict_label);
  const claimHead = item.cited_authority || (item.claim_text ? friendlyText(item.claim_text) : "");
  if (targetText && !(hasOtherLine && claimHead && targetText === claimHead)) {
    const targetLine = node("p", null, "summary-line summary-target clamp");
    targetLine.append(node("strong", "확인 대상: "), document.createTextNode(targetText));
    summaryBox.append(targetLine);
  }

  // 2) 사유 / 확인 필요 사항
  const verificationText = (tier === 3 && item.counteraction) ? friendlyText(String(item.counteraction).trim()) : "";
  const rawReason = (item.reasoning_sections?.review || item.legal_reasoning || item.ai_generation_basis || (leadF ? leadF.detail : "") || item.verdict_label || "").trim();
  // V1.0.0 7-5: 사유를 자르지 않으면서 '확인 대상'과 같은 글이 두 번 나오지 않게 한다(한쪽이 다른 쪽을 담으면 생략).
  const squash = t => friendlyText(t).replace(/\s+/g, "").replace(/[.…]+$/, "");
  const sameAsTarget = targetText && rawReason && (squash(targetText).includes(squash(rawReason)) || squash(rawReason).includes(squash(targetText)));
  if (verificationText) {
    // 261116 8·8-1: 3단 4열에는 3열 결론 검증을 위해 확인해야 할 구체적 사실·자료·근거를 우선 제시한다.
    const verifLine = node("p", null, "summary-line summary-verification clamp");
    verifLine.append(node("strong", "확인 필요 사항: "), document.createTextNode(verificationText));
    summaryBox.append(verifLine);
  } else {
    // 사유가 대상 글을 담고 더 길면 대상 줄을 사유 전문으로 바꿔 정보가 빠지지 않게 한다.
    if (sameAsTarget && squash(rawReason).length > squash(targetText).length) {
      const targetLine = summaryBox.querySelector(".summary-target");
      if (targetLine) targetLine.lastChild.textContent = friendlyText(rawReason);
    }
    // TK-264: '확인 대상' 줄을 생략한 행은 사유가 대상 글과 겹쳐도 사유를 반드시 적는다.
    if (rawReason && (!sameAsTarget || !summaryBox.querySelector(".summary-target"))) {
      // V1.0.0 7-5: 문장을 자르지 않는다. 길면 4줄까지 보이고 '더보기'로 펼친다.
      const reasonLine = node("p", null, "summary-line summary-reason clamp");
      // TK-264: 공식 기록과 일치한 행에는 '의심 사유'가 아니라 '확인 결과'라고 적는다.
      const confirmed = verdictCls === "badge SUCCESS";
      const reasonText = shortReason(rawReason, confirmed);
      reasonLine.append(node("strong", confirmed ? "확인 결과: " : "의심 사유: "), document.createTextNode(reasonText));
      if (reasonText !== friendlyText(rawReason)) reasonLine.title = friendlyText(rawReason);
      summaryBox.append(reasonLine);
    }
  }

  // 4) 상세 법리 의견
  if (item.reasoning_sections || item.legal_reasoning) {
    const extra = node("details", null, "summary-details");
    extra.append(node("summary", "상세 법리 의견"));
    extra.append(reasoningBlock(item));
    summaryBox.append(extra);
  }

  tdSummary.append(summaryBox);
  tr.append(tdLoc, tdClaim, tdBasis, tdSummary);
  return tr;
}

// V1.0.0 6-7·7-6: 긴 셀 글은 4줄까지 보이고 같은 자리에서 '더보기'로 펼친다.
function applyClamps(scope) {
  for (const el of scope.querySelectorAll(".clamp:not([data-clamp-ready])")) {
    el.dataset.clampReady = "1";
    if (el.scrollHeight <= el.clientHeight + 2) continue;
    const toggle = button("더보기", () => {
      const open = el.classList.toggle("expanded");
      toggle.textContent = open ? "접기" : "더보기";
    }, "link-button small clamp-toggle");
    el.after(toggle);
  }
}

function renderFindings() {
  const sevFilter = $("severityFilter")?.value || "";

  // V1.0.0 6-1: HIGH 이상 AI·보안 항목 안내 배너는 없앤다(상단 탭으로 이동 가능).
  const docs = state.result?.documents || [];
  const findingsMap = new Map((state.findings || []).map(f => [f.id || f.finding_id, f]));

  // 1. review_items 수집 (문서별 하위 배열)
  let allReviewItems = [];
  for (const d of docs) {
    const items = d.review_items || [];
    for (const item of items) {
      // TK-22 전: CLAIM(주장) 행은 켜지 않음 (지시사항)
      if (item.kind === "CLAIM") continue;
      allReviewItems.push({ doc: d, ...item });
    }
  }

  // 하위 호환 폴백: 만약 review_items가 없는 데이터라면 ai_hallucination_table 및 findings로부터 합성
  if (!allReviewItems.length && docs.length) {
    const nonAIFindings = (state.findings || []).filter(f => !isAISecurityFinding(f));
    const attachedFindingIds = new Set();

    for (const d of docs) {
      const docId = d.id || d.document_id || "";
      if (d.ai_hallucination_table && Array.isArray(d.ai_hallucination_table)) {
        for (const row of d.ai_hallucination_table) {
          const matchedFids = [];
          for (const f of nonAIFindings) {
            const fid = f.id || f.finding_id;
            if (attachedFindingIds.has(fid)) continue;
            const sameDoc = !f.document_id || !docId || f.document_id === docId;
            if (!sameDoc) continue;

            const citMatch = (row.citation_id && f.citation_id === row.citation_id);
            const authMatch = row.cited_authority && (
              (f.detail && f.detail.includes(row.cited_authority)) ||
              (f.title && f.title.includes(row.cited_authority))
            );
            const pageMatch = row.location && f.page && String(row.location).includes(String(f.page));

            if (citMatch || authMatch || pageMatch) {
              matchedFids.push(fid);
              attachedFindingIds.add(fid);
            }
          }

          // 만약 인용 행이 1개이고 남은 비-AI finding도 1개라면 인용에 결합
          if (!matchedFids.length && d.ai_hallucination_table.length === 1 && nonAIFindings.length === 1) {
            const onlyF = nonAIFindings[0];
            const onlyFid = onlyF.id || onlyF.finding_id;
            if (!attachedFindingIds.has(onlyFid)) {
              matchedFids.push(onlyFid);
              attachedFindingIds.add(onlyFid);
            }
          }

          allReviewItems.push({
            doc: d,
            item_id: `${docId}_CITATION_${row.citation_id || row.location}`,
            kind: "CITATION",
            document_id: docId,
            location: { display: row.location },
            claim_text: row.claim_text,
            cited_authority: row.cited_authority,
            official_status: row.basis === "OFFICIAL_CONFIRMED" ? "OFFICIAL_CONFIRMED" : "OFFICIAL_NOT_FOUND",
            reference_status: "NOT_CHECKED",
            verdict_label: row.validity_verdict,
            severity: (String(row.validity_verdict).includes("부당") || String(row.validity_verdict).includes("결여")) ? "CRITICAL" : "HIGH",
            finding_ids: matchedFids,
            reasoning_sections: row.reasoning_sections,
            counteraction: row.recommended_counteraction,
            ai_generation_basis: row.ai_generation_basis,
            context_review: row.context_review,
            legal_reasoning: row.legal_reasoning,
            basis: row.basis,
          });
        }
      }

      // 인용에 결합되지 않은 나머지 비-AI/보안 finding 처리
      // 1) citation_id가 있는 finding들은 같은 인용별로 한 행으로 묶음
      const remainingByCitation = new Map();
      for (const f of nonAIFindings) {
        const fid = f.id || f.finding_id;
        if (attachedFindingIds.has(fid)) continue;
        if (f.document_id && docId && f.document_id !== docId) continue;
        if (f.citation_id) {
          if (!remainingByCitation.has(f.citation_id)) remainingByCitation.set(f.citation_id, []);
          remainingByCitation.get(f.citation_id).push(f);
        }
      }

      for (const [cid, group] of remainingByCitation.entries()) {
        const lead = group[0];
        const groupFids = group.map(x => x.id || x.finding_id);
        for (const fid of groupFids) attachedFindingIds.add(fid);

        allReviewItems.push({
          doc: d,
          item_id: `${docId}_CITATION_${cid}`,
          kind: "CITATION",
          document_id: docId,
          location: { page: lead.page },
          claim_text: lead.detail || lead.title,
          cited_authority: lead.title,
          official_status: lead.status === "CONFIRMED" ? "OFFICIAL_CONFIRMED" : "OFFICIAL_NOT_FOUND",
          reference_status: "NOT_CHECKED",
          verdict_label: lead.title,
          severity: lead.severity,
          finding_ids: groupFids,
          reasoning_sections: null,
          counteraction: lead.recommendation,
        });
      }

      // 2) citation_id가 없는 나머지 finding은 독립 행으로 추가
      for (const f of nonAIFindings) {
        const fid = f.id || f.finding_id;
        if (attachedFindingIds.has(fid)) continue;
        if (f.document_id && docId && f.document_id !== docId) continue;
        attachedFindingIds.add(fid);
        const cf = f.confidence_features || {};
        const primaryEv = (Array.isArray(f.evidence) ? f.evidence : []).find(
          ev => ev && ev.excerpt && !String(ev.description || "").startsWith("근거:") && ev.description !== "세부 금액"
        );
        const statedClaim = String(cf.stated_claim || cf.claim || cf.claim_quote || primaryEv?.excerpt || "").trim();
        const claimText = statedClaim || f.detail || f.title;
        let rawVerdict = String(cf.judgment || cf.verdict || f.title || f.type || "").trim();
        if (statedClaim && rawVerdict.includes(" — '")) {
          rawVerdict = rawVerdict.split(" — '", 1)[0].trim();
        }
        const lawfulReview = String(cf.lawful_calculation || (f.detail && f.detail !== claimText ? f.detail : "") || "").trim();
        const basisSources = (Array.isArray(cf.basis) ? cf.basis : [])
          .filter(b => b && b.name)
          .map(b => b.url ? `${b.name} (${b.url})` : b.name);
        allReviewItems.push({
          doc: d,
          item_id: `${docId}_FINDING_${fid}`,
          kind: "FACT",
          document_id: docId,
          location: { page: f.page },
          claim_text: claimText,
          cited_authority: cf.cited_authority || cf.compared || null,
          official_status: "NOT_ASSESSED",
          reference_status: "NOT_CHECKED",
          verdict_label: rawVerdict,
          severity: f.severity,
          evidence_sources: basisSources,
          finding_ids: [fid],
          reasoning_sections: lawfulReview ? { review: lawfulReview, ai_label: "", opinions: [] } : null,
          counteraction: cf.verification_needed || f.recommendation || null,
        });
      }
    }
  }

  const unmatchedReferences = attachReferenceObservations(allReviewItems, docs);
  unmatchedReferences.forEach(entry => allReviewItems.push(referenceObservationRow(entry)));
  applyStoredExternalAnswers(allReviewItems);
  // 판례 통계 요약 갱신
  let hallucinationRows = [];
  for (const d of docs) {
    if (d.ai_hallucination_table && Array.isArray(d.ai_hallucination_table)) {
      for (const r of d.ai_hallucination_table) hallucinationRows.push(r);
    }
  }
  renderHallucinationSummary(hallucinationRows);

  // 2. 필터링 (심각도). V1.0.0 6-0: 항목 검색창은 없앴다.
  const filteredItems = allReviewItems.filter(item => {
    if (sevFilter && item.severity !== sevFilter) return false;

    return true;
  });

  const rankMap = { CRITICAL: 5, HIGH: 4, MEDIUM: 3, LOW: 2, INFO: 1 };
  filteredItems.sort((a, b) => (rankMap[b.severity] || 0) - (rankMap[a.severity] || 0));

  // 상단 카드 '법률적으로 무리한 주장'은 필터와 무관한 전체 기준으로 센다(V1.0.0 1-3·D1).
  const tierCounts = {2: 0, 3: 0};
  for (const item of allReviewItems) {
    const t = classifyReviewItemTier(item, findingsMap) === 2 ? 2 : 3;
    tierCounts[t] += 1;
  }
  state.reviewTierCounts = tierCounts;
  // V1.0.0 6-1(사용자 11-13 포함 결정): 없앤 HIGH 배너 대신 'AI 작성·보안 진단' 탭 버튼에 높음 이상 건수를 단다.
  // 글자는 CSS ::after로 그려 버튼 이름(접근성 이름·기존 시험의 버튼 문구)은 바꾸지 않는다.
  const aiTabButton = document.querySelector('.tabs button[data-tab="ai-verification"]');
  if (aiTabButton) {
    const highAi = (state.findings || []).filter(f => isAISecurityFinding(f) && ["HIGH", "CRITICAL"].includes(f.severity)).length;
    if (highAi) {
      aiTabButton.dataset.highCount = String(highAi);
      aiTabButton.title = `높음 이상 AI 작성·보안 진단 항목 ${highAi}건`;
    } else {
      delete aiTabButton.dataset.highCount;
      aiTabButton.removeAttribute("title");
    }
  }
  renderSummary();

  // 3. 2단(인용 오류·미확인) 및 3단(무리한 주장) 분리 렌더링 (TK-88)
  const tier2Items = [];
  const tier3Items = [];
  for (const item of filteredItems) {
    const tier = classifyReviewItemTier(item, findingsMap);
    if (tier === 2) tier2Items.push(item);
    else tier3Items.push(item);
  }

  // [2단] 판례·법령·주요참고문헌 인용 오류·미확인 검토 표
  const rowsContainer = $("aiVerificationRows");
  const emptyMsg = $("aiVerificationEmpty");
  if (rowsContainer) {
    rowsContainer.replaceChildren();
    if (!tier2Items.length) {
      if (emptyMsg) {
        emptyMsg.hidden = false;
        emptyMsg.textContent = state.run ? "표시할 인용 오류·미확인 항목이 없습니다." : "검증 결과가 없습니다.";
      }
    } else {
      if (emptyMsg) emptyMsg.hidden = true;
      for (const item of tier2Items) {
        rowsContainer.append(renderReviewRow(item, 2, findingsMap));
      }
    }
  }

  // [3단] 법률적으로 무리한 주장 표
  const tier3Container = $("tier3Rows");
  const tier3EmptyMsg = $("tier3Empty");
  if (tier3Container) {
    tier3Container.replaceChildren();
    if (!tier3Items.length) {
      if (tier3EmptyMsg) {
        tier3EmptyMsg.hidden = false;
        tier3EmptyMsg.textContent = state.run ? "무리한 주장 또는 참고자료 모순 항목이 없습니다." : "검증 결과가 없습니다.";
      }
    } else {
      if (tier3EmptyMsg) tier3EmptyMsg.hidden = true;
      for (const item of tier3Items) {
        tier3Container.append(renderReviewRow(item, 3, findingsMap));
      }
    }
  }

  labelTableCells("reviewTable");
  labelTableCells("tier3Table");
  requestAnimationFrame(() => applyClamps(document));

// TK-94: 미확인 판례/법령 정리된 표 하단부에 [📋 엘박스/AI 검증 프롬프트] 소형 버튼 단일 배치
  const tableActions = $("reviewTableActions");
  if (tableActions) {
    tableActions.replaceChildren();

    // 외부 AI 전송 정책 확인: LOCAL_ONLY인 경우 외부 전송 버튼 숨김
    const policy = state.project?.external_ai_policy || "LOCAL_ONLY";
    if (policy === "LOCAL_ONLY") {
      tableActions.hidden = true;
    } else {
      // 대상 필터: filterUnverifiedAuthorities 함수 사용 (공식 확인 항목 배제)
      const unverifiedAuthorities = filterUnverifiedAuthorities(filteredItems);

      if (unverifiedAuthorities.length > 0) {
        const promptBtn = button("📋 엘박스/AI 검증 프롬프트 만들기", () => {
          rememberPromptCodes("A", unverifiedAuthorities);
          copyToClipboard(
            buildExternalAiPromptForUnverifiedAuthorities(unverifiedAuthorities, state.project?.incident_date, policy),
            "엘박스/법률 AI 검증 프롬프트가 복사되었습니다."
          );
        }, "primary external-ai-prompt-btn");
        promptBtn.title = `미확인 판례·법령 ${unverifiedAuthorities.length}건을 엘박스 등 법률 AI에 한 번에 질의할 수 있는 일괄 프롬프트를 복사합니다.`;

        const badge = node("span", `(미확인 판례·법령 ${unverifiedAuthorities.length}건)`, "muted small review-prompt-count");
        tableActions.append(promptBtn, externalAnswerButton("A", unverifiedAuthorities), badge);
        const syncWarnA = externalSyncStatusNode();
        if (syncWarnA) tableActions.append(syncWarnA);
        tableActions.hidden = false;
      } else {
        tableActions.hidden = true;
      }
    }
  }

  // 2026-10-25 사용자 요구: '법률적으로 무리한 주장' 탭에도 엘박스/AI 검증 프롬프트와 답변 붙여넣기를 둔다.
  // 주장 문장이 들어가므로 서버의 프로젝트 정책 가림을 거친 문장만 프롬프트에 넣는다.
  const legalActions = $("legalClaimsActions");
  if (legalActions) {
    legalActions.replaceChildren();
    const policy = state.project?.external_ai_policy || "LOCAL_ONLY";
    if (policy === "LOCAL_ONLY" || !tier3Items.length) {
      legalActions.hidden = true;
    } else {
      const promptBtn = button("📋 엘박스/AI 검증 프롬프트 만들기", action(async () => {
        const pid = state.project.id;
        const {texts} = await api(`/projects/${pid}/external-ai/prompt-texts`, {method: "POST", body: {texts: tier3Items.map(i => friendlyText(i.claim_text || ""))}});
        const entries = tier3Items.map((item, index) => ({
          code: `B${index + 1}`, claim: texts[index] || "",
          authority: item.cited_authority ? (policy === "MASKED" ? maskAuthorityIdentifier(item.cited_authority) : item.cited_authority) : "",
        }));
        rememberPromptCodes("B", tier3Items);
        await copyToClipboard(buildExternalAiPromptForLegalClaims(entries, state.project?.incident_date), "엘박스/법률 AI 검토 프롬프트가 복사되었습니다.");
      }), "primary external-ai-prompt-btn");
      promptBtn.title = `이 표의 주장 ${tier3Items.length}건을 개인정보 가림 후 한 번에 질의하는 프롬프트를 복사합니다.`;
      legalActions.append(promptBtn, externalAnswerButton("B", tier3Items),
        node("span", `(검토 대상 주장 ${tier3Items.length}건)`, "muted small review-prompt-count"));
      const syncWarnB = externalSyncStatusNode();
      if (syncWarnB) legalActions.append(syncWarnB);
      legalActions.hidden = false;
    }
  }
  for (const id of ["referenceStatus", "legalReferenceStatus"]) {
    const box = $(id);
    if (!box) continue;
    if (id === "referenceStatus") captureReferenceDetailsState(box);
    box.replaceChildren();
    const line = referenceStatusLine(docs, unmatchedReferences.length, id === "referenceStatus");
    if (line) box.append(line);
  }

  // 4. 하단 미확인 범위 및 RAG/추가 법조문 보존 (정보 손실 0 유지)
  const unverifiedContainer = $("unverifiedScopeContainer");
  if (unverifiedContainer) {
    unverifiedContainer.replaceChildren();
    // 실제로 확인하지 못한 것이 없으면 카드를 만들지 않는다.
    const all = state.run?.unverified_items || [], items = all.filter(isTrulyUnverified);
    if (items.length) {
      const counts = countBy(items, it => ({reference_library: "참고자료", reference_review: "참고자료", citation: "인용"})[it.kind] || "기타");
      const card = node("details", null, "unverified-card");
      const head = node("summary");
      head.append(node("strong", `확인하지 못한 범위 ${items.length}건`), node("span", ` · ${counts.map(([k, n]) => `${k} ${n}`).join(" · ")}`, "unverified-counts"));
      card.append(head, unverifiedTypeList(items, false));
      unverifiedContainer.append(card);
    }
    const revised = revisedProvisions(all);
    if (revised) unverifiedContainer.append(revised);
  }

  const refContainer = $("reviewReferencesContainer");
  if (refContainer) {
    refContainer.replaceChildren();

    for (const d of docs) {
      const related = d.engine_data?.related_authorities;
      if (!related) continue;
      const section = node("details", null, "detail-section");
      section.append(node("summary", `${d.filename}: 추가 관련 법조문 검토`),
        node("p", related.note || related.reason || "추가 확인 필요"));
      for (const candidate of related.candidates || []) {
        const verdict = (related.verdicts || []).find(v => v.citation_id === candidate.citation_id);
        section.append(node("p", `${candidate.raw_text} · 출처 조회: ${label(verdict?.status || "NOT_ASSESSED")} · 사건 당시 적용·주장 타당성: 별도 검토 필요`));
      }
      // 조 번호 표기: '7의2' → '제7조의2'(평가 측 보완 R2)
      const articleLabel = (a) => {
        const m = String(a ?? "").match(/^(\d+)(?:의(\d+))?$/);
        return m ? `제${m[1]}조${m[2] && m[2] !== "0" ? `의${m[2]}` : ""}` : `제${a}조`;
      };
      for (const item of related.delegations || []) {
        const titlePart = item.target_title ? `(${item.target_title})` : "";
        section.append(node("p", `[위임] ${item.source_law} ${articleLabel(item.source_article)} → ${item.target_law} ${articleLabel(item.target_article)}${titlePart} · 검토 자료`));
      }
      for (const item of related.explicit_references || []) {
        const titlePart = item.target_title ? `(${item.target_title})` : "";
        section.append(node("p", `[참조] ${item.source_law} ${articleLabel(item.source_article)} → ${item.target_law} ${articleLabel(item.target_article)}${titlePart} · 검토 자료`));
      }
      if (related.precedents && related.precedents.length > 0) {
        // 질의(인용 조문)마다 검색 범위가 다르다 — 질의별로 한 번씩 적는다(평가 측 보완 K1)
        const scopes = [];
        for (const p of related.precedents) {
          const s = p.search_query && p.search_scope ? `${p.search_query}: ${p.search_scope}` : (p.search_scope || "");
          if (s && !scopes.includes(s)) scopes.push(s);
        }
        const scopeDesc = scopes.length ? `${scopes.join(" · ")} — ` : "";
        section.append(node("p", `[관련 판례] ${scopeDesc}권위 순 정렬 ${related.precedents.length}건 · 검토 자료`));
        for (const p of related.precedents) {
          const kindPart = p.case_kind ? `, ${p.case_kind}` : "";
          const namePart = p.case_name ? ` \"${p.case_name}\"` : "";
          section.append(node("p", `· ${p.case_number} (${p.court}, ${p.decision_date}${kindPart})${namePart} (사건 당시 적용·주장 타당성은 별도 검토)`));
        }
      }
      if (related.disposition_criteria && related.disposition_criteria.status === "COMPLETED") {
        // 문구: 사용자 결정 11-04 '권고안 적용' — 보고서 disposition_line과 같은 구성
        const crit = related.disposition_criteria;
        const mRow = crit.matched_row || {};
        const cClaim = crit.document_claim || {};
        const order = cClaim.claimed_order;
        const raw = mRow.criteria_raw || {};
        const critVal = raw[order] || raw[String(order)] || "";
        const industry = String(mRow.industry || "").split(/\s+영\s*제\d+조/)[0].trim();
        const resultLabel = { MATCHED: "일치", DISCREPANCY_DETECTED: "불일치(확인 필요)" }[crit.comparison_result] || "확인 필요";
        const parts = [`[처분기준 검토] ${crit.law_name || ""} ${crit.appendix_label || ""}`.trim()];
        if (industry) parts.push(industry);
        parts.push(`${order}차 위반 '${mRow.violation_text || ""}': 별표 ${critVal} / 서면 ${cClaim.raw_disposition || ""} → ${resultLabel}`);
        if (crit.discretionary_notes) parts.push(crit.discretionary_notes);
        parts.push("검토 자료");
        section.append(node("p", parts.join(" · ")));
      }
      refContainer.append(section);
    }
  }
}

function renderAIVerification() {
  const cardsContainer = $("aiSummaryCards");
  if (!cardsContainer) return;
  cardsContainer.replaceChildren();

  // 배정표 로드 실패 시 AI 탭 오류 안내
  if (state.findingCategories?.error) {
    const errBox = node("div", "배정표를 불러오지 못했습니다. 모든 검토 항목은 '출처가 확인되지 않는 항목' 탭에서 확인할 수 있습니다.", "alert-box error");
    errBox.id = "findingCategoriesErrorNotice";
    cardsContainer.append(errBox);
  }

  const docs = state.result?.documents || [];
  let detectorResults = [];
  let hasQuarantine = false;

  for (const d of docs) {
    if (d.quarantined) hasQuarantine = true;
    const det = (d.ai_detector_result && d.ai_detector_result.verdict) ? d.ai_detector_result : (d.engine_data && d.engine_data.ai_detector_result && d.engine_data.ai_detector_result.verdict ? d.engine_data.ai_detector_result : null);
    if (det) {
      detectorResults.push({ filename: d.filename, ...det });
    }
  }

  // 1) 문서 AI 생성 여부 진단 카드
  const card1 = node("div", null, "summary-card summary-card-wide");
  card1.append(node("h3", "문서 AI 생성 여부 진단"));
  if (detectorResults.length > 0) {
    for (const res of detectorResults) {
      const [verdictLabel, badgeClass] = authorshipVerdict(res.verdict);
      const item = node("div", null, "card-item");
      // TK-264: 파일명과 판정을 한 줄에 두고, 점수 정의·분포·검토 범위는 '점수와 검토 범위'에 접어 둔다.
      const head = node("div", null, "item-head");
      head.append(node("span", res.filename || "문서", "item-name"), node("span", verdictLabel, badgeClass));
      item.append(head);
      const more = node("details", null, "more score-details");
      more.append(node("summary", "점수와 검토 범위"));
      more.append(node("p", `AI 작성 가능성 추정치 ${(res.score || 0).toFixed(2)}`, "muted"));
      const dist = Object.entries(res.signals?.verdict_distribution || {}).filter(([, n]) => n);
      if (dist.length) more.append(node("p", `모델별 판단 분포: ${dist.map(([v, n]) => `${authorshipVerdict(v)[0]} ${n}`).join(", ")}`, "muted"));
      if (res.signals?.score_definition) more.append(node("p", friendlyText(`추정치: ${res.signals.score_definition} 신뢰도: ${res.signals.confidence_definition}`), "muted metric-definition"));
      const coverage = res.signals?.coverage;
      let scopeLimited = null;
      if (coverage) {
        const total = coverage.total_chars || 0;
        const inspected = coverage.inspected_chars || 0;
        const ruleChars = coverage.rule_inspected_chars;
        let scopeText;
        if (!coverage.model_executed) {
          const rulePart = ruleChars != null
            ? `규칙 기반 ${ruleChars}자 전수 검사 완료`
            : "규칙 기반 1차 진단 수행";
          const aiState = coverage.sampling_mode === "not_run" ? "미실행" : "호출 실패·차단";
          scopeText = `작성 주체 검토 범위: ${rulePart} · 외부 AI 모델 ${inspected}/${total}자 (${aiState}). 직접 인용·문서 속 지시문은 작성 주체 근거에서 제외합니다.`;
        } else if (coverage.is_full_coverage) {
          const ruleNote = ruleChars != null ? ` (규칙 전수 ${ruleChars}자)` : "";
          scopeText = `작성 주체 검토 범위: ${inspected}/${total}자 · 대상 본문 전체${ruleNote}. 직접 인용·문서 속 지시문은 작성 주체 근거에서 제외합니다.`;
        } else {
          const ruleNote = ruleChars != null ? ` (규칙 기반 ${ruleChars}자 전수 검사 완료)` : "";
          scopeText = `작성 주체 검토 범위: 외부 AI 모델 표본 ${inspected}/${total}자 · 일부 표본${ruleNote}. 직접 인용·문서 속 지시문은 작성 주체 근거에서 제외합니다.`;
        }
        // 본문 전체를 모델이 검토한 정상 경우만 접는다. 미실행·실패·표본 검토는 결과를 읽는 데 필요한 제한이므로 바로 보인다.
        if (coverage.model_executed && coverage.is_full_coverage) more.append(node("p", scopeText, "muted"));
        else scopeLimited = node("p", scopeText, "muted scope-limited");
      }
      const opinions = res.signals?.llm_opinions || res.model_opinions || res.opinions || [];
      const failures = Object.entries(res.signals?.llm_failures || {});
      const summary = (res.reasons || []).filter(r => !opinions.length || !/^\[[a-z]+\] /.test(r));
      if (summary.length) {
        const reasonList = node("ul", null, "reason-list");
        for (const r of summary) reasonList.append(node("li", friendlyText(r).replace(/^객관적 작성 흔적을 찾지 못해 판단을 유보함(\(흔적이 없다는 것이 사람 작성의 근거는 아님\))?$/, "AI가 썼다고 볼 객관적 흔적을 찾지 못했습니다. 사람이 썼다는 뜻은 아닙니다.")));
        item.append(reasonList);
      }
      if (scopeLimited) item.append(scopeLimited);
      if (opinions.length || failures.length) item.append(modelOpinions(opinions, failures, res.signals?.llm_failure_models || {}));
      item.append(more);
      card1.append(item);
    }
  } else {
    card1.append(node("p", state.run ? "검증 완료 후 분석 결과를 표시합니다." : "검증을 시작하면 AI 작성 여부를 진단합니다.", "muted"));
  }

  // P1: AI 진단(AI_DIAGNOSIS) 범주의 finding 목록도 카드가 하나씩 보여준다
  const aiFindings = (state.findings || []).filter(isAIDiagnosisFinding);
  if (aiFindings.length > 0) {
    card1.append(node("h4", "AI 작성 진단 세부 항목"));
    const list = node("ul", null, "security-finding-list ai-finding-list");
    // V1.0.0 5·5-2: 같은 제목의 항목은 제목을 한 번만 쓰고 근거를 번호 목록으로 묶는다.
    const groups = new Map();
    for (const f of aiFindings) {
      const key = `${f.severity}|${f.title}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(f);
    }
    for (const members of groups.values()) {
      const f = members[0];
      const item = node("li", null, "security-finding-item");
      const head = node("div", null, "finding-group-head");
      head.append(node("span", label(f.severity), `badge ${f.severity}`), node("strong", ` ${friendlyText(f.title)}`));
      if (members.length > 1) head.append(node("small", ` (${members.length}건)`, "muted"));
      item.append(head);
      const reasons = node("ol", null, "finding-group-reasons");
      for (const m of members) {
        const li = node("li");
        li.append(button(friendlyText(m.detail) || "상세 보기", () => openFinding(m), "link-button reason-link"));
        reasons.append(li);
      }
      item.append(reasons);
      list.append(item);
    }
    card1.append(list);
  }

  // 2) 프롬프트 인젝션 검증 카드 & 3) 보안 카드
  cardsContainer.append(card1, injectionCard(docs, hasQuarantine, state.findings), securityCard(docs, state.findings));
}

// '법리적 타당성 검토 및 반박 근거' 칸: 검토 결과 / AI 교차검증 요약 / 모델별 판정·근거를 줄마다 나눈다.
// 구조(reasoning_sections)가 없는 이전 결과는 문자열의 줄바꿈을 그대로 살려 보여 준다.
function reasoningBlock(r) {
  const sec = r.reasoning_sections;
  if (!sec || !sec.review) return node("p", r.legal_reasoning || "", "legal-reasoning");
  const box = node("div", null, "legal-reasoning-block");
  const review = node("p", null, "reasoning-line");
  review.append(node("strong", "타당성 검토 결과"), document.createTextNode(` : ${sec.review}`));
  box.append(review);
  if (sec.ai_label) {
    const label = node("p", null, "reasoning-line");
    label.append(node("strong", "AI 교차검증 결과 참고"), document.createTextNode(` : ${sec.ai_label}`));
    const list = node("ul", null, "ai-opinion-list");
    for (const o of sec.opinions || []) {
      const item = node("li");
      item.append(node("span", `(${o.name} : ${o.verdict})`, "ai-opinion-verdict"));
      if (o.reasoning) item.append(node("span", o.reasoning, "ai-opinion-reason"));
      list.append(item);
    }
    box.append(label, list);
  }
  return box;
}

function formatTimelineDateLabel(item) {
  if (item?.formatted_date) return item.formatted_date;
  const raw = String(item?.date || item?.event_date || "").trim();
  const match = raw.match(/^(\d{4})-(\d{1,2})-(\d{1,2})/);
  if (!match) return raw || "일시 미확인";
  const dt = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const weekdays = ["일", "월", "화", "수", "목", "금", "토"];
  return `${String(Number(match[1]) % 100).padStart(2, "0")}.${Number(match[2])}.${Number(match[3])}.(${weekdays[dt.getDay()]})`;
}

// TK-266: 날짜 다음에 시각으로 정렬한다. 시각을 적지 않은 사실은 그날의 맨 앞에 둔다.
function timelineSortKey(item) {
  const raw = String(item?.date || item?.event_date || "").trim();
  const day = /^\d{4}-\d{2}-\d{2}/.test(raw) ? raw.slice(0, 10) : "9999-99-99";
  return `${day} ${Number.isFinite(item?.time_minutes) ? String(item.time_minutes + 1).padStart(4, "0") : "0000"}`;
}

// 쪽이 정해져 있는 파일은 PDF뿐이다. 한글·워드 파일은 모두 1쪽으로 읽히므로 장·절로 위치를 적는다.
function timelinePlace(doc, item) {
  const paged = item.page && (!doc || /\.pdf$/i.test(doc.filename || ""));
  return paged ? `${item.page}쪽` : String(item.section || "").replace(/ /g, "\u00a0");
}

// 같은 사실을 여러 곳에 적었으면 위치를 모두 적는다.
function timelineSourceLabel(doc, item) {
  const places = [item, ...(item.same_time_statements || [])].map(i => timelinePlace(doc, i)).filter(Boolean);
  return [doc?.filename || "서면", [...new Set(places)].join(", ")].filter(Boolean).join(" ");
}

function formatTimelineEvidence(item) {
  if (item?.evidence_summary) return item.evidence_summary;
  const refs = Array.isArray(item?.evidence_references) ? item.evidence_references : [];
  const texts = refs.map(r => String(r?.raw_text || "").trim()).filter(Boolean);
  return texts.length ? texts.join(", ") : "[근거 미작성]";
}

// TK-268: 양측이 말하는 사실이 다르면 그 차이를 사실 아래에 나란히 둔다. 법리 주장은 서버가 덜어 낸다.
function timelinePositions(event) {
  return (event.disputes || []).filter(d => d.positions?.length).map((dispute, _, all) => {
    const box = node("div", null, "timeline-positions"), list = node("ul");
    box.append(node("div", new Set(dispute.positions.map(p => p.party)).size > 1 ? "양측이 말하는 사실이 다름" : "한쪽이 다르게 말함", "timeline-positions-title"));
    if (all.length > 1 && dispute.topic) box.append(node("div", dispute.topic, "timeline-positions-topic"));
    for (const position of dispute.positions) {
      const row = node("li"), doc = state.documents.find(d => d.id === position.document_id);
      row.append(node("strong", position.party), node("span", position.summary || position.text));
      const place = timelinePlace(doc, position);
      if (place) row.append(node("span", ` (${place})`, "timeline-place"));
      if (position.text && position.text !== position.summary) row.title = position.text;
      list.append(row);
    }
    box.append(list);
    return box;
  });
}
function timelinePositionLines(event) {
  return (event.disputes || []).flatMap(d => (d.positions || []).map(p => `${p.party}: ${p.summary || p.text}`));
}
// 상세 창에 넘길 원문 위치. 확인 항목(finding)이 아니므로 등급·판정 정보는 없다.
function timelineSource(event) {
  const statements = [event, ...(event.same_time_statements || [])].filter(s => s.description && (!s.document_id || s.document_id === event.document_id));
  return {place: true, page: event.page, title: `${formatTimelineDateLabel(event)} ${event.formatted_time || ""}`.trim(),
    detail: event.formatted_content || "",
    evidence: statements.map(s => ({excerpt: s.description, page: s.page, block_id: s.block_id, document_id: event.document_id}))};
}
function renderTimeline() {
  const tbody = $("timelineRows");
  const emptyEl = $("timelineEmpty");
  const countEl = $("timelineCount");
  const copyBtn = $("copyTimelineMarkdown");
  if (!tbody) return;
  tbody.replaceChildren();
  const rawEvents = Array.isArray(state.run?.timeline) ? [...state.run.timeline] : [];
  rawEvents.sort((a, b) => timelineSortKey(a).localeCompare(timelineSortKey(b)));
  if (countEl) countEl.textContent = rawEvents.length ? `${rawEvents.length}건` : "";
  if (emptyEl) emptyEl.hidden = rawEvents.length > 0;
  if (copyBtn) {
    copyBtn.disabled = !rawEvents.length;
    copyBtn.onclick = async () => {
      const escapeMd = v => String(v ?? "").replace(/\s+/g, " ").trim().replace(/\\/g, "\\\\").replace(/\|/g, "\\|");
      const md = [
        "| 일시 | 내용 | 관련근거 |",
        "| :--- | :--- | :--- |",
        ...rawEvents.map(ev => {
          const d = escapeMd(`${formatTimelineDateLabel(ev)} ${ev.formatted_time || ""}`);
          const c = escapeMd([ev.formatted_content || ev.description || ev.text || "", ...timelinePositionLines(ev)].join(" / "));
          const e = escapeMd(formatTimelineEvidence(ev));
          return `| ${d} | ${c} | ${e} |`;
        }),
      ].join("\n");
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(md);
    };
  }
  for (const e of rawEvents) {
    const tr = document.createElement("tr");
    const dateTd = document.createElement("td");
    dateTd.append(node("strong", formatTimelineDateLabel(e), "timeline-date-text"));
    if (e.formatted_time) dateTd.append(node("span", e.formatted_time, "timeline-time-text"));

    const contentTd = document.createElement("td");
    contentTd.append(node("div", String(e.formatted_content || e.description || e.text || "").trim() || "-", "timeline-content"));
    // 내용은 핵심 사실 요약이다. 요약이 뜻을 바꾸지 않았는지 볼 수 있게 원문을 함께 둔다.
    const restated = Array.isArray(e.same_time_statements) ? e.same_time_statements : [];
    const originals = [e, ...restated].filter(r => r.description);
    const srcDoc = state.documents.find(d => d.id === e.document_id);
    if (originals.length > 1 || (originals[0] && originals[0].description !== e.formatted_content)) {
      const more = node("details", "", "timeline-original");
      const list = node("ul");
      for (const r of originals) {
        const item = node("li", r.description);
        const place = originals.length > 1 ? timelinePlace(srcDoc, r) : "";
        if (place) item.append(node("span", ` (${place})`, "timeline-place"));
        list.append(item);
      }
      more.append(node("summary", originals.length > 1 ? `원문 ${originals.length}건` : "원문"), list);
      contentTd.append(more);
    }
    contentTd.append(...timelinePositions(e));

    // 관련근거: 서면이 든 증거가 먼저, 그 사실이 적힌 파일과 위치가 다음 줄이다.
    const evTd = document.createElement("td");
    const evidenceText = formatTimelineEvidence(e);
    const evidence = node("div", "", "timeline-evidence");
    if (evidenceText === "[근거 미작성]") evidence.append(node("span", "[근거 미작성]", "badge evidence-missing"));
    else evidence.textContent = evidenceText;
    evTd.append(evidence);
    if (srcDoc || e.page) {
      const source = node("div", "", "timeline-source");
      const locBtn = node("button", timelineSourceLabel(srcDoc, e), "timeline-source-link");
      locBtn.type = "button";
      if (srcDoc) locBtn.onclick = () => openDocument(srcDoc, timelineSource(e));
      source.append(locBtn);
      evTd.append(source);
    }

    tr.append(dateTd, contentTd, evTd);
    tbody.append(tr);
  }
  labelTableCells("timelineTable");
}
async function openDocument(d, finding = null, runId = state.run?.id) {
  const viewing = state.viewing = {document: d, finding, targets: [], cards: new Map()};
  state.page = finding?.page || 1;
  $("detailTitle").textContent = friendlyText(finding?.title) || "자료 원문";
  $("viewerFilename").textContent = d.filename;
  $("originalDownload").href = `/api/documents/${d.id}/original`;
  $("originalDownload").hidden = false;
  $("pageArea").replaceChildren();
  $("detailContent").replaceChildren();
  if (finding) renderDetail(finding);
  else $("detailContent").append(node("p", `${d.evidence_number||"증거번호 미지정"} · ${label(d.submitted_by)}`), node("p", `SHA-256: ${d.sha256}`, "technical"));
  if (!$("detailDialog").open) $("detailDialog").showModal();
  const blocks = await api(`/documents/${d.id}/blocks?include_hidden=false${runId?`&run_id=${runId}`:""}`);
  if (state.viewing !== viewing) return;
  state.pages = blocks.pages || [];
  state.blocks = blocks.blocks || [];
  linkEvidence();
  // 첫 근거가 있는 곳을 바로 연다. 결과에 쪽이 없어도 본문에서 찾은 위치를 쓴다.
  if (viewing.targets.length) state.page = viewing.targets[0].page || state.page;
  await renderPage();
  if (viewing.targets.length) showEvidence(viewing.targets[0].number, false);
}
async function openFinding(f) {
  const d = state.documents.find(d => d.id === f.document_id);
  if (d) return openDocument(d, f);
  state.viewing = null;
  $("detailTitle").textContent = friendlyText(f.title);
  $("viewerFilename").textContent = "프로젝트 전체";
  $("originalDownload").hidden = true;
  $("prevPage").disabled = true;
  $("nextPage").disabled = true;
  $("pageNumber").textContent = "";
  $("pageArea").replaceChildren(node("p", "여러 자료를 함께 본 결과라 한 본문에 표시하지 않습니다.", "muted"));
  $("detailContent").replaceChildren();
  renderDetail(f);
  if (!$("detailDialog").open) $("detailDialog").showModal();
}
// 오른쪽 근거마다 본문 위치를 찾아 번호를 붙인다. 서면 본문이 아닌 근거(공식 원문·설명)는 그렇다고 적는다.
function linkEvidence() {
  const viewing = state.viewing;
  const link = ({item, card}) => {
    const parts = !item.document_id || item.document_id === viewing.document.id ? sourceView.locate(item, state.blocks) : null;
    if (!parts) return false;
    const number = viewing.cards.size + 1;
    viewing.targets.push(...parts.map((part, i) => ({...part, number, first: i === 0})));
    viewing.cards.set(number, card);
    card.prepend(node("span", String(number), "evidence-number"));
    card.append(button("본문에서 보기", () => showEvidence(number), "evidence-jump"));
    return true;
  };
  for (const row of viewing.pending || []) if (!link(row)) row.card.append(node("small", "서면 밖 자료·설명", "muted"));
  // 근거가 모두 공식 기록·설명이면, 이 항목이 가리키는 인용을 본문에 표시한다.
  const id = viewing.finding?.confidence_features?.citation_id;
  const citation = !viewing.cards.size && id && (state.result?.documents || []).flatMap(d => d.citations || []).find(c => c.citation_id === id);
  if (citation?.raw_text) {
    const card = evidenceCard(citation.raw_text, "서면의 인용");
    if (link({item: {...citation, excerpt: citation.raw_text}, card})) viewing.evidenceRoot.prepend(card);
  }
}
function evidenceCard(text, caption) {
  const card = node("blockquote", null, "evidence");
  if (caption) card.append(node("span", friendlyText(caption), "evidence-caption"));
  card.append(node("span", text, "evidence-text"));
  return card;
}
async function showEvidence(number, fromRight = true) {
  const viewing = state.viewing, target = viewing?.targets.find(t => t.number === number);
  if (!target) return;
  if (target.page && target.page !== state.page) { state.page = target.page; await renderPage(); }
  for (const [n, card] of viewing.cards) card.classList.toggle("current", n === number);
  const marks = [...$("pageArea").querySelectorAll("[data-evidence]")];
  for (const mark of marks) mark.classList.toggle("current", mark.dataset.evidence === String(number));
  const mark = marks.find(m => m.dataset.evidence === String(number));
  if (mark) {
    // 창 전체가 아니라 왼쪽 본문만 움직인다.
    const area = $("pageArea"), gap = mark.getBoundingClientRect().top - area.getBoundingClientRect().top;
    area.scrollTop += gap - area.clientHeight / 4;
    if (fromRight && innerWidth <= 900) area.scrollIntoView({block: "nearest"});
  }
}
function pickEvidence(number) {
  showEvidence(number, false);
  state.viewing?.cards.get(number)?.scrollIntoView({block: "nearest"});
}
async function renderPage() {
  const {document: d, finding: f, targets} = state.viewing;
  $("pageNumber").textContent = `${state.page} / ${Math.max(state.pages.length,state.page)}`;
  $("prevPage").disabled = state.page <= 1;
  $("nextPage").disabled = state.page >= state.pages.length;
  const area = $("pageArea"), blocks = (state.blocks || []).filter(b => b.page === state.page);
  area.replaceChildren();
  area.scrollTop = 0;
  if (!d.filename.toLowerCase().endsWith(".pdf")) {
    area.append(sourceView.textPage(blocks, targets, pickEvidence));
    return;
  }
  const sheet = node("div", null, "source-page page-sheet"), img = node("img");
  img.alt = `${d.filename} ${state.page}쪽 원문`;
  img.src = `/api/documents/${d.id}/pages/${state.page}.png`;
  // 쪽 그림을 만들 수 없으면 추출한 본문을 대신 보인다.
  img.onerror = () => { if (sheet.isConnected) area.replaceChildren(node("p", "쪽 그림을 표시할 수 없어 추출한 본문을 보입니다.", "muted"), sourceView.textPage(blocks, targets, pickEvidence)); };
  sheet.append(img);
  area.append(sheet);
  const page = state.pages.find(p => p.page_number === state.page);
  if (!page?.width || !page?.height) return;
  const boxes = targets.filter(t => t.page === state.page && t.block.bbox).map(t => [t.block.bbox, t.number]);
  if (!boxes.length && f?.bbox && f.page === state.page) boxes.push([f.bbox, null]);
  for (const [[x0, y0, x1, y1], number] of boxes) {
    const box = node("div", null, "highlight-box");
    Object.assign(box.style, {left: `${x0/page.width*100}%`, top: `${y0/page.height*100}%`,
      width: `${(x1-x0)/page.width*100}%`, height: `${(y1-y0)/page.height*100}%`});
    if (number) { box.dataset.evidence = number; box.append(node("span", String(number), "evidence-number")); }
    sheet.append(box);
  }
}

function renderDetail(f) {
  const area = $("detailContent");
  area.replaceChildren();
  if (!f.place) area.append(findingNavigation(f), node("span", `${label(f.severity)} · ${label(f.status)}`, `badge ${f.severity}`));
  const detail = friendlyText(sourceView.withoutRepeatedExcerpt(f.detail, f.evidence)).replace(/([^.])\.\.$/, "$1.");
  if (detail) area.append(node("p", detail));
  const pending = [], root = node("div", null, "evidence-list");
  for (const e of f.evidence || []) {
    const card = e.sealed ? evidenceCard("보호된 내용은 별도 열람 승인이 필요합니다.") :
      evidenceCard(e.excerpt || e.description || e.note || "발췌문 없음", e.excerpt ? e.description : "");
    root.append(card);
    if (!e.sealed && e.excerpt) pending.push({item: e, card});
  }
  area.append(root);
  if (state.viewing) Object.assign(state.viewing, {pending, evidenceRoot: root});
  for (const source of f.sources || []) area.append(safeLink(typeof source === "string" ? source : source.url, "근거 출처"), node("br"));
  if (f.place) return;
  area.append(...workflowUI.citationReviews(f));
  const technical = node("details", null, "detail-section");
  technical.append(node("summary", "기술적 판정 정보"), node("pre", `유형: ${f.type}\n상태: ${f.status}\n엔진: ${f.engine}\n근거 등급: ${f.evidence_grade}\n신뢰도 지표: ${f.confidence} (확률 아님)\n실행 ID: ${f.run_id}`, "technical"));
  area.append(technical);
  icons();
}
function findingNavigation(f) {
  const nav = node("div", null, "toolbar finding-navigation"), all = state.findings || [], index = all.findIndex(item => item.id === f.id);
  for (const [step, icon, title] of [[-1, "arrow-left", "이전 항목"], [1, "arrow-right", "다음 항목"]]) {
    const target = all[(index + step + all.length) % all.length];
    const move = iconButton(icon, title, () => openFinding(target));
    move.disabled = index < 0 || !target || target.id === f.id;
    nav.append(move);
  }
  if (index >= 0) nav.append(node("span", `${index + 1} / ${all.length}`, "muted"));
  return nav;
}
async function loadReports() {
  const id = state.project.id;
  const reports = await api(`/projects/${id}/reports`);
  if (state.project?.id !== id) return;
  $("reportList").replaceChildren();
  if (!reports.length) empty($("reportList"), "생성된 보고서가 없습니다.");
  for (const report of reports) {
    const row = node("article", null, "row-item report-row");
    const info = node("div", null, "report-row-info");
    info.append(node("span", `${dateText(report.created_at)} · 실행 ${report.run_id.slice(0,8)}`, "muted"));
    const links = node("div", null, "report-links");
    for (const [fmt, artifact] of Object.entries(report.artifacts || {})) {
      if (artifact.download) {
        const a = node("a", fmt.toUpperCase(), "button");
        a.href = artifact.download;
        links.append(a);
      } else if (artifact.error) links.append(node("span", `${fmt}: 생성 실패`, "error"));
    }
    row.append(info, links);
    reportWorkbench.decorate(report, row);
    $("reportList").append(row);
  }
  await reportWorkbench.showActive(id, $("reportList"));
}
async function createReport() {
  return reportWorkbench.create();
}
document.querySelectorAll("[data-close]").forEach(el => el.onclick = () => el.closest("dialog").close());
document.querySelectorAll("[data-tab]").forEach(el => el.onclick = () => switchTab(el.dataset.tab));
document.querySelectorAll("[data-mobile-nav]").forEach(el => el.onclick = () => {
  const navKey = el.dataset.mobileNav;
  if (navKey === "home") {
    const overview = $("templateAOverview");
    if (overview) overview.hidden = false;
    switchTab("documents");
    syncMobileBottomNav("home");
    window.scrollTo({top: 0, behavior: "smooth"});
  } else if (navKey) {
    switchTab(navKey);
  }
});
document.querySelectorAll(".sidebar-menu [data-side-nav]").forEach(el => el.onclick = () => {
  document.querySelectorAll(".sidebar-menu [data-side-nav]").forEach(b => b.classList.toggle("active", b === el));
  const key = el.dataset.sideNav;
  if (key === "projects") {
    loadProjects({ interactiveAuth: false }).catch(() => {});
    $("projectSearch")?.focus();
  } else if (key === "history") {
    const histBtn = [...document.querySelectorAll("#jobControls button")].find(b => b.textContent.includes("검증 이력"));
    histBtn?.click();
  } else if (key === "reports") {
    if (!state.project) return toast("먼저 프로젝트를 선택하세요.");
    switchTab("reports");
  } else if (key === "settings") {
    $("settingsButton")?.click();
  }
});
document.addEventListener("click", e => {
  const jump = e.target.closest("[data-jump-tab]");
  if (jump) {
    e.preventDefault();
    const target = jump.getAttribute("data-jump-tab");
    if (target) switchTab(target);
  }
  const sidebar = $("sidebar");
  const menuBtn = $("menuButton");
  if (sidebar && sidebar.classList.contains("open") && !sidebar.contains(e.target) && (!menuBtn || !menuBtn.contains(e.target))) {
    sidebar.classList.remove("open");
    if (menuBtn) menuBtn.setAttribute("aria-expanded", "false");
  }
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && $("sidebar")?.classList.contains("open") && !document.querySelector("dialog[open]")) {
    $("sidebar").classList.remove("open");
    $("menuButton")?.setAttribute("aria-expanded", "false");
  }
});
$("menuButton").onclick = () => {
  if (narrowScreen()) {
    const opened = $("sidebar").classList.toggle("open");
    if (opened) loadProjects({ interactiveAuth: false }).catch(() => {});
  } else {
    const collapsed = document.querySelector(".workspace").classList.toggle("sidebar-collapsed");
    try { localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0"); } catch (e) { /* 저장 불가 환경: 이번 화면에서만 적용 */ }
  }
  syncSidebarToggle();
};
try { if (localStorage.getItem(SIDEBAR_KEY) === "1") document.querySelector(".workspace").classList.add("sidebar-collapsed"); } catch (e) { /* 저장 불가 환경 */ }
window.matchMedia("(max-width: 700px)").addEventListener("change", syncSidebarToggle);
syncSidebarToggle();
$("projectSearch").oninput = renderProjects;
$("newProjectBtn").onclick = action(() => editProject(true));
for (const id of ["editProject"]) $(id).onclick = action(() => editProject());
$("projectForm").onsubmit = saveProject;
$("scopeFilter").onchange = renderDocuments;
$("selectAll").onchange = () => {
  for (const d of filteredDocuments())
    if ($("selectAll").checked) state.selected.add(d.id);
    else state.selected.delete(d.id);
  renderDocuments();
};
$("bulkExclude").onclick = action(() => setScope([...state.selected], false));
$("bulkInclude").onclick = action(() => setScope([...state.selected], true));
if ($("privacyAck")) {
  $("privacyAck").onchange = e => {
    if (e.target.checked && $("privacyAckError")) {
      $("privacyAckError").hidden = true;
      $("privacyAckError").textContent = "";
    }
  };
}
if ($("privacyConfirmBtn")) {
  $("privacyConfirmBtn").onclick = handlePrivacyConfirm;
}
if ($("privacyCancelBtn")) {
  $("privacyCancelBtn").onclick = () => {
    pendingUploadFiles = [];
    if ($("fileInput")) $("fileInput").value = "";
    $("privacyDialog")?.close();
  };
}
if ($("privacyNoticeRevisit")) {
  $("privacyNoticeRevisit").onclick = e => {
    e.preventDefault();
    pendingUploadFiles = [];
    openPrivacyDialog(false);
  };
}
if ($("privacyDialog")) {
  $("privacyDialog").addEventListener("close", () => {
    if (pendingUploadFiles.length > 0) {
      pendingUploadFiles = [];
      if ($("fileInput")) $("fileInput").value = "";
    }
  });
}
const fileBtnEl = $("fileInputButton") || document.querySelector('label[for="fileInput"]');
if (fileBtnEl) {
  fileBtnEl.addEventListener("click", e => {
    if (!isPrivacyNoticeLoaded()) {
      e.preventDefault();
      const msg = privacyNoticeConfig?.error || "개인정보 처리 안내를 불러오는 중입니다. 잠시 후 다시 시도해 주세요.";
      toast(msg);
    }
  });
}
$("fileInput").onchange = action(e => {
  if (!isPrivacyNoticeLoaded()) {
    $("fileInput").value = "";
    const msg = privacyNoticeConfig?.error || "개인정보 처리 안내를 불러오는 중입니다. 잠시 후 다시 시도해 주세요.";
    return toast(msg);
  }
  const files = [...e.target.files];
  if (!files.length) return;
  const id = state.project?.id;
  if (!id) return;
  if (getPrivacyAck(id)) {
    return upload(files);
  }
  pendingUploadFiles = files;
  openPrivacyDialog(true);
});
$("dropArea").ondragover = e => {
  e.preventDefault();
  e.currentTarget.classList.add("dragging");
};
$("dropArea").ondragleave = e => e.currentTarget.classList.remove("dragging");
$("dropArea").ondrop = action(async e => {
  e.preventDefault();
  e.currentTarget.classList.remove("dragging");
  if (!isPrivacyNoticeLoaded()) {
    const msg = privacyNoticeConfig?.error || "개인정보 처리 안내를 불러오는 중입니다. 잠시 후 다시 시도해 주세요.";
    return toast(msg);
  }
  const files = [...e.dataTransfer.files];
  if (!files.length) return;
  const id = state.project?.id;
  if (!id) return;
  if (getPrivacyAck(id)) {
    return upload(files);
  }
  pendingUploadFiles = files;
  openPrivacyDialog(true);
});
$("documentForm").onsubmit = action(async e => {
  e.preventDefault();
  await api(`/documents/${state.editDocumentId}`, {
    method: "PATCH",
    body: {...Object.fromEntries(new FormData(e.currentTarget)), submitted_on:e.currentTarget.elements.submitted_on.value || null}
  });
  $("documentDialog").close();
  await refreshScope();
});
for (const id of ["verifyBtn", "reverify"]) $(id).onclick = action(verify);
$("severityFilter")?.addEventListener("input", renderFindings);
$("severityFilter")?.addEventListener("change", renderFindings);
$("reportBtn").onclick = action(createReport);
$("prevPage").onclick = action(async () => {
  state.page--;
  await renderPage();
});
$("nextPage").onclick = action(async () => {
  state.page++;
  await renderPage();
});
function renderDiagnostics(data) {
  const capabilities = data.capabilities || {};
  const ocr = capabilities.ocr || {};
  const ready = ocr.ready === true;
  const reasons = {
    NOT_INSTALLED: "글자 인식 프로그램을 찾지 못했습니다. 서버에 Tesseract와 한국어·영어 언어팩을 설치하고 재시작해야 합니다.",
    PYTHON_DEPENDENCY_MISSING: "글자 인식에 필요한 Python 구성 요소가 없습니다. 배포 이미지의 의존성을 확인하세요.",
    ENGINE_FAILED: "글자 인식 프로그램을 실행하지 못했습니다. 실행 권한과 서버 설치 상태를 확인하세요.",
    LANGUAGES_UNAVAILABLE: "언어팩 목록을 확인하지 못했습니다. 언어팩이 정상이라는 뜻은 아닙니다.",
    LANGUAGES_MISSING: `필요한 인식 언어가 준비되지 않았습니다: ${(ocr.missing_languages || ocr.required_languages || []).join(", ")}`,
    KOREAN_TEST_FONT_MISSING: "자체 점검에 필요한 한국어 글꼴이 없습니다. 배포 이미지에 fonts-nanum을 설치하세요.",
    SCANNED_PDF_RECOGNITION_FAILED: "한국어 시험 PDF의 글자 또는 위치를 확인하지 못했습니다. OCR과 PDF 변환 구성을 점검하세요.",
    SCANNED_PDF_CHECK_FAILED: "한국어 시험 PDF 점검을 완료하지 못했습니다. 서버의 OCR·PDF 구성 요소를 확인하세요."
  };
  const content = $("settingsContent");
  content.replaceChildren(node("p", data.note, "diagnostic-summary"));
  function row(title, status, detail, tone = "LOW") {
    const section = node("section", null, "diagnostic-row");
    const heading = node("div", null, "diagnostic-heading");
    heading.append(node("h3", title), node("span", status, `badge ${tone}`));
    section.append(heading, node("p", detail));
    content.append(section);
  }
  row("스캔 문서 읽기", ready ? "준비 완료" : "점검 필요", ready
    ? "한국어 시험 PDF의 본문과 페이지 위치를 인식했습니다. 실제 문서의 인식 정확도는 별도 확인이 필요합니다."
    : reasons[ocr.self_test?.reason] || reasons[ocr.status] || "OCR 준비 상태를 확인하지 못했습니다.", ready ? "LOW" : "HIGH");
  row("PDF 이미지 변환", capabilities.rasterizer?.available ? "사용 가능" : "사용 불가",
    capabilities.rasterizer?.available ? "PDF 페이지를 이미지로 변환할 수 있습니다. 글자 인식 준비 상태와는 별개입니다."
      : "스캔 PDF를 처리하려면 서버의 pypdfium2 설치를 확인해야 합니다.", capabilities.rasterizer?.available ? "LOW" : "HIGH");
  const dialect = capabilities.database?.dialect;
  const sessionPolicy = capabilities.browser_session;
  if (sessionPolicy) row("로그인 유지", "사용 중 자동 연장",
    `일반 미사용 ${sessionPolicy.idle_hours}시간 · 일반 로그인 최대 ${sessionPolicy.absolute_hours}시간. 비밀번호 로그인은 분석 시작부터 최대 ${sessionPolicy.analysis_protection_hours || 168}시간 보호하고, 종료 후 ${sessionPolicy.result_review_hours || 24}시간 결과 확인 시간을 둡니다. 로그아웃·비밀번호 변경·계정 중지는 즉시 적용하며 토큰·SSO 원본 만료는 별도입니다.`);
  // 저장소가 재시작을 견디는지. 잘못된 배포는 화면상 정상으로 보이므로
  // 무엇이 사라지는지와 조치를 함께 적는다.
  const durability = capabilities.durability;
  const atRisk = durability?.verdict === "AT_RISK";
  const storageLabel = dialect === "postgresql" ? "PostgreSQL" : dialect === "sqlite" ? "SQLite" : "확인 필요";
  row("자료 저장소", atRisk ? `${storageLabel} · 보존되지 않음` : storageLabel,
    atRisk
      ? `재시작·재배포하면 ${(durability.at_risk || []).join(", ")}이(가) 사라집니다. `
        + `데이터베이스: ${durability.database?.reason || "확인 필요"} `
        + `업로드 원본: ${durability.storage?.reason || "확인 필요"} ${durability.remedy || ""}`
      : durability
        ? `${durability.database?.reason || ""} ${durability.storage?.reason || ""} ${durability.note || ""}`
        : "업로드 원본의 영구 저장 위치와 백업을 확인해야 합니다.",
    atRisk ? "HIGH" : "LOW");
  const crypto = capabilities.storage_encryption;
  if (crypto) row("저장 시 암호화",
    crypto.configured === false ? "키 설정 오류" : crypto.enabled ? "적용" : "미적용",
    crypto.note, crypto.enabled && crypto.configured !== false ? "LOW" : "HIGH");
  const worker = capabilities.worker || {};
  const resolved = {inprocess: "서버 내부 처리", celery: "별도 작업 서버"}[worker.mode];
  row("검증 작업 실행", {auto: "자동 선택", inprocess: "서버 내부 처리", celery: "별도 작업 서버"}[capabilities.worker_mode] || "확인 필요",
    (capabilities.worker_mode === "auto" && resolved ? `현재 ${resolved}로 동작합니다. 자동 선택 자체는 오류가 아닙니다. `
      : capabilities.worker_mode === "auto" ? "작업 서버 연결 설정에 따라 실행 방식을 선택합니다. 자동 선택 자체는 오류가 아닙니다. " : "")
    + (worker.concurrency ? `동시에 ${worker.concurrency}건까지 실행합니다. ` : "")
    + (worker.shares_api_process ? "검증이 화면 응답과 같은 서버 자원을 씁니다. 동시 실행을 늘리면 화면이 느려집니다. "
      : worker.shares_api_process === false ? "검증이 별도 서버에서 실행되어 화면 응답에 영향을 주지 않습니다. " : "")
    + "실제 작업의 진행 및 오류는 작업 기록에서 확인합니다.");
  const llm = capabilities.llm;
  if (llm) row("AI 검토 공급자",
    llm.usable_count ? `${llm.usable_count}곳 · 교차검증 ${{all: "전체", auto: "선택적", off: "안 함"}[llm.cross_check] || llm.cross_check}` : "없음",
    (llm.providers || []).map(p => `${p.name}(${p.model})${p.key_present ? "" : " 키 없음"}`).join(", ")
      + " · " + llm.note + (llm.cross_check_note ? " " + llm.cross_check_note : ""),
    llm.usable_count ? "LOW" : "HIGH");
  row("법률정보 조회", capabilities.network_allowed ? "외부 연결 허용" : "외부 연결 차단",
    capabilities.source_keys_present?.law_go_kr ? "국가법령정보센터 조회 정보가 설정되어 있습니다. 실제 조회 성공 여부는 검증 결과의 출처 기록에서 확인합니다."
      : "국가법령정보센터 조회 정보가 설정되지 않았습니다. 공식 출처를 확인하지 못한 항목은 미검증으로 남습니다.");
  const technical = node("details", null, "diagnostic-technical");
  technical.append(node("summary", "기술 진단 정보"), node("pre", JSON.stringify(capabilities, null, 2), "technical"));
  content.append(technical);
}

function bytesText(value) {
  const n = Number(value) || 0;
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(2)} GB`;
  if (n >= 1024 ** 2) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${Math.round(n / 1024)} KB`;
}

// TK-157b: 담당자 검토 결정을 경고 유형별로 모아 보인다(서버 /api/review-quality, TK-157a).
// 개수와 비율만 보인다(문서·제목·메모·작성자 없음). 결정이 적은 유형은 비율 대신 '표본 부족'.
const REVIEW_QUALITY_ROWS = 15;
const percentText = rate => (typeof rate === "number" ? `${Math.round(rate * 100)}%` : "표본 부족");
async function renderReviewQuality() {
  const content = $("settingsContent");
  if (!content) return;
  let data;
  try {
    data = await api("/review-quality", {interactiveAuth: false});
  } catch (error) {
    if ([401, 403].includes(error.status)) return;  // 로그인 전·권한 없음: 칸을 만들지 않는다
    const failed = node("section", null, "diagnostic-row review-quality-panel");
    failed.append(node("h3", "경고 유형별 검토 결정"), node("p", "집계를 불러오지 못했습니다. 잠시 뒤 다시 여세요.", "muted"));
    content.append(failed);
    return;
  }
  await loadFindingCategories({interactiveAuth: false});
  const names = displayTables().names || {};
  const rows = (data.types || []).filter(t => t.total > 0)
    .sort((a, b) => b.decided - a.decided || b.total - a.total);
  const section = node("section", null, "diagnostic-row review-quality-panel");
  const heading = node("div", null, "diagnostic-heading");
  const decided = rows.reduce((n, t) => n + t.decided, 0);
  heading.append(node("h3", "경고 유형별 검토 결정"), node("span", `결정 ${decided.toLocaleString("ko-KR")}건`, "badge LOW"));
  section.append(heading);
  if (!rows.length) {
    section.append(node("p", "아직 검토 결정이 없습니다. 검토 표에서 지적 수용·오탐·조치 완료를 고르면 여기에 모입니다.", "muted"));
    content.append(section);
    return;
  }
  const table = node("table", null, "review-quality-table");
  const head = node("tr");
  for (const [text, tip] of [["경고 유형", ""], ["결정 / 전체", "검토 결정을 내린 경고 수 / 전체 경고 수"],
                             ["수용률", "지적 수용과 조치 완료를 합친 비율"], ["오탐률", "오탐으로 표시한 비율"]]) {
    const th = node("th", text);
    if (tip) th.title = tip;
    head.append(th);
  }
  const body = node("tbody");
  for (const t of rows.slice(0, REVIEW_QUALITY_ROWS)) {
    const tr = node("tr");
    tr.append(node("td", names[t.type] || friendlyText(t.type)),
              node("td", `${t.decided} / ${t.total}`),
              node("td", percentText(t.acceptance_rate)),
              node("td", percentText(t.false_positive_rate)));
    body.append(tr);
  }
  table.append(node("thead"), body);
  table.querySelector("thead").append(head);
  section.append(table);
  if (rows.length > REVIEW_QUALITY_ROWS) section.append(node("p", `외 ${rows.length - REVIEW_QUALITY_ROWS}개 유형`, "muted"));
  section.append(node("p", `결정이 ${data.min_decided}건 미만인 유형은 비율을 보이지 않습니다. 담당자 결정의 개수이며 법률가 독립 검증(정밀도)을 대신하지 않습니다.`, "muted"));
  content.append(section);
}

// 저장 공간: PostgreSQL은 행을 지워도 파일이 바로 줄지 않는다. 사용량과 회수 방법을 관리자에게 보인다.
async function renderStorage() {
  const content = $("settingsContent");
  const section = node("section", null, "diagnostic-row storage-panel");
  content.append(section);
  async function draw(message) {
    const data = await api("/admin/storage", {interactiveAuth: false});
    section.replaceChildren();
    const heading = node("div", null, "diagnostic-heading");
    heading.append(node("h3", "저장 공간"), node("span", `DB ${bytesText(data.database_bytes)}`, "badge LOW"));
    const parts = data.files?.parts || {};
    section.append(heading,
      node("p", `파일 저장소 ${bytesText(data.files?.root_bytes)} (원본 ${bytesText(parts.originals)} · 보고서·고정본 ${bytesText(parts.derivatives)})`
        + (data.dead_rows ? ` · 정리 대기 행 ${Number(data.dead_rows).toLocaleString("ko-KR")}개` : "")),
      node("p", data.note, "muted"));
    if (data.tables?.length) {
      const list = node("ul", null, "storage-tables");
      for (const t of data.tables.slice(0, 6)) list.append(node("li", `${t.table} ${bytesText(t.bytes)} · 행 ${t.live_rows}${t.dead_rows ? ` · 정리 대기 ${t.dead_rows}` : ""}`));
      section.append(list);
    }
    const actions = node("div", null, "storage-actions");
    const reclaim = (full) => async () => {
      if (full && await ask("디스크 반환", "테이블을 새로 써서 빈 공간을 운영체제에 돌려줍니다. 실행하는 동안 해당 테이블의 읽기·쓰기가 잠시 멈추고, 가장 큰 테이블만큼의 여유 공간이 필요합니다. 사용자가 적을 때 실행하세요.") === null) return;
      for (const b of actions.querySelectorAll("button")) b.disabled = true;
      try {
        const r = await api("/admin/storage/reclaim", {method: "POST", body: {full}, timeoutMs: 600000});
        await draw(`${full ? "디스크 반환" : "빈 공간 정리"} 완료: ${bytesText(r.before_bytes)} → ${bytesText(r.after_bytes)} (${r.seconds}초)`);
      } finally { for (const b of actions.querySelectorAll("button")) b.disabled = false; }
    };
    actions.append(button("빈 공간 정리", reclaim(false)), button("디스크 반환(잠시 멈춤)", reclaim(true)));
    section.append(actions);
    if (message) section.append(node("p", message, "storage-result"));
  }
  try { await draw(); } catch (error) { section.replaceChildren(node("h3", "저장 공간"), node("p", error.message, "error")); }
}

$("settingsButton").onclick = action(async () => {
  const data = await api("/diagnostics");
  renderDiagnostics(data);
  $("settingsDialog").showModal();
  try {
    await renderStorage();
  } finally {
    await renderReviewQuality();  // TK-157b: 저장 공간 조회가 실패해도 집계는 보인다
  }
});
if ($("calculationForm")) {
  $("calculationForm").onsubmit = action(async e => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.currentTarget));
    data.inclusive = e.currentTarget.elements.inclusive.checked;
    const result = await api("/calculations/interest", {
      method: "POST",
      body: data
    });
    $("calculationResult").replaceChildren(node("h3", `이자 ${Number(result.interest).toLocaleString("ko-KR")}원`), node("p", `${result.days}일 · 합계 ${Number(result.total).toLocaleString("ko-KR")}원`), node("p", result.formula, "technical"), node("p", "연 365일 기준 단리 계산. 적용 이율·기간 및 초일 산입 여부는 담당 변호사가 확정합니다.", "muted"));
  });
}
// 화면 구성요소는 각각 별도 파일이다. 배포 중이거나 캐시가 어긋나면 그중
// 하나가 로드되지 않을 수 있고, 그때 남는 것은 "operationsUI is not defined"
// 같은 문구와 빈 프로젝트 목록이다. 자료가 사라진 것처럼 보이지만 실제로는
// 조회를 시작하지도 못한 상태다. 그 둘을 구분해 알린다.
// 각 구성요소는 최상위 const로 선언된다. const 바인딩은 globalThis의 속성이
// 아니므로 globalThis[name]으로 찾으면 정상일 때도 "없음"이 된다.
// 식별자에 직접 typeof를 쓴다. 선언되지 않은 식별자에도 typeof는 안전하다.
function missingModules() {
  return [
    [typeof operationsUI, "로그인·계정"],
    [typeof adminUI, "사용자 관리"],
    [typeof workflowUI, "입력 창"],
    [typeof sourceView, "원문 보기"],
    [typeof projectTools, "프로젝트 관리"],
  ].filter(([kind]) => kind === "undefined").map(([, label]) => label);
}

function showLoadFailure(missing) {
  $("connection").textContent = "화면 구성요소 미로드";
  const panel = $("emptyState");
  if (panel) {
    panel.hidden = false;
    panel.replaceChildren(
      node("h1", "화면을 완전히 불러오지 못했습니다"),
      node("p", `${missing.join(", ")} 구성요소가 로드되지 않았습니다. 배포 직후이거나 ` +
        "브라우저 캐시가 어긋났을 때 생깁니다."),
      node("p", "저장된 프로젝트와 자료는 영향을 받지 않습니다. 조회를 시작하지 못한 상태입니다.", "muted"),
      button("새로고침", () => location.reload(), "primary")
    );
  }
  toast(`화면 구성요소를 불러오지 못했습니다(${missing.join(", ")}). 새로고침하세요.`);
}

async function init() {
  renderPrivacyNoticeElements();
  loadPrivacyNotice();
  icons();
  const missing = missingModules();
  if (missing.length) return showLoadFailure(missing);
  try {
    const health = await api("/health");
    const identity = await operationsUI.refreshIdentity();
    if (!privacyNoticeConfig.loaded) {
      // 신원 확인 후 개인정보 처리 안내가 로드되지 않은 상태면 재호출
      await loadPrivacyNotice();
    }
    projectTools.start();
    $("connection").textContent = `${identity.authentication === "local" ? "로컬" : "조직"} 작업 공간 · v${health.version}`;
    await loadProjects();
  } catch (error) {
    $("connection").textContent = "연결 확인 필요";
    toast(error.message);
  }
}
if (!missingModules().length) {
  workflowUI.init();
  operationsUI.init();
  projectTools.init();
}
init();
