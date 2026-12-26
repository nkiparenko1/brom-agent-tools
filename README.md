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

Проверенная комбинация: Python 3.13, `pybrom==1.1.11` и расширение Брома `1.0.0.6`. Расширение 1С устанавливается отдельно.

## Расширение Бром для 1С

Если Бром уже установлен в вашей базе 1С, достаточно настроить клиент и проверить соединение. Для новой установки администратор может получить файл `.cfe` через раздел «Скачать» на [официальном сайте ITworks](https://brom.itworks.group/) и следовать [инструкции по установке и публикации веб-сервиса](https://brom.itworks.group/documentation/extension/installation/).

В этом репозитории поставляется клиентская доработка. Доступность расширенных метаданных и других операций зависит от WSDL установленного расширения. Список объявленных операций можно проверить через `BromReadOnlyClient.capabilities()` или инструмент MCP `capabilities`.

## Тесты

```powershell
Set-Location tools
python -m unittest discover -s brom_client -v
```
