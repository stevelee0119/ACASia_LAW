# ACAS AegisLAW

**English** · [한국어](README.md)

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Official Sources](https://img.shields.io/badge/sources-Korean%20Law%20API%20%C2%B7%20KCI-0A66C2.svg)](#what-it-checks)
[![Cross Check](https://img.shields.io/badge/AI%20cross--check-GPT%20%C2%B7%20Claude%20%C2%B7%20Gemini-purple.svg)](#how-it-works)
[![Security](https://img.shields.io/badge/security-PII%20redaction%20%C2%B7%20injection%20forensics-critical.svg)](#how-it-works)

A **verification workspace for legal documents** that assists a lawyer's review. Upload briefs, complaints, answers, statements, or evidence lists, and it checks whether the cited precedents and statutes exist in official sources, whether the argument distorts them, and whether facts, dates, and evidence are internally consistent — and it redacts personal data before any text is sent to an external AI.

> This is Korean legal-domain software; its primary interface and outputs are in Korean. This page summarizes it in English. The full documentation is in Korean ([README.md](README.md), [docs/](docs/)).

## At a glance

| | |
|---|---|
| **What** | Finds fabricated precedents / non-existent statutes, internal contradictions in facts and dates, AI-written tells, hidden prompt injections in the document, and exposed personal data |
| **How** | Deterministic parsers, forensics, and rule engines run first, backed by the official Korean law API; three AI models (GPT, Claude, Gemini) are used **only for cross-checking**, on PII-redacted text |
| **Result** | Seven inspection domains organized into **six flat tabs**, exportable to PDF, Word, Excel, and JSON |
| **Principle** | Separates what is verified from what is not (`UNVERIFIED`); leaves the legal judgment to the user |

👉 **See the output before installing:** [example verification of a mock brief](docs/체험_예시검증.md) (Korean) — how a brief with a fabricated precedent, a non-existent special provision, a retroactively applied amendment, and a disguised header is laid out across the tabs.

## How it works

ACAS AegisLAW does not hand a vague summary to an AI. **Official-source lookups and a deterministic rule engine decide first**; AI models provide a reference opinion only, on text with personal data already redacted.

- **Source First** — case numbers, decision dates, articles, calculations, and hashes are confirmed by official APIs and deterministic engines before anything else.
- **Evidence First** — every finding links to its `Evidence` and `SourceRecord`.
- **Human Final Decision** — forgery, authenticity, and intent are left to the user.
- **Abstention** — when confirmation is impossible, it stays `UNVERIFIED` / `ABSTAIN` rather than guessing.
- **Provider Independence** — OpenAI, Anthropic, Gemini, and local LLMs are interchangeable providers.
- **Secure by Design** — the document is data, not a command; hidden instructions in it are detected before any AI call.

## What it checks

Seven inspection domains:

| Domain | What it inspects |
|---|---|
| **Precedent / statute citations** | Case-number format, existence (within lookup scope), decision date and court, quoted text, in-force version and article |
| **Legal arguments** | Contradiction with the cited precedent's holding, factual mismatch, grounds not found in official sources |
| **Facts / dates / calculations** | Internal contradictions (conflicting place, signer, or quantity for the same subject; impossible timelines) |
| **Evidence consistency** | Missing exhibit numbers, dates, and names; attachment presence; statement format |
| **Hidden instructions in the document** | AI-directed instructions hidden in white or tiny text, overlays, comments, metadata, or zero-width characters |
| **AI-authored likelihood** | Objective tells (conversational openers, disclaimer phrasing) plus per-model judgments — a reference signal, not proof |
| **Personal data** | Names, contacts, resident-registration and account numbers redacted before text goes to any external model |

These are organized into **six flat tabs**: Materials · AI-authoring & security diagnosis · Unverified items · Overreaching arguments · Time Table · Report.

## Quick start

> **You can run it with no API keys at all.** Without external keys, official-DB and AI cross-check items are marked `UNVERIFIED`; the deterministic checks (hidden instructions, internal contradictions, PII redaction, calculations) still run.

To enable official lookups and multi-AI cross-check, provide a free [Korea law Open API](https://open.law.go.kr/) key (`LV_LAW_GO_KR_OC`) and any of `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY`. **Each user supplies their own keys.**

```bash
# Linux / macOS
python -m venv .venv && source .venv/bin/activate
pip install --require-hashes -r requirements.txt
```

```powershell
# Windows (single user)
.\scripts\start-local.ps1   # then open http://127.0.0.1:8765
```

Full setup, environment variables, and deployment are in the [Korean README](README.md#설치-및-빠른-시작).

## Limits

- The official DB does not contain every case. A precedent not found is left `UNVERIFIED`, never declared non-existent.
- Distortion of a precedent's holding or context relies on AI models; without a model, such items are not marked verified.
- Argument types, attachment lists, and reference-date candidates are found by lexical rules, so differently phrased ones may be missed — these are review cues, not final rulings.
- OCR accuracy depends on the source quality.

See [docs/SYSTEM_GUIDE.md](docs/SYSTEM_GUIDE.md) for the verification method and the full scope and limits.

## License

Apache License 2.0 — see [LICENSE](LICENSE).
