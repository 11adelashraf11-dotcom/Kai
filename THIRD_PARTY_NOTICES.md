# إشعارات الأطراف الثالثة — Kai v6

**آخر تحديث:** 12 ديسمبر 2026

Kai تطبيق سطح مكتب محلي. لا يعيد توزيع معظم المكوّنات المذكورة أدناه؛ بل يستدعيها أو
يتكامل معها عند تثبيتها على جهاز المستخدم. يوضّح هذا الملف الترخيص وشروط الاستخدام
والالتزامات المطلوبة عند نشر Kai تجارياً أو توزيعه مع أي من هذه المكوّنات.

> **ملاحظة قانونية:** هذا الملف توثيق تقني وليس استشارة قانونية. راجع المستشار القانوني
> قبل البيع أو التوزيع التجاري، خصوصاً بخصوص XTTS v2 وEvolution API.

## 1. كود Kai نفسه

كود تطبيق Kai ووثائقه وتصميمه مملوكة لمشروع Kai، © 2026 Kai. لا يمنح هذا المستودع أي
ترخيص مفتوح المصدر لكود Kai إلا إذا أُرفق ترخيص منفصل صريح. جميع الحقوق محفوظة.

مكوّنات Python المضمّنة مع Kai:

| المكوّن | المسار | الترخيص |
| --- | --- | --- |
| `tiny_voca_ar` (قاموس عربي) | `app/tiny_voca_ar/` | Apache License 2.0 |
| `catt_tashkeel` (تشكيل عربي) | `app/catt_tashkeel/` | Apache License 2.0 |

نسخ تراخيص هذين المكوّنين محفوظة داخل مجلديهما.

## 2. Hermes Agent — MIT

- **المشروع:** Hermes Agent، Nous Research — https://github.com/NousResearch/hermes-agent
- **الإصدار المختبر:** 0.23.6 (2026.9.24)
- **الترخيص:** MIT License
- **طريقة التكامل:** يستدعي Kai واجهة Hermes CLI وبروكسي Hermes المحلي عند تثبيتهما
  على جهاز المستخدم. لا يُضمَّن كود Hermes داخل حزمة Kai.
- **الالتزام:** عند توزيع نسخة تتضمّن كود Hermes أو جزءاً منه، يجب إرفاق نص MIT
  وإشعار حقوق النشر التالي:

