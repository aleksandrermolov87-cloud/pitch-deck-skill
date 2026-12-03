# Нативные страницы сверяются с выбранными исходниками в доске согласования. Для компонентных
# дек проверяется имя компонента в fields.json или причина собственной раскладки.
# Запуск: $SKILL/.venv/bin/python -I library_check.py <src-проекта> [--json report.json]
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPT = {'cover'}            # обложку собирает шапка и 3D-объект: компонента обложки в библиотеке нет


def native_choices(project):
    # Reuse the board validator, including its registry, source hashes and user decision.
    sys.path.insert(0, os.path.join(SKILL, 'scripts'))
    from layout_review import read_json, require, safe_path, verify_inputs

    meta = project / 'deck.json'
    config = read_json(meta)[0].get('layoutReview', {}) if meta.is_file() else {}
    require(isinstance(config, dict), 'layoutReview must be an object')
    manifest = safe_path(project, config.get('manifest', 'out/choice-site/manifest.json'), 'manifest')
    require(manifest.name == 'manifest.json', 'board manifest must be named manifest.json')
    decision = safe_path(project, config.get('decision', 'out/choice-site/choices.json'), 'decision')
    _, _, _, picked, _ = verify_inputs(project, manifest.parent, decision)
    return [(unit['id'], variant['id'], variant['kind']) for unit, variant, _ in picked]


ap = argparse.ArgumentParser()
ap.add_argument('src')
ap.add_argument('--json')
a = ap.parse_args()

man = os.path.join(a.src, 'out', 'slides.json')
if not os.path.isfile(man):
    sys.exit(f'нет {man}: соберите деку (node build.js)')
with open(man, encoding='utf-8') as file:
    slides = json.load(file)

# каталог: строка таблицы «| вопрос | `компонент` [+ `компонент`] | `архетип` | …»
by_arch = {}
for line in open(os.path.join(SKILL, 'components', 'README.md'), encoding='utf-8'):
    m = re.match(r'\|[^|]+\|\s*((?:`\w+`(?:\s*\+\s*)?)+)\s*\|\s*`([\w-]+)`\s*\|', line)
    if m:
        for comp in re.findall(r'`(\w+)`', m.group(1)):
            by_arch.setdefault(m.group(2), []).append(comp)
# Машинный каталог включает nativeChart, чья строка README имеет несколько архетипов.
with open(os.path.join(SKILL, 'components', 'fields.json'), encoding='utf-8') as f:
    known = {name for name in json.load(f) if not name.startswith('_')}

errors, warns, rows = [], [], []
native = (Path(a.src) / 'out/native-export.json').exists() or any(
    s.get('archetype') == 'native-reference' and not s.get('hidden') for s in slides
)
choices = None
if native:
    try:
        choices = native_choices(Path(a.src).resolve())
        if len(choices) != len(slides):
            errors.append('число нативных слайдов отличается от согласованной компоновки')
    except (ValueError, KeyError, TypeError, OSError, ImportError, subprocess.SubprocessError) as error:
        errors.append(f'источники нативных слайдов не подтверждены: {error}')
else:
    slides = [s for s in slides if not s.get('hidden')]

content = [s for s in slides if native or s.get('archetype') not in EXEMPT]
covered = provided = custom = 0
for position, s in enumerate(slides, 1):
    n, arch, lib, why = s.get('n', position), s.get('archetype') or '', s.get('lib') or [], (s.get('custom') or '').strip()
    if native:
        if choices is None:
            rows.append((n, arch, 'источник не подтверждён', ''))
            continue
        choice = s.get('layoutChoice')
        if position <= len(choices):
            unit, ref, kind = choices[position - 1]
            if (s.get('n') == position and arch == 'native-reference' and not s.get('hidden') and lib == [ref]
                    and choice == {'unitId': unit, 'variantId': ref}):
                if kind == 'provided':
                    provided += 1
                    rows.append((n, arch, ref, 'страница пользователя'))
                else:
                    covered += 1
                    rows.append((n, arch, ref, 'библиотека Figma' if kind == 'figma' else 'библиотека шаблонов'))
                continue
        errors.append(f'слайд {n}: источник {lib} не соответствует выбранной странице на позиции {position}')
        rows.append((n, arch, 'источник не подтверждён', ''))
        continue
    have = by_arch.get(arch, [])
    if arch in EXEMPT:
        rows.append((n, arch, 'исключение', ''))
        continue
    if lib:
        unknown = sorted(set(lib) - known)
        if unknown:
            errors.append(f'слайд {n}: неизвестные компоненты библиотеки: {", ".join(unknown)}. Проверьте имена в components/README.md')
            rows.append((n, arch, '+'.join(lib), 'неизвестный компонент'))
            continue
        covered += 1
        rows.append((n, arch, '+'.join(lib), ''))
        continue
    if not why:
        hint = f'в библиотеке для «{arch}» есть {", ".join(have)}' if have else 'подберите компонент по вопросу зрителя в components/README.md'
        errors.append(f'слайд {n} «{s.get("title", "")[:50]}»: собран без компонента библиотеки и без причины ({hint}). Используйте компонент или верните custom: «почему не подошёл»')
        rows.append((n, arch, '—', 'нет причины'))
    else:
        custom += 1
        if have:
            warns.append(f'слайд {n}: своя раскладка, хотя для «{arch}» в библиотеке есть {", ".join(have)}. Причина: «{why}». Если причина в виде, сделайте новый компонент (components/README.md → «Как пополнять библиотеку»)')
        rows.append((n, arch, 'своя', why))

share = covered / len(content) if content else 1.0
for r in rows:
    print(f'  слайд {r[0]:>2} {r[1]:<22} {r[2]}' + (f' — {r[3]}' if r[3] else ''))
for w in warns:
    print('[WARN]', w)
for e in errors:
    print('[ERR]', e)
print(f'\nсодержательных слайдов {len(content)}, из библиотеки {covered} ({share:.0%}), страниц пользователя {provided}, своих с причиной {custom}, с ошибками {len(errors)}')
if a.json:
    json.dump({'slides': len(content), 'library': covered, 'provided': provided, 'share': share, 'errors': errors, 'warnings': warns}, open(a.json, 'w'), ensure_ascii=False, indent=1)
sys.exit(1 if errors else 0)
