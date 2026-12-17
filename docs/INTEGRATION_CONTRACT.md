# عقد التكامل — Python AI Service ⇄ Main Backend ⇄ Flutter

**Service:** El Hirfawy Python AI Microservice  **Version:** 2.4.0 (handoff)  **العملة:** EGP فقط (لا piastres في أي مكان)

> الأمثلة هنا **مولّدة من الكود الفعلي** (FakeLLM + FakeCategories) والقيم توضيحية.
> IDs مثل `cat-plumbing` اختبارية؛ الـ IDs الحقيقية تأتي دائمًا من Categories API في الـ Main Backend.

---

## 1. حالة التحقق (صريحة)

| البند | الحالة |
|---|---|
| Unit + API tests بـ mocks (Fake Gemini / Fake Backend) | ✅ ناجحة (الأرقام في `AUDIT_REPORT.md`) |
| Gemini الحقيقي (جودة الاستخراج، اسم الموديل `gemini-3.5-flash-lite`) | ❌ **لم يُختبر** — شغّلوا `python scripts/check_integrations.py --gemini` |
| Categories API الحقيقي (schema، header، تطابق الأسماء مع الكتالوج) | ❌ **لم يُختبر** — شغّلوا `python scripts/check_integrations.py --categories` |
| Main Backend الحقيقي (الاتجاهان) | ❌ لم يُختبر |
| Socket.IO / Flutter / End-to-End | ❌ لم يُختبر (خارج هذا المستودع) |
| تجربة الشات (ترحيب/استكمال/أزرار/ملخص) | ✅ مُجرَّبة بعمليتين حقيقيتين (uvicorn + Categories مزيّف) **بدون Gemini** — الردود النصية التي تعتمد على Gemini لم تُجرَّب |
| تخزين المحادثات | ✅ SQLite دائم (يعيش بعد restart) — ⚠️ process واحد وقرص دائم (§10) |

---

## 2. المسؤوليات

| الطرف | المسؤولية |
|---|---|
| **Flutter** | عرض Categories/Services، شاشة المحادثة، شاشة Request Summary (نفسها للـ Flow 1 و 2)، تأكيد العميل، الرد بـ ack على `request:ready`. **لا يتصل بـ Python ولا يحمل أي مفتاح.** |
| **Main Backend** | مصادقة العميل وتحديد `userId`، تقديم الـ Categories، تمرير الطلبات لـ Python، **Socket.IO (`request:ready`) بما فيه الحفظ/إعادة الإرسال/الاستعادة (§7)**، إنشاء الـ Service Request الحقيقي، إرسال callbacks (`CONFIRMED` ثم `SUBMITTED`/`CANCELLED`). |
| **Python** | فهم العربية عبر Gemini، التحقق المستقل من كل البيانات، حالة المحادثة، التسعير الحتمي، تجهيز `requestPayload`. **لا يُنشئ Service Request ولا يرسل Socket events.** |
| **Gemini** | استخراج بيانات منظمة فقط. **لا يحسب/يعدّل/يُرجع أسعارًا ولا يقرر الجاهزية.** |

---

## 3. المصادقة — 4 اتجاهات، 4 أسرار منفصلة

| المتغير | الاتجاه | Header | يحمي |
|---|---|---|---|
| `GEMINI_API_KEY` | Python → Gemini | (SDK) | — |
| `AI_SERVICE_API_KEY` | Backend → Python | `x-api-key` | `POST /chat/start`، `POST /chat`، `GET /conversations`، `GET /conversations/{id}`، `POST /pricing/estimate`، `GET /pricing/services` |
| `BACKEND_CALLBACK_API_KEY` | Backend → Python | `x-backend-callback-key` | `POST /conversations/{id}/status` فقط |
| `BACKEND_API_KEY` | Python → Backend | `x-api-key` | `GET {BACKEND_BASE_URL}{CATEGORIES_PATH}` |

