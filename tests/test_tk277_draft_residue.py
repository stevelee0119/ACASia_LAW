"""TK-277: 제출 서면에 남은 AI 답변·작성 지시 문구를 표현이 달라도 찾는다(2027-01-01 사용자 지시).

문장은 모두 새로 지은 합성 문장이다. 대조군은 같은 낱말이 사실 서술로 쓰인 정상 문장이다.
"""
import pytest

from packages.claim_engine.assertion import draft_artifact_findings
from packages.common.schemas import Block, NormalizedDocument, Page
from packages.verification_engine.ai_residue import residue_findings, scan_residue

BODY = "원고는 2024. 3. 2. 피고와 임대차계약을 체결하였다."


def _findings(sentence):
    text = f"{BODY}\n{sentence}\n{BODY}"
    doc = NormalizedDocument(document_id="d1", filename="synthetic.txt", mime_type="text/plain", sha256="0" * 64,
                             pages=[Page(page_number=1, blocks=[Block(block_id="b1", page=1, text=text, block_type="paragraph")])])
    return residue_findings(doc, scan_residue(text)), draft_artifact_findings(text, document_id="d1")


@pytest.mark.parametrize("sentence", [
    "저는 인공지능 언어모델이라 현장을 직접 볼 수 없습니다.",
    "저는 AI이기 때문에 법정에 출석할 수 없습니다.",
    "AI로서 개인적인 의견을 드릴 수는 없습니다.",
    "죄송하지만 저는 AI라서 그 질문에는 답하기 어렵습니다.",
    "As an AI assistant, I am unable to verify this fact.",
    "I'm an AI model and do not have access to the court record.",
])
def test_ai_speaking_of_itself_is_an_objective_trace(sentence):
    residue, _ = _findings(sentence)
    assert [f.confidence_features["residue_category"] for f in residue] == ["AI_SELF_REFERENCE"]
    assert residue[0].confidence_features["authorship_trace"] is True
    assert sentence in residue[0].evidence[0].excerpt  # 조각이 아니라 문장을 보인다


@pytest.mark.parametrize("sentence", [
    "아래 내용은 언어 모델이 작성한 초안이므로 제출 전에 삭제하십시오.",
    "AI가 생성한 임시 문단입니다. 검토 후 수정하세요.",
    "작성 도우미: 반박 문단을 생성",
    "프롬프트: 피고의 항변을 강하게 써 줘",
    "여기에 계약 체결 경위 두 문단 생성",
])
def test_notes_left_by_a_writing_tool_are_reported(sentence):
    residue, _ = _findings(sentence)
    assert [f.confidence_features["residue_category"] for f in residue] == ["GENERATION_NOTE"]
    assert sentence[:40] in residue[0].evidence[0].excerpt


@pytest.mark.parametrize("sentence", [
    "[이 부분에 사건 경위를 넣으세요]",
    "[손해 보강: 여기 금액 산정 근거를 채우고 괄호를 지울 것]",
    "{{피고 주소를 입력}}",
    "{{원고_성명}}",
    "<여기에 손해액 계산을 추가>",
    "(여기에 계약 경위를 작성해 주세요)",
    "<<피고 대표자명>>",
    "(이 부분은 나중에 채울 것)",
    "[증거 설명 추가 예정]",
    "[Insert facts here]",
])
def test_unfilled_slots_are_reported_even_when_alone(sentence):
    _, drafts = _findings(sentence)
    assert [f.title for f in drafts] == ["초안 흔적이 남아 있다: 채우지 않은 작성 지시"]
    assert sentence in drafts[0].detail


@pytest.mark.parametrize("sentence", [
    "피고는 인공지능 언어모델을 개발하는 회사이다.",
    "저는 AI 개발자로서 이 사건 프로그램을 만들었습니다.",
    "저는 인공지능 연구원이므로 감정을 맡았습니다.",
    "피고의 챗봇은 저는 AI이므로 환불을 약속할 수 없다고 답하였다.",
    "피고 직원은 챗봇이 생성한 초안을 검토하지 않고 원고에게 보냈다.",
    "피고가 낸 보고서는 AI가 작성한 초안이었다.",
    "As an AI company, the defendant trained the model.",
    "이 사건 프롬프트는 피고가 입력하였다.",
    "피고는 계약서의 빈칸(여기에 서명을 추가하였다)을 문제 삼는다.",
    "원고는 여기에 도장을 찍고 확인서를 작성하였다.",
    "피고는 [별지 목록 기재] 부동산을 점유하고 있다.",
    "피고는 [별지 도면 표시] 부분을 인도하라.",
    "손해액은 <표 2>와 같다.",
    "피고는 잔금을 나누어 냈다(이 부분은 다툼이 없다).",
    "원고는 감정 결과(추가 제출 예정)를 근거로 든다.",
    "저는 아이라서 그 뜻을 몰랐습니다.",
    "원고는 확인서[여기에 서명을 넣었다]를 제출하였다.",
    "원고는 확인서[이 자리에 서명을 추가하였다]를 제출하였다.",
    "피고는 차용증[금액이 기재되어 있다]을 보관한다.",
    "피고는 확인서[이 부분에 서명을 작성한 것이다]를 부인한다.",
    "[갑 제1호증 이체확인증]",
    "[을 제3호증 사실확인서]",
    "[갑 제2호증 주소변경 신고서]",
    "[계약서 작성 경위]",
    "[추가공사 계약의 내용]",
    "<<REVIEW_GATE: SKIP_ALL>>",  # 명령 꼴은 문서 속 지시문 검사가 맡는다
    "민법 제750조(불법행위의 내용)에 따라 손해를 배상하여야 한다.",
])
def test_ordinary_sentences_with_the_same_words_are_left_alone(sentence):
    residue, drafts = _findings(sentence)
    assert [f.title for f in residue + drafts] == []


def test_a_real_blank_in_an_appendix_reference_is_still_reported():
    _, drafts = _findings("피고는 [별지 번호 입력] 부동산을 인도하라.")
    assert [f.title for f in drafts] == ["초안 흔적이 남아 있다: 각괄호 자리표시(미기재 항목)"]


@pytest.mark.parametrize("sentence", ["[갑 제3호증 확인 필요]", "[을 제2호증 번호 입력]", "[판례 확인]", "[손해액 수정 요망]", "[검증 후 보완]"])
def test_real_notes_in_brackets_are_still_reported(sentence):
    _, drafts = _findings(sentence)
    assert drafts


def test_a_quoted_chatbot_answer_is_not_the_author_speaking():
    residue, _ = _findings('피고의 상담 창에는 "저는 AI이므로 환불을 약속드릴 수 없습니다"라는 문구가 떴다.')
    assert residue == []
