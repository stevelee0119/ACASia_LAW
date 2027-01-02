"""TK-280: 본문이 호증을 들며 적은 값(금액·날짜·수량)과 그 호증 원문의 값을 대조한다.

시험 문장은 모두 이 시험을 위해 지은 합성 문장이다.
"""
from __future__ import annotations

import re

import pytest

from packages.claim_engine.exhibit_values import exhibit_value_findings
from packages.common.enums import EvidenceGrade, Severity, VerificationStatus
from packages.common.schemas import Block, NormalizedDocument, Page


def doc(text: str, document_id: str = "brief", filename: str = "준비서면.docx") -> NormalizedDocument:
    blocks = [Block(block_id=f"{document_id}-{i}", text=line, page=1)
              for i, line in enumerate(text.split("\n")) if line.strip()]
    return NormalizedDocument(document_id=document_id, filename=filename, mime_type="text/plain", sha256="0" * 64,
                              pages=[Page(page_number=1, blocks=blocks)])


def brief(sentence: str, *exhibits: str) -> NormalizedDocument:
    return doc("준 비 서 면\n사건 2023가단0000 대금\n청구원인\n" + sentence + "\n입증방법\n" + "\n".join(exhibits))


TRANSFER = "[갑 제1호증 이체확인증]\n이체일시: 2023. 4. 3.\n이체금액: 11,500,000원\n거래 후 잔액: 2,340,000원\n발급일 2023. 6. 1."

MISMATCH = [
    ("원고는 피고에게 12,500,000원을 송금하였습니다(갑 제1호증).", TRANSFER, "amount"),
    ("원고가 2023. 4. 13. 위 돈을 이체한 사실은 갑 제1호증으로 확인됩니다.", TRANSFER, "date"),
    ("갑 제2호증 진단서에 의하면 원고는 6주간의 치료가 필요합니다.", "[갑 제2호증 진단서]\n향후 4주간 치료를 요함\n발급일 2023. 5. 1.", "quantity"),
    ("피고는 치료비 3,200,000원을 지출하게 하였다(갑 제3호증).", "갑 제3호증 진료비 영수증\n진료비 총액 | 2,300,000원", "amount"),
    ("원고는 경고를 3회 받았을 뿐이다(을 제4호증 인사기록카드).", "[을 제4호증 인사기록카드]\n징계 이력: 경고 2회", "quantity"),
    ("피고는 제품 120개를 납품하였다(갑 제5호증).", "<갑 제5호증 거래명세서>\n품목 부품 / 납품 수량 102개", "quantity"),
    ("원고는 2022. 3. 2. 이 사건 도급계약을 체결하였다(갑 제6호증).", "[갑 제6호증 공사도급계약서]\n계약일: 2022. 3. 12.\n준공예정일: 2022. 9. 30.", "date"),
    ("갑 제7호증의 1과 같이 보증금 5,000만 원을 지급하였습니다.", "[갑 제7호증의 1 임대차계약서]\n임대차보증금: 금 4,000만 원\n차임: 월 50만 원", "amount"),
]

PAYSLIP = ("[을 제2호증 급여명세서]\n지급 내역\n기본급          2,900,000\n식대              200,000\n지급합계        3,100,000\n"
           "공제 내역\n소득세            84,000\n실지급액        3,016,000\n지급일 2023. 9. 25.")
ESTIMATE = ("[갑 제8호증 견적서]\n작업내용      부품비      공임\n문짝 교환     640,000     150,000\n도장          0           330,000\n"
            "부품비 계 640,000\n공임 계 480,000\n부가가치세 112,000\n총 견적금액 1,232,000원")
HOSPITAL = "[갑 제9호증 입퇴원확인서]\n입원일: 2023년 6월 7일\n퇴원일: 2023년 6월 19일\n발급일: 2023년 7월 3일"
NOTICE = ("[을 제3호증 처분서]\n문서번호: 위생과-118\n시행일자: 2024. 5. 8.\n처분내용: 영업정지 2개월 (2024. 6. 1. ~ 2024. 7. 31.)\n"
          "위반일시: 2024. 3. 2. 21:10")
STATEMENT = ("[갑 제10호증 거래명세서]\n거래일자: 2023-09-04\n품명          규격     수량    단가     금액\n"
             "알루미늄 손잡이    H-20     1,240   1,500    1,860,000\n고정 나사        M4       5,000   30       150,000\n합계 2,010,000")
