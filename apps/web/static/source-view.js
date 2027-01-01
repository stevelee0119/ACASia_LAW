"use strict";

// 상세 창(TK-269): 왼쪽 본문을 문단·제목·표로 읽기 쉽게 보이고, 오른쪽 근거가 본문의 어디인지 번호로 잇는다.
const sourceView = (() => {
  const HEADING = /^(?:제\s*\d+\s*[편장절관]|[IVXⅠ-Ⅻ]+\s*\.|\d+(?:-\d+)*\s*\.|[가-하]\s*\.|[■◆●【[<]|결\s*론|서\s*론|목\s*차)/;

  // 띄어쓰기·줄바꿈·따옴표 모양이 달라도 찾을 수 있게 줄이고, 원래 글자 위치를 함께 둔다.
  function squeeze(text) {
    let out = "";
    const at = [];
    for (let i = 0; i < text.length; i += 1) {
      const piece = text[i].normalize("NFKC").replace(/[“”„]/g, '"').replace(/[‘’]/g, "'").replace(/\s/g, "");
      for (const char of piece) { out += char; at.push(i); }
    }
    return {out, at};
  }
  const quoteText = excerpt => String(excerpt || "").trim().replace(/^["“]|["”]$/g, "").replace(/(?:\.{3}|…)$/, "");

  // 근거 문구를 본문에서 찾아 표시할 구간들을 돌려준다. 문단·블록 경계에 걸친 문구도 찾는다.
  // 같은 문구가 여럿이면 적힌 블록·위치, 적힌 쪽, 앞쪽 순서로 고른다.
  function search(excerpt, target, blocks) {
    const wanted = squeeze(quoteText(excerpt)).out;
    if (wanted.length < 2) return [];
    let all = "";
    const owners = [];
    for (const block of blocks) {
      const {out, at} = squeeze(block.text || "");
      all += out;
      for (const i of at) owners.push([block, i]);
    }
    const near = Array.isArray(target.span) ? target.span[0] : 0;
    let best = null;
    for (let i = all.indexOf(wanted); i >= 0; i = all.indexOf(wanted, i + 1)) {
      const [block, at] = owners[i];
      const rank = [block.block_id === target.block_id ? 0 : 1, block.page === target.page ? 0 : 1, block.block_id === target.block_id ? Math.abs(at - near) : 0];
      const k = best ? rank.findIndex((v, n) => v !== best.rank[n]) : 0;
      if (!best || (k >= 0 && rank[k] < best.rank[k])) best = {i, rank};
    }
    const parts = [];
    for (const [block, at] of best ? owners.slice(best.i, best.i + wanted.length) : []) {
      const last = parts[parts.length - 1];
      if (last?.block === block) last.end = at + 1;
      else parts.push({block, page: block.page, start: at, end: at + 1});
    }
    return parts;
  }
  // 그대로 없으면 '앞부분 … 뒷부분'·'가 ↔ 나'처럼 이어 적은 문구를 나누어 찾는다.
  function locate(target, blocks) {
    const text = String(target.excerpt || "");
    for (const pieces of [[text], text.split(/\s*(?:\.{3}|…)\s+|\s*↔\s*/), [text.replace(/^\s*\d+\.\s*/, "")], text.split(/;\s*/)]) {
      const parts = pieces.map(piece => piece.replace(/^\s*\[\d+쪽\]\s*/, "")).filter(piece => pieces.length === 1 || squeeze(piece).out.length >= 8)
        .flatMap(piece => search(piece, target, blocks));
      if (parts.length) return parts;
    }
    return null;
  }

  // 한글 문서는 문단 여러 개가 한 블록으로 들어온다. 블록에 남은 줄 기록으로 원래 문단을 되살린다.
  function paragraphs(block) {
    const text = block.text || "", lines = block.attributes?.lines || [];
    const spans = [];
    if (lines.length > 1 && lines.every(line => !line.bbox)) {
      const {out, at} = squeeze(text);
      let cursor = 0;
      for (const line of lines) {
        const wanted = squeeze(String(line.text || "")).out;
        if (!wanted) continue;
        const i = out.indexOf(wanted, cursor);
        if (i < 0) continue;
        cursor = i + wanted.length;
        spans.push([at[i], at[cursor - 1] + 1]);
      }
    }
    if (spans.length < 2) {
      spans.length = 0;
      for (const part of text.matchAll(/[^\n]+/g)) if (part[0].trim()) spans.push([part.index, part.index + part[0].length]);
    }
    // 줄 기록에서 빠진 글자도 잃지 않는다.
    return spans.map(([start], i) => [i ? start : 0, i + 1 < spans.length ? spans[i + 1][0] : text.length]);
  }

  function marked(text, start, end, hits, onPick) {
    const parts = document.createDocumentFragment();
    let cursor = start;
    for (const hit of hits.filter(h => h.start < end && h.end > start).sort((a, b) => a.start - b.start)) {
      const from = Math.max(cursor, hit.start), to = Math.min(end, hit.end);
      if (to <= from) continue;
      parts.append(text.slice(cursor, from), markOf(hit, text.slice(from, to), hit.first && hit.start >= start, onPick));
      cursor = to;
    }
    parts.append(text.slice(cursor, end));
    return parts;
  }
  function markOf(hit, content, first, onPick) {
    const mark = node("mark", null, "source-mark");
    mark.dataset.evidence = hit.number;
    mark.title = `근거 ${hit.number}`;
    if (first) mark.append(node("span", String(hit.number), "evidence-number"));
    mark.append(content);
    mark.onclick = () => onPick(hit.number);
    return mark;
  }

  function tableOf(block, hits, onPick) {
    const table = node("table");
    const text = block.text || "";
    let cursor = 0;
    for (const cells of block.attributes.cells) {
      const tr = node("tr");
      for (const cell of cells || []) {
        const value = String(cell ?? ""), td = node("td"), at = value ? text.indexOf(value, cursor) : -1;
        if (at < 0) td.textContent = value;
        else { cursor = at + value.length; td.append(marked(text, at, cursor, hits, onPick)); }
        tr.append(td);
      }
      table.append(tr);
    }
    const wrap = node("div", null, "source-table");
    wrap.append(table);
    return wrap;
  }

  // 한 쪽의 본문. targets는 locate 결과에 번호를 붙인 것이다.
  function textPage(blocks, targets, onPick) {
    const root = node("div", null, "source-page");
    for (const block of blocks) {
      const hits = targets.filter(t => t.block === block);
      if (Array.isArray(block.attributes?.cells) && block.attributes.cells.length) {
        root.append(tableOf(block, hits, onPick));
        continue;
      }
      for (const [start, end] of paragraphs(block)) {
        const plain = block.text.slice(start, end).trim();
        if (!plain) continue;
        const heading = plain.length <= 60 && HEADING.test(plain) && !/[다음함]\s*\.$/.test(plain);
        const p = node(heading ? "h4" : "p", null, heading ? "source-heading" : "");
        p.append(marked(block.text, start, end, hits, onPick));
        root.append(p);
      }
    }
    if (!root.childNodes.length) root.append(node("p", "본문 추출 결과가 없습니다.", "muted"));
    return root;
  }

  // 설명 끝의 '발췌: "…"'는 바로 아래 인용 상자와 같은 문구이므로 뺀다. 상자에 없는 문구면 그대로 둔다.
  function withoutRepeatedExcerpt(detail, evidence) {
    const found = String(detail || "").match(/\s*발췌:\s*["“]([\s\S]+)["”]\.?\s*$/);
    if (!found) return detail;
    const shown = squeeze(quoteText(found[1])).out;
    const repeated = (evidence || []).some(e => {
      const box = squeeze(quoteText(e.sealed ? "" : e.excerpt)).out;
      return box && shown && (box.startsWith(shown) || shown.startsWith(box));
    });
    return repeated ? detail.slice(0, found.index) : detail;
  }

  return {locate, textPage, withoutRepeatedExcerpt};
})();
