# Развёртывание AI Farm при Windows Server 2019

Релиз 0.5.0 содержит образ Linux amd64. Skill Factory проверяет Linux amd64 и устанавливает seccomp перед выполнением инструмента. Сервер также использует Unix-блокировку каталога данных. Для готового выпуска используйте Docker Engine и Compose внутри Ubuntu Server 24.04 LTS amd64.

Docker Desktop не поддерживает Windows Server 2019. Windows Server 2019 LTSC имеет номер сборки 17763, а Microsoft указывает для WSL 2 на Windows Server порог 18362. Docker Engine в режиме Windows-контейнеров рассчитан на Windows-образы. [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/), [Microsoft о WSL на Windows Server](https://learn.microsoft.com/en-us/windows/wsl/install-on-server), [Сборки Windows Server](https://learn.microsoft.com/en-us/windows-server/get-started/windows-server-release-info)

## Если Windows-ВМ используется для других сервисов

Разместите AI Farm в отдельной Ubuntu-ВМ рядом с Windows-ВМ на внешнем гипервизоре. Запросите у администратора доступ к консоли, постоянный виртуальный диск и SSH-доступ. Если Ubuntu видна только из Windows, используйте существующий разрешённый маршрут. Windows может служить SSH jump host, если OpenSSH и перенаправление уже настроены и разрешены. [Инструкция для Ubuntu](DEPLOYMENT.md)

## Если доступна только текущая Windows-ВМ

Уточните у владельца гипервизора, поддерживается ли вложенная виртуализация для этой ВМ и можно ли передать ей расширения процессора. Настройку выполняет администратор внешнего гипервизора. Для Hyper-V требования зависят от процессора, версии внешнего хоста и конфигурации ВМ. Если внешним хостом служит Hyper-V, для подтверждения на хосте можно запросить вывод `Get-VMProcessor -VMName '<Windows-ВМ>' | Select-Object ExposeVirtualizationExtensions`. Смена настройки может требовать остановки Windows-ВМ, поэтому её согласуют с владельцем. [Вложенная виртуализация Hyper-V](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/enable-nested-virtualization)

При подтверждённой поддержке вложенной виртуализации создайте Ubuntu-гостя внутри Windows-ВМ. До развёртывания проверьте запуск гостя, сохранность виртуального диска после перезапуска, сетевой маршрут и SSH. Если провайдер не предоставляет вложенную виртуализацию, для готового выпуска потребуется отдельная Linux-ВМ.

## Затем внутри Ubuntu

1. Возьмите ZIP и контрольную сумму со страницы релиза 0.5.0. Проверьте сумму и загрузите вложенный образ.
2. Настройте Compose и запустите офлайн-приёмку с имитатором. Сетевые порты панели остаются привязаны к loopback внутри Ubuntu, а доступ идёт через SSH-туннель.
3. Открывайте Codex в checkout на Ubuntu. Для обновлений сверяйте тег и используйте инструкции в `AGENTS.md`. [Релиз](https://github.com/kubarevde/AI-Farm/releases/tag/v0.5.0), [Развёртывание](DEPLOYMENT.md), [Приёмка](ACCEPTANCE.md)

Пример туннеля с рабочей станции при прямом доступе к Ubuntu и при уже настроенном jump host соответственно:

```sh
ssh -N -L 8765:127.0.0.1:8765 user@UBUNTU
ssh -N -J user@WINDOWS -L 8765:127.0.0.1:8765 user@UBUNTU
```
