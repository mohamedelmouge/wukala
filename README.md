# وكالة (wukala)

شركة برمجة كاملة بوكلاء AI بيشتغلوا بنظام Scrum: تدخل فكرة العميل، تطلع
منتج متجرب — كل حاجة على موديلات محلية عن طريق أي endpoint متوافق مع OpenAI
(Ollama افتراضيًا).

A software company run by AI agents working as a Scrum team: a client idea
goes in, a tested deliverable comes out, on local models through any
OpenAI-compatible endpoint.

## إيه اللي في الريبو

| المكان | إيه اللي فيه |
|---|---|
| `main` | إعادة البناء على Django — ده الكود الأساسي |
| الوسم `legacy-stdlib` | النسخة القديمة (stdlib) زي ما هي، متجمّدة كمرجع للمقارنة |
| الفرع `django-first` | نفس آخر كوميت في `main` (شغل إعادة البناء بيحصل هنا وبعدين بيتدمج) |

النسختين بيعملوا نفس المراحل ونفس المخرجات العربية ونفس أسماء الملفات.
`wukala_django/PORTING.md` فيه اللي اتنقل واللي لسه، بقائمة قابلة للعد.
عشان تقارن بالنسخة القديمة: `git checkout legacy-stdlib` في نسخة تانية من الريبو.

## تشغيل النسخة الجديدة

```bash
cd wukala_django
python3 -m pip install -r requirements.txt
python3 manage.py migrate              # مرة واحدة
python3 manage.py createsuperuser      # مرة واحدة (حساب الدخول)
python3 manage.py wukala_serve         # الواجهة العربية على http://127.0.0.1:8000/
```

من غير واجهة:

```bash
python3 manage.py wukala run "موقع لحجز مواعيد عيادة أسنان"   # تشغيلة كاملة
python3 manage.py wukala run "..." --provider mock             # بدون موديل حقيقي
python3 manage.py wukala list                                  # كل التشغيلات
python3 manage.py wukala search "المنافسين"                     # بحث في المخرجات
python3 manage.py wukala digest --days 7                       # تقرير ماركداون
python3 manage.py wukala doctor                                # الموديل شغال؟
python3 manage.py parity "تطبيق عادات بسيط"                     # مقارنة بالنسخة القديمة
```

الأوامر اللي بتلمس قاعدة البيانات بتعمل الترحيلات لوحدها لو القاعدة لسه فاضية.

### الاختبارات

```bash
cd wukala_django
python3 run_tests.py        # الشلة كاملة في شريحتين
```

## إيه اللي جوه

```
wukala/            النسخة القديمة (مرجع، متجمّدة عند الوسم legacy-stdlib)
wukala_django/
  wk_core/         الإعدادات، الموديل، الأدوات المشتركة، المزوّدين
  wk_teams/        الأدوار، الفرق لكل ستاك، خرايط القواعد (rules map)
  wk_runs/         المحرك، الموديلات، البوابات (gates)، أوامر الإدارة
  wk_web/          الواجهة والـ API
  config/          إعدادات Django
```

## وضع الأمان

- الكود المولَّد **ما بيتنفذش** افتراضيًا: `run_tests: false` و`test_runner: none`،
  وتشغيله على الجهاز محتاج موافقة صريحة.
- إعدادات المشروع **مش قابلة للتعديل من الويب** — الاستثناء الوحيد هو ويب هوك
  الإشعارات (سوبر يوزر فقط، متحقَّق منه، وكل تغيير بيتسجل بمين غيّره).
- الواجهة على loopback بتفتح من غير تسجيل دخول افتراضيًا؛ أي عنوان تاني بيطلب
  تسجيل دخول إجباري.

## الترخيص

لسه محتاج قرار: مفيش ملف LICENSE في الريبو. الكود المتضمَّن من مشاريع تانية
(Django, sqlparse, asgiref) مرخَّص BSD-3 ومرفق نص ترخيصه في
`wukala/vendor/SOURCES.json` و`wukala/vendor/*/LICENSE`.
