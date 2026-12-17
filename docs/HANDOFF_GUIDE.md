# دليل التسليم المختصر

**للتفاصيل:** `INTEGRATION_CONTRACT.md` · **الـ audit والعوائق:** `AUDIT_REPORT.md`

## تشغيل سريع (Python)
```powershell
python -m venv venv; .\venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env        # املأوا 3 أسرار مختلفة (+ BACKEND_API_KEY)
pytest                              # 311 passed (mocks فقط)
python scripts/check_integrations.py   # اختبار حقيقي: Categories + Gemini
uvicorn app.main:app --port 8000    # worker واحد فقط؛ المحادثات في data/conversations.db (قرص دائم + backup)
```

## فريق Main Backend — قائمتكم
1. **Python → Backend:** وفّروا `GET {CATEGORIES_PATH}` يقبل `x-api-key` (يُفضّل مفتاح مخصص = `BACKEND_API_KEY`) ويرجع `{ "success": true, "data": [ { "id"|"_id", "name"... } ] }`. أسماء التصنيفات يجب أن تطابق (إنجليزي أو عربي): Plumbing/سباكة، Electrical/كهرباء، Painting، Carpentry، Plastering، Tiling، AC Repair، Appliances، Cleaning، Gardening — وإلا لا أسعار (`NO_PRICING_DATA`).
2. **Backend → Python:** `x-api-key` لـ `/chat`، `/conversations/{id}`، `/pricing/*`؛ و`x-backend-callback-key` لـ `/status` فقط.
3. مرّروا `userId` الموثّق دائمًا. لا تمرّروا توكن Flutter.
4. **Flow 1:** `GET /pricing/services?categoryId=` ثم `POST /pricing/estimate`. 422/503 = لا Summary. `status=NEEDS_INFO` أو `hasEstimate=false` = لا سعر.
5. **Flow 2:** بعد كل `/chat`: إن `requestReady` و`idempotencyKey` ≠ آخر مفتاح مؤكَّد ⇒ أرسلوا `request:ready` (لا تعتمدوا على `emitReadyEvent` وحده) وخزّنوا الـ ack (§7 في العقد).
6. **عند تأكيد العميل:** callback `CONFIRMED` + `idempotencyKey`. بعد نجاح إنشاء الطلب: `SUBMITTED` + نفس المفتاح. فشل الإنشاء: أعيدوا المحاولة أو `CANCELLED`. `409 PAYLOAD_VERSION_MISMATCH` ⇒ أعيدوا جلب المحادثة وأعيدوا عرض Summary.
7. أنشئوا الـ Service Request من `requestPayload` (EGP). تجاهلوا أو خزّنوا `quantity/complexity/pricing`.
8. شاشة "محادثاتي": `GET /conversations?userId=`؛ استكمال محادثة: `GET /conversations/{id}?userId=` ثم أكملوا `POST /chat` بنفس `conversationId`. `404` = غير موجودة أو انتهت مدة الاحتفاظ.

## شاشة الشات (Flow 2) — خطوة بخطوة
1. فتح الشاشة: `POST /chat/start` ⇒ اعرضوا `reply` (ترحيب تلقائي) و`suggestedReplies` كشرائح.
2. كل رسالة: `POST /chat {message}`؛ حتى `requestSummary != null` ⇒ اعرضوا شاشة الملخص بأزرار `requestSummary.actions`.
3. "تعديل" ⇒ `POST /chat {action:"edit"}` ثم رسالة نصية بالقيمة الجديدة؛ "تأكيد" ⇒ `POST /chat {action:"confirm"}` ثم عند `confirmRequested=true` الـ Backend ينفذ التأكيد.
4. العودة لاحقًا: `GET /conversations?userId=` ثم `POST /chat/start {conversationId}` (استكمال) أو `GET /conversations/{id}` (transcript).

## فريق Flutter — قائمتكم
1. لا تتصلوا بـ Python ولا تحملوا أي مفتاح.
2. Request Summary واحد للـ Flow 1 و 2: `minPrice/maxPrice` (أو `minEgp/maxEgp`) بالجنيه المصري.
3. اعرضوا دائمًا: «تقديري وغير ملزم»، `inspectionRequired`، `confidence` (`low` = تقدير مُولَّد)، وتحذير عند `stale=true`.
4. عند `request:ready`: خزّنوا `idempotencyKey`، ردّوا بـ **ack**، وتجاهلوا المكرر. عند إعادة الاتصال اطلبوا من الـ Backend مزامنة الحالة.
5. إذا كان `pricing.hasEstimate=false` اعرضوا «السعر يُحدَّد بعد المعاينة» بدل رقم.
6. عند `needsServiceChoice=true` اعرضوا `serviceOptions` كخيارات.

## Python — ما لن يفعله
لا يُنشئ طلبات في قاعدة البيانات، لا يرسل Socket events، لا يثق بأي سعر من Gemini، لا يعتمد على Gemini لقرار الجاهزية.
