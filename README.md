# paperless-download-sync

Единое приложение для документов **impots particuliers**, **impots pro** и **Schwab Equity Award
Center**. Адаптеры используют `paperless-import-common`: клиент Paperless,
нормализацию PDF, кэш копий, сравнение SHA-256, правила метаданных и ожидание задач.

Короткая инструкция для копирования в DokuWiki — [README.dokuwiki](README.dokuwiki).

В одном приложении доступны `paperless-import`, а также прежние команды
`impots-paperless`, `impots-pro` и `schwab-paperless`. `paperless-toolbox` и `pdf-cleanup`
по-прежнему поставляются общим пакетом.

## Установка

Один репозиторий содержит два Python-пакета: приложение `paperless-import` в корне
и независимую библиотеку `paperless-import-common` в `packages/paperless-import-common`.

```bash
git clone https://github.com/dmitry-pervushin/paperless-download-sync.git
cd paperless-download-sync
./setup-venv.sh --dev
```

В репозитории есть рабочий `config.yaml` владельца без токенов и паролей:
он содержит адрес Paperless, локальные пути и правила документов. Для другой
установки скопируйте `config.example.yaml` в `config.yaml` и настройте его перед запуском.
Скрипт сохраняет существующий config.yaml. Оба загрузчика используют установленный
Google Chrome с общим профилем и расширениями. Альтернативная ручная установка:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ./packages/paperless-import-common -e '.[dev]'
```

Задайте токен через переменную окружения:

```bash
export PAPERLESS_TOKEN='your-paperless-api-token'
```

В существующей локальной установке токен можно загрузить из исключённого
из Git файла `setup-me.sh`, если вы создали его ранее:

```bash
source ./setup-me.sh
```

## Общий конфиг

Один `config.yaml`, одна секция `paperless` и отдельные правила источников:

```yaml
paperless:
  url: https://paperless.example.net
  token_env: PAPERLESS_TOKEN
  index_cache: .state/paperless-index.json

browser:
  profile: .state/browser-chrome
  cdp_url: http://127.0.0.1:9233
  downloads_dir: .state/browser-downloads

impots_particuliers:
  download_dir: downloads/impots_particuliers

schwab:
  login_url: https://schwab.com/nvidia
  download_dir: downloads/schwab

import:
  schwab:
    normalized_dir: .state/normalized
    rules:
      - filename_pattern: ''
        correspondent_name: Charles Schwab
        tags: [incoming]
  impots_particuliers:
    normalized_dir: .state/normalized
    rules:
      - filename_pattern: ''
        correspondent_name: Impots.gouv.fr
        tags: [incoming]
```

Полный шаблон — [config.example.yaml](config.example.yaml). Отправители, теги и
типы из правил должны существовать в Paperless. Все совпавшие правила добавляют
теги; первый совпавший отправитель и тип имеют приоритет. Налоговая обработка
названий и дат действует только для `impots_particuliers`; банковские названия,
включая `(Corrected)`, сохраняются.

Документам Schwab со словом `Statement` в заголовке правило назначает существующий
тип `Account statement`; теги при этом продолжают добавляться всеми совпавшими правилами.

У Schwab дата документа автоматически извлекается из списка EAC и сохраняется
в поле `created` manifest. Она имеет приоритет над резервной датой из правил;
специальное правило `date` для этого не требуется. В `import.schwab.rules`
настроены дополнительные теги по исходному заголовку (`title_pattern`):

| Заголовок | Тег |
|---|---|
| Содержит `wire` | `wire` |
| Налоговые формы `1042S`, `1042-S`, `1099`, `3921`, `3922`, `W-8BEN`, `W-9`, `Tax…` | `tax` |
| Начинается с `ESPP Purchase Confirmation` | `purchase` |
| Начинается с `Confirms` (источник Equity Award Center) | `sell` |
| Начинается с `Year-end Statement` | `year-end statement` |

Общее правило добавляет `incoming` и отправителя `Charles Schwab` ко всем
банковским документам. Выписки и отчёты о начислении/удержании акций не получают
тег покупки или продажи по одному лишь факту начисления/удержания.

Индекс Paperless и каталог нормализованных копий общие. По умолчанию отчёты
раздельные: `.state/reports/schwab.json` и `.state/reports/impots_particuliers.json`.
В секции `import.<source>` можно явно задать `report_path`.

## Запуск

Проверить все настроенные архивы без браузера и записи в Paperless:

```bash
.venv/bin/paperless-import --source all --dry-run import
```

Загрузить документы выбранного источника локально:

```bash
.venv/bin/paperless-import --source impots_particuliers download
.venv/bin/paperless-import --source impots_pro download
.venv/bin/paperless-import --source schwab download
.venv/bin/paperless-import --source schwab download --recent-days 120
```

Другие команды:

```bash
.venv/bin/paperless-import --source schwab login
.venv/bin/paperless-import --source schwab scan
.venv/bin/paperless-import --source schwab verify
.venv/bin/paperless-import --source schwab status
.venv/bin/paperless-import paperless-index
```

Реальная отправка файлов:

```bash
.venv/bin/paperless-import --source schwab import
.venv/bin/paperless-import --source impots_particuliers import
```

`sync` выполняет download → import. `--dry-run sync` использует существующие
manifest, без браузера; фильтры дат нужно применить отдельным download.
`--source all` доступен для общих команд download/import/sync и выполняет
настроенные источники последовательно, с остановкой при ошибке. Источник должен
присутствовать в конфиге; старые конфиги с двумя источниками продолжают работать.
Опции и конфигурации проверяются для всех источников до начала выполнения. Операции нескольких
источников не являются одной транзакцией Paperless.

## Общий вход через Chrome

Профессиональный кабинет использует тот же профиль Chrome и Bitwarden.
Источник `impots_pro` работает с активным предприятием в «Compte fiscal»:
получает CFE, декларации и другие доступные PDF. Каждая декларация BIC
сохраняется отдельным PDF со всеми её формами через штатную очередь печати.
Подробнее: [impots pro](docs/impots-pro.md).

Используется обычный Chrome с выделенным профилем, затем подключается Playwright.
Прямой запуск браузера через Playwright в проверенном кабинете давал отказ;
обычный запуск с последующим подключением позволил пройти вход и MFA.
Пароль и MFA вводятся только на сайте Schwab/в мобильном приложении.
Если программа не может запустить Chrome из среды macOS, команда для Terminal:

```bash
'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' \
  --user-data-dir="$PWD/.state/browser-chrome" \
  --remote-debugging-address=127.0.0.1 --remote-debugging-port=9233 \
  https://schwab.com/nvidia
