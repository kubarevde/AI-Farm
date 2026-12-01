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
sha256sum -c ai-farm-0.8.0-computer-environment.zip.sha256
unzip ai-farm-0.8.0-computer-environment.zip
cd ai-academy
sha256sum -c SHA256SUMS
sudo install -d -m 0755 /opt/ai-farm/releases/0.8.0
sudo cp -a . /opt/ai-farm/releases/0.8.0/
sudo docker load -i ai-academy-linux-amd64.tar.gz
sudo docker image inspect ai-academy:0.8.0 --format '{{.Id}} {{.Os}}/{{.Architecture}}'
```

## 2. Три среды

| Среда | Compose project | Точка входа на ВМ | Том по умолчанию | Назначение |
|---|---|---|---|---|
| stable | `ai-farm-stable` | `127.0.0.1:8765` | `ai-farm-stable_academy-data` | Закреплённый образ и подтверждённый опыт |
| exp | `ai-farm-exp` | `127.0.0.1:8766` | `ai-farm-exp_academy-data` | Пилот, отдельные разрешённые профили и бюджет |
| dev | `ai-farm-dev` | `127.0.0.1:8767` | `ai-farm-dev_academy-data` | Имитатор, синтетические данные, тесты |

Команды далее выполняются оператором в Bash. Шаблоны команд рассчитаны на обычный rootful Docker без userns-remap. При rootless или userns-remap проверьте UID внутри контейнера и примените соответствующее отображение UID к файлу ключа. На общем хосте разные проекты изолируют тома и bridge-сети, а loopback ограничивает сетевую публикацию. Доступ к loopback есть у локальных пользователей. Для независимых зон доверия используйте отдельные VM или отдельные защитные контуры, согласованные по аудиту. Разработчик с доступом к Docker daemon получает доступ к другим средам этого daemon.

```sh
RELEASE=/opt/ai-farm/releases/0.8.0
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

Проверьте `af exp ps`, `af exp config --volumes` и фактические точки подключения через `sudo docker inspect "$(af exp ps -q academy)"`. Ищите отдельный именованный том, отдельную сеть и привязку 127.0.0.1. Для dev изменённые образы получают отдельный тег по commit и отдельный Compose-файл под контролем разработчика. Тег `ai-academy:0.8.0` зарезервирован под выпуск. Если разработчик работает на общей VM без Docker-прав, он запускает модуль из checkout с отдельным каталогом данных и синтетическими тестами. Команду `python3.12 -m academy --host 127.0.0.1 --port 8767 --data ./data` применяйте при свободном порте и очищенном окружении профилей.

## 3. Настройка внешнего API в exp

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

База `/data/academy.sqlite3` работает в WAL. Используйте SQLite Backup API для согласованного снимка. Храните его отдельно по средам с правами 0600, затем копируйте на защищённое хранилище вне VM. Утвердите период, хранение и RPO/RTO у оператора. Секреты и конфигурация хранятся отдельным способом. Скриншоты, промпты и SQLite могут содержать данные пилота.

Пример резервного копирования stable в Bash. Уникальный файл создаётся внутри тома, передаётся на хост, затем удаляется из контейнера. При прерывании проверьте и удалите только конкретный временный файл.

```sh
set -o pipefail
stamp=$(date -u +%Y%m%dT%H%M%SZ)
name="stable-$stamp.sqlite3"
af stable exec -T academy python -c '
import os, sqlite3, sys, tempfile
fd, path = tempfile.mkstemp(dir="/data", prefix="backup-", suffix=".sqlite3")
os.close(fd)
try:
    with sqlite3.connect("file:/data/academy.sqlite3?mode=ro",uri=True) as src, sqlite3.connect(path) as dst:
        src.backup(dst)
        assert dst.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert dst.execute("PRAGMA foreign_key_check").fetchall() == []
    with open(path, "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            sys.stdout.buffer.write(chunk)
finally:
    os.unlink(path)
' | sudo sh -c 'umask 077; set -C; cat > "$1"' sh "/var/backups/ai-farm/stable/$name.part" &&
sudo mv -T "/var/backups/ai-farm/stable/$name.part" "/var/backups/ai-farm/stable/$name"
sudo sha256sum "/var/backups/ai-farm/stable/$name"
```

Восстанавливайте в **новый** Compose project, с новым томом и свободным loopback-портом. Убедитесь, что проект `ai-farm-restore` отсутствует. Используйте шаблон stable без API и не подключайте override с секретом. Переменная BACKUP указывает на проверенную локальную копию. Команда записывает только в пустой том, тестирует целостность и атомарно публикует файл базы.

