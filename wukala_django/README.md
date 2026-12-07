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