* مفتاح الـ callback لا يفتح أي endpoint عادي، ومفتاح الخدمة لا يفتح الـ callback (tests).
* الخدمة **ترفض الإقلاع** إذا تساوى `AI_SERVICE_API_KEY` مع `BACKEND_CALLBACK_API_KEY`، أو تساوى `GEMINI_API_KEY` مع أي مفتاح خدمة.
* ⚠️ `BACKEND_API_KEY` اختياري للتوافق: إن لم يُضبط، ترسل Python قيمة `AI_SERVICE_API_KEY` للـ Backend (سر واحد لاتجاهين) مع **تحذير عند الإقلاع**. **مطلوب من فريق Backend تأكيد** أنه يقبل مفتاحًا مخصصًا وأن الـ header هو `x-api-key` — لم نتحقق من ذلك.
* `/`، `/health`، `/health/ready` عامة. `/docs`، `/redoc`، `/openapi.json` **مغلقة افتراضيًا** (`ENABLE_API_DOCS=true` للتطوير فقط).
* لا يُسجَّل محتوى رسائل العملاء ولا `userId`، والأسرار الأربعة تُحجب من اللوج (`***`).

---

## 4. Flow 1 — التسعير اليدوي

```text
Flutter ─► Main Backend ─ GET /pricing/services?categoryId=…        (اختيار الخدمة)
Main Backend ─ POST /pricing/estimate ─► Python
Python: يتحقق (Category من Backend، Service من Dataset، الانتماء، الكمية/التعقيد) ثم PricingEngine
Main Backend ─► Flutter (Request Summary) ─► العميل يؤكد ─► Main Backend ينشئ الطلب
```

### 4.1 `GET /pricing/services?categoryId=<backend id>`  *(جديد — إضافة مقترحة)*

لم يكن في Python أي endpoint يسرد خدمات الكتالوج، فلم يكن لـ Flutter/Backend طريق لبناء قائمة الخدمات. **بلا أسعار.** `categoryId` غير موجود ⇒ 422 `INVALID_CATEGORY`.

```json
{
  "categoryId": "cat-plumbing",
  "currency": "EGP",
  "datasetVersion": "2.0.0",
  "services": [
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
  ]
}
```

* `quantityRequired=true` ⇒ وحدة مساحة/طول (`متر مربع`، `متر طولي`، `متر`) والكمية إلزامية للسعر.
* `complexityOptions[].key` هي القيم المقبولة في `/pricing/estimate` (يُقبل أيضًا النص العربي المطابق تمامًا).

### 4.2 `POST /pricing/estimate`

Headers: `x-api-key`, `Content-Type: application/json`

| الحقل | مطلوب | ملاحظات |
|---|---|---|
| `categoryId` | ✅ | من Categories API |
| `serviceKey` | ✅ | من `/pricing/services` (مثل `EGP-0106`) |
| `quantity` | حسب الخدمة | رقم؛ `bool`/نص/NaN ⇒ 422. المقبول `0 < q ≤ 5000` |
| `complexity` | لا | `low` `normal` `medium` `high` `expanded` (وما يرادفها) أو النص العربي للسيناريو |
| `address`, `description` | لا | **جديدان**: يُقبلان (≤300 / ≤1000) كي لا يفشل تمرير النموذج كاملًا؛ **لا يؤثران على السعر**؛ إلزاميتهما تُفرض في الـ Backend عند الإنشاء. |

أي حقل آخر ⇒ 422 (`extra=forbid`).

```json
{
  "status": "OK",
  "currency": "EGP",
  "hasEstimate": true,
  "minEgp": 400.0,
  "maxEgp": 1200.0,
  "serviceKey": "EGP-0106",
  "serviceName": "دهان حائط داخلي (مصنعية)",
  "categoryId": "cat-painting",
  "categoryKey": "Painting",
  "unit": "متر مربع",
  "quantity": 20.0,
  "selectedVariant": "عادي",
  "confidence": "low",
  "inspectionRequired": false,
  "sourceRef": "turn351860search1",
  "sourceDateContext": "public web guide / current indexed page; verify before deployment",
  "evidenceClass": "estimated_benchmark",
  "geographicScope": "Egypt_general_not_city_verified",
  "priceValidity": "indicative_only",
  "recordOrigin": "model_estimated_scenario_needs_provider_validation",
  "priceType": "labor_only_or_basic_service_estimate",
  "materialsIncluded": false,
  "sparePartsIncluded": false,
  "requiredClarifications": "المنطقة، الكمية/المساحة، الماركة أو المقاس عند اللزوم، حالة العطل، هل توجد خامات أو قطع غيار",
  "scopeNote": "حالة منزلية معتادة ونطاق عمل قياسي",
  "stale": false,
  "dataAgeDays": 1,
  "datasetVersion": "2.0.0",
  "datasetDate": "2026-12-09",
  "missingInputs": [],
  "assumptions": [],
  "isEstimateOnly": true
}
```

