<p align="center">
  <img src="assets/menu-cover.jpg" alt="Кремовый конверт с елово-зелёной лентой и сургучной печатью" width="100%">
</p>

<h1 align="center">Тайный конверт</h1>

<p align="center"><strong>Тайный Санта для друзей, семьи и команд прямо в Telegram.</strong></p>

<p align="center">
  <a href="#быстрый-старт">Быстрый старт</a> ·
  <a href="#запуск-в-docker">Docker</a> ·
  <a href="#как-проходит-игра">Как играть</a> ·
  <a href="#english">English</a>
</p>

<p align="center">
  Python 3.12+ · aiogram · SQLite · Unlicense<br>
  <a href="https://github.com/Nekit-vp/secret-santa-telegram-bot/actions/workflows/ci.yml"><img src="https://github.com/Nekit-vp/secret-santa-telegram-bot/actions/workflows/ci.yml/badge.svg" alt="Проверки GitHub Actions"></a>
</p>

Создайте комнату, договоритесь о бюджете и дате, пригласите участников. Бот проведёт жеребьёвку и отправит каждому личный конверт с именем получателя и его пожеланиями.

## Как проходит игра

1. **Создайте комнату.** Бот по шагам предложит указать название, бюджет, дату и формат обмена. При желании задайте срок записи в настройках.
2. **Пригласите участников.** Поделитесь ссылкой или привяжите группу. Бот опубликует в ней приглашение с кнопкой вступления и сообщит, когда в комнате появится новый участник.
3. **Соберите пожелания.** Участники могут добавить текст, ссылку или фото с подписью. Организатор тоже может участвовать.
4. **Проведите жеребьёвку.** Для игры нужны минимум два участника. После жеребьёвки набор закрывается, а участники могут в любой момент открыть свой конверт в разделе «Мои комнаты».

В привязанной группе также доступны напоминания об игре и мини-игра «Снежки». Снежки можно выключить в настройках комнаты.

<details>
<summary>Обложки экранов бота</summary>

<img src="docs/covers.jpg" alt="Двенадцать елово-зелёных обложек для меню, приглашений и игровых состояний" width="100%">

</details>

## Быстрый старт

1. Создайте своего бота командой `/newbot` в [@BotFather](https://t.me/BotFather) и сохраните выданный токен.
2. Скачайте проект и создайте локальный файл конфигурации.

   ```bash
   git clone https://github.com/Nekit-vp/secret-santa-telegram-bot.git
   cd secret-santa-telegram-bot
   cp .env.example .env
   ```

3. Заполните `.env`.

   | Переменная | Значение |
   | --- | --- |
   | `BOT_TOKEN` | Токен вашего бота из BotFather. |
   | `ADMIN_ID` | Ваш числовой Telegram ID. Его можно узнать командой `/id` в своём боте. Для первого запуска можно временно указать `0`, затем подставить свой ID и перезапустить бота. |
   | `CHAT_ID` | Необязательный ID закрытого чата для копий фото из пожеланий. У бота должно быть право отправлять туда фото. По умолчанию поле пустое. |

Токен храните в локальном `.env`. Если нужен аватар или обложка для профиля бота, готовые изображения лежат в [assets/branding](assets/branding).

### Запуск с Python

Установите Python 3.12 или 3.13 и выполните команды из корня проекта.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

В PowerShell используйте `Copy-Item .env.example .env` и запускайте Python из виртуального окружения через `.\.venv\Scripts\python.exe`.

Откройте личный чат со своим ботом и отправьте `/start`. При локальном запуске SQLite создаётся в `src/db/database.db`.

## Запуск в Docker

С заполненным файлом `.env` выполните:

```bash
docker build -t secret-santa-bot .
docker run -d --name secret-santa-bot --restart unless-stopped \
  --env-file .env \
  --mount type=volume,source=secret-santa-data,target=/data \
  secret-santa-bot
docker ps --filter name=secret-santa-bot
```

Бот получает обновления через long polling. Для одного токена запускайте один экземпляр. После первого успешного запроса обновлений Docker покажет статус `healthy`.

При обновлении подключайте тот же том `secret-santa-data`, чтобы сохранить комнаты, пожелания и назначения. Резервную копию можно снять с остановленного контейнера.

```bash
mkdir -p backups
docker stop secret-santa-bot
docker cp secret-santa-bot:/data/. ./backups/
docker start secret-santa-bot
```

Рабочий журнал находится в `py_log.log`. В контейнере его можно посмотреть командой `docker exec secret-santa-bot tail -n 50 /app/py_log.log`.

## Группы и приглашения

- **Групповой чат.** Привяжите группу при создании комнаты или через «Настройки → Группа и снежки». Вы должны быть администратором выбранной группы, а бот должен иметь право писать в неё и отправлять фото.
- **Отправка из любого чата.** Включите `/setinline` у BotFather, чтобы появилась кнопка «Отправить в чат». Ссылку и карточку для пересылки можно использовать и без inline-режима. [Документация Telegram](https://core.telegram.org/bots/inline)

## Команды

| Команда | Действие |
| --- | --- |
| `/start`, `/menu` | Открыть главное меню. |
| `/help` | Посмотреть правила. |
| `/cancel` | Прервать ввод и вернуться в меню. |
| `/id` | Узнать свой числовой Telegram ID. |
| `/status` | Посмотреть статистику бота. Команда администратора. |
| `/backup` | Получить файлы базы и журнала в личном чате бота. Команда администратора. |

## Разработка

```bash
python -m compileall -q src main.py
DB_PATH=:memory: python -m pytest -q
```

Тесты проходят на временной SQLite и имитируют транспорт Telegram. Токен для них не нужен. GitHub Actions проверяет Python 3.12, Python 3.13 и сборку Docker.

- `src/handlers/` — меню, создание комнаты, приглашения и групповые действия.
- `src/db/` — SQLite, участники, пожелания и жеребьёвка.
- `assets/` — обложки, аватар и оформление.
- `test/` — сценарии игры, миграций и групповых объявлений.

Если проект пригодился, поставьте звезду. Идеи и ошибки можно оставить в [Issues](https://github.com/Nekit-vp/secret-santa-telegram-bot/issues).

## English

**Tayny Konvert** is a self-hosted Telegram Secret Santa bot with private draws, wish lists, group invitations, and reminders. The bot interface is in Russian. Copy `.env.example` to `.env`, fill in `BOT_TOKEN` and `ADMIN_ID`, then follow the [Docker quick start](#запуск-в-docker).

## Лицензия

Проект основан на [SaintBotTg](https://github.com/Kitiketov/saintBotTg) и распространяется на условиях [Unlicense](LICENSE).
