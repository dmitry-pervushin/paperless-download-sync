# Schwab Equity Award Center → Paperless-ngx

Адаптер корпоративных документов Schwab, использующий `paperless-import-common`
для нормализации, кэша, сравнения SHA-256, правил метаданных и импорта.
Источник — **Equity Award Center** на странице Statements & Tax Forms.
Брокерские документы Individual в выгрузку не входят.

## Установка

Можно выполнить `./setup-venv.sh --dev` либо установить вручную:

```bash
git clone https://github.com/dmitry-pervushin/paperless-download-sync.git
cd paperless-download-sync
python3 -m venv .venv
.venv/bin/python -m pip install -e ./packages/paperless-import-common -e '.[dev]'
cp -n config.example.yaml config.yaml
```

Укажите URL Paperless и существующие теги/типы/отправителей. API-токен берётся
из PAPERLESS_TOKEN. Конфигурация и пользовательские данные исключены из Git.

## Вход

Обычный Chrome запускается в выделенном профиле, после чего Playwright подключается
к его локальному порту. Этот же профиль используется для impots; общие настройки
и установка Bitwarden описаны в [инструкции браузера](../shared-browser.md).
В проверенном кабинете непосредственный запуск Chrome
через Playwright давал отказ авторизации; обычный запуск и подключение после него
позволили пройти ручной вход и MFA через schwab.com/nvidia.

```bash
.venv/bin/schwab-paperless --config config.yaml login
```

Если macOS не даёт программе открыть Chrome, запустите его из Terminal:

```bash
'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' \
  --user-data-dir="$PWD/.state/browser-chrome" \
  --remote-debugging-address=127.0.0.1 --remote-debugging-port=9233 \
  https://schwab.com/nvidia
```

Вводите пароль и подтверждайте MFA только на сайте/в приложении Schwab.
Программа не копирует профиль основного Chrome и не переносит его cookies.
Порт управления должен оставаться доступен только локально. После работы
можно закрыть отдельное окно Chrome; программа не закрывает его сама.

## Проверка и импорт

```bash
.venv/bin/schwab-paperless --config config.yaml scan
.venv/bin/schwab-paperless --config config.yaml download
.venv/bin/schwab-paperless --config config.yaml verify
.venv/bin/schwab-paperless --config config.yaml --dry-run import
.venv/bin/schwab-paperless --config config.yaml import
```

`scan` сохраняет метаданные списка без PDF. `download` выбирает Equity Award
Center, все категории и Last 10 years, сохраняет оригиналы и manifest.
Также доступны `--from YYYY-MM-DD --to YYYY-MM-DD` и `--recent-days 120`.
`sync` выполняет download → import; `--dry-run sync` использует существующий
manifest и не открывает браузер. `paperless-index` обновляет индекс Paperless.
`status` показывает последний проход и число локальных файлов.

Dry-run делает только GET/HEAD-запросы к Paperless: запросы записи дополнительно
заблокированы. Нормализованные копии и индекс при этом могут обновляться локально.
Реальный `import` или `sync` запускайте после просмотра `.state/reports/schwab.json`.

Список документов берётся из наблюдаемого ответа EAC после нажатия Search в UI.
PDF скачиваются кнопками сайта. Для каждого файла проверяется documentId фактического
запроса, формат, читаемость PDF и SHA-256. У одинаковых дат и названий сохраняется
разная идентичность. Повторный download сравнивает содержимое, обнаруживая замену
файла даже при прежнем ID; новые версии не перезаписывают прежние.

## Локальные данные и ограничения

- `downloads/schwab/manifest.json` — снимок для общего импортёра; `sources` содержит метаданные Schwab.
- `.state/schwab/catalog.sqlite3` — документы, версии файлов и состояния проходов.
- `.state/schwab/download-report.json` — полнота последней загрузки.
- `.state/normalized/v2/` — производные копии для Paperless, оригиналы не меняются.
- `.state/reports/schwab.json` — решения импорта и ID документов Paperless.

Неполная первая загрузка блокирует импорт. После последующих неудачных попыток
предыдущий завершённый архив доступен с предупреждением; `sync` при ошибке
скачивания останавливается. Исчезновение документа с сайта
не удаляет локальные копии. Один download обходит все страницы полученной выдачи;
для очень большого архива можно выполнять отдельные диапазоны дат. Работа
одновременных проходов с одним профилем не поддерживается. CSV/XML пока только
отмечаются как неподдерживаемые; импортируются PDF. Структура EAC может измениться;
неожиданная таблица, ID или преждевременный конец страниц останавливают проход.

Исторический проект: [DESIGN.md](DESIGN.md). Текущий реализованный интерфейс
и ограничения описаны в этом README.
