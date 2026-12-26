# Brom Agent Tools — доработка Брома

Клиентская доработка для работы с 1С через Бром в режиме чтения. В комплекте Python SDK, CLI для Windows и MCP-сервер через stdio. Клиент использует установленное расширение Брома и библиотеку `pybrom`.

- Оригинальный продукт ITworks: [Бром](https://brom.itworks.group/).
- [Документация оригинального клиента Python](https://brom.itworks.group/documentation/python/).
- [Репозиторий оригинального pybrom](https://git.albus.keenetic.pro/Python/brom), указанный в метаданных пакета.

## Установка и запуск

Из корня репозитория в PowerShell:

```powershell
python -m pip install -r tools/requirements-brom.txt
Copy-Item .dev.env.example .dev.env
```

Заполните `IBServer_PUBLISH_URL`, `IBServer_USER` и `IBServer_PASSWORD` в локальном `.dev.env`. Укажите базовый URL публикации. Используйте выданную вам учётную запись с правами чтения. Затем проверьте соединение и выполните простой запрос:

```powershell
.\tools\brom-query.ps1 --target work ping
.\tools\brom-query.ps1 --target work query --typed-json --query 'ВЫБРАТЬ 1 КАК Проверка'
```

Для MCP установите `tools/requirements-brom-mcp.txt`. Укажите в MCP-клиенте команду `python` и аргументы с абсолютным путём к `tools/brom_mcp.py`, затем `--target work`. Постоянный кеш выключен по умолчанию.

Проверенная комбинация: Python 3.13, `pybrom==1.1.11` и расширение Брома `1.0.0.6`.

## Расширение Бром для 1С

Клиент рассчитан на расширение Брома `1.0.0.6` из этого репозитория: в нём есть операции метаданных, списка расширений, карточек дополнительных отчётов и контекста доступа.

- Установочный файл: [`extension/Бром.cfe`](extension/Бром.cfe)
- Исходники выгрузки конфигуратора: [`extension/src`](extension/src)

Установка в информационную базу и публикация веб-сервиса `brom_api` выполняются администратором. Порядок установки расширения и публикации описан в [инструкции ITworks](https://brom.itworks.group/documentation/extension/installation/). Оригинальный продукт: [Бром](https://brom.itworks.group/).

Если в базе уже стоит другая версия Брома, сначала сверьте WSDL. Список объявленных операций можно проверить через `BromReadOnlyClient.capabilities()` или инструмент MCP `capabilities`.

## Тесты

```powershell
Set-Location tools
python -m unittest discover -s brom_client -v
```
