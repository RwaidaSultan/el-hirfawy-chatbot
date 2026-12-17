# دليل بيانات الأسعار (الـ Dataset الفعّال)

## 1. أي ملف هو الفعّال؟
**الوحيد المستخدم:** `app/data/source/data/pricing_catalog_500_egp.json` (يُضبط عبر `PRICING_CATALOG_PATH`).
الكتالوج القديم `app/data/pricing_catalog.json` (بالقروش وبدون خدمات) **حُذف** مع أي توثيق قديم يخصه. ملفات `app/data/source/**` الأخرى (CSV, README, docs) مرجعية ولا يقرؤها الكود، عدا الـ JSON أعلاه.

| بند | قيمة |
|---|---|
| الإصدار / التاريخ | `2.0.0` / `created_date = 2026-12-09` |
| العملة / الوحدة | EGP / جنيه مصري (لا قروش، لا ×100) |
| الصفوف | 500 = 100 خدمة أساسية × 5 سيناريوهات تعقيد |
| التصنيفات | 10 × 10 خدمات: Plumbing, Electrical, Painting, Carpentry, Plastering, Tiling, AC Repair, Appliances, Cleaning, Gardening |
| الـ `serviceKey` | أول `service_id` للخدمة (مثل `EGP-0001`) — الـ 5 سيناريوهات تحته |

## 2. جودة الأدلة (لا تصفوها بأنها "أسعار سوق موثّقة")
| `evidenceClass` | العدد | المعنى | الثقة في API |
|---|---|---|---|
| `published_range` | 165 | نطاق ظاهر في دليل أسعار عام (مصدر تجاري، ليس تسعيرة رسمية) | `medium` |
| `estimated_benchmark` | 335 | نطاق **مولَّد/مقدَّر** مبني على benchmark (`model_estimated_scenario_needs_provider_validation`) | `low` |

كل الصفوف: `priceValidity=indicative_only` · `geographicScope=Egypt_general_not_city_verified` · `price_type=labor_only_or_basic_service_estimate` (خامات/قطع غيار/ضريبة/تنقل غير مشمولة) · 200 صف `inspection_required=true`.
الـ 5 سيناريوهات ليست 5 مشاهدات مستقلة. المصادر في `app/data/source/data/source_registry.csv`، والمنهجية في `app/data/source/docs/METHODOLOGY_AND_LIMITATIONS.md`.

## 3. كيف يُحسب السعر (`PricingEngine`)
1. الخدمة موجودة + تتبع الـ category القادم من الـ Backend (مطابقة اسم إنجليزي/عربي، fail-closed).
2. السيناريو: من `complexity` (`low→اقتصادي / سهل`، `normal→عادي`، `medium→متوسط التعقيد`، `high→صعب / وصول محدود`، `expanded→موسع / أكثر من بند`)، أو "عادي" عند الغياب (مع assumption). تعقيد صريح غير معروف ⇒ `NEEDS_INFO` (لا fallback).
3. الكمية: إلزامية لوحدات المتر؛ افتراضيًا 1 لباقي الوحدات؛ المقبول `0 < q ≤ 5000`.
4. `min = سعر_الوحدة_الأدنى × الكمية`، `max` كذلك، تقريب `0.01` (ROUND_HALF_UP) بـ `Decimal`.
5. `inspection_required` ⇒ `INSPECTION_REQUIRED` **مع** النطاق.
6. الـ stale (§4).

## 4. الـ Stale
`PRICING_STALE_AFTER_DAYS` (90). العمر = اليوم − (`last_updated` إن وُجد وصحّ، وإلا `created_date`). `age > 90` أو تاريخ غير معروف ⇒ `stale=true` + `confidence=low` + assumption + تنبيه للعميل. الأسعار تبقى. **عند تحديث الأسعار حدّثوا `created_date` أو أضيفوا `last_updated` (YYYY-MM-DD)** وإلا سيصبح كل شيء stale بعد 90 يومًا (وهذا مقصود).

## 5. شروط قبل الاعتماد على الأسعار في الإنتاج (من منهجية الـ Dataset)
اختيار نطاق جغرافي للإطلاق · جمع 3–5 عروض مؤرخة من مزوّدين فعليين لكل خدمة عالية الاستخدام · فصل المصنعية/الخامات/القطع/التنقل/المعاينة · حساب نطاقات (median/percentiles) · مراجعة بشرية · تحديث شهري/ربع سنوي.

## 6. تغيير الكتالوج
أي ملف بديل يجب أن يملك `currency: "EGP"` وقائمة `records` بنفس الحقول (انظر `source/docs/DATA_DICTIONARY.md`)، وإلا يفشل `load_catalog` عند الإقلاع (فشل مبكر مقصود). شغّلوا `pytest` بعد أي تغيير (اختبارات تتحقق من 100 خدمة و10 خدمات لكل تصنيف في بعض الحالات).
