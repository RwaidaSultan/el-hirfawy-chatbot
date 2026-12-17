# ابدئي من هنا — تشغيل الشات بوت على VS Code

> الملف: **`el_hirfawy_chatbot_v2.4_final.zip`** (افتحي الفولدر `el_hirfawy_chatbot` جواه في VS Code).

## 1) المفاتيح الأربعة — كل واحد ليه دور

| المفتاح | مين بيستخدمه؟ | منين تجيبيه؟ | لازم تغيّريه؟ |
|---|---|---|---|
| `GEMINI_API_KEY` | Python → Gemini (فهم الكلام) | من Google AI Studio (**جديد**، القديم اتسرّب) | **أيوه** |
| `BACKEND_API_KEY` | **Python → الـ Backend** (جلب الـ Categories) | **الباك إند هو اللي بيديهولك** | ضعيه هنا |
| `AI_SERVICE_API_KEY` | الـ Backend → Python (`/chat` و`/pricing`) | **إنتِ تولّديه** وتديه للباك إند | غيّريه (ولّديه جديد) |
| `BACKEND_CALLBACK_API_KEY` | الـ Backend → Python (تأكيد/تسجيل الطلب فقط) | **إنتِ تولّديه** وتديه للباك إند | غيّريه (ولّديه جديد) |

**تصحيح مهم:** المفتاح اللي الباك إند بعتهولك علشان الـ Categories مكانه **`BACKEND_API_KEY`** مش `AI_SERVICE_API_KEY`. (النسخة القديمة كانت بتخلط بينهم.)
المفتاح الثالث (`BACKEND_CALLBACK_API_KEY`) **مهم**: من غيره الخدمة مش بتشتغل، وهو اللي بيسمح للباك إند يبلّغ Python إن الطلب اتأكد/اتسجّل.
**لو الباك إند أصرّ على مفتاح واحد للاتجاهين:** ضعي مفتاحه في `AI_SERVICE_API_KEY` واتركي `BACKEND_API_KEY` فاضي (بيشتغل بس أقل أمانًا).

## 2) التشغيل (PowerShell داخل VS Code)

```powershell
cd el_hirfawy_chatbot
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

python scripts/setup_env.py          # بيسألك على Gemini key و Backend key، ويولّد الباقي ويكتبلك .env
pytest                               # لازم يطلع: 3xx passed (اختبارات بدون إنترنت)
python scripts/check_integrations.py # اتصال حقيقي: الباك إند (Categories) + Gemini
python scripts/evaluate_extraction.py --report eval.json   # بيقيس فهم Gemini للعامية (~70 جملة)
uvicorn app.main:app --reload --port 8000                  # شغّلي السيرفر
python scripts/chat_cli.py           # جرّبي الشات: ترحيب + كلام + ملخص + /confirm /edit
```

**لو الباك إند لسه مش جاهز:** شغّلي بدله سيرفر وهمي للتجربة المحلية بس:
```powershell
python scripts/dev_fake_backend.py      # terminal منفصل (بورت 9000)
# وفي .env ضعي:  BACKEND_BASE_URL=http://127.0.0.1:9000
```

## 3) إزاي تعرفي إن Gemini شغّال ويفهم العامية؟
شغّلي `scripts/evaluate_extraction.py`. بيطلع لك **دقة اختيار التصنيف** على جمل ملخبطة (أخطاء إملائية، فرانكو، كلام مش مرتب) وجمل من الـ Dataset.
* دقة عالية (≥ ~90% على الجمل الواضحة) ⇒ تمام.
* ضعيفة ⇒ جرّبي في `.env`: `GEMINI_THINKING_LEVEL=low` ثم `medium`، أو `GEMINI_MODEL=gemini-3.8-flash` (أقوى وأغلى)، وأعيدي القياس.
* **أنا ما قدرتش أشغّل Gemini الحقيقي من عندي، فمفيش رقم دقة جاهز. الرقم الحقيقي هيطلع من جهازك.**
* اسم الموديل `gemini-3.5-flash-lite` **صحيح** حسب توثيق Google (ديسمبر 2026). وتم إصلاح مشكلة كانت ممكن تكسر كل الطلبات: الكود كان بيبعت `temperature` وموديلات Gemini 3 مش بتقبلها.

## 4) لو حصلت مشكلة
| العرض | السبب الغالب | الحل |
|---|---|---|
| الشات بيرد "المساعد مش متاح" (`AI_UNAVAILABLE`) | مفتاح Gemini غلط/إنترنت/اسم موديل غلط | شوفي سطر `gemini api error` في الـ Terminal (فيه الكود والسبب) |
| `CATEGORIES_UNAVAILABLE` | الباك إند واقع أو `BACKEND_API_KEY` غلط | شغّلي `check_integrations.py --categories` |
| كل الأسعار "مفيش بيانات تسعير" | أسماء تصنيفات الباك إند مش مطابقة للكتالوج | `check_integrations.py --categories` بيقولك مين مش متطابق |
| الخدمة مش بتقوم وبتقول keys must be different | استخدمتي نفس القيمة لمفتاحين | شغّلي `setup_env.py --force` |

## 5) الـ Dataset (قرار صريح)
* **مش هأألّف أسعار.** الأسعار الحالية (500 صف) سليمة هيكليًا (0 أخطاء في `validate_catalog.py`)، لكن **335 منها تقديرية مولّدة** و165 من نطاقات منشورة. مناسبة **للمشروع والعرض** طالما بتظهر للعميل "تقديرية وغير ملزمة" (وده بيحصل فعلًا).
* **تحسينها بأمان:** افتحي `app/data/source/data/service_pricing_500_egp.csv` في Excel، عدّلي الأسعار (واكتبي المصدر في `source_ref`)، ثم `python scripts/build_catalog_from_csv.py` ⇒ ملف جديد `pricing_catalog_updated.json` بعد فحصه تلقائيًا، وفعّليه بـ `PRICING_CATALOG_PATH` في `.env`. بدون أي تعديل في الكود.
* ملحوظة: خدمة "إصلاح سخان أو تغيير رمان بلي غسالة" فيها شغلتين مختلفتين في صف واحد (نطاقها واسع)؛ الأفضل تقسيمها لخدمتين في الـ CSV.
* لتقديم أسعار "حقيقية": اتصلي بـ 3–5 فنيين لكل خدمة مهمة، سجّلي الأسعار بتاريخها، وضعيها في الـ CSV.

## 6) اللي الـ AI team خلّصه، واللي لسه
**خلّص:** Flow 1 + Flow 2 + الترحيب التلقائي + الملخص + أزرار التأكيد/التعديل + حفظ المحادثات + أدوات القياس والفحص.
**لسه محتاج منك أنتِ (مش كود):** مفاتيح جديدة، تشغيل `check_integrations.py` و`evaluate_extraction.py` بمفاتيحك، وإن الباك إند يربط (`request:ready` + callback `CONFIRMED` ثم `SUBMITTED`).
