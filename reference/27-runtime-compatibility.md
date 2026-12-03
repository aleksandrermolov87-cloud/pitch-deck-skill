# Codex, Claude Code и ZCode Agent

Один SKILL.md и одна библиотека используются во всех трёх клиентах. `$SKILL` всегда означает папку реально прочитанного SKILL.md; пути автора не нужны.

| Клиент | Новая установка | Вызов |
|---|---|---|
| Codex | ~/.agents/skills/pitch-deck-skill | $pitch-deck-skill |
| Claude Code | ~/.claude/skills/pitch-deck-skill | /pitch-deck-skill |
| ZCode Agent | ~/.zcode/skills/pitch-deck-skill | $pitch-deck-skill |

В ZCode после установки обнови Settings → Skills → Refresh. Уже установленный навык можно импортировать через Import → Symlink, сохранив одну общую копию. Инструкции: [установка](../docs/install-zcode.md), [MCP](../docs/configuration.md#mcp-в-zcode-agent).

Используй доступные инструменты файлов и терминала текущего клиента. Для управления приложениями прочитай встроенный Computer Use; для веб-страниц — Browser Use. Не воспроизводи чужие названия API, request_access или SendUserFile, если таких инструментов нет. Готовые PDF/PPTX передавай как файлы и ссылки в формате текущего клиента.

Codex image_gen не предполагается в ZCode. Генератор выбирается по фактически доступным инструментам; MagicPatterns применяется только после настройки и входа, при отсутствии генератора используются готовые ресурсы и редактируемая векторная графика. Скрипт mcp_setup.sh --check --client zcode проверяет запись конфигурации, не подключённость инструмента, и не меняет настройки других клиентов. Setup и updater с --no-mcp не добавляют серверы.

Для адаптации готовой страницы в Codex, Claude Code и ZCode используй [нативный маршрут выбора](32-layout-choice.md). Превью строится из того же PowerPoint, что и финальная страница. Для рендера требуются LibreOffice Impress и Poppler, для фирменных шрифтов нужен лицензированный пакет пользователя.