```

Путь `--user-data-dir` должен совпадать с browser.profile из вашего config.yaml.
При объединении рабочей установки профиль оставлен по прежнему пути в
`../schwab/.state/`, чтобы не перемещать открытый браузер. Порт управления
должен быть доступен только на 127.0.0.1. Закройте отдельное окно после работы,
если оно больше не нужно. Все источники используют этот профиль; Bitwarden
устанавливается и разблокируется в нём вручную. Подробнее —
[общий Chrome и Bitwarden](docs/shared-browser.md).

Неудачное скачивание любого источника сохраняется отдельно в `manifest.incomplete.json`.
Последний завершённый архив остаётся доступен для `import` с предупреждением;
`sync` при ошибке скачивания останавливается до импорта.

Все источники используют один JSON-формат архива и общий запуск импорта:
проверка SHA-256 оригиналов, dry-run, отчёт и код завершения находятся в common.
Повреждённые или отсутствующие документы сохраняются в списке архива и блокируют
публикацию полного снимка. Записи состояния, индекса и отчётов заменяются атомарно.
Старый налоговый manifest версии 1 читается после проверки SHA-256; поскольку
в нём не отмечалась полнота скачивания, выводится предупреждение. Следующий
успешный `download` запишет новый формат без перемещения существующих PDF.

SQLite больше не используется для хранения состояния Schwab. Параметр
`schwab.state_dir` задаёт каталог JSON-отчётов. Старая база `catalog.sqlite3`
переносится в JSON при следующем скачивании; чтение выполняется без изменения
базы, пути и версии оригинальных PDF сохраняются. Файл базы остаётся резервной
копией. Прежний параметр `schwab.catalog` поддерживается только для поиска этой
базы при переходе; в новой конфигурации он не нужен.

При скачивании все источники сравнивают нормализованные копии PDF. Если сайт
изменил только служебные PDF-метаданные (например, даты генерации BIC), повторный
оригинал не сохраняется: выводится `already downloaded`. Изменённое содержимое
сохраняется отдельной версией. Существующие оригиналы и их SHA-256 не меняются.
В терминале номер документа выделяется синим, название жёлтым, статус серым;
при перенаправлении вывода цвета по умолчанию отключены.

Нормализация PDF версии v2 также устраняет случайные префиксы имён встроенных
шрифтов. Для старых документов Paperless проверяются нормализованные оригиналы:
совпадение имени выбирает кандидата, а дубликат подтверждается точным совпадением
нормализованного содержимого. При разных байтах сравнивается структура PDF:
номера объектов и упаковка потоков игнорируются, а содержимое потоков, шрифты,
поля форм и порядок страниц должны совпасть. Исходные и нормализованные копии
при таком сравнении не переписываются.

В `paperless-import-common` есть профили сравнения типов документов. Для ASDIR
(`Avis de situation déclarative`) на первой странице игнорируются распознанная строка
`Date de téléchargement` и содержимое 2D-DOC. Всё остальное, включая суммы,
дату подачи, шрифты, изображения и остальные страницы, должно совпасть.
Правило действует только когда оба документа распознаны как ASDIR; оригиналы
и сохранённые нормализованные PDF не меняются. Причина такого совпадения
показывается в выводе и отчёте. Профиль выбирается по типу документа независимо
от источника; его используют общий импорт и `paperless-toolbox duplicates-normalized`.
Для остальных документов сохраняется строгое сравнение.

## Совместимость и данные

При текущем объединении PDF и manifest не перемещались. Налоговый архив остаётся
в `downloads/`, банковский — в `../schwab/downloads/`; это явно указано в общем
конфиге. Нормализованные копии объединены в `.state/normalized` с проверкой
конфликтов по содержимому. Старый путь `../impot-paperless-sync` является ссылкой
на этот проект; `../schwab/config.yaml` ссылается на общий конфиг, старые команды
работают с теми же исходниками.

Старые плоские конфиги `import.rules` поддерживаются для отдельных источников.
В новом конфиге нельзя смешивать плоские настройки с `import.<source>`.
Отсутствующая секция выбранного источника вызывает ошибку, а не применение
чужих правил. Для manifest-зависимой команды toolbox укажите источник:

```bash
paperless-toolbox --config config.yaml --source schwab delete-imported-by-name
```

Без `--apply` это только план. Удаление никогда не вызывается из sync.
Dry-run импортёров дополнительно блокирует запросы записи к Paperless;
локальные кэши и отчёты при этом могут обновляться.

## Проверки

```bash
.venv/bin/python -m pytest -q tests packages/paperless-import-common/tests
```

Исторические описания источников сохранены в `docs/impots` и `docs/schwab`;
актуальные настройки и команды приведены здесь.
