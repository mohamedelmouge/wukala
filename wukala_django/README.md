# wukala على Django

نسخة Django من وكالة: نفس المراحل، نفس أسماء الملفات، نفس المخرجات العربية،
والفرق إن كل حاجة بقت تطبيق Django (موديلات، ترحيلات، صلاحيات، لوحة إدارة،
أوامر إدارة، قوالب عربية).

## التشغيل السريع

```bash
cd wukala_django
python3 -m pip install -r requirements.txt
python3 manage.py migrate            # مرة واحدة
python3 manage.py createsuperuser    # مرة واحدة (حساب الدخول)
python3 manage.py wukala_serve       # يفتح الواجهة العربية على http://127.0.0.1:8000/
```

من غير الواجهة:

```bash
python3 manage.py wukala_run "فكرة العميل"     # تشغيلة كاملة في الخلفية
python3 manage.py wukala_runs                  # كل التشغيلات وحالتها
python3 manage.py parity "فكرة العميل"          # يقارن المحرك الجديد بالأصلي
python3 manage.py wukala_audit <مسار التسليم>   # الفحص الأمني
python3 manage.py wukala_bench / wukala_smoke / wukala_doctor
```

الأوامر اللي بتلمس قاعدة البيانات بتعمل الترحيلات لوحدها لو القاعدة فاضية،
فمش لازم تفتكر خطوة `migrate` قبل أول استخدام.

### بايثون المدعوم

بايثون من **3.10 لـ 3.15** — التستات كلها (689) شغالة على 3.14.10 وعلى 3.15.2.
لو نسختك أحدث من 3.15، جرّب الأول:

```bash
python3 -m pip install pytest
python3 run_tests.py
```

لو عدّت يبقى مفيش مشكلة، ولو وقعت ابعتلي الخطأ. و`python3 manage.py wukala_doctor`
بيقولك نسخة بايثون اللي شغالة والمدى المجرب في أول سطر.

## الوضع الحالي

المشروع بيغطي لحد دلوقتي: البحث، الكانفس، قصص المستخدم، السبرينت، التصميم،
البناء (بمراجعة ذاتية وخريطة كود)، المراجعة، QA (البوابة الساكنة، عمق
الاختبارات، فحص الأمان)، التسليم (README، ملاءمة المنتج، فحص التوثيق،
الإتاحة)، التقرير (فجوات معروفة، تحقق من أسماء الملفات)، وأوامر audit/bench/
smoke/doctor. المتبقي مكتوب بالتفصيل في `PORTING.md`.

## مزوّد خارجي (NVIDIA NIM) جنب Ollama

الوضع الافتراضي زي ما هو: كل حاجة على Ollama المحلي. المزوّد الخارجي بيتفعّل
لما تحط موديل دور ببادئة المزوّد، فممكن دور تقيل يبقى على Nemotron والباقي
يفضل محلي.

```bash
export NVIDIA_API_KEY="..."          # على ويندوز: setx NVIDIA_API_KEY "..."
python3 manage.py wukala_provider enable   # موافقتك على إن برومبت الأدوار دي هيتبعت لطرف تالت
python3 manage.py wukala_provider check nvidia
python3 manage.py wukala_provider list
```

وفي `wukala.config.json`:

```json
{
  "models": {
    "default": "qwen3.5:4b",
    "nemotron": "nvidia:nvidia/nemotron-3-ultra-550b-a55b"
  },
  "roles": {"architect": {"model": "nemotron"}},
  "providers": {"nvidia": {"rpm": 40, "timeout": 180}}
}
```

- البادئة `nvidia:` هي اللي تحوّل الدور للمزوّد؛ أي اسم من غير بادئة مزوّد
  معروف بيفضل على Ollama زي ما هو (`qwen3.5:4b` فيه نقطتين برضه، فالبادئة
  بتتحسب بس لو الاسم قبل النقطتين مزوّد متسجل).
- حد الطلبات بيتحسب محليًا (40 طلب/دقيقة افتراضيًا) وبيحترم `Retry-After`؛
  لو الحصة خلصت الخطأ بيقول كده صريح، ولو المفتاح ناقص الخطأ بيسمّي متغير
  البيئة المطلوب.
- لو الموديل فشل والروت عنده موديل احتياطي، التشغيلة بتكمل بالاحتياطي
  وبتكتب في سجل النشاط إن الأساسي فشل (مفيش تبديل صامت).

## البروفايل السريع (smoke --fast)

`wukala_smoke --fast` بيطفي الإضافات اللي بتاكل نداءات زيادة، وكل مفتاح هنا لازم
يبقى مكتوب في الدليل ده وفي `wk_runs/smoke.py` في نفس الوقت:

```json
{
  "pipeline": {
    "design_debate": false,
    "review_verification": false,
    "verdict_votes": 1,
    "self_refine": false,
    "file_expansion": false,
    "task_decomposition": false,
    "memory_cards": false,
    "targeted_verification": false,
    "traceability": false,
    "dependency_check": false,
    "interface_grounding": false,
    "readme_check": false,
    "security_steering": false
  }
}
```

كل مفتاح بيتشال عشان يوفر نداءات موديل: `design_debate` (٥ نداءات معمار →
١)، `review_verification` (CoVe)، `verdict_votes` (٣ أصوات → ١)،
`self_refine` (٢ نداءات مطور)، `file_expansion` (لحد ٦)،
`task_decomposition` (١)، `memory_cards` (١)، `targeted_verification` (١–٢)،
`traceability`، `dependency_check`، `interface_grounding`، `readme_check`،
`security_steering`.
