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

كل مراحل النسخة الأصلية موجودة هنا: البحث (بمصادر حية وكانفس بيزنس وقصص
مستخدم وسبرينت)، التصميم (بمناظرة وبتوافق)، البناء (خريطة كود، مراجعة ذاتية،
تجزئة مهام، فريق مطورين أو منافسة لو ظبطت الإعدادات)، المراجعة (تحقق من
الادعاءات وأصوات على الحكم)، QA (بوابة ساكنة، عمق اختبارات، اختبارات علاقات،
فحص أمان)، التسليم (README، ملاءمة المنتج، فحص توثيق، إتاحة)، التقرير (فجوات
معروفة، تحقق من أسماء الملفات)، اقتراحات تعديلات بعد التسليم يوافق عليها
العميل وجولة تعديلات مبنية عليها، وأوامر audit/bench/smoke/doctor/parity.
الحالة سطر بسطر في `PORTING.md`.

## الـ API

كل المسارات دي محتاجة تسجيل دخول. التشغيلات بتتقسّم على صاحبها، والسوبر
يوزر بيشوف الكل. الأخطاء كلها JSON فيه `error` بالعربي.

| المسار | الطريقة | بيعمل إيه |
|---|---|---|
| `/api/runs` | GET | قايمة التشغيلات (`?q=` بحث، `?status=`، `?archived=only`) |
| `/api/runs` | POST | يبدأ تشغيلة: `{"idea": "..."}` → 201 `{"id": ...}` |
| `/api/runs/<id>` | GET | تفاصيل تشغيلة: المراحل، التسليم، التوكنز، الزمن |
| `/api/runs/<id>/log` | GET | سجل النشاط (`00-activity.log`) |
| `/api/runs/<id>/live` | GET | اللي الموديل بيكتبه دلوقتي (`10-live.json`) |
| `/api/runs/<id>/file?p=` | GET | محتوى ملف من مجلد التشغيلة (المسارات برّه المجلد 404) |
| `/api/runs/<id>/diff` | GET | فرق بين محاولتين في البناء |
| `/api/runs/<id>/export` | GET | zip للتشغيلة كلها |
| `/api/runs/<id>/download` | GET | zip للتسليم بس |
| `/api/runs/<id>/cancel` | POST | يوقف عند نهاية المرحلة الحالية |
| `/api/runs/<id>/resume` | POST | يكمّل تشغيلة فشلت (409 لو مش فاشلة أو شغالة) |
| `/api/runs/<id>/delete` | POST | يحذف تشغيلة خلصت بمجلدها (409 لو شغالة) |
| `/api/runs/<id>/note` | POST | ملاحظة على التشغيلة |
| `/api/runs/<id>/pin` | POST | تثبيت في أول القايمة |
| `/api/runs/<id>/archive` | POST | أرشفة (بتختفي من القايمة الافتراضية) |
| `/api/runs/<id>/suggestions` | GET | اقتراحات المراجع وحالة كل واحد |
| `/api/runs/<id>/suggestions/<sid>` | POST | `{"action": "approve"\|"reject"\|"reset"}` |
| `/api/runs/<id>/followup` | POST | جولة جديدة من التعديلات الموافق عليها (409 لو مفيش) |
| `/api/stats` · `/api/digest` · `/api/search?q=` | GET | إحصاءات، ملخص فترة، بحث في المخرجات |
| `/api/health` · `/api/doctor` | GET | سيرفر الموديل والموديلات |
| `/api/config` | GET | الإعدادات كما هي (`pipeline_readonly` مش قابل للتعديل) |
| `/api/config` | POST | الحقل الوحيد القابل للتعديل: `{"notifications": {...}}` (سوبر يوزر) |
| `/api/runs/start` | POST | نفس `/api/runs` POST (اسم تاني لنفس البداية) |
| `/api/queue` · `/api/schedules` | GET/POST | طابور الأفكار والجدولة |
| `/api/queue/<qid>/delete` · `/api/schedules/<sid>/delete` | POST | شيل عنصر من الطابور أو جدولة |
| `/api/ideas` · `/api/clients` | GET/POST | صندوق الأفكار والعملاء |
| `/api/ideas/<idea_id>/delete` · `/api/ideas/<idea_id>/start` | POST | امسح فكرة أو ابدأها |
| `/api/clients/<client_id>/delete` | POST | امسح عميل |
| `/api/onboarding` | GET | قايمة أول تشغيل |

## الإعدادات (`wukala.config.json`)

الملف بيتقري من `--config`، وبعده `WUKALA_CONFIG`، وبعده أول
`wukala.config.json` في مسار المشروع. لو مش موجود، بيشتغل على القيم
الافتراضية. `manage.py wukala init` بيكتب ملف فيه كل المفاتيح بتعليقات.

| المفتاح | الافتراضي | معناه |
|---|---|---|
| `endpoint.base_url` | `http://localhost:11434/v1` | سيرفر Ollama (أو أي حاجة بتتكلم OpenAI-compatible) |
| `endpoint.api_key` | `ollama` | مفتاح السيرفر المحلي (مش سر) |
| `models.default` | `qwen2.5-coder:1.5b` | الموديل اللي كل الأدوار بتستخدمه |
| `models.<name>` | - | أسماء إضافية تستخدمها `roles` |
| `roles.<role>.model` | `default` | موديل الدور (`researcher`, `po`, `scrum_master`, `architect`, `dev`, `reviewer`, `qa`, `devops`, `reporter`) |
| `roles.<role>.fallbacks` | - | موديلات بديلة بالترتيب لو الموديل وقع |
| `fallbacks` | `[]` | نفس الحاجة لكل الأدوار |
| `providers` | `{}` | مزوّدين خارجيين؛ المفتاح باسم متغير بيئة مش مكتوب هنا |
| `notifications.webhook_url` | `""` | POST بتقرير JSON لما التشغيلة تخلص أو تفشل |
| `notifications.webhook_events` | `["done", "failed"]` | إمتى يتبعت |
| `notifications.webhook_timeout` | `5` | ثواني مهلة الويب هوك |