```
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 3. Evolution API — Apache-2.0 مع شروط إضافية

- **المشروع:** Evolution API — https://github.com/EvolutionAPI/evolution-api
- **الترخيص:** Apache License 2.0 مع شروط إضافية من المنتج.
- **طريقة التكامل:** يتصل Kai بخادم Evolution API ذاتي الاستضافة عبر HTTP. لا يُضمَّن
  كود Evolution داخل Kai ولا يُشغَّل خادمه تلقائياً.
- **الالتزام 1 — إشعار الاستخدام:** عند استخدام Evolution كجزء من Kai، يجب عرض إشعار
  واضح بأن Evolution API مستخدم. هذا الإشعار ظاهر في Kai داخل
  **التواصل ← الخصوصية والتراخيص**، ومذكور أيضاً في هذا الملف.
- **الالتزام 2 — الشعار والحقوق:** لا يجوز إزالة شعار Evolution أو معلومات حقوق النشر
  من واجهة Evolution الأمامية عند استخدامها. Kai لا يستخدم مكوّنات Evolution الأمامية.
- **الالتزام 3 — التوزيع:** عند توزيع كود Evolution مع Kai، يجب إرفاق نسخة كاملة من
  رخصة Apache 2.0 وإشعارات المصدر.
- **التواصل التجاري:** `suporte@evofoundation.com.br`

نص شرط الإشعار من مشروع Evolution:

> If Evolution API is used as part of any project, including closed-source systems
> (e.g., proprietary software), the user is required to display a clear notification
> within the system that Evolution API is being utilized. This notification should be
> visible to system administrators and accessible from the system's documentation or
> settings page.

## 4. XTTS v2 — Coqui Public Model License 1.0.0

- **النموذج:** `coqui/XTTS-v2` على Hugging Face.
- **الترخيص:** Coqui Public Model License 1.0.0 (CPML) — https://coqui.ai/cpml.txt
- **الوضع في Kai:** نموذج اختياري يُنزَّل مرة واحدة إلى جهاز المستخدم عند تثبيت محرك
  الصوت. ليس جزءاً من مستودع Kai ولا يُعاد توزيعه معه.
- **تنبيه تجاري مهم:** CPML يقيّد استخدام النموذج من قِبل الكيانات التجارية أو الربحية
  خارج أغراض الاختبار والتقييم والبحث غير التجاري. الاستخدام التجاري الفعلي
  (بيع منتج يعتمد على XTTS v2 لتوليد الصوت) قد يتطلب ترخيصاً تجارياً من مالك النموذج.
- **بديل متوافق:** يمكن استخدام محرك الأصوات المفتوحة (Piper) والأصوات ذات التراخيص
  المسموحة بدلاً من XTTS، أو الحصول على ترخيص تجاري مناسب قبل النشر التجاري.

## 5. Coqui TTS ومكوّنات PyTorch

| المكوّن | الترخيص | ملاحظات |
| --- | --- | --- |
| coqui-tts | MPL-2.0 | مكتبة تشغيل نموذج XTTS |
| PyTorch / torchaudio | BSD-3-Clause | يعمل داخل بيئة Python معزولة |
| transformers | Apache-2.0 | تبعية للمحرك |
| soundfile | BSD-3-Clause | قراءة وكتابة WAV |
| numpy | BSD-3-Clause | حسابات رقمية |
| mishkal | GPL-2.0-or-later (اختياري) | يُثبَّت اختيارياً للتشكيل العربي؛ راجع الترخيص قبل إعادة التوزيع |

## 6. Vosk ونموذج العربية

| المكوّن | الترخيص | ملاحظات |
| --- | --- | --- |
| Vosk | Apache-2.0 | تعرّف كلام محلي |
| vosk-model-small-ar-0.3 | Apache-2.0 | يُنزَّل مرة واحدة إلى بيانات المستخدم |

## 7. GTK وlibadwaita وCairo

| المكوّن | الترخيص |
| --- | --- |
| GTK 4 | LGPL-2.1-or-later |
| libadwaita | LGPL-2.1-or-later |
| Cairo / Pycairo | LGPL-2.1-or-later / MPL-1.1 |
| Python 3 | PSF License |
| cryptography | Apache-2.0 OR BSD-3-Clause |

هذه المكوّنات تُستخدم كاعتماديات نظام ولا تُعاد توزيعها داخل مستودع Kai.

## 8. أدوات الصوت والنظام

| المكوّن | الترخيص | الاستخدام |
| --- | --- | --- |
| PipeWire (`pw-record`, `pw-cat`) | MIT | التقاط وتشغيل الصوت |
| PulseAudio (`parec`) | LGPL-2.1+ | بديل التقاط الصوت |
| ALSA (`arecord`) | LGPL-2.1+ | بديل التقاط الصوت |
| FFmpeg | LGPL-2.1+ أو GPL حسب البناء | تحويل الصوت |
| espeak-ng / spd-say | GPL-3.0 / LGPL-2.1+ | نطق بديل عند غياب الصوت المستنسخ |
| libnotify | LGPL-2.1+ | إشعارات سطح المكتب |

## 9. الأصوات المفتوحة

كتالوج الأصوات المفتوحة في `app/voicepack.py` لا يدرج إلا أصواتاً بتراخيص مسموحة،
ويعرض ترخيص كل صوت داخل الواجهة:

| الصوت | الترخيص | المصدر |
| --- | --- | --- |
| Tiny Voca Arabic | Apache-2.0 | https://huggingface.co/oddadmix/tiny-voca-arabic |
| Piper en_US ljspeech | ملكية عامة | https://huggingface.co/rhasspy/piper-voices |
| Piper en_US norman | ملكية عامة | https://huggingface.co/rhasspy/piper-voices |
| Piper en_US kristin | ملكية عامة | https://huggingface.co/rhasspy/piper-voices |
| Piper en_GB cori | CC BY 4.0 | https://huggingface.co/rhasspy/piper-voices |

Piper نفسه مشروع MIT — https://github.com/rhasspy/piper. عند استخدام صوت CC BY 4.0
يجب الإبقاء على الإسناد المذكور في بطاقة النموذج.

## 10. خدمات التواصل الاختيارية

Kai لا يتصل بأي خدمة تواصل إلا بعد تفعيلها وضبط بياناتها من المستخدم:

- **WhatsApp:** عبر خادم Evolution API ذاتي الاستضافة. يخضع الاستخدام لشروط WhatsApp
  وMeta. ممنوع الإرسال الجماعي أو غير المطلوب.
- **Telegram Bot API:** يخضع لشروط Telegram. يُستخدم بوت يملكه المستخدم.
- **Mastodon:** واجهة برمجية عامة؛ يخضع الاستخدام لشروط الخادم الذي يختاره المستخدم.
  خوادم Mastodon مبنية على برمجيات AGPL-3.0، لكن Kai لا يضمّن كودها.
- **LM Studio:** برنامج تجاري مجاني الاستخدام الشخصي؛ راجع شروطه.
- **Hermes Proxy / Nous:** الاستخدام يخضع لحساب المستخدم وشروط مزوّد النموذج.
  النماذج المجانية والمدفوعة لها شروط منفصلة.

## 11. إقرار الاستخدام المقبول

Kai يوفّر إرسالاً يدوياً بعد تأكيد صريح، وقائمة سماح إلزامية، وحدّ معدل. المستخدم مسؤول
عن:

- امتلاك حساب التواصل وصلاحية استخدامه.
- الحصول على موافقة المرسل إليهم.
- عدم استخدام Kai للإرسال الجماعي أو الرسائل غير المطلوبة أو الانتحال.
- مراجعة قوانين حماية البيانات المحلية قبل معالجة رسائل الآخرين.

## 12. تحديث هذا الملف

تُحدَّث هذه الإشعارات عند إضافة تكامل جديد أو تغيير طريقة التوزيع. آخر مراجعة:
ديسمبر 2026، مع Kai 6.0.0.
