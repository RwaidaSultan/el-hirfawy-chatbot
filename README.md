# El Hirfawy — AI Chatbot Service

**Version:** 2.4.0  
**Project:** El Hirfawy (حرفاوي)  
**Service:** Independent Python AI Chatbot Service

An independent FastAPI service that powers the AI chatbot for the El Hirfawy platform. It understands Egyptian Arabic, extracts service-request information, maps requests to backend categories, manages conversation state, and provides deterministic price estimates when catalog data is available.

---

## 1. Responsibilities

The AI Service is responsible for:

- Understanding customer messages in Egyptian Arabic.
- Identifying the requested service and its category.
- Extracting service-request information.
- Asking for missing information.
- Managing conversation lifecycle and state.
- Retrieving categories from the Main Backend.
- Preparing structured request payloads.
- Providing deterministic price estimates using a local pricing catalog.
- Exposing HTTP APIs for chat, conversation restoration, status updates, and pricing.

The AI Service does **not**:

- Authenticate customers directly.
- Own the Flutter Socket.IO connection.
- Create service requests in the Main Backend database.
- Send Socket.IO events directly to Flutter.
- Use Gemini to calculate or invent service prices.

---

## 2. Architecture

```text
Flutter Application
        |
        | Socket.IO
        v
Main Backend
        |
        | HTTP + x-api-key
        v
Python AI Chatbot Service
        |
        +---- Gemini API
        |
        +---- Backend Categories API
        |
        +---- Local Pricing Catalog
        |
        +---- Conversation Store
```

### Responsibility boundaries

| Component | Responsibility |
|---|---|
| Flutter | Chat UI, displaying messages, confirmation screen |
| Main Backend | Customer authentication, Socket.IO, database, request creation |
| Python AI Service | AI conversation, extraction, lifecycle, request preparation, pricing |
| Gemini | Language understanding and response generation |
| Pricing Engine | Deterministic price calculation from catalog data |
| Categories API | Authoritative service categories and IDs |

Main Backend authenticates the customer and passes the verified `userId` to the AI Service.

The Gemini API key and internal service keys must remain server-side.

---

## 3. Tech Stack

- Python 3.12
- FastAPI
- Uvicorn
- Pydantic
- Pydantic Settings
- Google GenAI SDK
- HTTPX
- python-dotenv
- pytest

---

## 4. Project Structure

```text
el_hirfawy_chatbot/
│
├── app/
│   ├── api/
│   │   ├── chat.py
│   │   ├── health.py
│   │   └── pricing.py
│   │
│   ├── core/
│   │   ├── config.py
│   │   ├── container.py
│   │   ├── logging.py
│   │   └── security.py
│   │
│   ├── data/
│   │   └── source/
│   │       └── data/
│   │           └── pricing_catalog_500_egp.json
│   │
│   ├── llm/
│   │
│   ├── models/
│   │   ├── chat.py
│   │   ├── conversation.py
│   │   └── pricing.py
│   │
│   ├── services/
│   │   ├── pricing/
│   │   │   ├── catalog.py
│   │   │   ├── engine.py
│   │   │   └── money.py
│   │   │
│   │   ├── categories_service.py
│   │   ├── chat_service.py
│   │   ├── conversation_store.py
│   │   ├── extraction.py
│   │   ├── prompting.py
│   │   ├── rate_limiter.py
│   │   └── replies.py
│   │
│   └── main.py
│
├── docs/
│   ├── INTEGRATION_CONTRACT.md
│   └── PRICING_DATA_GUIDE.md
│
├── scripts/
│   └── chat_cli.py
│
├── tests/
│
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

---

## 5. Installation

### Requirements

- Python 3.12+
- pip
- A valid Gemini API key
- Access to the Main Backend Categories API

### Windows PowerShell

Clone or open the project directory, then run:

```powershell
python -m venv venv
```

Activate the virtual environment:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\venv\Scripts\Activate.ps1
```

Install dependencies:

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Create the environment file:

```powershell
Copy-Item .env.example .env
```

Configure the required environment variables in `.env`.

### Run the service

```powershell
uvicorn app.main:app --reload --port 8000
```

Local API:

```text
http://127.0.0.1:8000
```

Interactive API documentation is **disabled by default** (it is unauthenticated).
For local development only, set `ENABLE_API_DOCS=true` and open `http://127.0.0.1:8000/docs`.

---

## 6. Environment Variables

Configure these variables in `.env`:

