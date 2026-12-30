# Общий Chrome для Schwab и налоговых кабинетов

Schwab, impots particuliers и impots pro используют установленный Google Chrome с одним отдельным
профилем. В этом профиле доступны расширения, включая Bitwarden. Вход и MFA
проходят вручную; программа подключается к открытому Chrome через локальный CDP.
После завершения загрузки окно и вкладки остаются открытыми.
Если Schwab после входа показывает Security Questions или другое модальное окно,
завершите этот шаг либо закройте окно вручную. Загрузчик ждёт закрытия окна,
прежде чем переходить к документам; ответы на вопросы вводятся только на сайте.

Общие настройки в `config.yaml`:

```yaml
browser:
  profile: .state/browser-chrome
  cdp_url: http://127.0.0.1:9233
  chrome_executable: /Applications/Google Chrome.app/Contents/MacOS/Google Chrome
  downloads_dir: .state/browser-downloads
  timeout_seconds: 45
  headless: false
```

Пути считаются от каталога `config.yaml`. `profile` указывает на каталог данных
Chrome, внутри которого находится `Default`. В существующей установке можно
сохранить прежний путь профиля Schwab. Общие поля имеют приоритет над прежними
`schwab.browser_profile` и `impots_particuliers.browser_profile`.

При запуске `download` приложение откроет Chrome, если он ещё не запущен.
Если автоматический запуск не открыл окно, запустите в Terminal:

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --user-data-dir="$PWD/.state/browser-chrome" \
  --remote-debugging-address=127.0.0.1 \
  --remote-debugging-port=9233 \
  https://schwab.com/nvidia
```

Затем повторите загрузку:

```bash
export PAPERLESS_TOKEN='your-paperless-api-token'
.venv/bin/paperless-import --source all download
.venv/bin/paperless-import --source all --dry-run import
```

Установите [Bitwarden из Chrome Web Store](https://chromewebstore.google.com/detail/bitwarden-password-manager/nngceckbapebfimnlniiiahkandclblb)
один раз именно в это окно Chrome и разблокируйте самостоятельно.
Шаг можно выполнить позже: он не обязателен для ручного входа.
См. [официальную инструкцию Bitwarden](https://bitwarden.com/help/getting-started-browserext/).
Основной профиль Chrome и его хранилище расширений копировать не требуется.

Не запускайте две загрузки одновременно: источники используют один профиль и
общий браузерный механизм скачивания. Порт CDP должен оставаться локальным.
Если порт занят другим профилем Chrome, приложение остановится до работы
с документами: закройте тот экземпляр либо выберите другой локальный порт.

Для разработчиков: требуется Playwright 1.66 или новее. Подключение использует
`no_defaults=True`, сохраняя настройки обычного Chrome; браузерные загрузки
отслеживаются через события CDP. Документ сверяется с запрошенным Schwab ID
перед сохранением в каталог. Временные GUID-файлы удаляются после сохранения
или отказа проверки. Установка Playwright Chromium для этих загрузчиков
не требуется.
