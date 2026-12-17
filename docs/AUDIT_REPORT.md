# تقرير الـ Audit والتسليم — Python AI Service v2.4.0

> مبني على فحص الكود الفعلي في `el_hirfawy_chatbot_v2.zip`. كل بند "تم" تم تنفيذه والتحقق منه باختبارات؛ ما لم يُتحقق منه مذكور صراحةً في §5.

## 1. جدول الـ Audit

| # | المشكلة | الخطورة | الملف | الإجراء | الحالة |
|---|---|---|---|---|---|
| 1 | الـ ZIP يحوي `.env` بـ **3 مفاتيح حقيقية** + `venv/` (10,716 ملفًا، 55MB) + `__pycache__` + `.pytest_cache` | **حرجة** | ZIP | حُذفت من التسليم. ⚠️ **يجب تدوير (rotate) الأسرار الثلاثة** لأنها شُورِكت داخل ZIP | تم (التدوير عليكم) |
| 2 | `POST /pricing/estimate` (قلب Flow 1) بلا أي HTTP test رغم أن العقد يصفه "منفّذ" | عالية | tests | 41 اختبار API جديد (نجاح، category/service/mismatch، كمية، تعقيد، stale، EGP من الـ Dataset) | تم |
| 3 | `PRICING_STALE_AFTER_DAYS` غير مستخدم، و`estimate(today)` يُحذف بـ `del today` | عالية | `config`, `engine`, `catalog` | منفّذ فعليًا: عمر الـ Dataset، `stale`/`dataAgeDays`/`datasetVersion`، خفض الثقة لـ `low`، تحذير للعميل، السعر يبقى | تم |
| 4 | `RequestPayload` بلا `quantity`/`complexity`/pricing metadata | عالية | `models/chat.py`, `chat_service.py` | أُضيفت (+`pricing` provenance)، وتدخل في hash النسخة (تعديل الكمية ⇒ نسخة جديدة) | تم |
| 5 | **Gemini يتحكم جزئيًا في الجاهزية** عبر `description_sufficient` | عالية | `chat_service.py` | Python يملك السياسة: حد أدنى حتمي (8 أحرف/كلمتان)، وGemini يؤجّل بحد أقصى مرتين ثم يقبل Python | تم |
| 6 | Python يرسل `AI_SERVICE_API_KEY` للـ Backend (سر واحد لاتجاهين) بينما README يدّعي `BACKEND_API_KEY` | عالية | `container.py`, `config.py` | `BACKEND_API_KEY` منفصل + fallback مع تحذير + رفض الإقلاع عند تطابق المفاتيح | تم (تأكيد الـ Backend مطلوب) |
| 7 | الـ callback بلا ربط بنسخة الـ payload ⇒ يمكن تأكيد/تسجيل نسخة قديمة بعد تعديل العميل | عالية | `chat.py`, `chat_service.py` | `idempotencyKey` اختياري ⇒ `409 PAYLOAD_VERSION_MISMATCH` + `currentIdempotencyKey` | تم |
| 8 | تضارب: مواصفاتكم (الخطوة 16) `SUBMITTED` فقط، والكود/اختبار قديم يشترط `CONFIRMED` أولًا | متوسطة | lifecycle | **أُبقي** على الصرامة (تقفل الـ payload أثناء الإنشاء) ووُثّق؛ قرار الفريقين مطلوب | موثّق |
| 9 | لا توجد طريقة HTTP لسرد خدمات الكتالوج لـ Flow 1 | متوسطة | `api/pricing.py` | `GET /pricing/services?categoryId=` (بلا أسعار) — **إضافة مقترحة** | تم |
| 10 | `extra=forbid` يرفض تمرير `address`/`description` من نموذج Flow 1 | متوسطة | `models/pricing.py` | يُقبلان اختياريًا (لا يؤثران على السعر) | تم |
| 11 | كتالوج قديم بالقروش + `PRICING_DATA_GUIDE` متناقض + README يذكر ملفات/سلوكًا خاطئًا | متوسطة | docs/data | حُذف الكتالوج القديم، أُعيدت كتابة الدليل، صُحّح README | تم |
| 12 | `/docs` و`/openapi.json` مكشوفة بلا مصادقة | متوسطة | `main.py` | مغلقة افتراضيًا (`ENABLE_API_DOCS`) | تم |
| 13 | تعريف `request:ready` الموثوق (ack/retry/recovery) غائب؛ `emitReadyEvent=false` عند إعادة الرسالة يضيّع الحدث | عالية (تصميم) | contract | بروتوكول موثّق (§7 في العقد) + اختبار يثبت السلوك — **التنفيذ على Main Backend** | موثّق |
| 14 | التخزين In-Memory (يضيع عند restart) — بينما الـ Final Architecture يشترط Persistent Conversation Database | **عالية** | `sqlite_store.py` (جديد) | **SQLite دائم** (الافتراضي) خلف نفس الواجهة، + احتفاظ، + `GET /conversations` للقائمة. **قيود مفتوحة:** worker واحد، قرص دائم، لا يصلح Serverless، لا قفل موزّع | تم جزئيًا |
| 19 | Flow 1 لا يُرجع الـ payload الموحّد (Flow 2 فقط) | متوسطة | `api/pricing.py` | `requestPayload` بنفس الدالة والشكل (عند وجود address+description) + `complexity` موحّد | تم |
| 20 | لا ترحيب تلقائي، لا أزرار تأكيد/تعديل، لا ملخص منظّم موحّد | عالية (تجربة) | `chat_service.py`, `api/chat.py`, `request_summary.py` | `/chat/start`، `action`، `requestSummary` (نفس البناء في Flow 1)، `confirmRequested` (Python لا يؤكد بنفسه) | تم |
| 21 | **الكود كان يرسل `temperature=0.2` لـ Gemini**، وتوثيق Google لموديلات 3.5/3.6 يشترط حذف معاملات العينة ⇒ كان ممكن كل طلب يفشل "المساعد مش متاح" | **عالية** | `gemini.py` | حُذف افتراضيًا + `GEMINI_TEMPERATURE`/`GEMINI_THINKING_LEVEL` اختياريان + سبب فشل Gemini يظهر في اللوج (سطر واحد بدل تراسباك) | تم (لم يُجرَّب على Gemini حقيقي) |
| 22 | اسم الموديل غير مُتحقَّق | متوسطة | `config.py` | `gemini-3.5-flash-lite` **مؤكد** في توثيق Google (مستقر، يوليو 2026)؛ بديل أقوى `gemini-3.8-flash` | تم |
| 23 | لا وسيلة لقياس فهم Gemini للعامية، ولا لتحديث الأسعار بأمان | عالية | `scripts/` | `evaluate_extraction.py` (جمل ملخبطة + 2000 جملة)، `validate_catalog.py`، `build_catalog_from_csv.py` (CSV→JSON مع فحص)، `setup_env.py`، `dev_fake_backend.py`، `chat_cli.py` محسّن | تم |
| 15 | لا rate limit على `/pricing/*`؛ لا حماية من تكرار رسالة الشات؛ `Settings` يحمل الأسرار كـ `str` (يظهر في `repr`) | منخفضة–متوسطة | — | موثّق فقط | مفتوح |
| 16 | `guard_reply` يمنع الأرقام+عملة لكن لا يمنع مبلغًا مكتوبًا بالحروف؛ alias `متوسط→normal` قد يلتبس مع "متوسط التعقيد" | منخفضة | `replies.py`, `extraction.py` | موثّق (لا يؤثر على الأسعار الحقيقية لأنها من الـ Dataset) | مفتوح |
| 17 | `pytest.ini` فيه خيار غير معروف (تحذير) | منخفضة | `pytest.ini` | حُذف | تم |
| 18 | اسم الموديل الافتراضي `gemini-3.5-flash-lite` غير مُتحقَّق منه | متوسطة | `config.py` | سكريبت `check_integrations.py --gemini` | **غير مُتحقَّق** |

