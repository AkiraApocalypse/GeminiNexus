# GeminiNexus

**[Русский](#русский) · [English](#english)**

AI module for the [Heroku](https://github.com/coddrago/Heroku) Telegram userbot: Gemini, Claude, OpenAI-compatible
APIs and CLI agents (Antigravity, Claude Code, Codex) right in your chats.

---

## Русский

### Что это

GeminiNexus - модуль для юзербота Heroku. Отвечает на ваши вопросы моделями ИИ прямо в Telegram.

- **Много провайдеров.** Gemini API, Anthropic, OpenAI и совместимые (OpenRouter, DeepSeek, Groq, xAI, NVIDIA,
  Perplexity, Qwen, Cohere, Hugging Face, свой сервер через Custom). Подписки через CLI: Antigravity (`agy`),
  Claude Code, Codex, а также OpenCode, GitHub Copilot CLI, Qwen CLI.
- **Медиа.** Фото, альбомы, стикеры (анимированные - раскадровкой), голосовые, видео, PDF, DOCX, ZIP. В Rich-ответах
  модель может прикреплять фото, коллажи, слайдшоу, видео, аудио и файлы (`telegram_rich_attach`, `telegram_rich_send`).
- **Мост в Telegram** (выключен по умолчанию, включается в `.gcfg` → «Настроить за 4 шага»). Модель может искать, читать и отправлять
  сообщения, но только по вашей команде; рискованные действия - после кнопки подтверждения. Если запрос неоднозначен
  или данных мало, модель уточняет кнопками и ждёт ответа.
- **Оркестратор.** Несколько моделей работают вместе: совет, конвейер или делегирование.
- **Память.** История диалогов, скользящее окно, заметки ИИ, база знаний, темы.
  В Rich-ответе, сразу под свёрнутыми блоками памяти и Agent Log, - маленькая кнопка на случай, если авто-окно не
  спасло: «🖱️ Окно 15» (окно включено: тот же вопрос ещё раз с окном на ступень меньше, 25 → 15 → 10 → 5 → 3 пар) или
  «🗜 Сжать память» (окно выключено: старые реплики в одну сводку, то же, что `.gmem compact`).
- **Чат в ЛС бота (бета)** (опция `bot_pm_chat`, по умолчанию выключен, строго только для владельца). Можно писать прямо
  в личку инлайн-бота без `.g`: с Rich-ответами работает живой draft-стриминг с `<tg-thinking>`, метриками токенов и
  кнопкой остановки (`/stop`, `/gstop`; при включении `/stop` добавляется в меню команд бота только для владельца).
- **Живые шаги, размышление и метрики токенов.** Во время работы агента показывается живое окно шагов (инструменты и текущий фрагмент размышления), которое скрывается с началом ответа; в метриках учитывается контекст (`in (+ctx) / out / total`). Выбор моделей и режимов `thinking` (`low`..`max`) - через Rich-пикер `.gcfg model --s`.
- **Как устроен код** - объяснение простыми словами: [docs/](docs/README.md). Изменения по версиям:
  [CHANGELOG.md](CHANGELOG.md).

### Установка

```
.dlm https://raw.githubusercontent.com/AkiraApocalypse/GeminiNexus/main/dist/GeminiNexus.py
```

| Нужно | Зачем |
|---|---|
| Heroku | сам юзербот |
| Python **3.11+** (на 3.10 работает, но Google больше не обновляет под него свои библиотеки) | проверено на 3.10-3.14: Ubuntu 22.04 / 24.04 / 26.04, Debian 12 / 13 |
| `ffmpeg` (желательно) | голосовые, видео, кадры из видео |
| `pip install rlottie-python` (по желанию) | модель видит анимированные стикеры и премиум-эмодзи картинкой |

Python-зависимости Heroku поставит сам при загрузке модуля.

### Первый запуск

1. После установки бот Heroku пришлёт вам в личку короткую инструкцию и проверку памяти сервера.
2. Напишите `.g привет`. Если модель ещё не подключена, появятся кнопки:
   - **бесплатный ключ Gemini** - [aistudio.google.com/apikey](https://aistudio.google.com/apikey) → Create API key → вставить кнопкой;
   - **бесплатный CLI OpenCode** - автоматическая настройка для Linux, UserLAnd (Android), Windows и WSL2: кнопка «Установить OpenCode» в мастере или `.gcfg` → CLI → OpenCode (работает без root, бинарник находится сам);
   - **подписка** - Antigravity / Claude Code / Codex через `.gsubs`.
3. В `.gcfg` есть «🚀 Настроить за 4 шага» (доступ к Telegram, память, часовой пояс, CLI-агенты) и «📖 Инструкция» (включая раздел «🖥 CLI-агенты»).
4. Всё остальное - `.gcfg` → «🛠 Расширенные настройки»: каждая опция с объяснением.

### Основные команды

| Команда | Что делает |
|---|---|
| `.g [текст]` | спросить модель (можно ответом на сообщение или с медиа) |
| `.gask [текст]` | быстрый вопрос без сохранения в память |
| `.gans [текст]` | ответить на вопрос, который задала модель (можно с фото, файлами, голосовым) |
| `.gstop` | остановить то, что выполняется (алиас `.stop`) |
| `.gcfg` | все настройки: провайдер, модель (`.gcfg model --s`), мост, сеть, CLI, вид |
| `.gsubs` | подписки agy / Claude / Codex: вход, несколько аккаунтов, лимиты |
| `.gorch` | оркестратор из нескольких моделей |
| `.gmem` | память и контекст: `show`, `find`, `clear`, `reset`, `del`, `export`, `import`, `on`/`off`, `window`, `compact`, `notes`, `themes`, `kb`, `prompt`, `presets`, `ch` |
| `.ggen` | расширенные команды: `img`, `music`, `3d`, `code`, `research`, `mcp`, `skills`, `skey`, `auto`, `tgp`, `theme`, `proxy`, `auth`, `doctor`, `stat`, `info`, `map` |

### Слабый сервер (мало RAM)

Хостинг убивает юзербот целиком, если ему не хватает памяти. Замеры на тестовом сервере (сверх самого бота):

| Что | Сколько |
|---|---|
| CLI-агент (agy, Claude Code, Codex) | около +400 МБ на запрос |
| видео, отданное CLI-агенту целиком | до +1 ГБ |
| локальное распознавание речи (whisper, если установлен) | до +800 МБ |

Модуль сам определяет память (лимит контейнера, иначе RAM сервера). Если её меньше 2 ГБ, включается режим
**«Лёгкий»**: без локального распознавания речи, видео для CLI - только кадрами и звуком, CLI не запускается при
нехватке памяти (вместо падения бота - сообщение). На тесте пик с видео упал с 1855 до 811 МБ.
Переключить: `.gcfg` → Общие → «Память» (авто / лёгкий / обычный).

На сервере с ~700 МБ лучше API-провайдер (ключ), а не CLI-агент.

### Приватность

- **Ключи и входы.** API-ключи хранятся в базе юзербота. Входы CLI-подписок лежат в файлах самих CLI и в пулах
  аккаунтов модуля в `~/.gemini/…` с правами 600 (см. «Где хранятся данные»). Ключ уходит только своему провайдеру;
  CLI, которому он нужен (OpenCode, agy в режиме ключа), получает его в переменных окружения своего процесса.
- **Что получают провайдеры:** текст запроса, приложенные медиа, включённую историю и окно контекста, заметки ИИ,
  базу знаний, системный промпт и результаты инструментов моста (например, прочитанные сообщения). Автотемы
  отправляют модели фрагменты диалога, векторная память - заголовки и описания тем в Google, OpenAI или OpenRouter
  (смотря какой ключ). CLI-агенты видят файлы своей рабочей папки и папки чата.
- **Сторонние сервисы:** защита страны узнаёт страну выхода через Cloudflare (`/cdn-cgi/trace`) и api.country.is;
  локальная модель эмбеддингов скачивается с Hugging Face, xray - с GitHub (только когда вы это включаете).
- Мост в Telegram работает только из ваших команд. Для Custom-провайдера (чужой сервер) мост выключен по умолчанию.
- **Файлы с сервера** - только после кнопки подтверждения, даже в YOLO; в форме видно, что, куда и чем грозит.
- **eval моста выключен по умолчанию** (`.gcfg` → «eval в мосте»; доступен и автономный режим Heroku Eval без полного моста в настройках CLI). Включённый - **в отдельном
  процессе**, читает сразу, а первое изменение в Telegram (отправить, изменить, удалить, нажать кнопку, открыть ссылку)
  идёт по кнопке с кодом; без Landlock в ядре кнопка до запуска, как раньше. Исключение - YOLO (у agy он включён по
  умолчанию): до 5 простых изменений за запуск идут без карточки (обычное сообщение или ответ в любой открытый чат,
  правка, реакция, «прочитано»). В нём нет сессии Telegram, ключей и объектов бота; ядро Linux (Landlock) не пускает его в папку Heroku,
  `~/.ssh` и входы CLI, запрещает сеть и сигналы боту; shell и нативный код закрыты. Telegram он использует через бота,
  а бот отказывает во входе и настройках безопасности аккаунта, платежах (звёзды, подарки, TON-кошелёк), входе в
  мини-приложения, токенах ваших ботов, чтении кодов входа (777000), отложенных
  командах (`.e` в отложенном сообщении) и в отправке собственных ключей бота. **Секреты** - сессию Telegram,
  `database.db`, `config-*.json`, ключи, входы CLI - мост не отправляет никогда. Это проверяется и по виду строки:
  всё, что по известному префиксу похоже на ключ или сессию (`AIza`, `sk-`, `gsk_`, `hf_`, `nvapi-`, `ghp_`, токен
  бота, строка сессии, приватный ключ), не уходит ни через мост, ни через eval, ни в адрес или запрос в сети, даже
  если ключ пришёл из чужого сообщения или код собрал его по кусочкам. Смотрится и содержимое отправляемых
  файлов, и аргументы своих инструментов, и пересылаемые сообщения, и текст уже без разметки и %-кодов. Каждой модели в системный промпт добавлена
  неотключаемая директива про ключи и сессию.
- **Скрипты в мосте (урезанный eval)** включены по умолчанию (`.gcfg` → «Скрипты в мосте»): модель пишет короткий
  скрипт без импортов, файлов и сети, а каждое его обращение к Telegram - обычное действие моста с теми же проверками
  и кнопками.
- **Критичные действия - всегда по кнопке, даже в YOLO:** права админа, юзернеймы, приватность, срок самоудаления
  аккаунта, удаление чатов и истории, выход из чата; всё, что адресовано @BotFather и крипто-кошелькам. Своего
  инлайн-бота Heroku (его кнопки - твои подтверждения, настройки и терминал) модель не трогает вообще, eval тоже.
  Отложенное сообщение, которое ядро выполнило бы как команду (в том числе в русской раскладке: «юу» = «.e»),
  мост и eval не отправят.
- **Ключи бота** скрыты во всём, что модель читает через мост (в том числе в CLI), и не уходят ни в одном сообщении,
  пересылке или копии. Файлы сессии, конфига и бэкапов Heroku мост не пересылает и не скачивает. Служебный канал
  Heroku `heroku-userbot` (бэкапы базы, логи) для модели закрыт целиком, даже на чтение.
- **Навыки**, которые предлагает модель, сохраняются только по кнопке: навык попадает в подсказки всех будущих
  запросов, поэтому в форме виден весь его текст.
- **Сеть** (`.gcfg` → 🌐 Сеть): свой прокси или VPN (`http://`, `socks5://` или ссылка `vless://` - модуль сам
  запустит xray), маршруты agy / API / аккаунтов, управление Antigravity Unlocker (патч agy, прокси разработчика - по умолчанию выключен, ввод ключа группы
  `agk1.…`; анлокер, установленный раньше модуля, тоже находится).
  Claude, Codex, Copilot и API Anthropic/OpenAI никогда не идут через меняющиеся выходы анлокера - только напрямую
  или через ваш статичный прокси. **Защита страны:** если выход в интернет сейчас из РФ (или другой страны из
  списка), запрос к ним не отправляется - за такой IP банят аккаунт. Держите IP статичным: частая смена - риск.
  Если заданный прокси не подходит, запрос не отправляется напрямую, а завершается ошибкой. `https://`-прокси не
  поддерживаются (ссылка подписки или адрес панели - это не прокси); Gemini API не работает через `socks5://` -
  для него нужен `http://` или `vless://`.
- **Звёзды, подарки, TON** модели не тратят никогда, даже в YOLO: платные реакции в мосте выключены, апгрейд
  подарка - только бесплатный (если его уже оплатил отправитель), eval такие запросы не пропускает.
- **Изоляция CLI.** Claude Code, Codex, OpenCode: ядро Linux (Landlock, нужно Linux 5.13+) не пускает их в папки
  Heroku (сессия, ключи, база), `~/.ssh` и ваши входы git и GitHub (`gh` открыт только Copilot), даже в «Полном
  доступе». Остальной сервер им доступен как root - это защита от случайностей и простых атак, а не песочница. **agy** (его собственная песочница несовместима с
  Landlock) работает в полной песочнице на пространствах имён Linux (нужны root и `unshare`): не видит `/root`,
  кроме своих файлов, логины других CLI и системные секреты; система для него только для чтения; монтирования
  «заперты», изнутри их не снять. Подключения agy - только на порты 443/80/53 (и порт вашего прокси), но это
  ограничение работает лишь на ядре **Linux 6.7+** (Landlock ABI 4); на более старом ядре сеть agy не ограничена -
  это видно на его странице в `.gcfg`. Если песочница на сервере недоступна, agy работает без неё (тоже видно в
  `.gcfg`); если доступна, но не собирается безопасно, запуск отменяется. Цена - agy в песочнице не администрирует
  сервер; для этого выключите «🔒 Изоляция» на его странице в `.gcfg`. Если какой-то CLI не запускается - тоже
  выключите изоляцию.
- **Несколько юзерботов на одном сервере** (основной + твинк): у каждого свой мост и свои папки чатов; агент одного
  бота не может действовать в аккаунте другого. **Одна установка - один аккаунт:** если в одной установке Heroku
  несколько аккаунтов Telegram, история диалогов модуля у них пока общая - ставьте отдельную установку на аккаунт.
- **Расшифровка речи через Gemini API** (для моделей, которые не слышат звук: Claude Code, Codex, OpenAI…) отправляет
  звук в Google. Выключена по умолчанию: `.gcfg` → Общие → «Речь через Gemini API».

### Где хранятся данные

| Что | Где |
|---|---|
| настройки, API-ключи, заметки, база знаний | база юзербота Heroku |
| история диалогов, темы | `<папка Heroku>/gemini_history.db`, `gemini_themes.db` |
| навыки, свои MCP-инструменты, MCP-сервер моста | `<папка Heroku>/AI_SKILLS.md`, `custom_mcp_tools/`, `tg_mcp_server.py`, `telegram_mcp_tools.json`; для agy - `~/.gemini/config/mcp_config.json` |
| входы и аккаунты CLI-подписок | `~/.gemini/antigravity-cli`, `~/.gemini/antigravity-pool`, `~/.gemini/cli-subs-pool`, `~/.claude`, `~/.codex` |
| рабочие папки CLI и файлы из чатов | `~/.gemini/gnx-workspace`, `/tmp/gnx-chats-*` (временные) |
| xray и его настройки (в них ваша ссылка `vless://`) | `~/.gemini/gnx-net` |
| локальная модель эмбеддингов | `~/.cache/gemininexus` |

Выгрузка модуля (`.ulm`) эти данные не удаляет. Чтобы убрать всё: выгрузите модуль и удалите файлы и папки из
таблицы. Входы в `~/.gemini/antigravity-cli`, `~/.claude`, `~/.codex` - это данные самих CLI: удалив их, вы выйдете
из аккаунтов. Настройки и ключи останутся в базе юзербота - сбросьте их в `.cfg`.

### Риски

Подписки через CLI, сторонний Antigravity Unlocker и обход региональных ограничений могут нарушать условия сервисов
(Google, Anthropic, OpenAI) и привести к ограничению или блокировке аккаунта; юзерботы могут противоречить правилам
Telegram. Статичный IP и защита страны снижают риск, но не гарантируют, что блокировки не будет. Используйте на свой
риск.

### Если что-то не работает

1. `.ggen doctor` - проверка окружения, ключей и CLI.
2. Провайдер и модель - `.gcfg`; вход CLI - `.gsubs`; маршрут сети - `.gcfg` → 🌐 Сеть.
3. Ошибки модуля - в `.logs` Heroku.
4. Сообщить об ошибке - в Issues этого репозитория: версии Heroku и Python, ОС, команда и текст ошибки из `.logs`.
   **Не прикладывайте** ключи, файлы сессии, `config-*.json`, `database.db` и личную переписку - проверьте лог перед
   отправкой.

### WSL (Windows)

> Не проверено вживую - отзывы приветствуются.

По коду препятствий нет, но учтите:
- нужен **WSL2**, не WSL1;
- ставьте Heroku в домашнюю папку Linux (`~`), **не** в `/mnt/c/…` - там медленно и не работают права на файлы с ключами;
- если закрыть окно терминала, WSL может выключиться вместе с ботом (`vmIdleTimeout=-1` в `.wslconfig` или systemd);
- подписки CLI (agy, Claude Code, Codex) нужно войти **внутри WSL** - вход в Windows-версии модуль не видит.

### Исходники и сборка

Код лежит в `src/`: основной файл `src/GeminiNexus.py` и части в `src/gnx/` по областям
([что где](docs/README.md)). Файл для установки собирается из них одной командой:

```
python3 build_single.py
```

Получается `dist/GeminiNexus.py` - тот самый файл, что лежит в репозитории, так что можно проверить: в нём то же,
что и в исходниках. Через `.dlm` и `.lm` ставьте только его: файлы из `src/` по отдельности не запускаются.
Рабочие комментарии разработки в публичные исходники не входят.

Правки присылайте в `src/` (Issues или Pull Request); `dist/` пересобирается из них.

### Авторы

- **SenkoSan** ([@SenkoGuardianModules](https://t.me/SenkoGuardianModules)) - исходный модуль
- **AkiraApocalypse** ([@StarProject_01](https://t.me/StarProject_01)) - архитектура, новые возможности

Новая версия сделана вместе с командой ИИ:

- **Claude Code** - Claude Opus 5.5, Claude Sonnet 5.5
- **Codex** - GPT Astra 6, GPT-6.1 Sol
- **Antigravity** - Gemini 4 Hydrogen, Gemini 4 Neon

Лицензия: [MIT](LICENSE).

---

## English

### What it is

GeminiNexus is a module for the Heroku userbot. It answers your questions with AI models right in Telegram.

- **Many providers.** Gemini API, Anthropic, OpenAI and compatible APIs (OpenRouter, DeepSeek, Groq, xAI, NVIDIA,
  Perplexity, Qwen, Cohere, Hugging Face, your own server via Custom). Subscriptions through CLI agents: Antigravity
  (`agy`), Claude Code, Codex, plus OpenCode, GitHub Copilot CLI, Qwen CLI.
- **Media.** Photos, albums, stickers (animated ones as a 3-frame strip), voice, video, PDF, DOCX, ZIP. In Rich answers
  the model can attach photos, collages, slideshows, video, audio and files (`telegram_rich_attach`, `telegram_rich_send`).
- **Telegram bridge** (off by default, enable it in `.gcfg` → «Настроить за 4 шага»). The model can search, read and send messages - only
  from your own commands; risky actions need a confirmation button. When a request is ambiguous or gives too little to go on,
  the model asks you with buttons and waits.
- **Orchestrator.** Several models work together: council, pipeline or delegation.
- **Memory.** Chat history, sliding window, AI notes, knowledge base, topics.
  A small button sits in a rich answer right under the folded memory and Agent Log blocks, for when the auto-window did
  not save the day: "🖱️ Окно 15" (window on: the same question again with the window one step smaller, 25 → 15 → 10 →
  5 → 3 pairs) or "🗜 Сжать память" (window off: the old turns become one summary, the same as `.gmem compact`).
- **Live steps, thinking and token metrics.** While an agent works, a live steps window shows active tool calls and the latest thought, hiding once the answer starts; token metrics account for context (`in (+ctx) / out / total`). `.gcfg model --s` opens an interactive Rich picker for models and `thinking` levels (`low`..`max`).
- **Bot DM chat (beta)** (`bot_pm_chat`, off by default, strictly owner-only). Message your inline bot directly without `.g`:
  with Rich answers it uses live draft streaming with `<tg-thinking>`, token metrics and a Stop button (`/stop`, `/gstop`; when enabled, `/stop` is registered in the bot command menu for the owner only).

> The interface is in Russian.

### Install

```
.dlm https://raw.githubusercontent.com/AkiraApocalypse/GeminiNexus/main/dist/GeminiNexus.py
```

| Requirement | Why |
|---|---|
| Heroku | the userbot itself |
| Python **3.11+** (3.10 works, but Google no longer updates its libraries for it) | tested on 3.10-3.14: Ubuntu 22.04 / 24.04 / 26.04, Debian 12 / 13 |
| `ffmpeg` (recommended) | voice, video, video frames |
| `pip install rlottie-python` (optional) | the model sees animated stickers and premium emoji as pictures |

Heroku installs the Python dependencies when the module loads.

### First start

1. After installing, the Heroku bot sends you a short guide and a server memory check in DM.
2. Send `.g hi`. If no model is connected yet, you get buttons:
   - **free Gemini key** - [aistudio.google.com/apikey](https://aistudio.google.com/apikey) → Create API key → paste it;
   - **free OpenCode CLI** - automatic setup for Linux, UserLAnd (Android), Windows and WSL2: «Установить OpenCode» button in the wizard or `.gcfg` → CLI → OpenCode (works without root, binary is discovered automatically);
   - **subscription** - Antigravity / Claude Code / Codex via `.gsubs`.
3. `.gcfg` has a four-step setup (Telegram access, memory, time zone, CLI agents) and a built-in guide (in Russian, including the CLI agents page).
4. Everything else: `.gcfg` → «Расширенные настройки», each option with an explanation.

### Main commands

| Command | What it does |
|---|---|
| `.g [text]` | ask the model (also as a reply or with media) |
| `.gask [text]` | quick question, not saved to memory |
| `.gans [text]` | answer a question the model asked (text, photos, files, voice) |
| `.gstop` | stop what is running (alias `.stop`) |
| `.gcfg` | all settings: provider, model (`.gcfg model --s`), bridge, network, CLI, look |
| `.gsubs` | agy / Claude / Codex subscriptions: login, several accounts, limits |
| `.gorch` | multi-model orchestrator |
| `.gmem` | memory and context: `show`, `find`, `clear`, `reset`, `del`, `export`, `import`, `on`/`off`, `window`, `compact`, `notes`, `themes`, `kb`, `prompt`, `presets`, `ch` |
| `.ggen` | extended commands: `img`, `music`, `3d`, `code`, `research`, `mcp`, `skills`, `skey`, `auto`, `tgp`, `theme`, `proxy`, `auth`, `doctor`, `stat`, `info`, `map` |

### Low-RAM servers

The host kills the whole userbot when it runs out of memory. Measured on a test server (on top of the bot itself):

| What | How much |
|---|---|
| CLI agent (agy, Claude Code, Codex) | about +400 MB per request |
| a whole video handed to a CLI agent | up to +1 GB |
| local speech recognition (whisper, if installed) | up to +800 MB |

The module detects available memory (container limit, otherwise system RAM). Below 2 GB it switches to the **light**
mode: no local speech recognition, videos reach CLI agents as frames + sound only, and a CLI run is refused (with a
message instead of a crash) when memory is short. On the test, the peak with a video dropped from 1855 to 811 MB.
Switch it in `.gcfg` → Общие → «Память» (auto / light / normal).

On a ~700 MB server prefer an API provider (key) over a CLI agent.

### Privacy

- **Keys and logins.** API keys are stored in the userbot's database. CLI subscription logins live in the CLIs' own
  files and in the module's account pools under `~/.gemini/…` with mode 600 (see "Where data is stored"). A key goes
  only to its own provider; a CLI that needs it (OpenCode, agy in key mode) gets it in its process environment.
- **What providers receive:** the request text, attached media, the enabled history and context window, AI notes, the
  knowledge base, the system prompt and the bridge tools' results (for example, messages the model read). Auto-topics
  send dialog fragments to the model; vector memory sends topic titles and descriptions to Google, OpenAI or
  OpenRouter (whichever key you have). CLI agents see the files of their working folder and of the chat folder.
- **Third-party services:** the region guard checks the egress country through Cloudflare (`/cdn-cgi/trace`) and
  api.country.is; the local embedding model is downloaded from Hugging Face and xray from GitHub (only when you turn
  them on).
- The Telegram bridge works only from your own commands. For the Custom provider (someone else's server) it is off
  by default.
- **Server files** - only after a confirmation button, even with YOLO; the form shows what, where and the risk.
- **The bridge's eval is off by default** (`.gcfg` → «eval в мосте»; a standalone Heroku Eval mode without the full bridge is also available in CLI settings). When on - **in a
  separate process**: it reads at once, and the first change in Telegram (send, edit, delete, press a button, open a
  link) asks with a button that shows the code; without Landlock in the kernel the button comes before the run, as
  before. The exception is YOLO (on by default for agy): up to 5 simple changes per run need no card (a plain message
  or reply to any open chat, an edit, a reaction, "mark as read"). It has no Telegram session, keys or bot objects; the Linux kernel (Landlock) keeps it out of the
  Heroku folder, `~/.ssh` and CLI logins and forbids network and signals to the bot; shell and native code are closed.
  It reaches Telegram through the bot, which refuses logins and account-security settings, payments (Stars, gifts,
  the TON wallet), mini-app logins, your bots' tokens, reading login
  codes (777000), scheduled commands (`.e` in a scheduled message) and sending the bot's own keys. **Secrets** - the
  Telegram session, `database.db`, `config-*.json`, keys, CLI logins - are never sent by the bridge. This is also
  checked by the shape of a string: anything that looks like a key or a session by a known prefix (`AIza`, `sk-`,
  `gsk_`, `hf_`, `nvapi-`, `ghp_`, a bot token, a session string, a private key) leaves neither through the bridge
  nor through eval, nor inside an address or a query on the web, even if the key came from someone else's message or
  the code built it from pieces. The contents of files being sent, the arguments of custom tools, forwarded messages
  and the text with markup and %-escapes undone are checked as well. Every model gets a fixed directive about keys and the session in its system prompt.
- **Bridge scripts (a cut-down eval)** are on by default (`.gcfg` → «Скрипты в мосте»): the model writes a short script
  with no imports, files or network, and every Telegram call in it is an ordinary bridge action with the same checks
  and buttons.
- **Critical actions always need the button, even with YOLO:** admin rights, usernames, privacy, the account's
  self-destruct period, deleting chats and history, leaving a chat; anything addressed to @BotFather or crypto
  wallets. The model never touches your Heroku inline bot (its buttons are your confirmations, settings and
  terminal), eval neither. A scheduled message the core would run as a command (also typed in the other keyboard
  layout: «юу» = «.e») is never sent by the bridge or eval.
- **The bot's keys** are hidden in everything the model reads through the bridge (CLIs included) and never leave in
  a message, forward or copy. Session, config and Heroku backup files are never forwarded or downloaded by the
  bridge. Heroku's service channel `heroku-userbot` (database backups, logs) is closed to the model entirely, even
  for reading.
- **Skills** proposed by the model are saved only after the button: a skill goes into every future prompt, so the
  form shows its whole text.
- **Network** (`.gcfg` → 🌐 Сеть): your own proxy or VPN (`http://`, `socks5://` or a `vless://` link - the module
  runs xray itself), routes for agy / API / accounts, Antigravity Unlocker controls (agy patch, developer proxy - off by default, entering the `agk1.…` group key; an
  unlocker installed before the module is detected too).
  Claude, Codex, Copilot and the Anthropic/OpenAI APIs never go through the unlocker's changing exits - only direct
  or through your static proxy. **Region guard:** if the egress is in Russia (or another listed country), requests
  to them are not sent - such an IP gets the account banned. Keep the IP static: frequent changes are a risk.
  If the configured proxy can't be used, the request fails instead of going direct. `https://` proxies are not
  supported (a subscription link or a panel address is not a proxy); the Gemini API doesn't work over `socks5://` -
  use `http://` or `vless://` for it.
- **Stars, gifts, TON** are never spent by a model, even with YOLO: paid reactions are off in the bridge, a gift
  upgrade is done only when it is free (already paid by the sender), and eval refuses such requests.
- **CLI isolation.** Claude Code, Codex, OpenCode: the Linux kernel (Landlock, Linux 5.13+) keeps them out of the
  Heroku folders (session, keys, database), `~/.ssh` and your git and GitHub logins (`gh` stays open to Copilot only),
  even in full-access mode. The rest of the server is open to
  them as root - this guards against accidents and simple attacks, it is not a sandbox. **agy** (its own sandbox is
  incompatible with Landlock) runs in a full Linux-namespace sandbox (needs root and `unshare`): it can't see `/root`
  except its own files, other CLIs' logins or system secrets; the system is read-only for it; the mounts are locked
  and can't be undone from inside. agy may connect only to ports 443/80/53 (and your proxy's port), but that limit
  works only on **Linux 6.7+** (Landlock ABI 4); on older kernels agy's network is not limited - its `.gcfg` page
  shows this. If the sandbox is not available on the server, agy runs without it (also shown in `.gcfg`); if it is
  available but can't be set up safely, the run is cancelled. The price: agy in the sandbox doesn't administer the
  server - turn off «🔒 Изоляция» on its `.gcfg` page for that. If a CLI fails to start, turn isolation off too.
- **Several userbots on one server** (main + twin): each has its own bridge and its own chat folders; one bot's agent
  can't act in the other account. **One install - one account:** if one Heroku install runs several Telegram
  accounts, they share the module's chat history for now - use a separate install per account.
- **Speech transcription via Gemini API** (for models that can't hear audio: Claude Code, Codex, OpenAI…) sends the
  audio to Google. Off by default: `.gcfg` → Общие → «Речь через Gemini API».

### Where data is stored

| What | Where |
|---|---|
| settings, API keys, notes, knowledge base | the Heroku userbot database |
| chat history, topics | `<Heroku folder>/gemini_history.db`, `gemini_themes.db` |
| skills, custom MCP tools, the bridge MCP server | `<Heroku folder>/AI_SKILLS.md`, `custom_mcp_tools/`, `tg_mcp_server.py`, `telegram_mcp_tools.json`; for agy - `~/.gemini/config/mcp_config.json` |
| CLI subscription logins and accounts | `~/.gemini/antigravity-cli`, `~/.gemini/antigravity-pool`, `~/.gemini/cli-subs-pool`, `~/.claude`, `~/.codex` |
| CLI working folders, files from chats | `~/.gemini/gnx-workspace`, `/tmp/gnx-chats-*` (temporary) |
| xray and its settings (they contain your `vless://` link) | `~/.gemini/gnx-net` |
| local embedding model | `~/.cache/gemininexus` |

Unloading the module (`.ulm`) doesn't delete this data. To remove everything: unload the module and delete the files
and folders above. The logins in `~/.gemini/antigravity-cli`, `~/.claude` and `~/.codex` belong to the CLIs
themselves - deleting them logs you out. Settings and keys stay in the userbot database - reset them in `.cfg`.

### Risks

CLI subscriptions, the third-party Antigravity Unlocker and getting around regional restrictions may break the terms
of the services (Google, Anthropic, OpenAI) and get an account limited or banned; userbots may go against Telegram's
rules. A static IP and the region guard lower the risk but don't guarantee there will be no ban. Use at your own
risk.

### Troubleshooting

1. `.ggen doctor` - checks the environment, keys and CLIs.
2. Provider and model - `.gcfg`; CLI login - `.gsubs`; network route - `.gcfg` → 🌐 Сеть.
3. Module errors - Heroku's `.logs`.
4. Report a bug - in this repository's Issues: Heroku and Python versions, OS, the command and the error text from
   `.logs`. **Don't attach** keys, session files, `config-*.json`, `database.db` or private chats - check the log
   before sending.

### WSL (Windows)

> Not tested live - feedback welcome.

Nothing in the code blocks it, but:
- use **WSL2**, not WSL1;
- install Heroku in your Linux home (`~`), **not** under `/mnt/c/…` - it's slow there and file permissions for key
  files don't work;
- closing the terminal may shut WSL down together with the bot (`vmIdleTimeout=-1` in `.wslconfig`, or systemd);
- log in to CLI subscriptions (agy, Claude Code, Codex) **inside WSL** - the module can't see Windows-side logins.

### Sources and build

The code is in `src/`: the main file `src/GeminiNexus.py` and the parts in `src/gnx/`, grouped by area. The file you
install is built from them with one command:

```
python3 build_single.py
```

The result is `dist/GeminiNexus.py`, the same file that is in this repository, so you can check that it holds what the
sources hold. Install only that file with `.dlm` / `.lm`: files from `src/` don't run on their own. Development
comments are not part of the public sources. Send changes against `src/`; `dist/` is rebuilt from it.

### Authors

- **SenkoSan** ([@SenkoGuardianModules](https://t.me/SenkoGuardianModules)) - original module
- **AkiraApocalypse** ([@StarProject_01](https://t.me/StarProject_01)) - architecture, new features

The new version was built together with a team of AIs:

- **Claude Code** - Claude Opus 5.5, Claude Sonnet 5.5
- **Codex** - GPT Astra 6, GPT-6.1 Sol
- **Antigravity** - Gemini 4 Hydrogen, Gemini 4 Neon

License: [MIT](LICENSE).