مفاتيح `pipeline` الرقمية:

| المفتاح | الافتراضي | معناه |
|---|---|---|
| `max_retries` | `2` | محاولات إعادة النداء عند فشل الشبكة |
| `max_review_rounds` | `2` | جولات «مطور ← مراجع» قبل ما التشغيلة تفشل (٠–١٠) |
| `validate_retries` | `2` | محاولات تصحيح لما مخرجة مرحلة تطلع ناقصة |
| `request_timeout` | `null` | مهلة النداء بالثواني (null = مفيش سقف) |
| `dev_count` | `1` | عدد المطورين (فريق بيقسّم الملفات) |
| `candidates` | `1` | عدد نسخ البناء المتنافسة (لحد ٨) |
| `verdict_votes` | `3` | أصوات على حكم المراجع (١–٥، فردي) |
| `test_timeout` | `300` | مهلة تشغيل الاختبارات |

مفاتيح `pipeline` اللي بتتشال (كلها `true` افتراضيًا): `design_debate`،
`design_review`، `review_verification`، `run_memory`، `memory_cards`، `base_rules`،
`interface_grounding`، `file_expansion`، `validate_outputs`، `clarify`،
`spec_align`، `metamorphic_tests`، `suggestions`، `known_gaps`، `product_fit`،
`docstring_audit`، `readme_check`، `report_grounding`، `static_gate`،
`test_depth`، `code_map`، `dependency_check`، `task_decomposition`،
`self_refine`، `security_audit`، `security_checklist`، `security_steering`.

مفاتيح الأمان (سيبها زي ما هي إلا لو فاهم النتيجة): `run_tests: false`،
`test_runner: "none"`، `allow_host_execution: false` — تشغيل كود متولّد من
موديل بيتفعّل بإيدك، مش تلقائيًا.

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

## التشغيل على ويندوز (دبل كليك، من غير تيرمنال)

الملف `wukala.bat` في أعلى مجلد المشروع (اللي بيتفك من الـ ZIP). دوس عليه دبل كليك وخلاص:

- أول مرة بس: بيعمل بيئة خاصة جوه المشروع (`.venv`)، بينزّل Django، وبيفتح
  الصفحة لوحده على `http://127.0.0.1:8000/`. محتاج نت شغال أول مرة بس.
- أول مرة بس: بيطبع في الشباك اسم مستخدم `admin` وباسورد مرة واحدة - سجلهم،
  مش هيظهروا تاني (تقدر تغيّر الباسورد من `/accounts/password_change/`).
- بعد كده كل مرة: دبل كليك، والصفحة تفتح. عشان تقفله: اقفل الشباك.
- لو مفيش بايثون على الجهاز، الملف بيفتح صفحة التنزيل ويقولك تعلّم على
  «Add python.exe to PATH» في شاشة التنصيب.

## تغيير الموديلات من غير ملفات

في الواجهة: **الموديلات** (للأدمن). فيه سطر لكل دور (الباحث، المصمم،
المهندس، المطوّر، المراجع...) وجنب كل دور قايمة بالموديلات اللي على جهازك
فعلاً، وزرار «اختبره» بيبعت سؤال صغير للموديل ويقولك رد في كام ثانية.

الحفظ بيكتب بس `models` و`roles` في `wukala.config.json`، وباقي الملف ما
بيتلمسش. مفاتيح التشغيل (`run_tests`، `test_runner`، تشغيل الكود على الجهاز)
مش موجودة في الشاشة دي أبدًا.

## سيرفر محلي تاني (Magnitude وأي حاجة بتتكلم OpenAI)

الوكالة بتكلم أي سيرفر متوافق مع OpenAI، مش Ollama بس. يعني Magnitude أو
LM Studio أو vLLM أو سيرفر llama.cpp نفسه بيشتغلوا من غير أي كود جديد - بس
العنوان بيختلف.

```bash
python3 manage.py wukala init --base-url http://127.0.0.1:PORT
```

`wukala init` بيجرب Ollama الأول (`/api/tags`)، ولو مفيش، بيسأل
`/v1/models` وبياخد أسماء الموديلات من اللي السيرفر بيقولها. لما يلاقي سيرفر
مش Ollama بيكتب `endpoint.backend: "openai"` في الإعدادات، وده مهم: العنوان
المحلي (127.0.0.1) معناه افتراضيًا «حمّل GGUF بنفسك» (الباك-إند المباشر)،
فمن غير المفتاح ده التشغيلة كانت هتدور على ملف موديل محلي ومتوصلش للسيرفر
اللي إنت لسه محددّه.

- أسماء الموديلات هي اللي السيرفر بيطلعها في `/v1/models` بالحرف.
- `wukala_doctor` بيقرا `/api/ps` بتاع Ollama عشان نصيحة الـVRAM/الطبقات على
  الـGPU؛ على سيرفر تاني السطر ده بيقول إنه مقدرش يقراه، والباقي شغال عادي.
- الباك-إند المباشر (`endpoint.backend: "direct"`) لسه موجود ومفيد لو معاك
  ملف GGUF على الجهاز: `n_gpu_layers: -1` بيحط كل الطبقات على الـGPU،
  و`n_ctx: 8192` طول السياق.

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
