# Развёртывание и эксплуатация на Ubuntu Server

Если текущая ВМ работает под Windows Server 2019, сначала выберите способ размещения Ubuntu. [Схема для Windows Server 2019](WINDOWS-SERVER-2019.md).

## 1. Чистый сервер

Базовая цель — поддерживаемая Ubuntu Server 24.04 LTS, x86-64, с SSH, временем от NTP и достаточным местом для образа, трёх томов и резервных копий. Документируйте версию ОС, Docker и Compose, идентификатор исходного релиза и ответственного оператора. Команды установки ниже предназначены для чистой VM с правами sudo. На существующей машине сначала согласуйте пересечение с установленным Docker или containerd и работающими сервисами. Docker daemon даёт эффективный административный доступ к хосту. Оператор выполняет системное развёртывание через sudo. Разработчику Codex права Docker stable отдельно не выдаются. [Установка Docker на Ubuntu](https://docs.docker.com/engine/install/ubuntu/)

```sh
test "$(dpkg --print-architecture)" = amd64
sudo apt-get update
sudo apt-get install -y ca-certificates curl unzip git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<APT
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
APT
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker version
sudo docker compose version
```

Проверьте SHA-256 ZIP по значению поставки через доверенный канал. Контрольная сумма обнаруживает изменения, происхождение значения проверяет оператор. Из каталога распакованного архива установите файлы релиза в отдельный каталог. Создавайте его на новой VM либо используйте новый путь при обновлении. Загрузите вложенный образ без сборки.

```sh
sha256sum -c ai-farm-0.8.8-integration-security-audit.zip.sha256
unzip ai-farm-0.8.8-integration-security-audit.zip
cd ai-academy
sha256sum -c SHA256SUMS
sudo install -d -m 0755 /opt/ai-farm/releases/0.8.8
sudo cp -a . /opt/ai-farm/releases/0.8.8/
sudo docker load -i ai-academy-linux-amd64.tar.gz
sudo docker image inspect ai-academy:0.8.8 --format '{{.Id}} {{.Os}}/{{.Architecture}}'
```

## 2. Три среды

| Среда | Compose project | Точка входа на ВМ | Том по умолчанию | Назначение |
|---|---|---|---|---|
| stable | `ai-farm-stable` | `127.0.0.1:8765` | `ai-farm-stable_academy-data` | Закреплённый образ и подтверждённый опыт |
| exp | `ai-farm-exp` | `127.0.0.1:8766` | `ai-farm-exp_academy-data` | Пилот, отдельные разрешённые профили и бюджет |
| dev | `ai-farm-dev` | `127.0.0.1:8767` | `ai-farm-dev_academy-data` | Имитатор, синтетические данные, тесты |

Команды далее выполняются оператором в Bash. Шаблоны команд рассчитаны на обычный rootful Docker без userns-remap. При rootless или userns-remap проверьте UID внутри контейнера и примените соответствующее отображение UID к файлу ключа. На общем хосте разные проекты изолируют тома и bridge-сети, а loopback ограничивает сетевую публикацию. Доступ к loopback есть у локальных пользователей. Для независимых зон доверия используйте отдельные VM или отдельные защитные контуры, согласованные по аудиту. Разработчик с доступом к Docker daemon получает доступ к другим средам этого daemon.

```sh
RELEASE=/opt/ai-farm/releases/0.8.8
for env in stable exp dev; do
  sudo install -d -m 0700 "/etc/ai-farm/$env" "/var/backups/ai-farm/$env"
  sudo install -m 0600 "$RELEASE/deploy/$env.env.example" "/etc/ai-farm/$env/app.env"
done

af() {
  local env="$1"
  shift
  case "$env" in stable|exp|dev) ;; *) return 2 ;; esac
  sudo docker compose --project-directory "$RELEASE" -p "ai-farm-$env" \
    --env-file "/etc/ai-farm/$env/app.env" -f "$RELEASE/compose.yaml" "$@"
}

for env in stable exp dev; do
  af "$env" config --quiet
  af "$env" up -d --no-build --pull never --wait --wait-timeout 120
done
for port in 8765 8766 8767; do
  curl -fsS "http://127.0.0.1:$port/health"
done
```

Повторное создание файла app.env через install заменит конфигурацию. После первичной установки редактируйте существующие файлы отдельно. Не экспортируйте переменные `ACADEMY_*` в окружение Compose, поскольку переменные процесса имеют приоритет над env-файлом. Явные `-f` исключают неявные override. Для доступа с рабочей станции выполните `ssh -N -L 8765:127.0.0.1:8765 -L 8766:127.0.0.1:8766 operator@VM`. Откройте нужный локальный порт. Проверка из внешней сети должна подтвердить закрытие прямых портов 8765–8767. Используйте доверенную SSH-учётку и не публикуйте сокет Docker.

Проверьте `af exp ps`, `af exp config --volumes` и фактические точки подключения через `sudo docker inspect "$(af exp ps -q academy)"`. Ищите отдельные именованные тома данных и ключей, отдельную сеть и привязку 127.0.0.1. Для dev изменённые образы получают отдельный тег по commit и отдельный Compose-файл под контролем разработчика. Тег `ai-academy:0.8.8` зарезервирован под выпуск. Если разработчик работает на общей VM без Docker-прав, он запускает модуль из checkout с отдельным каталогом данных и синтетическими тестами. Команду `python3.12 -m academy --host 127.0.0.1 --port 8767 --require-auth --data ./data` применяйте при свободном порте и очищенном окружении профилей.

## 3. Настройка внешнего API в exp

Подключайте новые профили через «Модели и API» после входа в панель. Для ИИШКО Gateway выберите готовый профиль. Задайте пределы установки в `app.env`, если значения по умолчанию не подходят. `ACADEMY_FARM_DAILY_USD_MICRO` и `ACADEMY_FARM_MONTHLY_USD_MICRO` задают пределы в миллионных долях USD. Приведённые ниже команды конфигурируют существующий формат `ACADEMY_PROVIDERS`. [Подключение нового профиля и пилот](UNIVERSAL-API-MANAGER-0.8.5.md)

### Унаследованные профили

Сначала зафиксируйте разрешённый сценарий и версию условий поставщика, допустимость передачи тестовых данных и сохранения ответов, модель и точную ревизию, ставки, лимит на стороне провайдера, разрешение оператора на пилот. Для Chat Completions базовый URL включает нужный префикс, например `https://provider.example/v1`. Academy добавляет `/chat/completions`. Профиль работает по HTTPS. Совместимость `max_tokens`, параметров генерации и фактической ревизии подтвердите в пилоте.

1. Выпустите отдельный ключ и проект аккаунта для exp. В примере ниже привилегированный оператор вводит ключ без эха, не помещая его в историю, аргументы или Git. Для stable требуется отдельный ключ, если этот профиль станет необходим. В dev используется имитатор.
2. Скопируйте `deploy/provider-mount.compose.example.yaml` в `/etc/ai-farm/exp/provider.compose.yaml` и проверьте источник и целевой путь. Монтируется один приватный файл read-only. Внутри контейнера он должен быть обычным файлом, доступным UID 10001, с правами 0400/0600. Используйте хранилище секретов организации или приватный файл с контролируемой ротацией.

```sh
sudo install -d -m 0700 /etc/ai-farm/exp/secrets
sudo -v
read -rsp 'Ключ пилота: ' pilot_key
printf '\n'
printf '%s' "$pilot_key" | sudo sh -c 'umask 077; set -C; cat > /etc/ai-farm/exp/secrets/pilot.key'
unset pilot_key
sudo chown 10001:10001 /etc/ai-farm/exp/secrets/pilot.key
sudo chmod 0400 /etc/ai-farm/exp/secrets/pilot.key
sudo install -m 0600 "$RELEASE/deploy/provider-mount.compose.example.yaml" /etc/ai-farm/exp/provider.compose.yaml
```

3. Задайте JSON в exp/app.env через sudoedit. Здесь вымышленная модель и выключенный профиль. Замените URL, идентификаторы и цены на проверенные. Установите `approved:true` после допуска пилота. Для отдельного учителя и исполнителя заведите разные алиасы, укажите `model_roles` и `scenarios`. Алиасы одного аккаунта получают общее `provider`.

```dotenv
ACADEMY_PROVIDERS='{"pilot":{"url":"https://provider.example/v1","model":"provider-model","revision":"exact-revision","protocol":"openai","provider":"pilot-account","key_file":"/run/ai-farm/pilot.key","approved":false,"model_roles":["teacher","executor","examiner","student"],"scenarios":["academy","factory","router"],"daily":5000,"output":384,"timeout":30,"interval":30,"context":16000,"daily_usd_micro":1000000,"profile_daily_usd_micro":300000,"input_usd_micro_per_million":1000000,"output_usd_micro_per_million":3000000,"cost_rank":1,"capacity_rank":1,"generation":{"temperature":0}}}'
```

Для внешнего предложения плана рабочего пространства добавьте роль `orchestrator` и сценарий `workspace` к утверждённому профилю. Проверьте разрешение на передачу текста поручения и имён файлов. Содержимое исходников остаётся внутри рабочей области. Для первоначальной офлайн-приёмки используйте встроенный имитатор.

Денежная единица — миллионная доля USD. `daily_usd_micro` сравнивается с общим дневным резервом установки, `profile_daily_usd_micro` ограничивает источник. `daily` ограничивает токены алиаса, `ACADEMY_DAILY_TOKENS` — всю установку. Общий аккаунт между установками контролируйте лимитами поставщика. У маршрута дополнительно есть `max_cost_micro`, `max_tokens`, `max_calls`, `max_seconds`. Суточная граница задаётся `ACADEMY_TZ`, окно внешних вызовов — 08:00–22:00. При 429 сохраняются паузы; смена профиля не используется для обхода ограничения. При неизвестном расходе сохраняется резерв. Ставки и usage дают оценку, жёсткий потолок оплаты задаётся у поставщика.

```sh
af exp -f /etc/ai-farm/exp/provider.compose.yaml config --quiet
af exp -f /etc/ai-farm/exp/provider.compose.yaml up -d --no-build --pull never --wait --wait-timeout 120
af exp exec -T academy python -c "import os,stat; p='/run/ai-farm/pilot.key'; s=os.stat(p); assert stat.S_ISREG(s.st_mode) and os.access(p,os.R_OK) and not (s.st_mode & 0o077)"
```

В панели проверьте профиль и отсутствие ключа в выдаче и логах. Healthcheck обращается к внутреннему HTTP. Первый реальный вызов — отдельный управляемый шаг [ACCEPTANCE.md](ACCEPTANCE.md). Для ротации подготовьте новый приватный файл, остановите или поставьте сессии на паузу, замените файл штатной процедурой секрета, пересоздайте контейнер с тем же томом и проверьте права без вывода содержимого. При утечке отзовите ключ у поставщика, зафиксируйте инцидент и проверьте расходы.

## 4. Резервное копирование и восстановление

Команда `academy.storage_admin backup` создаёт согласованный снимок SQLite и всех объектов, на которые ссылается схема 9–13. Сканирование удерживает блокировку публикации объектов. Для большого тома выделите окно обслуживания. Снимок схемы 8 содержит SQLite с исходными BLOB. Схемы 8–13 проверяются при восстановлении. Пароль панели и ключи API хранятся отдельно. Снимок содержит рабочие документы, поэтому храните его на защищённом отдельном разделе, включая ключ шифрования вне тома.

Пример для rootful Docker. Установите нужный том и свободное имя в каталоге снимков. Для rootless Docker проверьте отображение UID.

```bash
backup_dir=/var/backups/ai-farm/stable
volume=ai-farm-stable_academy-data
snapshot=before-0.8.8.tar
sudo install -d -o 10001 -g 10001 -m 0700 "$backup_dir"
sudo docker run --rm --network none --read-only --cap-drop ALL   --mount "type=volume,source=$volume,target=/data"   --mount "type=bind,source=$backup_dir,target=/snapshots"   --entrypoint python ai-academy:0.8.8 -m academy.storage_admin backup   --data /data --archive "/snapshots/$snapshot"
sudo sha256sum "$backup_dir/$snapshot"
```

Восстанавливайте в новый том. В примере первый контейнер проверяет снимок и сохраняет всю папку под `recovered`, второй переносит её в корень нового тома. Перед включением сети используйте синтетические данные или обеспечьте допуск рабочих документов.

```bash
restore_volume=ai-farm-restore_academy-data
! sudo docker volume inspect "$restore_volume" >/dev/null 2>&1 || exit 1
sudo docker volume create "$restore_volume"
sudo docker run --rm --network none --read-only --cap-drop ALL   --mount "type=volume,source=$restore_volume,target=/data"   --mount "type=bind,source=$backup_dir,target=/snapshots,readonly"   --entrypoint python ai-academy:0.8.8 -m academy.storage_admin restore   --data /data/recovered --archive "/snapshots/$snapshot"
sudo docker run --rm --network none --read-only --cap-drop ALL   --mount "type=volume,source=$restore_volume,target=/data"   --entrypoint python ai-academy:0.8.8 -c '
from pathlib import Path
root=Path("/data")
recovered=root/"recovered"
assert list(root.iterdir())==[recovered]
for child in recovered.iterdir():
    child.rename(root/child.name)
recovered.rmdir()
'
```

Подключите новый том к отдельному Compose-проекту с другим loopback-портом и профилями API, отключёнными до проверки. Панель выдаст новый пароль. Проверьте `/health`, ответ 401 без пароля и загрузку рабочего результата после входа. Прямой запуск Python в каталоге данных поддерживает `--require-auth`. [Лимиты и диагностика хранилища](ADVANCED-ENVIRONMENT-0.8.2.md)

### Отдельная защищённая копия ключей

Том `academy-secrets` содержит обычные файлы 0400 в каталоге 0700. Для защиты от доступа к диску используйте шифрованное хранилище хоста и ограничьте доступ администратора Docker. При переносе выпусков остановите внешние вызовы и изменения профилей. Согласуйте снимок SQLite с состоянием тома ключей. Пароль панели храните отдельно.

Пример отдельной копии для exp с шифрованием через `age` на хосте. Подставьте утверждённый публичный ключ и существующий закрытый каталог для снимков. Храните закрытый ключ расшифрования отдельно. Запускайте в Bash с доверенной учётной записи, которой доступна запись в целевой каталог.

```bash
set -o pipefail
umask 077
vault=ai-farm-exp_academy-secrets
target=/secure/backups/ai-farm-exp/keys-0.8.8.tar.age
recipient=AGE_PUBLIC_RECIPIENT
sudo docker volume inspect "$vault" >/dev/null
sudo docker run --rm --network none --read-only --cap-drop ALL   --mount "type=volume,source=$vault,target=/secrets,readonly"   --entrypoint tar ai-academy:0.8.8 -C /secrets -cf - . |
  age -r "$recipient" -o "$target"
sha256sum "$target"
```

Восстановление только базы оставляет управляемые профили без доступного ключа. Для первого восстановления предпочтительно ввести перевыпущенные ключи через панель и проверить историю и новые допуски. Для восстановления прежней пары «SQLite и ключи» оператор проверяет архив в закрытом контуре, создаёт пустой том и восстанавливает в него только файлы со случайными именами из 32 шестнадцатеричных символов. Затем проверяет UID 10001, права каталога 0700 и права файлов 0400. Подключайте этот том только к отдельной проверочной среде до приёмки. План восстановления должен включать отзыв лишних старых ключей и проверку доступа к копиям. Операцию с `age` следует воспроизвести на тестовом ключе в целевой инфраструктуре.

## Прямое обновление с 0.8.2 и возврат

1. Остановите принятие заданий. Дождитесь завершения активных вызовов, сохраните журнал неопределённых исходов. Запишите ID старого образа, имена томов по docker inspect, приватную конфигурацию и значения квот. Остановите старый сервис. Сохраните образ 0.8.2, файл окружения, отдельные ключи и пароль.
2. Выполните команды backup и проверки SHA-256 из раздела 4 на остановленном томе. Ожидается схема 9. Команда restore из того же раздела должна развернуть копию в новом томе. Проверьте владельца данных (UID 10001). Исходный том сохраните для возврата.
3. Подключите восстановленный том к отдельному Compose-проекту и используйте новый порт loopback. Укажите его явно через override volumes.academy-data.external=true и volumes.academy-data.name=<имя восстановленного тома>. Убедитесь через compose config, что путь базы находится в корне /data согласно шагу переноса из /data/recovered. Восстановите ключи в отдельный том, пароль поместите в /data/.panel-password с владельцем 10001 и правами 0600 либо получите новый пароль первого входа.
4. Запустите образ 0.8.8 с --no-build --pull never. При инициализации последовательно применяются bundle_control (10), orchestration (11), api_manager (12), control_center (13). Проверьте health, вход, PRAGMA user_version=13, PRAGMA integrity_check=ok, реестр прежних поручений, байты объектов и значения настроек. Повторите после рестарта. Промежуточные образы для испытанной базы не потребовались.
5. Если проверка не прошла, остановите новый проект. Поднимите прежний Compose с исходным образом 0.8.2 и сохранённым томом схемы 9 либо с заново восстановленной копией предмиграционного снимка и соответствующими секретами. Сверьте хеши и тестовое чтение. Операции, выполненные после переключения, требуют отдельной сверки. Открытие схемы 13 старой версией не является процедурой отката.

## 5. Обновление и откат с 0.8.6

1. Остановите новые запросы и зафиксируйте версию. Сделайте согласованные копии базы схемы 13 и тома ключей. Проверьте SHA-256.
2. Поднимите копию в отдельном Compose-проекте. 0.8.8 открывает схему 13 без миграции. Сверьте обучающие сессии, историю, реестр провайдеров, файлы и ZIP.
3. После приёмки загрузите 0.8.8 в нужный контур. Пройдите первый запуск из веб-интерфейса. Требования к отдельному допуску реальных запросов сохраняются. [Руководство оператора](USER-EXPERIENCE-0.8.7.md)
4. Для возврата запустите образ `ai-academy:0.8.6` со схемой 13 и утверждённой конфигурацией. Для проверки используйте свежую копию тома. При необходимости восстановите предрелизный снимок и согласованную копию ключей.

## 6. Продвижение навыков и знаний между средами

0.8.6 поддерживает NDJSON для разрешённых обучающих примеров и согласованный снимок рабочих данных. Выборочный обмен реестром отсутствует. Перенос выполняется оператором без прямой записи SQL.

1. В exp оформите карточку кандидата. Укажите ID и версию источника, хеш тела или декларации, происхождение, авторов, область и право на перенос, ревизии моделей, ссылку на пройденные испытания и ограничения. Оставьте в exp секреты, личные данные, закрытые задачи, историю и резервы. Согласуйте состав с владельцем данных.
2. **Память.** В stable предложите запись через «База знаний», выберите целевую область и добавьте происхождение. Другой уполномоченный оператор сверяет хеш, проверку и права и подтверждает запись. Сопоставьте ID исходной и целевой записи во внешнем журнале.
3. **Текстовый Skill.** В целевой роли, модуле и уровне создайте черновик практикой. Через «Новая версия» внесите согласованный текст, сохраните внешнюю связь версий, сдайте независимый экзамен и активируйте вручную. Стендовая проверка имитатором подтверждает только путь исполнения. Применимость к реальному исполнителю подтверждается разрешённой серией.
4. **Программный Skill.** В Skill Factory зарегистрируйте черновик из согласованной декларации, снова прогоните независимые проверки, сверьте хеш и утвердите. Сохраните предыдущую активную версию для отката.
5. Запишите оператора, второго проверяющего, время, сочетание ID, хеш и решение. При отзыве подтверждения верните прежнюю версию навыка. Для памяти штатное review закрывает только pending, поэтому согласуйте коррекцию новой версией и остановите использование проблемной установки, если нужна немедленная изоляция. Автоматический отзыв и подписанный обмен рассматриваются после пилота.

Экспорт обучающих примеров используйте только для ранее разрешённой цели. Полная копия базы нужна для аварийного восстановления одной среды. Для разработки используйте синтетический каталог и тестовые тома.


## Воспроизведение поставки

На чистом checkout ветки разработки Linux amd64 создайте образ из закреплённого базового слоя и проверьте тесты. Артефакты должны находиться вне checkout.

```bash
set -e -o pipefail
out=$(mktemp -d)
docker build --platform linux/amd64 -t ai-academy:0.8.8 .
docker save ai-academy:0.8.8 | gzip -n > "$out/ai-academy-linux-amd64.tar.gz"
python3 -m unittest discover -s tests -q
python3 scripts/package_release.py "$out"
(cd "$out" && sha256sum -c ai-farm-0.8.8-integration-security-audit.zip.sha256)
```
