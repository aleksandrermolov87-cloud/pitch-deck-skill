"""CLI contract tests: real prepared previews, no auto-generated decisions."""
import copy
import base64
import hashlib
import html
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/helpers"))
from reference_fixture import select_reference

CLI = ROOT / "scripts/layout_review.py"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class LayoutReviewCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "project"
        self.project.mkdir()
        (self.project / "data").mkdir()
        (self.project / "prepared").mkdir()
        self.site = self.project / "out/choice-site"
        self.source = self.project / "data/source.md"
        self.text = "Доход вырос на 25% при 120 клиентах"
        self.source.write_text("# Проверка\n\n" + self.text + "\n", encoding="utf-8")
        self.library = self.project / "data/library.json"
        self.write_json(self.library, {"schemaVersion": 1, "items": [
            {"id": "template-001", "title": "Ось", "collection": "templates", "status": "reference"},
            {"id": "figma-01", "title": "Редакционный", "collection": "figma", "status": "reference"},
            {"id": "template-002", "title": "Запрещённый", "collection": "templates", "status": "exclude"},
        ]})
        select_reference(self.project, self.library)
        variants = []
        for name, kind, ids, markup in [
            ("axis", "library", ["template-001"], "article"),
            ("editorial", "figma", ["figma-01"], "section"),
            ("split", "mixed", ["template-001", "figma-01"], "main"),
        ]:
            preview = "prepared/" + name + ".html"
            (self.project / preview).write_text(
                '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
                '<style>body{font:24px sans-serif;color:#252525;background:#fff}</style>'
                f'</head><body><{markup}><p>{html.escape(self.text)}</p></{markup}></body></html>',
                encoding="utf-8")
            variants.append({"id": name, "label": name.title(), "kind": kind,
                             "sourceIds": ids, "layoutKey": name, "preview": preview})
        self.spec = {"schemaVersion": 1, "title": "Выбор компоновки", "contentFile": "data/source.md",
                     "units": [{"id": "results", "title": self.text, "referenceIds": ["template-001"], "referenceUse": "Общая ось", "text": self.text, "variants": variants}]}
        self.spec_file = self.project / "layout-spec.json"
        self.write_json(self.spec_file, self.spec)

    def write_json(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(CLI), *map(str, args)],
                              text=True, capture_output=True, cwd=self.project)

    def build(self):
        self.write_json(self.spec_file, self.spec)
        return self.run_cli("build", self.spec_file, "--out", self.site, "--library", self.library)

    def built(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads((self.site / "manifest.json").read_text())

    def decision(self, manifest=None):
        manifest = manifest or json.loads((self.site / "manifest.json").read_text())
        return {"schemaVersion": 1, "choiceSource": "user", "boardId": manifest["boardId"],
                "contentHash": manifest["contentHash"], "libraryHash": manifest["libraryHash"],
                "manifestHash": digest(self.site / "manifest.json"),
                "choices": {u["id"]: u["variants"][0]["id"] for u in manifest["units"]},
                "comments": {"results": "Берём ось"}, "exportedAt": "2026-11-30T12:00:00.000Z"}

    def check(self, decision=None):
        path = self.project / "choices.json"
        self.write_json(path, decision or self.decision())
        return self.run_cli("check", self.site, "--decision", path, "--project", self.project)

    def assert_rejected(self, result, phrase=None):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if phrase:
            self.assertIn(phrase, result.stderr)

    def test_options_need_current_user_reference_decision(self):
        decision = self.project / "data/reference-choice.json"
        value = json.loads(decision.read_text())
        decision.unlink()
        self.assert_rejected(self.build(), "reference choice")
        for edits in ({"referenceIds": []}, {"referenceIds": ["unknown"]}, {"choiceSource": "agent"},
                      {"offerHash": "0"*64}):
            self.write_json(decision, {**value, **edits})
            self.assert_rejected(self.build(), "reference")

    def test_cannot_substitute_another_active_composition_for_the_selected_source(self):
        catalog = json.loads(self.library.read_text())
        catalog["items"].append({"id": "another", "collection": "templates", "status": "reference"})
        self.write_json(self.library, catalog)
        select_reference(self.project, self.library)
        self.spec["units"][0]["variants"][0]["sourceIds"] = ["another"]
        self.assert_rejected(self.build(), "selected source")

    def test_rejects_unit_title_absent_from_candidate_slide(self):
        self.spec["units"][0]["title"] = "Все заявки одобрены"
        self.assert_rejected(self.build(), "title")

    def test_copy_checks_display_blocks_but_preserves_meaningful_punctuation(self):
        first = self.project / self.spec["units"][0]["variants"][0]["preview"]
        original = first.read_text()
        for bad in ["План — запустить пилот", "Начинаем пилот."]:
            first.write_text(original.replace("</body>", f"<p>{bad}</p><p>Пилот</p></body>"))
            self.assert_rejected(self.build(), "точку")
        first.write_text(original.replace("</body>", "<p>К 03.12.2026</p><p>Версия 2.1</p><p>1–5 шт.</p></body>"))
        self.built()

    def test_reference_page_is_original_only_and_local_page_changes_invalidate_selection(self):
        jpg = ROOT / "reference/library-200/previews/001.jpg"
        original = self.project / "data/client.jpg"
        original.write_bytes(jpg.read_bytes())
        out = self.run_cli("references", self.project, "template-001", "--page", "Страница клиента=data/client.jpg")
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        board = Path(result["site"]).read_text()
        self.assertNotIn(self.text, board)
        self.assertIn("data:image/jpeg;base64,", board)
        local_id = result["referenceIds"][-1]
        decision = {"schemaVersion": 1, "choiceSource": "user", "offerHash": result["offerHash"], "referenceIds": [local_id]}
        self.write_json(self.project / "data/reference-choice.json", decision)
        gate = ["node", str(ROOT / "templates/deck-starter/layout-review.js"), "references", str(self.project)]
        self.assertEqual(subprocess.run(gate, capture_output=True).returncode, 0)
        original.write_bytes(jpg.read_bytes() + b"changed")
        self.assertNotEqual(subprocess.run(gate, capture_output=True).returncode, 0)
        self.assert_rejected(self.run_cli("references", self.project, "figma-03"), "inactive")

    def test_build_freezes_real_previews_and_content_hash(self):
        manifest = self.built()
        self.assertEqual(manifest["contentHash"], digest(self.source))
        self.assertEqual((self.site / "library.json").read_bytes(), self.library.read_bytes())
        self.assertEqual(manifest["libraryHash"], digest(self.library))
        self.assertEqual(manifest["units"][0]["text"], self.text)
        for variant in manifest["units"][0]["variants"]:
            frozen = self.site / variant["preview"]
            self.assertEqual(variant["previewHash"], digest(frozen))
            self.assertIn(self.text, frozen.read_text())
        self.assertTrue((self.site / "index.html").exists())
        self.assertFalse((self.site / "choices.json").exists())
        self.assertEqual(self.check().returncode, 0)

    def test_board_id_changes_when_content_or_structure_changes(self):
        first = self.built()["boardId"]
        self.assertEqual(first, self.built()["boardId"])
        self.spec["units"][0]["variants"][0]["label"] = "Другая подпись"
        self.assertNotEqual(first, self.built()["boardId"])

    def test_source_tokens_must_exist_in_current_content_file(self):
        self.source.write_text("Доход вырос на 24%. Клиентов — 120.", encoding="utf-8")
        self.assert_rejected(self.build(), "contentFile")

    def test_preview_cannot_replace_words_or_repeated_numbers(self):
        preview = self.project / self.spec["units"][0]["variants"][0]["preview"]
        preview.write_text("<body>Доход вырос на 24%. Клиентов — 120.</body>")
        self.assert_rejected(self.build(), "visible")

    def test_script_and_hidden_text_do_not_count_as_visible_content(self):
        preview = self.project / self.spec["units"][0]["variants"][0]["preview"]
        for markup in [
            f'<body><script>{self.text}</script></body>',
            f'<body><div hidden>{self.text}</div></body>',
            f'<body><div style="display:none">{self.text}</div></body>',
            f'<style>.x{{opacity:0}}</style><body><div class="x">{self.text}</div></body>',
            f'<body><template>{self.text}</template></body>',
            f'<head><title>{self.text}</title></head><body>Пусто</body>',
        ]:
            with self.subTest(markup=markup):
                preview.write_text(markup, encoding="utf-8")
                self.assert_rejected(self.build())

    def test_dynamic_or_remote_previews_are_rejected(self):
        preview = self.project / self.spec["units"][0]["variants"][0]["preview"]
        for extra in ['<script src="x.js"></script>', '<img src="https://example.org/x.png">',
                      '<img onerror="alert(1)" src="data:image/png;base64,AA==">',
                      '<link rel="stylesheet" href="x.css">', '<style>@import "x.css";</style>']:
            with self.subTest(extra=extra):
                preview.write_text(f'<body><p>{self.text}</p>{extra}</body>', encoding="utf-8")
                self.assert_rejected(self.build())

    def test_normal_slide_geometry_variables_svg_and_data_image_are_supported(self):
        preview = self.project / self.spec["units"][0]["variants"][0]["preview"]
        preview.write_text('''<!doctype html><html><head>
          <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'">
          <style>:root{--ink:#222}body{color:var(--ink)}.cv{position:relative;overflow:hidden}
          .t{position:absolute;left:10%;top:10%;font-size:24px}</style></head>
          <body><div class="cv"><div style="clip-path:polygon(50% 0,100% 100%,0 100%)"></div>
          <svg viewBox="0 0 100 100"><line x1="0" x2="100" y1="0" y2="100"/></svg>
          <img alt="" src="data:image/jpeg;base64,AA=="><p class="t">''' + self.text + '</p></div></body></html>', encoding="utf-8")
        self.built()

    def test_hidden_class_text_is_not_credited_even_in_late_stylesheet(self):
        preview = self.project / self.spec["units"][0]["variants"][0]["preview"]
        preview.write_text(f'<body><p class="secret">{self.text}</p><style>.secret{{display:none}}</style></body>')
        self.assert_rejected(self.build(), "visible")

    def test_transparent_svg_and_zero_sized_text_are_not_visible(self):
        preview = self.project / self.spec["units"][0]["variants"][0]["preview"]
        for markup in [f'<svg><text opacity="0">{self.text}</text></svg>',
                       f'<p style="opacity:.0">{self.text}</p>',
                       f'<p style="font-size:0px">{self.text}</p>',
                       f'<p style="color:rgba(10,10,10,0)">{self.text}</p>',
                       f'<div style="height:0;overflow:hidden">{self.text}</div>']:
            with self.subTest(markup=markup):
                preview.write_text(markup)
                self.assert_rejected(self.build(), "visible")

    def test_inline_emphasis_can_split_words_without_changing_visible_tokens(self):
        preview = self.project / self.spec["units"][0]["variants"][0]["preview"]
        preview.write_text('<body><p>До<strong>ход</strong> вырос на 25% при 120 клиентах</p></body>')
        self.built()

    def test_repeated_source_tokens_cannot_be_lost(self):
        self.text = "Рост 25 и 25"
        self.source.write_text(self.text)
        self.spec["units"][0]["text"] = self.text
        for variant in self.spec["units"][0]["variants"]:
            (self.project / variant["preview"]).write_text(f'<body><p>{self.text}</p><b>{variant["id"]}</b></body>')
        preview = self.project / self.spec["units"][0]["variants"][0]["preview"]
        preview.write_text('<body><p>Рост 25 и</p></body>')
        self.assert_rejected(self.build(), "visible")

    def test_requires_all_three_kinds_distinct_layout_keys_and_bytes(self):
        original = copy.deepcopy(self.spec)
        mutations = [lambda vs: vs.pop(),
                     lambda vs: vs[1].update(kind="library", sourceIds=["template-001"]),
                     lambda vs: vs[1].update(layoutKey="axis"),
                     lambda vs: vs[1].update(preview="prepared/axis.html")]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                self.spec = copy.deepcopy(original)
                mutate(self.spec["units"][0]["variants"])
                self.assert_rejected(self.build())

    def test_blocked_unknown_and_wrong_collection_sources_are_rejected(self):
        for sources in [["template-002"], ["template-999"], ["figma-01"]]:
            with self.subTest(sources=sources):
                self.spec["units"][0]["variants"][0]["sourceIds"] = sources
                self.assert_rejected(self.build(), "source")

    def test_paths_and_symlinks_cannot_escape_project(self):
        outside = self.project.parent / "outside.html"
        outside.write_text(f'<body>{self.text}</body>')
        link = self.project / "prepared/escape.html"
        link.symlink_to(outside)
        for path in ["../outside.html", str(outside), "prepared/escape.html", "prepared\\axis.html"]:
            with self.subTest(path=path):
                self.spec["units"][0]["variants"][0]["preview"] = path
                self.assert_rejected(self.build(), "path")

    def test_rejects_duplicate_unit_and_variant_ids(self):
        self.spec["units"].append(copy.deepcopy(self.spec["units"][0]))
        self.assert_rejected(self.build(), "duplicate")
        self.spec["units"].pop()
        self.spec["units"][0]["variants"][1]["id"] = "axis"
        self.assert_rejected(self.build(), "duplicate")

    def test_check_rejects_changed_content_manifest_preview_and_library(self):
        manifest = self.built()
        decision = self.decision(manifest)
        cases = [self.source, self.site / "manifest.json", self.site / "library.json",
                 self.site / manifest["units"][0]["variants"][1]["preview"]]
        for path in cases:
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                self.assert_rejected(self.check(decision))
                path.write_bytes(original)

    def test_check_rejects_incomplete_foreign_and_automatic_decisions(self):
        manifest = self.built()
        original = self.decision(manifest)
        mutations = [lambda d: d.update(choices={}),
                     lambda d: d["choices"].update(unknown="axis"),
                     lambda d: d["choices"].update(results="missing"),
                     lambda d: d.update(choiceSource="agent"),
                     lambda d: d.update(boardId="other"),
                     lambda d: d.update(manifestHash="0" * 64),
                     lambda d: d.update(contentHash="0" * 64),
                     lambda d: d.update(libraryHash="0" * 64),
                     lambda d: d["comments"].update(unknown="x"),
                     lambda d: d["comments"].update(results=42)]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                decision = copy.deepcopy(original)
                mutate(decision)
                self.assert_rejected(self.check(decision))

    def test_check_revalidates_manifest_semantics_even_with_matching_decision_hash(self):
        manifest = self.built()
        manifest["units"][0]["variants"][0]["sourceIds"] = ["template-002"]
        self.write_json(self.site / "manifest.json", manifest)
        self.assert_rejected(self.check(self.decision(manifest)), "source")

    def test_check_rejects_frozen_path_escape(self):
        manifest = self.built()
        manifest["units"][0]["variants"][0]["preview"] = "../../prepared/axis.html"
        self.write_json(self.site / "manifest.json", manifest)
        self.assert_rejected(self.check(self.decision(manifest)), "path")

    def test_optional_actual_render_image_is_frozen_hashed_and_checked(self):
        png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l9kAAAAASUVORK5CYII=')
        image = self.project / "prepared/axis.png"
        image.write_bytes(png)
        self.spec["units"][0]["variants"][0]["previewImage"] = "prepared/axis.png"
        manifest = self.built()
        variant = manifest["units"][0]["variants"][0]
        self.assertIn("previewImageHash", variant)
        self.assertEqual(variant["previewImageHash"], digest(image))
        frozen = self.site / variant["previewImage"]
        self.assertEqual(frozen.read_bytes(), png)
        decision = self.decision(manifest)
        self.assertEqual(self.check(decision).returncode, 0)
        frozen.write_bytes(png + b" ")
        self.assert_rejected(self.check(decision), "previewImageHash")

    def test_preview_image_cannot_be_html_or_escape_root(self):
        fake = self.project / "prepared/fake.png"
        fake.write_text('<script>alert(1)</script>')
        variant = self.spec["units"][0]["variants"][0]
        variant["previewImage"] = "prepared/fake.png"
        self.assert_rejected(self.build(), "image")
        variant["previewImage"] = "../image.png"
        self.assert_rejected(self.build(), "path")

    def test_output_symlinks_cannot_overwrite_another_frozen_file(self):
        target = self.site / "previews/results/axis.html"
        target.parent.mkdir(parents=True)
        target.symlink_to("../../manifest.json")
        self.assert_rejected(self.build(), "path")


if __name__ == "__main__":
    unittest.main()