**أخطاء صلبة — لا تعرضوا Summary:**

| HTTP | `detail.code` | المعنى |
|---|---|---|
| 422 | `INVALID_CATEGORY` | category غير موجود في الـ Backend |
| 422 | `UNKNOWN_PRICING_SERVICE` | الخدمة ليست في الكتالوج |
| 422 | `SERVICE_CATEGORY_MISMATCH` | الخدمة لا تتبع هذا الـ category |
| 422 | (Pydantic) | حقول ناقصة/زائدة/نوع خاطئ |
| 503 | `CATEGORIES_UNAVAILABLE` / `INVALID_CATEGORY_DATA` / `PRICING_UNAVAILABLE` | تعذّر التحقق |
| 500 | `PRICING_ERROR` | خطأ غير متوقع |

**مدخلات تسعير غير صالحة ⇒ HTTP 200 + `status=NEEDS_INFO`** (قرار: الإبقاء على السلوك الموجود): كمية ناقصة لخدمة بالمتر، كمية `≤0` أو `>5000`، تعقيد غير معروف/غير متاح. تكون `hasEstimate=false` و`minEgp/maxEgp=null` و`missingInputs` ∈ (`quantity`, `valid_quantity`, `complexity`). **لا يُعرض سعر؛ صحّحوا المدخل وأعيدوا النداء.** لا يوجد fallback صامت إلى السيناريو العادي عند تعقيد صريح غير معروف.

`status` ∈ `OK` · `INSPECTION_REQUIRED` (السعر موجود **مع** تحذير معاينة) · `NEEDS_INFO` · `NO_PRICING_DATA`.

**Request Summary موحّد:** نفس `requestSummary` يعود هنا عند وجود `requestPayload`، ويطابق ملخص الشات حرفيًا لنفس المدخلات (اختبار `test_flow1_and_flow2_show_identical_summary_and_price`)، فيرى العميل **نفس الشاشة ونفس أقل/أعلى سعر** سواء اختار بنفسه أو عبر الشات.

**Unified Request Payload:** إذا أُرسل `address` **و** `description` وكان هناك تقدير سعر، تحتوي الاستجابة على `requestPayload` **مبني بنفس الدالة وبنفس الشكل** الذي يرجعه الشات (§5.2)، مع `complexity` موحّد (`low|normal|medium|high|expanded`). اختبار `test_flow1_and_flow2_build_the_same_payload` يثبت تطابق الـ JSON حرفيًا. لا يوجد `idempotencyKey` في Flow 1 (لا توجد محادثة؛ الـ Backend يستخدم مفتاحه). يكون `requestPayload=null` عند غياب العنوان/الوصف أو عند `NEEDS_INFO`.

> فرق تسمية: استجابة `/pricing/estimate` تستخدم `minEgp/maxEgp`، بينما `requestPayload` يستخدم `minPrice/maxPrice` — القيمتان بنفس العملة (EGP) ونفس الوحدة. الـ Backend يربط `minEgp→minPrice` عند بناء Summary الـ Flow 1.

---

## 5. Flow 2 — محادثة الـ AI

### 5.0 تجربة الشات الكاملة (Flow 2) — الترتيب الذي يتبعه Flutter/Backend

```text
1) العميل يفتح شاشة الشات      ─► POST /chat/start        (ترحيب تلقائي + suggestedReplies)
2) يتناقش مع البوت              ─► POST /chat {message}    (يكرر حتى تكتمل البيانات)
3) البيانات اكتملت              ─► الرد يحوي requestSummary + أزرار (confirm / edit) + requestPayload
4a) زر "تعديل"                  ─► POST /chat {action:"edit"} ثم رسالة بالقيمة الجديدة ⇒ ملخص وسعر جديدان
4b) زر "تأكيد"                  ─► POST /chat {action:"confirm"} ⇒ confirmRequested=true
                                   الـ Backend ينفّذ: callback CONFIRMED ثم ينشئ الطلب ثم SUBMITTED
5) العميل يخرج ثم يرجع          ─► POST /chat/start {conversationId} ⇒ resumed=true (لا رسائل جديدة)
                                   (+ GET /conversations?userId= لقائمة محادثاتي، GET /conversations/{id} للـ transcript)
```
كل الرسائل (الترحيب، الأزرار، ردود البوت) تُخزَّن في قاعدة البيانات وتُسترجع بـ `conversationId`.