| Variable | Description |
|---|---|
| `GEMINI_API_KEY` | Gemini API key |
| `AI_SERVICE_API_KEY` | Key used by Main Backend to access AI Service APIs |
| `BACKEND_CALLBACK_API_KEY` | Key used to authenticate status callbacks from Main Backend |
| `BACKEND_API_KEY` | (Recommended) Key Python sends to the Main Backend Categories API. If unset, falls back to `AI_SERVICE_API_KEY` with a startup warning |
| `MIN_DESCRIPTION_CHARS` / `MAX_DESCRIPTION_CLARIFICATIONS` | Python-owned description readiness policy |
| `ENABLE_API_DOCS` | Expose `/docs`, `/redoc`, `/openapi.json` (default `false`) |
| `GEMINI_MODEL` | Gemini model name |
| `LLM_TIMEOUT_SECONDS` | LLM request timeout |
| `LLM_MAX_RETRIES` | Maximum LLM retry attempts |
| `BACKEND_BASE_URL` | Main Backend base URL |
| `CATEGORIES_PATH` | Backend categories endpoint path |
| `BACKEND_TIMEOUT_SECONDS` | Backend request timeout |
| `CATEGORIES_TTL_SECONDS` | Categories cache lifetime |
| `CATEGORIES_STALE_MAX_SECONDS` | Maximum allowed stale categories age |
| `CONVERSATION_TTL_SECONDS` | Conversation expiration time |
| `MAX_CONVERSATIONS` | Maximum stored conversations |
| `MAX_HISTORY_MESSAGES` | Maximum conversation history messages |
| `MAX_MESSAGE_CHARS` | Maximum customer message length |
| `RATE_LIMIT_MESSAGES` | Allowed messages per rate-limit window |
| `RATE_LIMIT_WINDOW_SECONDS` | Rate-limit window duration |
| `PRICING_CATALOG_PATH` | Pricing catalog file path |
| `PRICING_STALE_AFTER_DAYS` | Dataset older than this (days) is flagged `stale` and its confidence capped at `low` (implemented) |
| `REQUIRE_PRICE_FOR_READY` | Whether price availability is required for readiness |
| `LOG_LEVEL` | Application logging level |

Never commit `.env` or expose secret values in Flutter.

---

## 7. API Endpoints

Base URL:

```text
http://127.0.0.1:8000
```

| Method | Endpoint | Authentication | Description |
|---|---|---|---|
| `GET` | `/` | None | Root endpoint |
| `GET` | `/health` | None | Liveness check |
| `GET` | `/health/ready` | None | Readiness check |
| `POST` | `/chat` | `x-api-key` | Send a chat message |
| `GET` | `/conversations/{conversationId}` | `x-api-key` | Restore conversation |
| `POST` | `/conversations/{conversationId}/status` | `x-backend-callback-key` | Update conversation status |
| `POST` | `/pricing/estimate` | `x-api-key` | Get a deterministic price estimate |
| `POST` | `/chat/start` | `x-api-key` | Open the chat screen: automatic welcome (new) or resume (existing conversationId) |
| `GET` | `/conversations?userId=` | `x-api-key` | List a user's conversations (resume any time) |
| `GET` | `/pricing/services?categoryId=` | `x-api-key` | List selectable catalog services (no prices) |

### Health checks

**Liveness**

```http
GET /health
```

Confirms that the application is running.

**Readiness**

```http
GET /health/ready
```

Checks whether the categories service is available.

It returns HTTP `503` with a degraded status when categories cannot be retrieved.

### Chat

```http
POST /chat
```

Headers:

```http
x-api-key: <AI_SERVICE_API_KEY>
Content-Type: application/json
```

Example request:

```json
{
  "message": "محتاج فني يصلح تسريب مياه في المطبخ",
  "conversationId": "thread-123",
  "userId": "user-9"
}
```

`conversationId` is optional for a new conversation. `userId` is required and must be supplied by Main Backend after customer authentication.

The request and response JSON use **camelCase** field names.

### Conversation restoration

```http
GET /conversations/thread-123?userId=user-9&limit=50
```

Header:

```http
x-api-key: <AI_SERVICE_API_KEY>
```

Returns the conversation state, status, service data, pricing information, request payload, and recent messages.

### Status callback

```http
POST /conversations/thread-123/status
```

Header:

```http
x-backend-callback-key: <BACKEND_CALLBACK_API_KEY>
```

Example:

```json
{
  "status": "CONFIRMED",
  "userId": "user-9",
  "idempotencyKey": "thread-123:v1"
}
```

`idempotencyKey` (optional, recommended for `CONFIRMED`/`SUBMITTED`) must match the current payload version, otherwise the callback is rejected with `409 PAYLOAD_VERSION_MISMATCH`. `CONFIRMED` is mandatory before `SUBMITTED`.

