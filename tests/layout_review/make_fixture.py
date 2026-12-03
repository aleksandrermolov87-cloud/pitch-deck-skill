"""Generate an isolated selection from two real public reference pages."""

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from layout_review import build, reference_options


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def make(project, render=True):
    project = Path(project).resolve()
    project.mkdir(parents=True, exist_ok=True)
    ids = ["template-097", "figma-08"]
    offer = reference_options(project, ids, [])
    write(
        project / "data/reference-choice.json",
        dict(
            schemaVersion=1,
            choiceSource="user",
            offerHash=offer["offerHash"],
            referenceIds=ids,
        ),
    )
    units = []
    for uid, title, body, options in (
        ("results", "Результат проверки", "Проверка завершена", ids),
        ("next", "Дальнейшие шаги", "Повторим наблюдение", ids[:1]),
    ):
        variants = []
        for key in options:
            title_id, body_id = ("2", "5") if key == "template-097" else ("42", "39")
            variants.append(
                dict(
                    referenceId=key,
                    fields={title_id: title, body_id: body},
                    omitUnmappedText=True,
                )
            )
        units.append(
            dict(id=uid, title=title, text=title + "\n" + body, variants=variants)
        )
    spec = dict(
        schemaVersion=2,
        title="Проверка выбора",
        contentFile="data/source.md",
        units=units,
    )
    (project / "data/source.md").write_text("\n\n".join(u["text"] for u in units))
    write(project / "layout-spec.json", spec)
    if render:
        return build(project / "layout-spec.json", project / "out/choice-site")
    return spec


if __name__ == "__main__":
    print(json.dumps(make(sys.argv[1]), ensure_ascii=False))