### 5.0.1 `POST /chat/start`  (`x-api-key`)  *(جديد — إضافة مقترحة)*
```json
{"userId": "u1", "conversationId": "optional-id"}
```
* **محادثة جديدة:** تُنشأ، وتُخزَّن رسالة الترحيب كأول رسالة من البوت، ويرجع `reply` الترحيب (`"أهلاً بيك في حرفاوي! 👋 أقدر أساعدك إزاي النهارده؟ …"`) + `suggestedReplies` (شرائح جاهزة مبنية على تصنيفات الـ Backend الفعلية، مثل `"محتاج فني سباكة"`) + `resumed=false` + `status=NEW`. يعمل حتى لو الـ Backend غير متاح (تكون الشرائح فارغة).
* **محادثة موجودة (نفس المستخدم):** `resumed=true`، **لا تُضاف رسائل**، والرد حسب الحالة: جمع بيانات ⇒ "كمّل من حيث وقفنا"؛ `READY_FOR_REVIEW` ⇒ مع `requestSummary` والأزرار و`requestPayload` (`emitReadyEvent=false` دائمًا)؛ `CONFIRMED` ⇒ ملخص للقراءة فقط بلا أزرار؛ `SUBMITTED/CANCELLED` ⇒ دعوة لطلب جديد.
* مستخدم آخر على نفس `conversationId` ⇒ `403`.

### 5.1 `POST /chat`  (`x-api-key`)

```json
{"message": "عندي تسريب مياه تحت حوض المطبخ", "conversationId": "c1", "userId": "u1"}
```
`userId` إلزامي (يحدده الـ Backend بعد المصادقة). `conversationId` اختياري في أول رسالة. `message` ≤ 1000 حرف.

**إما `message` أو `action` (واحد بالضبط، وإلا 422):** `action` ∈ `confirm` | `edit` | `cancel` (زر من شاشة الملخص؛ يتطلب `conversationId` موجودًا وإلا 404):

| `action` | السلوك |
|---|---|
| `confirm` | إن كان الطلب `READY_FOR_REVIEW` ⇒ `confirmRequested=true` (+`requestPayload` و`idempotencyKey`). **Python لا يغيّر الحالة ولا يؤكد بنفسه**؛ الـ Backend هو من ينفذ callback `CONFIRMED` وينشئ الطلب. إن لم يكن جاهزًا ⇒ `confirmRequested=false` ورد توضيحي. |
| `edit` | رد يسأل "تحب تعدّل إيه؟" + `suggestedReplies`؛ الحالة والملخص كما هما، ثم رسالة العميل التالية بالقيمة الجديدة تُنتج ملخصًا وسعرًا جديدين و`idempotencyKey` جديدًا (`:v2`…). |
| `cancel` | `CANCELLED`. |

بعد `CONFIRMED`: `confirm` ⇒ رد "اتأكد بالفعل"، و`edit/cancel` ⇒ `409 REQUEST_ALREADY_CONFIRMED`. الرسالة النصية "أكد" (`intent=confirm`) **لا** تضبط `confirmRequested` (يلزم الزر الصريح)، لتفادي تأكيد بالخطأ.

