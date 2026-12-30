# Профессиональный кабинет impots pro

Источник: `impots_pro`, вход: https://cfspro.impots.gouv.fr.
Использует общий Chrome с Bitwarden, common-архив оригиналов, нормализацию,
сравнение PDF и импорт. Пароль и код безопасности вводятся только на сайте.

```bash
./setup-venv.sh --dev
.venv/bin/paperless-import --source impots_pro login
.venv/bin/paperless-import --source impots_pro scan
.venv/bin/paperless-import --source impots_pro download
.venv/bin/paperless-import --source impots_pro --dry-run import
```

`scan` только исследует списки. `download` скачивает PDF и не обращается к Paperless.
Импорт — отдельная команда после проверки плана и правил `import.impots_pro`.
`--source all` обрабатывает все источники, присутствующие в общем конфиге.

## Настройки

```yaml
impots_pro:
  login_url: https://cfspro.impots.gouv.fr
  download_dir: downloads/impots_pro
  state_dir: .state/impots_pro
  login_timeout_seconds: 900
  timeout_seconds: 45
  print_timeout_seconds: 180
  max_pages: 1000
  sections: []

import:
  impots_pro:
    normalized_dir: .state/normalized
    update_existing_metadata: false
    report_path: .state/reports/impots_pro.json
    rules: []
```

Пустой `sections` означает все поддерживаемые разделы, доступные в меню:
`cfe`, `bic`, `tva`, `rcm`, `cvae`, `cvae_releves`, `cfe_relances`,
`taxe_fonciere`, `cessions`, `urbanisme`, `cfe_archives`. Для ограниченного
прохода можно указать, например, `[cfe, bic]`.

Работает с активным предприятием в окне «Compte fiscal». При нескольких
предприятиях выберите нужное в кабинете перед запуском. Во время прохода
идентификатор предприятия проверяется; оригиналы разных предприятий
разделяются по каталогам. Сохранённые фильтры таблиц нужно очистить:
адаптер останавливается, если они могут скрыть часть истории.

## Декларации и оригиналы

Avis CFE скачивается штатной ссылкой из столбца скачивания. Для деклараций
открывается список форм, выбираются все формы на всех страницах и создаётся
запрос печати. Адаптер ждёт новый готовый запрос в консоли и сверяет предприятие,
год, полный список форм и индексы повторений. Сохраняется один серверный PDF
на декларацию; поля и изображения PDF не изменяются.

Кнопки оплаты, подачи деклараций и удаления запросов печати не используются.
Старый интерфейс архивов CFE сейчас распознаётся для пустой выдачи; при
неизвестной непустой разметке обход останавливается и сообщает об ограничении.
Непроверенные варианты элементов скачивания также вызывают ошибку,
вместо молчаливого пропуска документа.

Оригиналы версионируются по содержимому. `manifest.incomplete.json` хранит
промежуточный результат; `manifest.json` публикуется только после полного
успешного прохода. При ошибке прежний завершённый архив сохраняется, а `sync`
останавливается до импорта. Отчёт скачивания: `.state/impots_pro/download-report.json`.

Официальная справка: [консультация деклараций и платежей](https://www.impots.gouv.fr/professionnel/questions/comment-consulter-mes-declarations-etou-mes-paiements-en-ligne).
