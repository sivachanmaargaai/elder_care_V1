# Persistent Chatbot API — Frontend Integration Guide

> **Scope:** `/api/v1/chatbot` (lipid reports only, local internal demo).  
> **Not included yet:** **Suggested follow-up questions (`suggested_questions`) and charts (`chart`) are NOT included** in this API. Do not render or expect those fields.

---

## 1. Authentication & Ownership

Every endpoint requires a valid JWT access token:

```http
Authorization: Bearer <access_token>
Content-Type: application/json
```

All conversations and messages are scoped to both the authenticated user and the selected `patient_profile_id` inside a care group owned by that user. Accessing another user's profile or conversation returns `404`.

---

## 2. Endpoints Summary

| Method | Path | Success | Purpose |
|---|---|---:|---|
| `POST` | `/api/v1/chatbot/conversations` | `201 Created` | Create a new conversation for a patient profile |
| `GET` | `/api/v1/chatbot/conversations` | `200 OK` | List the current user's conversations |
| `GET` | `/api/v1/chatbot/conversations/{conversation_id}/messages` | `200 OK` | List saved messages in order |
| `DELETE` | `/api/v1/chatbot/conversations/{conversation_id}` | `204 No Content` | Delete a conversation and its messages |
| `POST` | `/api/v1/chatbot/message` | `200 OK` | Send a message and save the user + assistant turn (JSON or buffered SSE) |

---

## 3. Create Conversation

```http
POST /api/v1/chatbot/conversations
```

**Request body** (`extra="forbid"` — do not send unknown fields):

```json
{
  "patient_profile_id": "00000000-0000-0000-0000-000000000001",
  "title": "Report chat",
  "poc": false
}
```

- `patient_profile_id` (UUID, required)
- `title` (string, optional, 1–150 chars, default `"Report chat"`)
- `poc` (boolean, optional, default `false` — set `true` only for authorized synthetic test data in local dev)

**Response (`201 Created`):**

```json
{
  "id": "11111111-1111-1111-1111-111111111111",
  "patient_profile_id": "00000000-0000-0000-0000-000000000001",
  "title": "Report chat",
  "poc": false,
  "turn_count": 0,
  "created_at": "2026-12-29T08:00:00Z",
  "updated_at": "2026-12-29T08:00:00Z"
}
```

---

## 4. List Conversations

```http
GET /api/v1/chatbot/conversations?patient_profile_id=<uuid>&limit=50&offset=0
```

- `patient_profile_id` (UUID, optional filter)
- `limit` (int, `1..100`, default `50`)
- `offset` (int, `>= 0`, default `0`)

Returns `ConversationResponse[]` ordered by most recently updated first.

---

## 5. List Messages

```http
GET /api/v1/chatbot/conversations/{conversation_id}/messages?limit=50&offset=0
```

- `limit` (int, `1..100`, default `50`)
- `offset` (int, `>= 0`, default `0`)

Returns `ChatMessageResponse[]` ordered by `sequence` ascending (`1, 2, 3, ...`).

---

## 6. Delete Conversation

```http
DELETE /api/v1/chatbot/conversations/{conversation_id}
```

Returns `204 No Content`. All associated messages are deleted automatically.

---

## 7. Send Message

```http
POST /api/v1/chatbot/message
POST /api/v1/chatbot/message?stream=true
```

**Request body** (`extra="forbid"`):

```json
{
  "patient_profile_id": "00000000-0000-0000-0000-000000000001",
  "conversation_id": "11111111-1111-1111-1111-111111111111",
  "message": "Is my LDL high?"
}
```

- `patient_profile_id` (UUID, required)
- `conversation_id` (UUID, required — must belong to the same user and `patient_profile_id`)
- `message` (string, required, trimmed, 1–4000 chars)

**JSON Response (`200 OK`):**