```json
{
  "reply": "…(نص مراجعة عربي مصري من Templates ثابتة في replies.py)…",
  "conversationId": "c1",
  "messageId": "86ca54ff-6220-425d-945e-75a2273d2302",
  "createdAt": "2026-12-10T19:48:14.276459Z",
  "status": "READY_FOR_REVIEW",
  "serviceData": {
    "serviceName": "إصلاح تسريب حوض المطبخ",
    "categoryId": "cat-plumbing",
    "categoryName": "Plumbing",
    "address": "المعادي، شارع 9",
    "description": "تسريب مياه تحت حوض المطبخ",
    "minPrice": 100.0,
    "maxPrice": 250.0,
    "currency": "EGP"
  },
  "missingFields": [],
  "requestReady": true,
  "emitReadyEvent": true,
  "idempotencyKey": "c1:v1",
  "requestPayload": {
    "serviceName": "إصلاح تسريب حوض المطبخ",
    "categoryId": "cat-plumbing",
    "title": "إصلاح تسريب حوض المطبخ",
    "address": "المعادي، شارع 9",
    "description": "تسريب مياه تحت حوض المطبخ",
    "minPrice": 100.0,
    "maxPrice": 250.0,
    "currency": "EGP",
    "quantity": 1.0,
    "complexity": "normal",
    "pricing": {
      "status": "INSPECTION_REQUIRED",
      "confidence": "medium",
      "hasEstimate": true,
      "serviceKey": "EGP-0001",
      "unit": "زيارة",
      "selectedVariant": "عادي",
      "inspectionRequired": true,
      "evidenceClass": "published_range",
      "sourceRef": "turn351860search7",
      "priceType": "labor_only_or_basic_service_estimate",
      "materialsIncluded": false,
      "sparePartsIncluded": false,
      "stale": false,
      "datasetVersion": "2.0.0",
      "datasetDate": "2026-12-09",
      "isEstimateOnly": true
    }
  },
  "pricing": {
    "status": "INSPECTION_REQUIRED",
    "confidence": "medium",
    "hasEstimate": true,
    "minEgp": 100.0,
    "maxEgp": 250.0,
    "currency": "EGP",
    "serviceKey": "EGP-0001",
    "serviceName": "كشف ومعاينة سباكة",
    "categoryKey": "Plumbing",
    "unit": "زيارة",
    "quantity": 1.0,
    "selectedVariant": "عادي",
    "inspectionRequired": true,
    "sourceRef": "turn351860search7",
    "sourceDateContext": "public web guide / current indexed page; verify before deployment",
    "evidenceClass": "published_range",
    "geographicScope": "Egypt_general_not_city_verified",
    "priceValidity": "indicative_only",
    "recordOrigin": "expanded_scenario_from_public_benchmark",
    "priceType": "labor_only_or_basic_service_estimate",
    "materialsIncluded": false,
    "sparePartsIncluded": false,
    "requiredClarifications": "المنطقة، الكمية/المساحة، الماركة أو المقاس عند اللزوم، حالة العطل، هل توجد خامات أو قطع غيار",
    "scopeNote": "حالة منزلية معتادة ونطاق عمل قياسي",
    "stale": false,
    "dataAgeDays": 1,
    "datasetVersion": "2.0.0",
    "datasetDate": "2026-12-09",
    "missingInputs": [],
    "assumptions": [
      "quantity_defaulted_to_one_unit"
    ],
    "isEstimateOnly": true
  },
  "budget": null,
  "needsServiceChoice": false,
  "serviceOptions": []
}
```

| الحقل | المعنى |
|---|---|
| `status` | `RequestStatus` |
| `missingFields` | `category_id` `service_name` `description` `address` (+`price_estimate`/`pricing_input:*` إن `REQUIRE_PRICE_FOR_READY=true`) |
| `requestReady` | الـ payload جاهز للمراجعة |
| `emitReadyEvent` | `true` مرة واحدة لكل نسخة payload. **تلميح وليس ضمان توصيل** (§7) |
| `idempotencyKey` | `"{conversationId}:v{version}"`؛ يتغير عند أي تعديل يغيّر الـ payload |
| `pricing` | نتيجة PricingEngine الكاملة + المصدر/الثقة/stale |
| `budget` | ميزانية العميل **منفصلة** ولا تؤثر على السعر |
| `needsServiceChoice` / `serviceOptions` | أكثر من مشكلة في رسالة: يختار العميل أولًا |
| `requestSummary` | **شاشة الملخص المنظّمة** (نفسها في Flow 1): `categoryName` `serviceName` `problem` `address` `quantityLabel` `complexityLabel` `minPrice` `maxPrice` `currency` `priceLabel` (مثل "من 400 جنيه إلى 1,200 جنيه") `confidence`/`confidenceLabel` `inspectionRequired` `notes[]` `disclaimer` `actions[]` (`confirm`/`edit` فقط أثناء المراجعة). السعر منها = `requestPayload` = `pricing` (من الـ Dataset) |
| `suggestedReplies` | نصوص قابلة للضغط (شاشة الترحيب/التعديل) |
| `confirmRequested` | `true` فقط بعد ضغط زر التأكيد على طلب جاهز |
| `resumed` | `true` عند استكمال محادثة قديمة عبر `/chat/start` |