Valid statuses:

```text
NEW
COLLECTING_INFORMATION
NEEDS_CLARIFICATION
READY_FOR_REVIEW
CONFIRMED
SUBMITTED
CANCELLED
```

### Pricing estimate

```http
POST /pricing/estimate
```

Header:

```http
x-api-key: <AI_SERVICE_API_KEY>
```

The endpoint validates the category against backend categories and the service against the local pricing catalog before calculating an estimate.

The request includes the category ID, service key, and applicable quantity and complexity inputs.

The response includes the estimate, currency, confidence, source information, assumptions, and whether inspection is required.

---

## 8. Conversation Lifecycle

The conversation lifecycle is managed by the Python service.

```text
NEW
  |
  v
COLLECTING_INFORMATION
  |
  +----> NEEDS_CLARIFICATION
  |              |
  +--------------+
  |
  v
READY_FOR_REVIEW
  |
  | Customer confirms
  v
CONFIRMED
  |
  | Main Backend creates the real request
  v
SUBMITTED
```

Cancellation is allowed from the applicable non-terminal states.

### RequestStatus values

| Status | Meaning |
|---|---|
| `NEW` | New conversation |
| `COLLECTING_INFORMATION` | Collecting service details |
| `NEEDS_CLARIFICATION` | More information or clarification is needed |
| `READY_FOR_REVIEW` | Request data is ready for customer review |
| `CONFIRMED` | Customer confirmed the request |
| `SUBMITTED` | Main Backend successfully created the real request |
| `CANCELLED` | Request cancelled |

### Important lifecycle rules

- `READY_FOR_REVIEW` means the request data is ready for review, not that a database request has already been created.
- `CONFIRMED` means the customer confirmed the request.
- `SUBMITTED` is allowed only after Main Backend successfully creates the real request.
- `SUBMITTED` and `CANCELLED` are terminal states.
- `CONFIRMED` is not terminal.

Allowed transitions are validated by the domain model.

---

## 9. Request Readiness and Socket.IO

The AI Service returns two important Boolean fields:

| Field | Meaning |
|---|---|
| `requestReady` | The request payload is ready for review |
| `emitReadyEvent` | Main Backend should emit `request:ready` for this newly ready payload version |

The AI Service does not own Socket.IO and does not send events directly to Flutter.

### Expected integration flow

```text
Flutter
   |
   | Send customer message
   v
Main Backend
   |
   | POST /chat
   v
Python AI Service
   |
   | Chat response
   v
Main Backend
   |
   | Forward bot response
   v
Flutter
```

When the payload becomes ready for the first time:

```text
Python AI Service
   |
   | emitReadyEvent = true
   v
Main Backend
   |
   | request:ready
   v
Flutter
   |
   | Show request review screen
   v
Customer confirms
   |
   v
Main Backend creates database request
   |
   v
Main Backend sends SUBMITTED callback
```

Socket.IO URL, namespace, path, event names, authentication, rooms, and exact payload schemas must be agreed upon by Main Backend and Flutter.

---

## 10. Pricing System

The pricing system uses a local structured catalog and a deterministic Python pricing engine.

Gemini is not responsible for calculating prices.

### Dataset

The current pricing dataset contains:

- 500 service-scope records.
- 100 base service benchmarks.
- 10 service categories.
- 5 scenarios per base service.
- 2,000 synthetic Arabic utterances.

**Dataset interpretation:** The 500 records are not 500 independently collected provider quotations. They are structured pricing and service-scope records, and their evidence and limitations must be considered when presenting estimates.

### Pricing rules

- Currency is Egyptian Pounds (`EGP`).
- Prices are not converted to piastres.
- Missing or unsupported prices remain unavailable (`null`).
- Estimates are indicative, not binding quotations.
- Some services require an on-site inspection.
- The pricing engine uses catalog evidence and validated inputs.
- Customer budget is stored separately from the service price estimate.
- Customer budget must not be used to calculate or manipulate the service estimate.

### Pricing information

Pricing responses may include:

- Minimum and maximum estimated prices.
- Currency.
- Confidence.
- Unit and quantity.
- Selected variant.
- Source reference and date context.
- Evidence class and geographic scope.
- Price validity.
- Materials and spare-parts inclusion.
- Required clarifications.
- Assumptions and missing inputs.
- Inspection requirement.

See `docs/PRICING_DATA_GUIDE.md` for the dataset details and interpretation guidance.

---

## 11. Backend Categories Integration

The AI Service retrieves the authoritative categories from Main Backend.

```http
GET /internal/ai/categories
```

