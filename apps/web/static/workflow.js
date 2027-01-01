"use strict";

const workflowUI = (() => {
  function field(name, title, value = "", type = "text", options = null) {
    const labelEl = node("label", title);
    const input = node(options ? "select" : type === "textarea" ? "textarea" : "input");
    input.name = name;
    input.setAttribute("aria-label", title);
    if (options) for (const [key, title] of Object.entries(options)) {
      const option = node("option", title); option.value = key; input.append(option);
    }
    else if (type === "textarea") input.rows = 3;
    else input.type = type;
    input.value = value ?? "";
    if (type === "checkbox") input.checked = !!value;
    labelEl.append(input);
    return labelEl;
  }
  function modal(title, fields, save, wide = false) {
    const dialog = node("dialog", null, wide ? "wide workflow-dialog" : "workflow-dialog");
    dialog.setAttribute("aria-label", title);
    const form = node("form");
    const header = node("div", null, "dialog-heading");
    header.append(node("h2", title), iconButton("x", "닫기", () => dialog.close()));
    const grid = node("div", null, "form-grid"); grid.append(...fields);
    const error = node("p", "", "error"); error.setAttribute("role", "alert");
    const footer = node("div", null, "dialog-footer");
    const submit = node("button", "저장", "primary"); submit.type = "submit";
    const cancel = button("취소", () => dialog.close());
    footer.append(cancel, submit);
    form.append(header, grid, error, footer);
    form.onsubmit = async event => {
      event.preventDefault(); submit.disabled = true; error.textContent = "";
      try { await save(Object.fromEntries(new FormData(form)), form); dialog.close(); }
      catch (e) { error.textContent = e.message; }
      finally { submit.disabled = false; }
    };
    dialog.append(form); dialog.addEventListener("close", () => dialog.remove(), {once:true});
    document.body.append(dialog); dialog.showModal(); icons();
    return {dialog, form, grid, submit, readOnly() {
      submit.hidden = true; cancel.textContent = "닫기";
      form.onsubmit = event => event.preventDefault();
    }};
  }
  function table(headers, rows) {
    const wrap = node("div", null, "table-wrap workflow-table");
    const t = node("table"), head = node("thead"), hr = node("tr"), body = node("tbody");
    for (const h of headers) hr.append(node("th", h));
    head.append(hr);
    for (const cells of rows) {
      const tr = node("tr");
      for (const cell of cells) { const td = node("td"); td.append(cell instanceof Node ? cell : node("span", cell)); tr.append(td); }
      body.append(tr);
    }
    t.append(head, body); wrap.append(t); return wrap;
  }
  // 이 항목이 가리키는 인용의 검증 단계와 공식 출처.
  function citationReviews(f) {
    const doc=(state.result?.documents || []).find(d=>d.document_id===f.document_id), out=[];
    const citationIds=new Set((doc?.citations || []).filter(c=>f.confidence_features?.citation_id ? c.citation_id===f.confidence_features.citation_id :
      f.block_id ? c.block_id===f.block_id : f.page && c.page===f.page).map(c=>c.citation_id));
    for (const verdict of doc?.engine_data?.legal_verdicts || []) {
      if(!citationIds.has(verdict.citation_id))continue;
      if(verdict.components?.length)out.push(citationComponents(verdict,(doc.citations || []).find(c=>c.citation_id===verdict.citation_id)));
      const inline=verdict.official_record;
      const record=state.result?.source_objects?.[inline?.source_object_ref] || inline;
      if (!record) continue;
      const detail=node("details",null,"detail-section");
      detail.append(node("summary",`공식 출처 대조 · ${verdict.reference_date || record.effective_date || "기준일 미확인"}`));
      for(const note of (verdict.notes || []).filter(n=>!ONLY_APPLIES.test(n) || /개정됐다/.test(n)))detail.append(node("p",note));
      detail.append(node("pre",record.full_text || record.text || JSON.stringify(record,null,2),"technical source-text"));
      out.push(detail);
    }
    return out;
  }
  // 인용 하나의 상태는 가장 약한 단계를 따른다. 법령·조문이 확인됐어도 기준일이 없으면
  // '일부 확인'이 되므로, 무엇을 확인했고 무엇이 남았는지를 단계별로 따로 보인다.
  const COMPONENT_STATUS={CONFIRMED:"확인",TEXT_AVAILABLE:"본문 확보",PARTIAL:"일부 확인",MISMATCH:"불일치",
    NOT_FOUND_IN_SEARCHED_SCOPE:"조회 범위 내 미발견",NOT_FOUND_IN_SELECTED_VERSION:"조회한 버전에 없음",
    DELETED:"삭제된 조문",INVALID_FORMAT:"성립 불가 형식",UNVERIFIED:"미확인",NOT_RUN:"검토 전",
    REVIEW_NEEDED:"사람 검토 필요",NOT_APPLICABLE:"해당 없음"};
  function citationComponents(verdict,citation) {
    const box=node("section",null,"detail-section citation-components");
    box.append(node("h3",`인용 검증 단계 · ${citation?.raw_text || verdict.citation_id}`));
    box.append(table(["확인 항목","결과","설명"],(verdict.components || []).filter(c=>c.key!=="case_applicability").map(c=>{
      const status=node("span",COMPONENT_STATUS[c.status] || c.status,`component-status status-${c.status.toLowerCase()}`);
      return [c.label,status,c.meaning || ""];
    })));
    const dates=verdict.reference_date_candidates || [];
    if(dates.length)box.append(node("p",`문서의 기준일 후보(자동 적용하지 않음): ${dates.map(d=>`${d.label} ${d.date}`).join(", ")}`,"muted"));
    return box;
  }
  function init() {
    const submitted=field("submitted_on","제출일","","date");$("documentForm").querySelector(".form-grid").append(submitted);
  }
  return {init,field,modal,table,citationReviews};
})();