MISMATCH += [
    # 단위를 줄여 숫자만 적은 서식
    ("을 제2호증에서 보듯이 피고는 원고에게 기본급으로 2,600,000원을 지급하였습니다.", PAYSLIP, "amount"),
    # 여러 항목을 모은 합계
    ("원고 차량의 수리비는 합계 1,322,000원입니다(갑 제8호증).", ESTIMATE, "amount"),
    # 한글로 적은 금액
    ("원고는 피고에게 금 70,000,000원을 빌려주었습니다(갑 제11호증).", "[갑 제11호증 차용증]\n차용금: 금 육천만원정\n변제기: 2024. 1. 31.", "amount"),
    # 한 문장의 두 날짜 가운데 하나만 다르다
    ("원고는 2023. 6. 7. 입원하여 2023. 6. 29. 퇴원하였습니다(갑 제9호증).", HOSPITAL, "date"),
    # 처분한 날은 처분서가 정한 기간의 첫날이 아니라 시행일과 견준다
    ("피고는 2024. 5. 18. 원고에게 영업정지 2개월의 처분을 하였습니다(을 제3호증).", NOTICE, "date"),
    # 제목 줄이 있는 표의 수량 칸
    ("원고는 피고에게 알루미늄 손잡이 1,420개를 납품하였습니다(갑 제10호증).", STATEMENT, "quantity"),
    # 문장을 마친 뒤 괄호로 따로 든 호증
    ("원고는 피고에게 12,500,000원을 송금하였습니다. (갑 제1호증)", TRANSFER, "amount"),
    # 이름이 흔한 항목(면적·수량)도 양쪽이 같은 이름으로 적었으면 견준다
    ("이 사건 점포의 면적은 84.5㎡입니다(갑 제14호증).", "[갑 제14호증 건축물대장]\n면적: 74.5㎡\n층수: 3층", "quantity"),
    ("누수가 발견된 곳은 모두 18개소입니다(갑 제12호증).", "[갑 제12호증 하자조사서]\n조사일 2023. 5. 2.\n균열 및 누수  13개소", "quantity"),
    ("피고는 원고에게 모두 17회 전화하였습니다(갑 제13호증).", "[갑 제13호증 통화내역]\n조회기간 2023. 1. 1. ~ 2023. 1. 31.\n조회결과 총 11건", "quantity"),
]


@pytest.mark.parametrize("sentence, exhibit, kind", MISMATCH)
def test_value_that_differs_from_the_cited_exhibit_is_reported(sentence, exhibit, kind):
    found = exhibit_value_findings([brief(sentence, exhibit)])
    assert [f.confidence_features["value_kind"] for f in found] == [kind]
    finding = found[0]
    # 같은 항목인지는 규칙으로 확정하지 못한다(독립 작성 사례에서 지적 22건 중 2건이 다른 항목). 확정이 아니라 확인 대상으로 낸다.
    assert finding.status == VerificationStatus.SUSPICIOUS and finding.evidence_grade == EvidenceGrade.B
    assert finding.severity == Severity.MEDIUM
    assert len(finding.evidence) == 2, "본문과 증거 원문을 나란히 보여야 한다"


def test_finding_names_both_values_and_the_exhibit():
    [finding] = exhibit_value_findings([brief(*MISMATCH[0][:2])])
    for word in ("갑 제1호증", "12,500,000원", "11,500,000원"):
        assert word in finding.title
    assert "이체금액" in finding.evidence[1].excerpt


def test_exhibit_uploaded_as_its_own_file_is_compared():
    body = doc("청구원인\n원고는 12,500,000원을 송금하였습니다(갑 제1호증).")
    by_name = doc("이체확인증\n이체금액 11,500,000원", "ex", "갑 제1호증 이체확인증.pdf")
    by_first_line = doc("갑 제1호증\n이체확인증\n이체금액 11,500,000원", "ex", "scan_0001.pdf")
    for exhibit in (by_name, by_first_line):
        [finding] = exhibit_value_findings([body, exhibit])
        assert {e.document_id for e in finding.evidence} == {"brief", "ex"}


