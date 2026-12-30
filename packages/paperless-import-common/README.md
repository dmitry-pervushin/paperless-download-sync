# paperless-import-common

Общие инструменты импорта в Paperless-ngx: API-клиент, индекс SHA-256,
правила метаданных, загрузка и ожидание задач, отчёты, кэш преобразованных копий,
нормализация PDF, самостоятельные команды `paperless-toolbox` и `pdf-cleanup`.
Не зависит от налогового импортёра или Playwright.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
paperless-toolbox --help
pdf-cleanup --help
```

Корень репозитория `paperless-download-sync` содержит приложение `paperless-import`
с адаптерами impots particuliers, impots pro и Schwab: скачивание и подготовку названий и дат.
Сам common устанавливается независимо. Оба CLI устанавливаются из этого общего пакета;
`pdf-cleanup` — команда, отдельного Python-дистрибутива для неё нет.

Минимальный `config.yaml`:

```yaml
paperless:
  url: https://paperless.example.net
  token_env: PAPERLESS_TOKEN
  verify_tls: true
  index_cache: paperless-index.json
manifest_path: downloads/manifest.json
```

Токен задаётся через переменную окружения. Старые YAML impots поддерживаются;
`manifest_path` по умолчанию учитывает прежний `impots.download_dir`. Индекс
нужно хранить отдельно для каждого инстанса Paperless.

```bash
paperless-toolbox --config config.yaml paperless-index
paperless-toolbox --config config.yaml duplicates
paperless-toolbox --config config.yaml duplicates-by-name
paperless-toolbox --config config.yaml duplicates-normalized
paperless-toolbox --config config.yaml nra-max
pdf-cleanup statement.pdf --output statement-normalized.pdf
```

`delete-imported-by-name` сохраняет прежнюю семантику: без `--apply` только план,
с `--apply` подтверждение каждой группы. `--dry-run` запрещает удаление даже
вместе с `--apply`. Имя файла — критерий отбора для ручного решения, а не
доказательство одинакового содержимого.

Кэш `paperless_import_common.cache.cached_copy` принимает исходный файл, каталог,
версию преобразования, расширение и callbacks build/validate. Адресуется SHA-256
исходника и версией, проверяет копии и атомарно публикует результат. Для разных
преобразований нужны разные версии или каталоги. Частичные результаты удаляются.

Нормализация `paperless_import_common.pdf_normalize.normalized_pdf_copy` использует
этот кэш с версией алгоритма `v2`; старые записи `v1` сохраняются.
Подробнее: [PDF_CLEANUP.md](PDF_CLEANUP.md).

## Сравнение PDF и профили типов документов

Импорт и `paperless-toolbox duplicates-normalized` используют единый механизм
`paperless_import_common.pdf_compare.compare_pdf_content`. Он сравнивает структуру
нормализованных PDF независимо от номеров объектов и упаковки потоков. После
строгого сравнения применяются профили типов документов из `pdf_profiles`.

Встроенный профиль ASDIR распознаёт оба документа по названию или исходному
имени файла и игнорирует только дату скачивания и текстовый 2D-DOC первой
страницы. Остальные операторы, суммы, даты подачи, шрифты, изображения и страницы
должны совпасть. Преобразования выполняются в памяти; оригиналы и сохранённые
нормализованные копии не переписываются. Профиль не зависит от impots или
какого-либо загрузчика и работает для документов из любого источника.

```python
from pathlib import Path
from paperless_import_common.pdf_compare import PdfDocument, compare_pdf_content

# Пути к уже нормализованным копиям, исходные названия сохраняются отдельно.
one = PdfDocument(Path("old-normalized.pdf"), title="Avis de situation déclarative 2026")
two = PdfDocument(Path("new-normalized.pdf"), title="Avis de situation déclarative 2026")
reason = compare_pdf_content(one, two)  # Причина совпадения или None.
strict = compare_pdf_content(one, two, profiles=())  # Только строгое сравнение.
```

Новые типы добавляются через `PdfComparisonProfile`: распознавание обоих
документов, подготовка в памяти и объяснение совпадения. `pdf_text.mask_page_text`
предоставляет общий механизм точной замены строк и маскирования текста выбранных
шрифтов с проверкой маркера и количества замен. Источники не подключают профили
вручную. Python API импорта и поиска дубликатов принимает `comparison_profiles`,
если нужен другой набор профилей; пустой набор отключает их.

В результате поиска дубликатов `NormalizedDuplicateGroup.sha256` задан только
при совпадении хэшей нормализованных файлов. Для совпадения структуры или профиля
при разных байтах он равен `None`; `comparison_reason` объясняет совпадение.

Общий импорт не содержит налоговых правил названий и дат. Адаптер источника
передаёт их явно; для upload документ предоставляет `path`, `import_title`,
`import_created`. Python namespace общего пакета — `paperless_import_common`.

## Конфигурация нескольких источников

`load_config(path, source="schwab")` выбирает `import.schwab`;
`source="impots_particuliers"` — `import.impots_particuliers`. Настройки
`paperless` общие. Кэш нормализованных копий по умолчанию общий,
отчёты — `.state/reports/<source>.json`. Старые плоские конфиги поддерживаются.
При смешивании схем или отсутствии выбранной секции возвращается ошибка.
Для toolbox-команд, использующих manifest, добавьте `--source`.

## Получение и хранение оригиналов

`browser.chrome_page` открывает обычный Chrome и умеет выбирать нужную вкладку
через `preferred_page`, сохраняя сессию и расширения. `pdf_capture.capture_pdf`
получает PDF из конкретного браузерного действия, включая новый popup и встроенный
просмотрщик. Вызывающий адаптер задаёт точный предикат запроса документа; остальные
запросы не перехватываются для получения содержимого.

`archive.DocumentArchive` хранит неизменяемые оригиналы по SHA-256, сохраняет
различные версии, проверяет существующие копии и записывает промежуточный manifest.
При новом SHA-256 входящего PDF сравниваются нормализованные копии: если их SHA-256
совпадает, повторный оригинал не добавляется и возвращается `already downloaded`.
В архиве остаются исходные байты и SHA-256 ранее сохранённого оригинала; временные
копии удаляются. Изменение содержимого создаёт новую версию. Уже существующие
копии архива не переписываются и не удаляются.
Завершённый `manifest.json` заменяется атомарно только после успешного полного
обхода; незавершённый проход можно продолжить. `state.atomic_json` обеспечивает
атомарную запись приватного состояния.

`source_import.import_archive` проверяет полноту manifest и хэши PDF, запускает
общий импорт и сохраняет отчёт. В dry-run блокируются запросы записи к Paperless.


Общий сценарий скачивания для всех адаптеров — `download.download_run`:
он сохраняет отчёт о запуске, публикует полный архив только при успехе и оставляет
предыдущий полный снимок при ошибке. Полученные PDF сохраняются через
`DocumentArchive.store`; все источники используют один формат manifest без SQLite.
Файлы, отсутствующие или не совпадающие с SHA-256, не удаляются из списка архива:
проверка целостности блокирует публикацию полного снимка и импорт.

`source_import.import_archive` также принимает тип документа и адаптер метаданных
`import_documents`, чтобы источник мог сохранить свою обработку названий и дат
без копирования проверок архива, dry-run и формирования отчёта.