```sh
set -o pipefail
BACKUP=/var/backups/ai-farm/stable/ACTUAL_BACKUP.sqlite3
restore() {
  sudo ACADEMY_PORT=18765 docker compose -p ai-farm-restore --env-file "$RELEASE/deploy/stable.env.example" -f "$RELEASE/compose.yaml" "$@"
}
sudo docker volume ls --filter name=ai-farm-restore
sudo cat "$BACKUP" | restore run --rm -T --no-deps --pull never --entrypoint python academy -c '
import os, shutil, sqlite3, sys
from pathlib import Path
db=Path("/data/academy.sqlite3")
if any(db.parent.iterdir()):
    sys.exit("Restore requires an empty volume")
tmp=db.with_suffix(".restore")
try:
    os.umask(0o077)
    with tmp.open("xb") as f:
        shutil.copyfileobj(sys.stdin.buffer,f)
    with sqlite3.connect("file:"+str(tmp)+"?mode=ro",uri=True) as con:
        assert con.execute("PRAGMA integrity_check").fetchall()==[("ok",)]
        assert con.execute("PRAGMA foreign_key_check").fetchall()==[]
        assert con.execute("PRAGMA user_version").fetchone()[0]==8  # Для пробной миграции со снимка 0.7.0 укажите 7.
    tmp.rename(db)
finally:
    tmp.unlink(missing_ok=True)
'
restore up -d --no-build --pull never --wait --wait-timeout 120
curl -fsS http://127.0.0.1:18765/health
```

Сравните схему, количество записей, образцы Skills и памяти, состояние паузы и исходные идентификаторы задач. Проверьте показания журнала. Если обслуживается выпуск с другой схемой, проверяйте снимок в версии, которая его создала. Продвижение восстановленного тома в stable выполняет оператор в окно обслуживания после остановки старой установки и контроля доступов. Храните прежний том до подтверждения. Для удаления пробного контейнера можно выполнить `restore down`; том останется для разбора.

## 5. Обновление и откат

1. Зафиксируйте коммит, хеш образа, текущую схему и конфигурацию. Закройте внешние запуски, дождитесь завершения активных шагов или используйте паузу. Сделайте снимок до обновления.
2. Проверьте новый образ на копии в изолированном проекте. Сверьте `user_version`, целостность, внешние ключи, память, активные Skills, историю, резерв и остановку. При переходе с 0.7.0 ожидается схема 8. Проверьте запуск и выгрузку DOCX на синтетическом файле. Для возврата к 0.7.0 используйте его образ и снимок схемы 7 до миграции. База 0.8.0 включает документы и артефакты. Сохраните её копию и выгрузите подтверждённые результаты при откате. См. [сценарий рабочих пространств](COMPUTER-ENVIRONMENT-0.8.md).
3. Остановите исходный сервис. Переключите RELEASE на новый каталог и загрузите проверенный образ, сохраните имя проекта и том. Запустите соответствующий Compose с тем же набором явных файлов. Проверьте health и офлайн-приёмку. Верните допуск внешних вызовов по решению оператора.
4. При ошибке остановите новую версию, сохраните копию для анализа, запустите прежний образ с отдельным томом из резерва до обновления. Прежний бинарный выпуск может не читать новую схему. Согласуйте обработку записей между точкой снимка и инцидентом.

## 6. Продвижение навыков и знаний между средами

0.8.0 поддерживает NDJSON для разрешённых обучающих примеров и полный backup SQLite. Выборочный обмен реестром отсутствует. Перенос выполняется оператором без прямой записи SQL.

1. В exp оформите карточку кандидата. Укажите ID и версию источника, хеш тела или декларации, происхождение, авторов, область и право на перенос, ревизии моделей, ссылку на пройденные испытания и ограничения. Оставьте в exp секреты, личные данные, закрытые задачи, историю и резервы. Согласуйте состав с владельцем данных.
2. **Память.** В stable предложите запись через «База знаний», выберите целевую область и добавьте происхождение. Другой уполномоченный оператор сверяет хеш, проверку и права и подтверждает запись. Сопоставьте ID исходной и целевой записи во внешнем журнале.
3. **Текстовый Skill.** В целевой роли, модуле и уровне создайте черновик практикой. Через «Новая версия» внесите согласованный текст, сохраните внешнюю связь версий, сдайте независимый экзамен и активируйте вручную. Стендовая проверка имитатором подтверждает только путь исполнения. Применимость к реальному исполнителю подтверждается разрешённой серией.
4. **Программный Skill.** В Skill Factory зарегистрируйте черновик из согласованной декларации, снова прогоните независимые проверки, сверьте хеш и утвердите. Сохраните предыдущую активную версию для отката.
5. Запишите оператора, второго проверяющего, время, сочетание ID, хеш и решение. При отзыве подтверждения верните прежнюю версию навыка. Для памяти штатное review закрывает только pending, поэтому согласуйте коррекцию новой версией и остановите использование проблемной установки, если нужна немедленная изоляция. Автоматический отзыв и подписанный обмен рассматриваются после пилота.

Экспорт обучающих примеров используйте только для ранее разрешённой цели. Полная копия базы нужна для аварийного восстановления одной среды. Для разработки используйте синтетический каталог и тестовые тома.