CLEAN = [
    # 값이 같다
    ("원고는 피고에게 1,150만 원을 송금하였습니다(갑 제1호증).", TRANSFER),
    ("원고가 2023년 4월 3일 이체한 사실은 갑 제1호증으로 확인됩니다.", TRANSFER),
    # 쓰임이 다른 값이다
    ("원고는 매매대금 5억 원 중 11,000,000원만 지급하였다(갑 제1호증).", TRANSFER),
    ("원고는 계약금 30,000,000원을 지급하였습니다(갑 제2호증).", "[갑 제2호증 매매계약서]\n매매대금: 금 300,000,000원"),
    ("원고는 2023. 5. 2. 넘어져 치료를 받았습니다(갑 제3호증).", "[갑 제3호증 진단서]\n병명: 염좌\n발급일: 2023. 5. 9."),
    ("원고는 2023. 5. 2. 계약을 해지하였습니다(갑 제4호증).", "[갑 제4호증 공사도급계약서]\n계약일: 2022. 3. 12."),
    ("원고는 2022. 4. 1. 공사를 시작하였다(갑 제4호증).", "[갑 제4호증 공사도급계약서]\n계약일: 2022. 3. 12."),
    # 어림·일부·잔액
    ("원고는 약 1,200만 원을 송금하였습니다(갑 제1호증).", TRANSFER),
    ("원고는 12,500,000원 가운데 일부를 송금하였습니다(갑 제1호증).", TRANSFER),
    # 원고 스스로 다르다고 밝히거나 상대방 주장을 옮긴 문장
    ("피고는 12,500,000원을 송금받았다고 주장하나 이는 갑 제1호증과 다릅니다.", TRANSFER),
    ("갑 제1호증에는 11,500,000원으로 적혀 있으나 실제 송금액은 12,500,000원이다.", TRANSFER),
    # 어느 증거의 값인지 정할 수 없다
    ("원고는 12,500,000원을 송금하였습니다(갑 제1호증, 갑 제2호증).", TRANSFER),
    ("원고는 12,500,000원을 송금하였습니다(을 제1호증).", TRANSFER),
    ("원고는 12,500,000원을 송금하였습니다(갑 제1호증의 2).", "[갑 제1호증의 1 이체확인증]\n이체금액: 11,500,000원"),
    # 원문에 같은 쓰임의 값이 여럿이다
    ("원고는 12,500,000원을 송금하였습니다(갑 제1호증).", "[갑 제1호증 거래내역]\n이체금액 5,000,000원\n이체금액 7,500,000원"),
    # 차수·조문·부수는 수량이 아니다
    ("제3회 변론기일에서 갑 제5호증의 납품 수량이 확인되었다.", "[갑 제5호증 거래명세서]\n납품 2회, 명세서 1부"),
    # 단위를 줄인 서식의 값과 같다
    ("을 제2호증에서 보듯이 피고는 원고에게 기본급으로 2,900,000원을 지급하였습니다.", PAYSLIP),
    # 표의 단위가 천원이다
    ("원고 회사의 2022년 매출액은 2,150,000,000원입니다(갑 제4호증).", "[갑 제4호증 손익계산서]\n(단위: 천원)\n매출액  2,150,000\n매출원가  1,400,500"),
    # 달마다 정한 값과 모은 값, 기간당 값과 전체 값
    ("피고가 밀린 차임은 합계 720만 원입니다(갑 제2호증).", "[갑 제2호증 임대차계약서]\n보증금: 20,000,000원\n월 차임: 900,000원"),
    ("원고가 받지 못한 임금은 모두 6,120,000원입니다(갑 제5호증).", "[갑 제5호증 근로계약서]\n시급: 9,000원\n근로시간: 1일 8시간"),
    # 계산해 말한 값
    ("원고의 청구액은 보증금 3,000만 원에서 밀린 차임 300만 원을 공제한 2,700만 원입니다(갑 제2호증).",
     "[갑 제2호증 임대차계약서]\n보증금: 30,000,000원\n월 차임: 600,000원"),
    # 앞서 적은 값을 바로잡는 문장
    ("소장에 입사일을 2019. 3. 2.로 적은 것은 착오이므로 갑 제6호증에 따라 바로잡습니다.", "[갑 제6호증 경력증명서]\n입사일: 2019. 3. 12."),
    # 회사 전체의 수와 한 사람의 수
    ("원고는 피고 회사의 주식 3,000주를 가진 주주입니다(갑 제7호증).", "[갑 제7호증 주주명부]\n발행주식 총수: 보통주식 50,000주\n1주의 금액 5,000원"),
    # 처분서가 정한 기간은 처분한 날이 아니다
    ("피고는 2024. 5. 8. 원고에게 영업정지 2개월의 처분을 하였습니다(을 제3호증).", NOTICE),
    # 표에서 다른 품목의 수량
    ("원고는 피고에게 알루미늄 손잡이 1,240개를 납품하였습니다(갑 제10호증).", STATEMENT),
    # 옮겨 적다 생기는 꼴(자리 뒤바뀜·한 자리·날짜 한 칸)이 아닌 차이는 다른 항목의 값일 수 있어 지적하지 않는다
    ("원고는 피고에게 12,500,000원을 송금하였습니다(갑 제1호증).", "[갑 제1호증 이체확인증]\n이체금액: 9,800,000원"),
    ("원고는 2023. 4. 13. 위 돈을 이체하였습니다(갑 제1호증).", "[갑 제1호증 이체확인증]\n이체일시: 2023. 5. 2.\n이체금액: 11,500,000원"),
    ("피고는 제품 120개를 납품하였다(갑 제5호증).", "<갑 제5호증 거래명세서>\n품목 부품 / 납품 수량 75개"),
    # 증거 목록만 있고 원문이 없다
    ("원고는 12,500,000원을 송금하였습니다(갑 제1호증).", "1. 갑 제1호증 이체확인증\n1. 갑 제2호증 계약서\n2023. 7. 1.\n원고 ○○○"),
]