أخطاء: `401 INVALID_API_KEY` · `404 CONVERSATION_NOT_FOUND` (action على محادثة غير موجودة) · `403 CONVERSATION_FORBIDDEN` · `409 REQUEST_ALREADY_CONFIRMED` · `422` · `429 RATE_LIMITED` (+`Retry-After`) · `503 CATEGORIES_UNAVAILABLE` · `503 AI_UNAVAILABLE` (Gemini غير متاح أو رد غير صالح مرتين) · `500 INTERNAL_ERROR`. لا تُسرَّب تفاصيل داخلية.

### 5.2 `requestPayload` (العقد)

| الحقل | النوع | ملاحظات |
|---|---|---|
| `serviceName` `categoryId` `title` `address` `description` | string | `categoryId` من الـ Backend فقط (يُتحقق منه) |
| `minPrice` `maxPrice` | number \| null | **EGP** من الـ Dataset فقط؛ `null` عند عدم توفر تقدير |
| `currency` | `"EGP"` | ثابت |
| `quantity` | number \| null | **الكمية المستخدمة فعليًا في الحساب** (قد تكون `1` افتراضيًا للخدمات بالزيارة/الحالة)، وإلا ما قاله العميل، وإلا `null` |
| `complexity` | string \| null | `low` `normal` `medium` `high` `expanded` أو `null` (السيناريو الفعلي في `pricing.selectedVariant`) |
| `pricing` | object | `status` `confidence` `hasEstimate` `serviceKey` `unit` `selectedVariant` `inspectionRequired` `evidenceClass` `sourceRef` `priceType` `materialsIncluded` `sparePartsIncluded` `stale` `datasetVersion` `datasetDate` `isEstimateOnly` |

⚠️ `quantity` و`complexity` و`pricing` **حقول جديدة** بطلب المواصفات. لم نتمكن من فحص مخطط الـ Service Request في الـ Backend: يجب أن **يتجاهل** الحقول غير المعروفة أو يخزّنها صراحةً.

### 5.3 `GET /conversations?userId=…&limit=20`  *(جديد — إضافة مقترحة)*
قائمة محادثات مستخدم واحد، الأحدث نشاطًا أولًا، **بدون payload** (لشاشة "محادثاتي"/استكمال محادثة): `conversationId` `status` `serviceName` `lastMessage` (أول 120 حرفًا) `createdAt` `updatedAt`. `limit` 1–50. (محمي بـ `x-api-key`؛ الـ Backend هو من يحدد `userId`.)

### 5.4 `GET /conversations/{id}?userId=…&limit=50`  (`x-api-key`)
يرجع `status` `version` `serviceData` `missingFields` `requestReady` `idempotencyKey` `requestPayload` `pricing` `budget` `messages`. الـ payload متاح في `READY_FOR_REVIEW` و`CONFIRMED` وغير متاح بعد `SUBMITTED`/`CANCELLED`. أخطاء: `404 CONVERSATION_NOT_FOUND`، `403 CONVERSATION_FORBIDDEN`.

---

## 6. دورة الحياة والـ Callback

```text
NEW → COLLECTING_INFORMATION ⇄ NEEDS_CLARIFICATION → READY_FOR_REVIEW
READY_FOR_REVIEW ─(callback)→ CONFIRMED ─(callback)→ SUBMITTED
أي حالة غير نهائية ─(callback، أو إلغاء في الشات)→ CANCELLED
```

| من | إلى (عبر callback) |
|---|---|
| `NEW` `COLLECTING_INFORMATION` `NEEDS_CLARIFICATION` | `CANCELLED` |
| `READY_FOR_REVIEW` | `CONFIRMED` `CANCELLED` |
| `CONFIRMED` | `SUBMITTED` `CANCELLED` |
| `SUBMITTED` `CANCELLED` | — (نهائيتان) |