```json
{
  "conversation_id": "11111111-1111-1111-1111-111111111111",
  "model": "gpt-6-luna",
  "synthetic_test_only": false,
  "user_message": {
    "id": "22222222-2222-2222-2222-222222222222",
    "conversation_id": "11111111-1111-1111-1111-111111111111",
    "sequence": 1,
    "role": "user",
    "content": "Is my LDL high?",
    "evidence": [],
    "answer_kind": null,
    "created_at": "2026-12-29T08:00:01Z"
  },
  "assistant_message": {
    "id": "33333333-3333-3333-3333-333333333333",
    "conversation_id": "11111111-1111-1111-1111-111111111111",
    "sequence": 2,
    "role": "assistant",
    "content": "Yes. Your LDL was 169 mg/dL on November 2, 2026...",
    "evidence": [
      {
        "path": "/claims/ldl_cholesterol/reading",
        "value": {
          "parameter": "ldl_cholesterol",
          "claim_type": "reading",
          "value": 169,
          "unit": "mg/dL",
          "date": "2026-11-02"
        }
      }
    ],
    "answer_kind": "report_answer",
    "created_at": "2026-12-29T08:00:05Z"
  }
}
```

### `answer_kind` values

| Value | Meaning & UI guidance |
|---|---|
| `"report_answer"` | Normal verified answer, greeting, medication boundary, or safe verified fallback |
| `"unavailable"` | Requested test or data is not present in the analyzed reports |
| `"clarification"` | Ambiguous request or missing report date; ask user to pick/clarify |
| `"out_of_scope"` | Unrelated to lab-report interpretation |
| `"urgent"` | Possible emergency symptoms (e.g., chest pain, breathing trouble, stroke signs — including today/yesterday). **Show prominently** with urgent-care styling; do not bury behind report cards |

### Buffered SSE Streaming (`?stream=true`)

Content type: `text/event-stream` (`Cache-Control: no-store`, `X-Accel-Buffering: no`).

Output is **buffered until deterministic verification completes**, then emitted as:

```text
event: delta
data: {"text": "<up to 120 chars>"}

event: delta
data: {"text": "<next chunk>"}

event: done
data: {<full ChatTurnResponse JSON>}
```

Use `done` as the authoritative saved turn (with IDs, `sequence`, `evidence`, `answer_kind`, and `synthetic_test_only`).

---

## 8. Error Codes

| Status | When it happens |
|---:|---|
| `401` | Missing, expired, or invalid bearer token |
| `404` | Patient profile or conversation not found (or owned by another user / wrong profile) |
| `409` | Conversation updated concurrently (retry send), **or** no eligible/authorized analysis exists for this profile/mode *(note: emergencies, medication-only decisions, and greetings still return `200` even with no report)* |
| `422` | Invalid request payload (e.g., blank message, >4000 chars, unknown field, invalid UUID) |
| `502` | Model API error or unparseable model output *(validation failures on a model reply do **not** return `502`; they return `200` with a verified safe fallback and `evidence: []`)* |
| `503` | Model credentials are not configured on the server |
| `504` | Model request timed out (safe to retry) |

---

## 9. Frontend Rendering Notes

- **Render Markdown subset** in `assistant_message.content`: `**bold**`, `*italic*` (used for shared unit line like `*Values are in mg/dL. Ratios have no units.*`), dash bullet lists (`- ...`), and line breaks.
- **Status indicators** in summary / `"show all"` lists use emoji icons (`🔴` High, `🟠` Low, `🟢` Within range, `🟡` Borderline, `⚠️` Critical) paired with plain text (`should be below X`, `should be at least X`). Never rely on color/emoji alone.
- **Single-value answers** are returned as short plain prose (no bullet list).
- **Multi-report comparisons** return plain lines (`went up from X to Y`, `went down from X to Y`, or `stayed the same at X`).
- **Synthetic badge:** When `synthetic_test_only === true`, show a subtle test-data indicator. The assistant text already includes at most one synthetic-data notice when discussing synthetic patient results.
- **Urgent answers:** When `assistant_message.answer_kind === "urgent"`, style as an immediate emergency notice.
- **Not included in this version:** `suggested_questions` and `chart` are **not** returned by `/api/v1/chatbot/message`. Do not show empty suggestion chips or chart placeholders.
- **Send one turn at a time per conversation:** Disable the send button while a request is in flight to avoid `409` conflicts.
- **History is server-managed:** You do not need to send `history` in `POST /api/v1/chatbot/message`; the backend loads recent saved turns automatically.