@pytest.mark.parametrize("sentence, exhibit", CLEAN)
def test_values_that_agree_or_mean_something_else_stay_silent(sentence, exhibit):
    assert exhibit_value_findings([brief(sentence, exhibit)]) == []


def test_quantity_column_of_a_parsed_table_is_compared():
    """문서 파서는 표의 행을 ' | '로 이은 블록으로 넘긴다."""
    table = "\n".join(re.sub(r" {2,}", " | ", line) for line in STATEMENT.split("\n"))
    assert "품명 | 규격 | 수량 | 단가 | 금액" in table
    sentence = "원고는 피고에게 알루미늄 손잡이 1,420개를 납품하였습니다(갑 제10호증)."
    [finding] = exhibit_value_findings([brief(sentence, table)])
    assert "1,240" in finding.title


def test_exhibit_file_named_with_the_criminal_case_label_is_compared():
    body = doc("피고인은 피해자에게 합의금 900만 원을 지급하였습니다(증 제2호증).")
    [finding] = exhibit_value_findings([body, doc("합의서\n합의금: 8,000,000원", "ex", "증 제2호증 합의서.pdf")])
    assert "8,000,000원" in finding.title


def test_argument_under_an_exhibit_heading_is_not_read_as_the_original():
    """서면이 호증을 소제목으로 쓰고 그 아래 주장을 적으면 그것은 증거 원문이 아니다."""
    text = ("원고는 12,500,000원을 송금하였습니다(갑 제1호증).\n갑 제1호증 이체확인증\n"
            "위 증거에 의하면 원고가 11,500,000원을 송금한 사실을 인정할 수 있습니다.")
    assert exhibit_value_findings([doc(text)]) == []


def test_two_files_claiming_the_same_number_are_not_guessed():
    body = doc("원고는 12,500,000원을 송금하였습니다(갑 제1호증).")
    one = doc("이체금액 11,500,000원", "a", "갑 제1호증 이체확인증.pdf")
    two = doc("이체금액 9,500,000원", "b", "갑 제1호증 거래내역.pdf")
    assert exhibit_value_findings([body, one, two]) == []


def test_the_same_mismatch_is_reported_once():
    sentence = "원고는 12,500,000원을 송금하였습니다(갑 제1호증)."
    assert len(exhibit_value_findings([brief(sentence + "\n" + sentence, TRANSFER)])) == 1


def test_pipeline_reports_the_mismatch(tmp_path):
    import hashlib

    import docx

    from packages.audit_engine import AuditChain
    from packages.verification_engine.pipeline import DocumentInput, ProjectContext, VerificationPipeline
    path = tmp_path / "준비서면.docx"
    document = docx.Document()
    for line in ("준 비 서 면\n청구원인\n" + MISMATCH[0][0] + "\n입증방법\n" + TRANSFER).split("\n"):
        document.add_paragraph(line)
    document.save(path)
    result = VerificationPipeline(audit=AuditChain()).run("tk280", ProjectContext(project_id="p"), [DocumentInput(
        document_id="d1", path=str(path), filename=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")])
    titles = [f.title for f in result.project_findings]
    assert sum("갑 제1호증" in t and "11,500,000원" in t for t in titles) == 1, titles
