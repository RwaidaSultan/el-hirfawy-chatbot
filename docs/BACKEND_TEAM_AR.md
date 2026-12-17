# رسالة للـ Backend team — إيه اللي هتستلموه وإيه المطلوب منكم

> **المشروع:** Python AI Service (مخ الشات + التسعير). **أنتم** أصحاب الـ Auth والداتابيز وإنشاء الطلب. Python **مش بيسجّل أي طلب**.
> المرجع التفصيلي الكامل: `INTEGRATION_CONTRACT.md` (في نفس فولدر `docs`).

---

## أولًا: اللي أنا (صاحبة الـ AI) هبعتهولكم

| # | حاجة | ملاحظة |
|---|---|---|
| 1 | **رابط سيرفر Python** | `https://________` (هكتبه لما نرفعه) |
| 2 | **`AI_SERVICE_API_KEY`** | تبعتوه في header اسمه `x-api-key` على كل نداء عادي |
| 3 | **`BACKEND_CALLBACK_API_KEY`** | تبعتوه في header اسمه `x-backend-callback-key` على نداء الـ status بس |
| 4 | ملفات `INTEGRATION_CONTRACT.md` و`BACKEND_TEAM_AR.md` | |

⚠️ المفتاحين يتبعتوا **على قناة آمنة** (مش جروب عام)، وما يتحطوش في Git ولا في تطبيق Flutter. كل مفتاح ليه دور مختلف ولازم يفضلوا مختلفين.

## ثانيًا: اللي محتاجاه منكم (عشان Python يشتغل)

**Categories API** — Python بينادي عليه علشان يعرف التصنيفات الحقيقية:
- `GET {BACKEND_BASE_URL}/internal/ai/categories` (المسار قابل للتغيير عندنا)
- Header: `x-api-key: <المفتاح اللي هتدوهولي>` ← **ده `BACKEND_API_KEY`** (يفضل مفتاح مخصص للـ AI).
- الرد المتوقع بالظبط:
```json
{ "success": true, "data": [ { "id": "665f...", "name": "Plumbing", "nameAr": "سباكة" } ] }
```
- `id` (أو `_id`) إلزامي. الاسم لازم يطابق (إنجليزي أو عربي) واحد من التصنيفات العشرة: **Plumbing / Electrical / Painting / Carpentry / Plastering / Tiling / AC Repair / Appliances / Cleaning / Gardening** (أو العربي: سباكة، كهرباء، نقاشة…). **لو الأسماء مختلفة، السعر مش هيظهر** (هيرجع "هيتحدد بعد المعاينة").

**أسئلة محتاجة إجابة منكم:**
1. المسار الفعلي للـ Categories API والـ header؟ ويقبل مفتاح مخصص؟
2. أسماء التصنيفات (`name` / `nameAr`) بالظبط؟
3. إيه حقول الـ Service Request عندكم؟ (هتحتاجوا تخزّنوا أو تتجاهلوا الحقول الجديدة `quantity`, `complexity`, `pricing`).
4. أسماء أحداث Socket.IO مع Flutter (غير `request:ready`)؟
5. هل مسموح لكم تبعتوا `CONFIRMED` قبل `SUBMITTED`؟ (ده إلزامي عندنا — شوفوا التاسك 5).

## ثالثًا: المطلوب تبنوه (8 تاسكات)

### 1) فتح الشات — `POST /chat/start`
لما العميل يفتح شاشة الشات (أو يستكمل محادثة قديمة):
```http
POST {PYTHON_URL}/chat/start
x-api-key: <AI_SERVICE_API_KEY>
{ "userId": "<id العميل بعد الـ Auth>", "conversationId": "اختياري لو بيستكمل" }
```
الرد (مختصر):
```json
{
  "reply": "أهلاً بيك في حرفاوي! 👋 أقدر أساعدك إزاي النهارده؟\nاحكيلي المشكلة اللي عندك بالتفصيل (زي: تسريب مياه، عطل كهرباء، دهان…) وأنا هحدد معاك الخدمة المناسبة، وأجهزلك طلبك مع تكلفة تقديرية.",
  "conversationId": "demo-1",
  "status": "NEW",
  "resumed": false,
  "suggestedReplies": [
    "محتاج فني كهرباء",
    "محتاج فني نقاشة",
    "محتاج فني سباكة",
    "محتاج فني نجارة",
    "محتاج فني محارة",
    "محتاج فني تركيب سيراميك"
  ]
}
```
- `userId` **إنتم اللي بتحددوه** من الـ Auth (مش من العميل).
- لو بعتوا `conversationId` موجود لنفس العميل ← `resumed: true` ومفيش رسايل جديدة بتتضاف.
- لو `conversationId` بتاع عميل تاني ← `403`.