* **`READY_FOR_REVIEW → SUBMITTED` مرفوض عمدًا (409)** حتى مع مفتاح صحيح. `CONFIRMED` إلزامية لأنها **تقفل الـ payload** أثناء إنشاء الطلب (رسالة شات في `CONFIRMED` ⇒ `409 REQUEST_ALREADY_CONFIRMED`).
* ⚠️ **تضارب مع المواصفات الأصلية:** الخطوة 16 تذكر `SUBMITTED` فقط. **على الـ Backend إرسال `CONFIRMED` عند تأكيد العميل ثم `SUBMITTED` بعد نجاح الإنشاء.** (إن رفض الفريق ذلك فهو قرار تصميم يحتاج تغييرًا مقصودًا في `ALLOWED_TRANSITIONS` + اختبار `test_direct_ready_to_submitted_is_rejected`.)
* قبل `CONFIRMED` يستطيع العميل تعديل البيانات بالشات ⇒ نسخة جديدة (`v2`…) و`emitReadyEvent=true` من جديد؛ لذلك أرسلوا `idempotencyKey`.
* فشل إنشاء الطلب بعد `CONFIRMED`: أعيدوا المحاولة (الـ payload متاح عبر GET) أو `CANCELLED`. لا رجوع من `CONFIRMED` للمراجعة.

### `POST /conversations/{id}/status`  (`x-backend-callback-key`)

```json
{"status": "CONFIRMED", "userId": "u1", "idempotencyKey": "c1:v1"}
```
`status` ∈ قيم `RequestStatus` السبع (غير ذلك ⇒ 422). `userId` إلزامي ويطابق المالك (وإلا 403 دون تغيير). `idempotencyKey` **اختياري وموصى به بشدة** لـ `CONFIRMED`/`SUBMITTED`.

```json
{
  "conversationId": "c1",
  "status": "CONFIRMED"
}
```

* **Idempotent:** تكرار نفس الحالة ⇒ `200` بلا أثر (آمن لإعادة المحاولة بعد timeout).
* `idempotencyKey` لا يطابق النسخة الحالية ⇒ **409** ولا تتغير الحالة:

```json
{
  "detail": {
    "code": "PAYLOAD_VERSION_MISMATCH",
    "message": "The request changed after this payload version was issued.",
    "currentIdempotencyKey": "c1:v1"
  }
}
```

  الإجراء: اجلبوا `GET /conversations/{id}`، اعرضوا الـ Summary الجديد، ولا تنشئوا الطلب من النسخة القديمة.
* انتقال غير مسموح ⇒ `409 INVALID_STATUS_TRANSITION`. محادثة غير موجودة ⇒ `404` (لم تُنشأ أصلًا، أو انتهت مدة الاحتفاظ `CONVERSATION_RETENTION_DAYS`، أو حُذف ملف قاعدة البيانات).

---

## 7. `request:ready` — التوصيل الموثوق (مسؤولية Main Backend)

Python لا يرسل Socket events، و`emitReadyEvent=true` **لا يثبت** وصول شيء لـ Flutter (قد تضيع الـ HTTP response، أو ينقطع Socket، أو تُعاد الرسالة فتأتي `emitReadyEvent=false`). البروتوكول المطلوب:

1. يحفظ الـ Backend لكل `conversationId` قيمة **`lastAckedReadyKey`** (في قاعدة البيانات).
2. بعد كل رد من `/chat`: إن `requestReady=true` و`idempotencyKey != lastAckedReadyKey` ⇒ أرسل `request:ready` (حتى لو `emitReadyEvent=false`). `emitReadyEvent` يقلّل التكرار فقط.
3. الحدث يحمل `idempotencyKey` + `requestPayload`؛ Flutter يردّ بـ **ack** ويتجاهل المكرر لنفس المفتاح.
4. عند الـ ack حدّث `lastAckedReadyKey`. بدون ack أعد الإرسال (backoff). عند إعادة اتصال Flutter استدعِ `GET /conversations/{id}` وأرسل الحدث إن كان `requestReady=true` ومفتاحه مختلف.
5. عند `409 PAYLOAD_VERSION_MISMATCH` أعد المزامنة بنفس الطريقة.
6. رسائل الشات المكررة (إعادة إرسال بعد timeout) **غير محمية في Python** (لا يوجد `clientMessageId`) وقد تُضاف مرتين للتاريخ؛ لا تعيدوا إرسال رسالة تلقائيًا دون فحص.

(الاختبار `test_ready_event_is_announced_once_but_state_stays_recoverable` يثبت هذا السلوك.)

---

## 8. قواعد التسعير والجاهزية

