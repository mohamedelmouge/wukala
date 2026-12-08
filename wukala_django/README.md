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
