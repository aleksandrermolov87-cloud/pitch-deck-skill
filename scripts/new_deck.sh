#!/bin/zsh
# Новый проект деки из заготовки: zsh new_deck.sh <папка> "<Название деки>" [файл-имя] ['<ответы планировщика>']
# Пример: zsh new_deck.sh src-инвесторы "Страховая платформа: раунд A" Платформа_раунд_A '{"topic":"Раунд A платформы","slides":10,"3d":true}'
# Ответы на обязательные вопросы этапа 0 (тема, число слайдов или "auto", нужны ли 3D) пишутся в deck.json → plan;
# без них plan пустой, и plan_check.py не пропустит деку, пока ответы не записаны.
set -e
setopt pipefail
SKILL="${0:A:h:h}"
DIR="$1"; TITLE="$2"; NAME="${3:-${TITLE// /_}}"; PLAN="${4:-}"
[ -n "$DIR" ] && [ -n "$TITLE" ] || { echo "usage: new_deck.sh <папка> \"<Название>\" [имя-файла]"; exit 1; }
# имя папки и файла: буквы, цифры, «_», «-», «.» — без кавычек, пробелов и путей наверх
case "$DIR" in .*|*/*|*\\*|*\'*|*\"*|*\`*|*\$*|*\ *|*\;*|*\&*|*\|*) echo "папка: без пробелов, кавычек, / и спецсимволов (получено: $DIR)"; exit 1 ;; esac
NAME="${NAME//[\/\\\'\"\`\$;&|<>]/_}"; NAME="${NAME#.}"
[ -e "$DIR" ] && { echo "$DIR уже существует, выберите другую папку"; exit 1; }
[ -z "$PLAN" ] || node -e 'JSON.parse(process.argv[1])' "$PLAN" 2>/dev/null || { echo "ответы планировщика — JSON вида {\"topic\":\"…\",\"slides\":10|\"auto\",\"3d\":true|false}"; exit 1; }
cp -R "$SKILL/templates/deck-starter" "$DIR"
node "$SKILL/templates/deck-starter/layout-review.js" migrate "$DIR" >/dev/null
mkdir -p "$DIR/img/3d" "$DIR/user-edits" "$DIR/out"
mkdir -p "$DIR/data"
# Exact snapshot of the active review registry; no fixture decision is copied.
cp "$SKILL/reference/curated-library/catalog.json" "$DIR/data/approved-library.json"
cp "$DIR/data/brief.md" "$DIR/data/source.md"
chmod +x "$DIR/render.sh"
node -e 'const fs=require("fs"),f=process.argv[1],d=JSON.parse(fs.readFileSync(f,"utf8"));d.title=process.argv[2];d.name=process.argv[3];
let p={topic:"",slides:null,"3d":null};if(process.argv[4]){try{p=JSON.parse(process.argv[4])}catch(e){console.error("ответы планировщика — JSON вида {\"topic\":\"…\",\"slides\":10|\"auto\",\"3d\":true|false}");process.exit(1)}}
d.plan={topic:p.topic??"",slides:p.slides??null,"3d":p["3d"]??null};fs.writeFileSync(f,JSON.stringify(d,null,2)+"\n")' "$DIR/deck.json" "$TITLE" "$NAME" "$PLAN"
# pptxgenjs ставит setup.sh в папку скилла; проект ссылается на него
[ -d "$SKILL/node_modules/pptxgenjs" ] || zsh "$SKILL/scripts/setup.sh" >/dev/null
ln -s "$SKILL/node_modules" "$DIR/node_modules"
# шрифт бренда не установлен — проект собирается на запасном шрифте из config.json (и это видно в render.sh: font=false)
BF=$(zsh "$SKILL/scripts/jget.sh" "$DIR/theme.json" font.regular)
if ! zsh "$SKILL/scripts/doctor.sh" --font "$BF"; then
  FB=$(zsh "$SKILL/scripts/jget.sh" "$SKILL/config.json" font_fallback Arial)
  node -e 'const fs=require("fs"),f=process.argv[1],t=JSON.parse(fs.readFileSync(f,"utf8"));t.font.regular=process.argv[2];t.font.thin=process.argv[2];fs.writeFileSync(f,JSON.stringify(t,null,2)+"\n")' "$DIR/theme.json" "$FB"
  echo "шрифт «$BF» не установлен: проект собирается на «$FB». Поставьте шрифт бренда и верните его в theme.json"
fi
# Background assets are independent of slide copy. Do not execute slides.js here.
(cd "$DIR" && "$SKILL/.venv/bin/python" -I bg.py >/dev/null)
# impeccable: интервал 1,2 только у однострочных подписей в фиксированных боксах (многострочные build.js поднимает до 1,1).
# Исключение с причиной ставится для обеих тем новой деки; если impeccable не установлен — пропускаем.
if zsh "$SKILL/scripts/impeccable.sh" --where >/dev/null 2>&1; then
  for f in "$DIR/out/deck.html" "$DIR/out-light/deck.html"; do
    zsh "$SKILL/scripts/impeccable.sh" hooks ignore-value tight-leading "*" --file "$f" \
      --reason "Claude: line-height 1.2 only on single-line slide labels in fixed PPTX boxes; multi-line boxes are raised to 1.32 by build.js" >/dev/null 2>&1 || true
  done
fi
cat > "$DIR/README.md" <<EOF
# $TITLE

Сохраните бриф в \`data/brief.md\`. Команды выполняются из папки проекта.

1. Покажите исходные страницы через \`"$SKILL/.venv/bin/python" -I "$SKILL/scripts/layout_review.py" references . <ID…>\`. Откройте ссылку из команды \`"$SKILL/.venv/bin/python" -I "$SKILL/scripts/layout_review.py" serve .\`. Подтверждение на странице сохраняет выбор в проекте.
2. Подготовьте текст в \`data/source.md\` и спецификацию \`layout-spec.json\`. Создайте варианты на основе выбранных страниц через \`"$SKILL/.venv/bin/python" -I "$SKILL/scripts/layout_review.py" build layout-spec.json --out out/choice-site\`.
3. Дождитесь появления вариантов в той же вкладке. Пользователь отмечает макеты и скачивает PowerPoint. При автономной работе откройте \`out/choice-site/index.html\` и сохраните решение как \`out/choice-site/choices.json\`.
4. Выполните \`node build.js\`. Команда собирает редактируемый PowerPoint из одобренных страниц и сохраняет их HTML-превью в \`out/deck.html\`. Имя PPTX можно задать через \`OUTFILE\`. При явном \`THEME=light\` копия HTML также доступна в \`out-light/deck.html\`. Оформление страниц соответствует выбранным оригиналам.
5. Проверьте собранные файлы через \`node layout-review.js check .\`. После изменения текста или исходных страниц повторите показ вариантов и получите актуальное решение.

Для перенесённого проекта можно задать \`PITCH_SKILL\` с абсолютным путём к установке pitch-deck-skill версии 1.18 или новее.
EOF
echo "ok: $DIR. Следующий шаг: выбрать исходные референсы"