### 2) رسايل الشات — `POST /chat`
```http
POST {PYTHON_URL}/chat
x-api-key: <AI_SERVICE_API_KEY>
{ "message": "عندي تسريب مياه تحت حوض المطبخ", "conversationId": "...", "userId": "..." }
```
**أو** زرار (واحد بس من `message` أو `action`):
```json
{ "action": "edit" | "confirm" | "cancel", "conversationId": "...", "userId": "..." }
```
- اللي بيرجع للـ Flutter: `reply` (نص البوت)، `requestSummary` (لو جاهز)، `suggestedReplies`، `status`.
- رد الجاهز:
```json
{
  "status": "READY_FOR_REVIEW",
  "requestReady": true,
  "emitReadyEvent": true,
  "idempotencyKey": "demo-1:v1",
  "confirmRequested": false,
  "requestPayload": {
    "serviceName": "دهان حائط داخلي (مصنعية)",
    "categoryId": "cat-painting",
    "title": "دهان حائط داخلي (مصنعية)",
    "address": "المعادي، شارع 9",
    "description": "دهان غرفة النوم",
    "minPrice": 400.0,
    "maxPrice": 1200.0,
    "currency": "EGP",
    "quantity": 20.0,
    "complexity": "normal",
    "pricing": {
      "status": "OK",
      "confidence": "low",
      "hasEstimate": true,
      "serviceKey": "EGP-0106",
      "unit": "متر مربع",
      "selectedVariant": "عادي",
      "inspectionRequired": false,
      "evidenceClass": "estimated_benchmark",
      "sourceRef": "turn351860search1",
      "priceType": "labor_only_or_basic_service_estimate",
      "materialsIncluded": false,
      "sparePartsIncluded": false,
      "stale": false,
      "datasetVersion": "2.0.0",
      "datasetDate": "2026-12-09",
      "isEstimateOnly": true
    }
  },
  "requestSummary": "… (انظر الشكل تحت) …"
}
```
- ⏱ **اعملوا timeout 60–70 ثانية** على النداء ده (Gemini ممكن ياخد وقت، وفيه إعادة محاولة).
- الحد: **1000 حرف** للرسالة، و**20 رسالة/دقيقة** لكل مستخدم (فوقها `429` + `Retry-After`).

### 3) Flow 1 (الاختيار اليدوي)
**أ) قايمة الخدمات** (بدون أسعار) لما العميل يختار تصنيف:
```http
GET {PYTHON_URL}/pricing/services?categoryId=<id التصنيف عندكم>
x-api-key: <AI_SERVICE_API_KEY>
```
عنصر من الرد:
```json
{
  "serviceKey": "EGP-0001",
  "serviceName": "كشف ومعاينة سباكة",
  "categoryKey": "Plumbing",
  "categoryNameAr": "سباكة",
  "unit": "زيارة",
  "quantityRequired": false,
  "complexityOptions": [
    {
      "key": "low",
      "label": "اقتصادي / سهل"
    },
    {
      "key": "normal",
      "label": "عادي"
    },
    {
      "key": "medium",
      "label": "متوسط التعقيد"
    },
    {
      "key": "high",
      "label": "صعب / وصول محدود"
    },
    {
      "key": "expanded",
      "label": "موسع / أكثر من بند"
    }
  ]
}
```
**ب) حساب السعر:**
```http
POST {PYTHON_URL}/pricing/estimate
x-api-key: <AI_SERVICE_API_KEY>
{ "categoryId": "...", "serviceKey": "EGP-0106", "quantity": 20, "complexity": "normal",
  "address": "المعادي، شارع 9", "description": "دهان غرفة النوم" }
```
الرد (مختصر) — وفيه كمان `requestSummary` و`requestPayload` **بنفس شكل الشات**:
```json
{
  "status": "OK",
  "hasEstimate": true,
  "minEgp": 400.0,
  "maxEgp": 1200.0,
  "currency": "EGP",
  "selectedVariant": "عادي",
  "confidence": "low",
  "stale": false,
  "isEstimateOnly": true
}
```
- `422` = بيانات غلط (تصنيف/خدمة غلط أو الخدمة مش تابعة للتصنيف) ← **ماتعرضوش ملخص**.
- `status: "NEEDS_INFO"` أو `hasEstimate: false` (HTTP 200) = لسه ناقص كمية/صعوبة صحيحة ← **ماتعرضوش سعر**، صحّحوا وأعيدوا.