## 2. الملفات

**معدّلة (استبدال كامل):** `app/main.py` · `app/api/chat.py` · `app/api/pricing.py` · `app/core/config.py` · `app/core/container.py` · `app/models/chat.py` · `app/models/conversation.py` · `app/models/pricing.py` · `app/services/chat_service.py` · `app/services/replies.py` · `app/services/pricing/catalog.py` · `app/services/pricing/engine.py` · `.env.example` · `pytest.ini` · `README.md` · `docs/INTEGRATION_CONTRACT.md` · `docs/PRICING_DATA_GUIDE.md`

**مضافة:** `docs/START_HERE_AR.md` · `scripts/{evaluate_extraction,validate_catalog,build_catalog_from_csv,setup_env,dev_fake_backend}.py` · `app/data/eval/messy_arabic_utterances.csv` · `tests/test_eval_tools.py` · `app/services/request_summary.py` · `tests/test_chat_experience.py` · `app/services/sqlite_store.py` · `tests/test_persistence_and_unified_payload.py` · `scripts/check_integrations.py` · `docs/AUDIT_REPORT.md` · `docs/HANDOFF_GUIDE.md` · `tests/test_pricing_api.py` · `tests/test_stale_and_catalog_dates.py` · `tests/test_payload_and_lifecycle.py` · `tests/test_config_and_security.py` · `tests/test_gemini_provider.py` · `tests/test_check_integrations_script.py`

**محذوفة:** `.env` · `venv/` · كل `__pycache__/` · `.pytest_cache/` · `app/data/pricing_catalog.json` (قديم، بالقروش، غير مستخدم)

**لم تُمَس:** `app/llm/*` · `app/services/{extraction,prompting,categories_service,conversation_store,rate_limiter}.py` · `app/core/{security,logging}.py` · `app/api/health.py` · `scripts/chat_cli.py` · الـ Dataset · الاختبارات القديمة (كلها تعمل دون تعديل).

## 3. تقرير الاختبارات (تشغيل فعلي، Python 3.12.3، `pytest 9.2.0`)