Header (`x-api-key`) carries `BACKEND_API_KEY` (or the `AI_SERVICE_API_KEY` fallback). The real backend's accepted header/credential has **not** been verified.

The service validates category IDs against the backend response before using them in request payloads and pricing operations.

The catalog's category names are matched against the backend category names; catalog category keys are not substitutes for backend MongoDB category IDs.

---

## 12. Security

- Gemini credentials remain inside the Python service.
- `AI_SERVICE_API_KEY` protects AI Service endpoints.
- `BACKEND_CALLBACK_API_KEY` protects status callback operations.
- Main Backend authenticates customers and supplies `userId`.
- Flutter must never receive internal service keys.
- Conversation ownership is checked using `userId`.
- `.env` must not be committed to source control.
- Logs should not expose secrets or sensitive authentication values.

---

## 13. Running Tests

Activate the virtual environment and run:

```powershell
python -m pytest -q -o addopts=""
```

**Latest local automated test result:**

```text
331 passed in 9.11s
```

These results represent **local Python automated tests** executed in the development environment. They validate the tested Python service behavior using the test suite's mocks/fakes and test fixtures, including simulated external dependencies where applicable.

**Important testing boundary:**

- The 331 passing tests do not mean that the service has completed a real integration test with Gemini.
- They do not verify live communication with the Main Backend Categories API.
- They do not verify Flutter or the complete Flutter → Main Backend → Python flow.
- They do not prove that Socket.IO events, customer confirmation, or real request creation work end to end.

The following real integration checks are still required when valid credentials and a reachable backend are available:

```powershell
python scripts/check_integrations.py --categories
python scripts/check_integrations.py --gemini
```

The Categories API check is intended to verify the real Categories API connection and category-name matching. The Gemini check is intended to verify the configured model and parsable extraction response.

Run these checks separately from the local automated test suite. A passing local test suite must not be reported as proof of live external integration.

---

## 14. Manual Chat Testing

A simple CLI is available:

```powershell
python scripts/chat_cli.py
```

For HTTP testing set `ENABLE_API_DOCS=true` locally and use `/docs`.

---

## 15. Known Limitations and Production Requirements

### Conversation storage

Conversations are persisted in **SQLite** by default (`CONVERSATION_STORE=sqlite`, file `CONVERSATION_DB_PATH`, default `./data/conversations.db`). They survive restarts and can be resumed by `conversationId` (`GET /conversations/{id}`) or listed per user (`GET /conversations?userId=`).

Limits:
- **One process/worker only** (in-process locks, local file).
- Needs a **persistent writable disk** — not suitable for Vercel/serverless.
- Back up the database file; `CONVERSATION_RETENTION_DAYS` (default 365) purges idle conversations.
- For multiple workers/hosts implement `ConversationStore` on Postgres/Redis/MongoDB.
- `CONVERSATION_STORE=memory` is volatile and meant for tests only.

### Integration

The Python API implementation and automated tests do not by themselves verify the complete Flutter-to-Backend-to-AI flow.

The following still require integration testing:

- Actual deployed AI Service URL.
- Main Backend authentication and API key configuration.
- Socket.IO URL, namespace, path, and event payloads.
- Flutter confirmation screen flow.
- Main Backend request creation.
- Status callback after successful database creation.
- Conversation persistence strategy.
- End-to-End behavior under retries and duplicate messages.

### Pricing data

Pricing estimates depend on the coverage, source quality, geographic scope, and freshness of the available catalog. They should not be presented as guaranteed provider quotations.

---

## 16. Integration Documentation

Team docs (Arabic): `docs/TEAM_GUIDE_AR.md` (full explanation), `docs/BACKEND_TEAM_AR.md`, `docs/FLUTTER_TEAM_AR.md`. See `docs/START_HERE_AR.md` (start here: keys, setup, troubleshooting), `docs/INTEGRATION_CONTRACT.md` (contract), `docs/HANDOFF_GUIDE.md` (short guide for both teams), `docs/AUDIT_REPORT.md` (audit, changes, tests, blockers).

This document defines the HTTP contract, authentication, request and response structures, lifecycle rules, pricing integration, and responsibilities of Python AI Service, Main Backend, and Flutter.

---

## 17. Project Completion Boundary

The Python AI Service provides:

- AI conversation APIs.
- Structured service extraction.
- Category validation.
- Conversation lifecycle management.
- Request payload preparation.
- Deterministic pricing estimates.
- Status callback support.
- Automated tests.

The Main Backend and Flutter teams are responsible for completing and verifying the external integration, including Socket.IO communication, customer confirmation, database request creation, and production deployment configuration.