### 4) ⭐ إرسال `request:ready` بشكل موثوق (أهم تاسك)
`emitReadyEvent: true` **مش ضمان** إن Flutter استلم. Python بيرجّعها **مرة واحدة بس** لكل نسخة، ولو ردّه ضاع مش هيكررها. لذلك:
1. خزّنوا لكل محادثة `lastAckedReadyKey` (في الداتابيز).
2. بعد كل رد من `/chat` أو `/chat/start`: لو `requestReady == true` **و** `idempotencyKey != lastAckedReadyKey` ⇒ ابعتوا `request:ready` لـ Flutter (حتى لو `emitReadyEvent == false`).
3. الحدث يحمل `idempotencyKey` + `requestSummary` + `requestPayload`.
4. Flutter يرد بـ **ack** ← تحدّثوا `lastAckedReadyKey`. من غير ack: أعيدوا الإرسال (backoff).
5. لو Flutter رجع (reconnect): نادوا `GET /conversations/{id}?userId=` وابعتوا الحدث لو لسه ما اتأكدش.

### 5) ⭐ التأكيد وتسجيل الطلب (بالترتيب ده بالظبط)
لما العميل يؤكد (زرار "تأكيد" ← `POST /chat {action:"confirm"}` ← الرد `confirmRequested: true`):
```text
1) POST /conversations/{id}/status   { "status":"CONFIRMED", "userId":"...", "idempotencyKey":"<المفتاح>" }
2) GET  /conversations/{id}?userId=  ← خدوا requestPayload (الـ JSON اللي هتسجّلوا منه)
3) سجّلوا الـ Service Request في الداتابيز
4) POST /conversations/{id}/status   { "status":"SUBMITTED", "userId":"...", "idempotencyKey":"<نفس المفتاح>" }
```
(الـ header هنا: `x-backend-callback-key: <BACKEND_CALLBACK_API_KEY>`)
- **`CONFIRMED` إلزامي قبل `SUBMITTED`** — بيقفل المحادثة فالعميل مايعدّلش أثناء التسجيل. من غيره `409`.
- لو التسجيل فشل: أعيدوا المحاولة (الـ payload لسه موجود) أو ابعتوا `CANCELLED`.
- **`409 PAYLOAD_VERSION_MISMATCH`**: العميل عدّل بعد ما اتبعتله الملخص. الرد فيه `currentIdempotencyKey`. **اعرضوا الملخص الجديد ومتسجّلوش من القديم.**
- تكرار نفس الحالة آمن (200).
```json
{
  "detail": {
    "code": "PAYLOAD_VERSION_MISMATCH",
    "message": "The request changed after this payload version was issued.",
    "currentIdempotencyKey": "c1:v1"
  }
}
```
(ده مثال الـ 409).