* **مصدر السعر الوحيد:** `app/data/source/data/pricing_catalog_500_egp.json` عبر `PricingEngine`، نفس المحرك للـ Flow 1 و 2. Gemini يختار **مفتاح خدمة** فقط، لا يستلم أسعارًا في الـ prompt، وأي رد منه يحتوي مبلغًا بالجنيه يُستبدل.
* EGP كما في الـ Dataset (لا ×100). السعر = سعر الوحدة × الكمية.
* **حقيقة البيانات:** 500 صف = 100 خدمة × 5 سيناريوهات (ليست 500 مصدرًا). `evidenceClass`:
  * `published_range` (165): نطاق منشور في دليل أسعار عام — ليس تسعيرة رسمية ولا عرض سعر.
  * `estimated_benchmark` (335): نطاق **تقديري مُولَّد** (`recordOrigin=model_estimated_scenario_needs_provider_validation`)، ثقته `low`.
  * كل الصفوف: `priceValidity=indicative_only`، نطاق `Egypt_general_not_city_verified`، مصنعية فقط (بدون خامات/قطع غيار/ضريبة/تنقل). **لا تُعرض كعروض أسعار**؛ Flutter يعرض `isEstimateOnly` و`inspectionRequired` و`confidence`.
* **Stale:** `PRICING_STALE_AFTER_DAYS` (90) **منفّذ الآن**: العمر من `last_updated` ثم `created_date` (الحالي `2026-12-09`)؛ تاريخ غير معروف = stale. عند stale: `stale=true`، `confidence="low"`، `assumptions` تحوي `pricing_dataset_stale`، وتنبيه عربي في رد المراجعة. **السعر يبقى** (تحذير لا إخفاء). Flutter يعرض تحذيرًا عند `stale=true`.
* **الجاهزية يقررها Python:** `READY_FOR_REVIEW` يتطلب `categoryId` صالحًا (من الـ Backend) + `serviceName` + `address` (ذكره العميل صراحةً) + وصفًا ≥ `MIN_DESCRIPTION_CHARS` (8) حرفًا وكلمتين. Gemini قد يطلب تفصيلًا أكثر لكن **حتى `MAX_DESCRIPTION_CLARIFICATIONS` (2) مرات فقط** ثم يقبل Python الوصف، ولا يستطيع Gemini تجاوز الحد الأدنى. السعر اختياري للجاهزية ما لم `REQUIRE_PRICE_FOR_READY=true`.
* ميزانية العميل لا تدخل في حساب السعر.

---

## 9. أمان وتحقق (ملخص)

ملكية المحادثة (`userId`) في chat/GET/callback ✔ · rate limit لكل مستخدم على `/chat` فقط (20/60s) ✔ · تحقق من الحقول والأطوال ✔ · عزل رسالة العميل داخل tags في الـ prompt ✔ · مقارنة المفاتيح بـ `hmac.compare_digest` ✔.
**غير مغطى:** rate limit على `/pricing/*` · منع تكرار رسالة الشات · TLS/WAF (مسؤولية النشر) · `repr(settings)` يطبع الأسرار إن طُبع (لا يُطبع في الكود الحالي).

## 10. قيود الإنتاج المعروفة

1. **التخزين الدائم (SQLite، الافتراضي `CONVERSATION_STORE=sqlite`):** تُحفظ حالة المحادثة كاملة (البيانات المجمّعة، الحالة، نسخة الـ payload والـ hash ومفتاح الـ emit، والـ transcript حتى `MAX_HISTORY_MESSAGES=200`)، فتستمر المحادثة بعد restart/نشر بنفس `conversationId`، وتبقى مفاتيح الـ idempotency ثابتة (مغطى باختبارات "restart" وبتشغيل uvicorn فعلي). الاحتفاظ `CONVERSATION_RETENTION_DAYS=365` (0 = للأبد). **قيود:** (أ) **process/worker واحد فقط** (القفل `asyncio.Lock` داخل العملية والملف محلي)؛ (ب) يلزم **قرص دائم قابل للكتابة** — لا يصلح على Vercel/Serverless؛ (ج) يلزم **نسخ احتياطي** للملف (`data/conversations.db`)؛ (د) تخزين رسائل العملاء كنص كامل: حدّدوا سياسة خصوصية/احتفاظ. للتوسع لأكثر من worker/سيرفر نفّذوا الواجهة `ConversationStore` (`get/save/lock/list_for_user`) على Postgres/Redis/MongoDB مع قفل موزّع.
2. الـ Dataset غير مُتحقَّق ميدانيًا (`PRICING_DATA_GUIDE.md`).
3. لا تكاملات حقيقية مُختبرة (§1).