| المرحلة | النتيجة |
|---|---|
| قبل أي تعديل (الأصل) | **150 passed**, 0 failed, 0 skipped |
| بعد التعديل | **331 passed**, 0 failed, 0 skipped (+ تشغيل فعلي بعمليتين: uvicorn + سيرفر Categories مزيّف — بدون Gemini) |

| الملف | عدد |
|---|---|
| test_conversation_flow | 48 (قديم) |
| test_pricing | 42 (قديم) |
| test_pricing_api | 41 (جديد) |
| test_chat_experience | 22 (جديد) |
| test_persistence_and_unified_payload | 18 (جديد) |
| test_config_and_security | 29 (جديد) |
| test_payload_and_lifecycle | 23 (جديد) |
| test_replies | 21 (قديم) |
| test_api | 18 (قديم) |
| test_stale_and_catalog_dates | 15 (جديد) |
| test_categories_service | 14 (قديم) |
| test_gemini_provider | 15 (جديد) |
| test_eval_tools | 15 (جديد) |
| test_llm_and_store | 7 (قديم) |
| test_check_integrations_script | 3 (جديد) |

**فحص جودة الاختبارات الجديدة (mutation):** كسرتُ الكود عمدًا في 6 أماكن (إلغاء فحص `idempotencyKey`، إلغاء الحد الأدنى للوصف، تعطيل الـ stale، إدخال `stale` في الـ hash، إلغاء فحص انتماء الخدمة، حذف `quantity` من الـ payload) وفشل اختبار واحد على الأقل في كل حالة، ثم أُعيد الكود وعادت الحزمة 100% ناجحة.

### تصنيف الاختبارات (بصراحة)
| النوع | الحالة |
|---|---|
| Unit (engine, catalog, money, models, config, stale, extraction, store, limiter, replies) | ✅ |
| API/Integration **بـ mocks** (FastAPI TestClient + FakeLLM + FakeCategories) | ✅ |
| Gemini provider ضد client **مزيف** (أخطاء/timeouts/retry) | ✅ — لا يثبت سلوك Gemini الحقيقي |
| **Real Gemini** | ❌ لم يُنفّذ (لا مفتاح صالح/شبكة محدودة في بيئتي) |
| **Real Main Backend / Categories API** | ❌ لم يُنفّذ |
| **End-to-End مع Flutter / Socket.IO** | ❌ لم يُنفّذ |

التغطية الموجودة لمتطلباتكم: تسعير يدوي ناجح/خاطئ ✔ · category/service/mismatch ✔ · كمية/تعقيد ✔ · EGP من الـ Dataset فقط (مقارنة بملف الـ JSON الخام) ✔ · استخراج Gemini ورد غير صالح (JSON فاسد/مرتين، إعادة محاولة) ✔ · معلومات ناقصة وتوضيح ✔ · ملكية المحادثة ✔ · أكثر من مشكلة في رسالة ✔ · `READY_FOR_REVIEW` والـ payload ✔ · مصادقة وانتقالات الـ callback ✔ · idempotency وتكرار الأحداث ✔ · خدمات خارجية غير متاحة ✔.

## 4. القرارات التي تحتاج موافقتكم
1. `CONFIRMED` إلزامية قبل `SUBMITTED` (الحالي) أم السماح بـ `READY_FOR_REVIEW → SUBMITTED`؟
2. هل `address`/`description` يجب أن تكونا **إلزاميتين** في `/pricing/estimate`؟ (الحالي: اختياريتان).
3. هل يقبل الـ Backend حقول `quantity`/`complexity`/`pricing` الجديدة في الـ payload؟
4. هل يقبل الـ Backend مفتاحًا مخصصًا لـ Categories API؟ وهل الـ header هو `x-api-key`؟
5. إدخال أو عدم إدخال `NEEDS_INFO` كخطأ 422 في Flow 1 (الحالي: 200).

## 5. العوائق قبل الإنتاج (Blockers)
1. **تدوير الأسرار الثلاثة** (تسرّبت داخل ZIP).
2. **استضافة Python على قرص دائم** (VPS/Docker volume/Render disk) + نسخ احتياطي لـ `data/conversations.db` + worker واحد؛ أو تنفيذ `ConversationStore` على Postgres/Redis/MongoDB إن كانت الاستضافة Serverless أو متعددة الـ workers.
3. تنفيذ **بروتوكول `request:ready`** (ack/retry/recovery) في الـ Backend وFlutter.
4. تشغيل `check_integrations.py` مع بيانات حقيقية: تأكيد schema الـ Categories، **تطابق أسماء التصنيفات مع الكتالوج** (إن اختلفت ستعود كل الأسعار `NO_PRICING_DATA` بصمت)، واسم موديل Gemini.
5. **بيانات أسعار حقيقية**: 335/500 صف تقديري مُولَّد، ولا يوجد تحقق جغرافي/ميداني؛ لا تُقدَّم كعروض أسعار.
6. اختبار End-to-End (Flutter ↔ Backend ↔ Python) بما فيه إعادة المحاولة والتكرار وانقطاع Socket.
7. rate limiting على `/pricing/*` وحماية من تكرار رسائل الشات (اختياري لكنه موصى به).