### 6) إيه اللي هتسجّلوه من `requestPayload`
```json
{
  "serviceName": "دهان حائط داخلي (مصنعية)",
  "categoryId": "cat-painting",
  "title": "دهان حائط داخلي (مصنعية)",
  "address": "المعادي، شارع 9",
  "description": "دهان غرفة النوم",
  "minPrice": 400.0,
  "maxPrice": 1200.0,
  "currency": "EGP",
  "quantity": 20.0,
  "complexity": "normal",
  "pricing": {
    "status": "OK",
    "confidence": "low",
    "hasEstimate": true,
    "serviceKey": "EGP-0106",
    "unit": "متر مربع",
    "selectedVariant": "عادي",
    "inspectionRequired": false,
    "evidenceClass": "estimated_benchmark",
    "sourceRef": "turn351860search1",
    "priceType": "labor_only_or_basic_service_estimate",
    "materialsIncluded": false,
    "sparePartsIncluded": false,
    "stale": false,
    "datasetVersion": "2.0.0",
    "datasetDate": "2026-12-09",
    "isEstimateOnly": true
  }
}
```
`categoryId` من عندكم. السعر بالجنيه (EGP) من الـ Dataset. الحقول `quantity` و`complexity` و`pricing` **جديدة**: خزّنوها أو تجاهلوها، بس ماتفشّلوش بسببها.

### 7) أكواد الأخطاء اللي لازم تتعاملوا معاها
| HTTP | `detail.code` | يعني | الإجراء |
|---|---|---|---|
| 401 | `INVALID_API_KEY` | مفتاح غلط/ناقص | راجعوا الـ header |
| 403 | `CONVERSATION_FORBIDDEN` | محادثة مستخدم تاني | ماتسمحوش |
| 404 | `CONVERSATION_NOT_FOUND` | مش موجودة/اتمسحت | ابدأوا `/chat/start` جديد |
| 409 | `REQUEST_ALREADY_CONFIRMED` | الطلب اتأكد، مايتعدّلش | اعرضوا حالة "جاري التسجيل" |
| 409 | `PAYLOAD_VERSION_MISMATCH` / `INVALID_STATUS_TRANSITION` | نسخة قديمة / ترتيب غلط | اعيدوا جلب المحادثة |
| 422 | — | بيانات غلط | صحّحوا الطلب |
| 429 | `RATE_LIMITED` | رسايل كتير | انتظروا `Retry-After` |
| 503 | `AI_UNAVAILABLE` | Gemini مش متاح | اعرضوا "جرب كمان شوية" (المحادثة محفوظة) |
| 503 | `CATEGORIES_UNAVAILABLE` | Python مش شايف الـ Categories API بتاعكم | افحصوا الـ API/المفتاح |

### 8) متفرقات
- **ماتبعتوش** أي مفتاح لـ Flutter.
- كل ردود `reply` و`requestSummary` **بالعربي جاهزة للعرض**.
- `GET /health` (حي) و`GET /health/ready` (جاهز + بيشوف الـ Categories) من غير مفتاح — للـ monitoring.

## رابعًا: جرّبوا كده (PowerShell/curl) — بدّلوا القيم
```bash
# 1) السيرفر شغّال؟
curl {PYTHON_URL}/health

# 2) ترحيب
curl -X POST {PYTHON_URL}/chat/start -H "x-api-key: KEY" -H "Content-Type: application/json" \
  -d '{"userId":"test-1"}'

# 3) رسالة
curl -X POST {PYTHON_URL}/chat -H "x-api-key: KEY" -H "Content-Type: application/json" \
  -d '{"message":"المايه بتنقط من تحت الحوض","conversationId":"<من الخطوة 2>","userId":"test-1"}'

# 4) Flow 1
curl "{PYTHON_URL}/pricing/services?categoryId=<id>" -H "x-api-key: KEY"
```
(على PowerShell استخدموا `curl.exe` أو Postman.)

## خامسًا: Checklist قبل ما تقولوا "خلصنا"
- [ ] Categories API شغّال بالشكل المطلوب، وأسماء التصنيفات متطابقة.
- [ ] `/chat/start` ثم `/chat` بيرجعوا للـ Flutter صح.
- [ ] `request:ready` بيتبعت بالبروتوكول (مع `lastAckedReadyKey` وack).
- [ ] تأكيد العميل ← `CONFIRMED` ← تسجيل ← `SUBMITTED` بنفس الـ `idempotencyKey`.
- [ ] تعديل العميل بعد الملخص ← `409` ← بتتعاملوا معاه.
- [ ] Flow 1: `/pricing/services` ثم `/pricing/estimate` والملخص بنفس شكل الشات.
- [ ] timeout 60–70 ثانية، وبتتعاملوا مع 429 و503.
- [ ] المفاتيح مش في Git ولا في Flutter.
