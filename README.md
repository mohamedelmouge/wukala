# وكالة (wukala)

شركة برمجة كاملة بوكلاء AI بيشتغلوا بنظام Scrum — من فكرة العميل لمنتج متجرب،
كله على مودلات محلية شغالة على جهازك.

A software company run by AI agents working as a Scrum team: a client idea
goes in, a tested deliverable comes out. Runs entirely on local models
through any OpenAI-compatible endpoint (Ollama by default) on your own
machine or another machine on your network.

## الأدوار (The team)

| الوكيل | الدور | بيعمل إيه |
|---|---|---|
| الباحث | Researcher | يفهم الفكرة والمخاطر التقنية |
| مالك المنتج | Product Owner | يكتب الـ user stories ومعايير القبول |
| قائد السبرينت | Scrum Master | يرتب الـ backlog ويحدد هدف السبرينت |
| المعماري | Architect | يصمم أبسط حل تقني |
| المطور | Developer | يكتب الكود ملفات كاملة |
| مراجع الكود | Code Reviewer | يراجع ويطلب تعديلات لو لقى مشاكل |
| مهندس الجودة | QA | يكتب اختبارات ويقرر PASS/FAIL |
| مهندس التشغيل | DevOps | يجهز التسليم والـ README |
| كاتب التقرير | Client Reporter | يكتب تقرير التسليم للعميل بالعربي |

## خط الإنتاج (Pipeline)

```
فكرة العميل → بحث → user stories → خطة سبرينت → تصميم
            → برمجة → مراجعة (لو رفض، يرجع للمطور)
            → اختبار (الاختبارات بتتشغّل فعلاً، ولو فشلت يرجع للمطور) → تسليم
```

كل مرحلة بتحفظ شغلها في مجلد التشغيل `runs/<run_id>/`، والكود والاختبارات
بتتكتب في `runs/<run_id>/deliverable/`. لو حصل أي عطل، كمّل من مكان ما وقفت:

```bash
python3 -m wukala run --resume <run_id>
```

## التشغيل (Setup)

المتطلبات: Python 3.9+ بس. مفيش أي مكتبات خارجية وقت التشغيل.

1. شغّل الموديل على جهازك (مثلاً بـ Ollama):

   ```bash
   ollama pull qwen2.5-coder:1.5b
   ollama serve
   ```

2. لو الموديل على جهاز تاني في الشبكة، عدّل `wukala.config.json`:

   ```json
   "endpoint": { "base_url": "http://192.168.1.50:11434/v1" }
   ```

   أو بمتغير بيئة: `export WUKALA_BASE_URL=http://192.168.1.50:11434/v1`

3. اتأكد إن كل حاجة شغالة:

   ```bash
   python3 -m wukala doctor
   ```

4. ابدأ أول مشروع:

   ```bash
   python3 -m wukala run "تطبيق لتتبع مصاريف البيت"
   ```

### جرّب من غير GPU

في وضع تجريبي بيشتغل على أي جهاز حتى من غير موديل:

```bash
python3 -m wukala run "فكرة" --provider mock
```

## تبديل الموديلات (Swapping models)

كل دور ليه موديل في `wukala.config.json`. جهازك ضعيف دلوقتي؟ شغّل موديل
صغير لكل الأدوار. لما تحسّن الجهاز، غيّر اسم الموديل في مكان واحد:

```json
"models": {
  "planner": "qwen3:32b",
  "coder": "qwen3-coder:30b"
}
```

أو جرّب موديل أكبر لكل الأدوار مرة واحدة من غير ما تلمس الملف:

```bash
WUKALA_MODEL=qwen3-coder:30b python3 -m wukala run "فكرة"
```

## واجهة الويب

```bash
python3 -m wukala serve            # http://localhost:8000
python3 -m wukala serve --provider mock   # تجربة من غير موديل
```

لوحة تحكم كاملة بالعربي (React): تكتب فكرة العميل، تتابع لوحة المراحل التسع
لايف (بتتحدث كل ثانيتين أثناء التشغيل)، تفتح مخرجات كل وكيل، وتتصفح ملفات
التسليم بتظليل كود، وتقرا تقرير العميل - كل ده من المتصفح.

الواجهة مبنية جاهزة ومتخزنة في `wukala/static/`، فمش محتاج Node ولا أي
تثبيت. لو عايز تعدّلها: الكود في `frontend/` (React)، وتحتاج Node مرة واحدة
بس لإعادة البناء: `cd frontend && npm install && npm run build`.

## مطوّرين بالتوازي

في `wukala.config.json` زوّد `"dev_count": 3` مثلاً. قائد فريق بيطلع خطة ملفات
من التصميم، والملفات بتتوزع على المطوّرين وكل واحد بيشتغل في نفس الوقت،
والنتيجة بتتلمّ في تسليم واحد. على جهاز ضعيف خلّيها 1.

## أوامر تانية

```bash
python3 -m wukala list          # كل التشغيلات
python3 -m wukala show <id>     # حالة تشغيل معين
python3 -m wukala roles         # الأدوار والموديلات
python3 -m wukala doctor        # فحص السيرفر والموديلات
```

## الأمان

تشغيل الاختبارات المولّدة = تشغيل كود مولّد. الافتراضي **ممنوع**
(`"test_runner": "none"`) والبايبلاين بتسجّل "SKIPPED" مش "ناجح". التشغيل
الآمن بيكون في كونتينر دوكر من غير شبكة (`"test_runner": "docker"`). التشغيل
على الجهاز مباشرة محتاج موافقتين صريحتين (`run_tests` + `allow_host_execution`)
لأنه بيدي الكود المولّد كل صلاحياتك. تفاصيل في DELIVERY_GUIDE.md.

## الاختبارات (Tests)

```bash
pip install pytest
python3 -m pytest
```

## خريطة الطريق (Roadmap)

- [x] نواة البايبلاين بالأدوار الثمانية
- [x] مراجعة بترجع الشغل للمطور + استئناف بعد الأعطال
- [x] تشغيل اختبارات الـ QA فعلياً وإرجاع الفشل للمطور - مقفول افتراضياً (أمان)، وبيشتغل في كونتينر دوكر معزول
- [x] لوحة تحكم ويب React بالعربي لمتابعة السبرينت لايف (`python3 -m wukala serve`)
- [x] دعم أكتر من مطوّر بالتوازي (`"dev_count"` في الملف)
- [x] تقرير للعميل بالعربي (وكيل "كاتب التقرير" في آخر البايبلاين)
