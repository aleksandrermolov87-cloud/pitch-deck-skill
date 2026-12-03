#!/usr/bin/env python3
"""Create a disposable, synthetic two-slide board for browser acceptance tests."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from layout_review import build
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests/helpers"))
from reference_fixture import select_reference


def make(project):
    project = Path(project).resolve()
    project.mkdir(parents=True, exist_ok=True)
    (project / "prepared").mkdir(exist_ok=True)
    items = [
        {"id": "template-001", "title": "Ось показателей", "collection": "templates", "status": "reference"},
        {"id": "figma-01", "title": "Крупная типографика", "collection": "figma", "status": "reference"},
    ]
    (project / "library.json").write_text(json.dumps({"schemaVersion": 1, "items": items}, ensure_ascii=False))
    select_reference(project, project / "library.json")
    parts = [
        ("results", "Результаты квартала", "Доход вырос на 25%", "120 клиентов"),
        ("next", "Следующий шаг", "Запуск в декабре", "Цель на декабрь составляет 40 новых клиентов"),
    ]
    source = "\n\n".join(title + "\n" + first + ". " + second + "." for _, title, first, second in parts)
    (project / "source.md").write_text(source, encoding="utf-8")
    units = []
    for uid, title, first, second in parts:
        variants = []
        for vid, label, kind, ids, css, markup in [
            ("axis", "Открытая ось", "library", ["template-001"],
             'main{border-bottom:2px solid #c32330;display:flex;gap:28px;padding-bottom:24px}p{flex:1}',
             f'<h1>{title}</h1><main><p>{first}</p><p>{second}</p></main>'),
            ("editorial", "Крупная типографика", "figma", ["figma-01"],
             'h1{font-size:18px;color:#626267}p:first-of-type{font-size:36px;font-weight:700;line-height:1.15}',
             f'<h1>{title}</h1><p>{first}</p><p>{second}</p>'),
            ("split", "Две смысловые зоны", "mixed", ["template-001", "figma-01"],
             'main{display:grid;grid-template-columns:1fr 1fr;gap:24px}p:last-child{background:#f5f5f3;padding:20px;margin:0}',
             f'<h1>{title}</h1><main><p>{first}</p><p>{second}</p></main>'),
        ]:
            preview = f"prepared/{uid}-{vid}.html"
            (project / preview).write_text('<!doctype html><html lang="ru"><head><meta charset="utf-8"><style>'
                'body{font:22px Arial;color:#242426;background:#fff;padding:24px;margin:0}h1{font-size:25px;line-height:1.2}'
                + css + '</style></head><body>' + markup + '</body></html>', encoding="utf-8")
            variants.append({"id": vid, "label": label, "kind": kind, "sourceIds": ids,
                             "layoutKey": vid, "preview": preview})
        units.append({"id": uid, "title": title, "referenceIds": ["template-001"], "referenceUse": "Общая ось", "text": f"{title}\n{first}\n{second}", "variants": variants})
    spec = {"schemaVersion": 1, "title": "Проверка выбора компоновки", "contentFile": "source.md", "units": units}
    (project / "layout-spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    return build(project / "layout-spec.json", project / "out/choice-site", project / "library.json")


if __name__ == "__main__":
    print(json.dumps(make(sys.argv[1]), ensure_ascii=False))
