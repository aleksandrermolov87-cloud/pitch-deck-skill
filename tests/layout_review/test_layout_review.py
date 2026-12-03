"""Public CLI regression checks for original-only selection and native export."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from make_fixture import ROOT, make, write

CLI = ROOT / "scripts/layout_review.py"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class NativeChoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = tempfile.TemporaryDirectory()
        make(Path(cls.base.name))

    @classmethod
    def tearDownClass(cls):
        cls.base.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name) / "deck"
        shutil.copytree(self.base.name, self.project)
        self.site = self.project / "out/choice-site"
        self.spec = self.project / "layout-spec.json"
        self.manifest = self.site / "manifest.json"
        self.receipt = self.project / "decision.json"
        self.m = json.loads(self.manifest.read_bytes())
        self.choices = {u["id"]: u["variants"][0]["id"] for u in self.m["units"]}
        self.decide()

    def decide(self, **changes):
        decision = {
            "schemaVersion": 1,
            "choiceSource": "user",
            "boardId": self.m["boardId"],
            "contentHash": self.m["contentHash"],
            "libraryHash": self.m["libraryHash"],
            "manifestHash": digest(self.manifest),
            "choices": self.choices,
            "comments": {},
            "exportedAt": "2026-01-01T10:00:00Z",
        }
        write(self.receipt, {**decision, **changes})

    def cli(self, *args, ok=True):
        p = subprocess.run(
            [sys.executable, "-I", CLI, *map(str, args)], capture_output=True, text=True
        )
        self.assertNotIn("Traceback", p.stderr)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        else:
            self.assertNotEqual(p.returncode, 0, p.stdout)
        return p

    def run_build(self, **kw):
        return self.cli("build", self.spec, "--out", self.site, **kw)

    def run_check(self, *flags, **kw):
        return self.cli(
            "check",
            self.site,
            "--project",
            self.project,
            "--decision",
            self.receipt,
            *flags,
            **kw,
        )

    def edit(self, fn):
        spec = json.loads(self.spec.read_bytes())
        fn(spec)
        write(self.spec, spec)

    def test_only_real_selected_pages_render_with_originals(self):
        self.assertEqual(
            [[v["id"] for v in u["variants"]] for u in self.m["units"]],
            [["template-097", "figma-08"], ["template-097"]],
        )
        for u in self.m["units"]:
            for v in u["variants"]:
                self.assertEqual(v["sourceIds"], [v["id"]])
                self.assertTrue((self.site / v["previewImage"]).is_file())
                self.assertNotEqual(
                    (self.site / v["previewImage"]).read_bytes(),
                    (self.site / v["originalImage"]).read_bytes(),
                )

    def test_new_board_rejects_old_three_way_custom_spec_and_forged_source(self):
        self.edit(lambda s: s.update(schemaVersion=1))
        self.run_build(ok=False)
        self.edit(lambda s: s.update(schemaVersion=2))
        self.edit(
            lambda s: s["units"][0]["variants"][0].update(preview="authored.html")
        )
        self.run_build(ok=False)
        self.edit(
            lambda s: s["units"][0]["variants"].__setitem__(
                0, {"referenceId": "template-001", "fields": {}}
            )
        )
        self.run_build(ok=False)

    def test_receipt_requires_only_its_selected_originals_including_other_collections(
        self,
    ):
        p = self.project / "data/reference-choice.json"
        d = json.loads(p.read_bytes())
        d["referenceIds"] = ["template-097"]
        write(p, d)
        self.run_build(ok=False)
        self.run_check(ok=False)
        self.edit(lambda s: s["units"][0]["variants"].pop())
        self.run_build()
        self.run_check(ok=False)
        self.assertTrue(
            all(
                len(u["variants"]) == 1
                for u in json.loads(self.manifest.read_bytes())["units"]
            )
        )

    def test_missing_stale_or_automatic_reference_choice(self):
        p = self.project / "data/reference-choice.json"
        d = json.loads(p.read_bytes())
        for patch in (
            {"referenceIds": []},
            {"choiceSource": "agent"},
            {"offerHash": "0" * 64},
        ):
            write(p, {**d, **patch})
            self.run_build(ok=False)
        p.unlink()
        self.run_build(ok=False)

    def test_native_copy_must_appear_in_existing_slots_and_pass_editorial_check(self):
        self.edit(
            lambda s: s["units"][0]["variants"][0]["fields"].update(
                {"5": "Не соответствует источнику"}
            )
        )
        self.run_build(ok=False)
        self.edit(
            lambda s: s["units"][0]["variants"][0]["fields"].update(
                {"5": "Проверка завершена."}
            )
        )
        self.run_build(ok=False)

    def test_frozen_board_files_current_inputs_and_decision_are_bound(self):
        v = self.m["units"][0]["variants"][0]
        for path in (
            self.site / v["previewImage"],
            self.site / v["originalImage"],
            self.site / "library.json",
            self.project / "data/source.md",
            self.project / "data/reference-offer.json",
        ):
            raw = path.read_bytes()
            path.write_bytes(raw + b" ")
            self.run_check(ok=False)
            path.write_bytes(raw)
        for changes in (
            {"manifestHash": "0" * 64},
            {"choiceSource": "agent"},
            {"choices": {}},
            {"choices": {**self.choices, "results": "ledger"}},
            {"exportedAt": ""},
        ):
            self.decide(**changes)
            self.run_check(ok=False)
        self.decide()
        self.run_check()

    def test_rejects_relabelled_shape_geometry_even_if_manifest_and_receipt_rehashed(
        self,
    ):
        self.m["units"][0]["variants"][0]["nativeSignature"] = "1" * 64
        sys.path.insert(0, str(ROOT / "scripts"))
        from layout_review import board_id

        self.m["boardId"] = board_id(self.m)
        write(self.manifest, self.m)
        self.decide()
        self.run_check(ok=False)

    def test_rendered_source_rejects_a_resealed_thumbnail(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        from layout_review import board_id, packaged_page

        variant = self.m["units"][0]["variants"][0]
        preview = self.site / variant["previewImage"]
        from PIL import Image

        with Image.open(self.site / variant["originalImage"]) as source:
            source.save(preview, format="PNG")
        variant["previewImageHash"] = digest(preview)
        self.m["boardId"] = board_id(self.m)
        write(self.manifest, self.m)
        images = {
            v[k]: (self.site / v[k]).read_bytes()
            for u in self.m["units"]
            for v in u["variants"]
            for k in ("originalImage", "previewImage")
        }
        library = json.loads((self.site / "library.json").read_bytes())
        (self.site / "index.html").write_bytes(packaged_page(self.m, library, images))
        self.decide()
        self.assertIn("preview differs", self.run_check(ok=False).stderr)

    def test_native_export_exposes_numeric_claims_to_the_existing_fact_check(self):
        spec = json.loads(self.spec.read_bytes())
        unit = spec["units"][0]
        claim = "Проверено 999 заявок"
        unit["text"] = unit["title"] + "\n" + claim
        for variant in unit["variants"]:
            body = "5" if variant["referenceId"] == "template-097" else "39"
            variant["fields"][body] = claim
        write(self.spec, spec)
        (self.project / "data/source.md").write_text(
            "\n".join(u["text"] for u in spec["units"])
        )
        self.run_build()
        self.m = json.loads(self.manifest.read_bytes())
        self.decide()
        self.cli(
            "export",
            self.site,
            "--project",
            self.project,
            "--decision",
            self.receipt,
            "--out",
            self.project / "deck.pptx",
        )
        html = self.project / "out/deck.html"
        facts = self.project / "out/facts.json"
        cmd = [
            sys.executable,
            "-I",
            ROOT / "scripts/facts_check.py",
            facts,
            "--html",
            html,
            "--root",
            self.project,
        ]
        missing = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("слайд 1: «999»", missing.stdout)
        write(
            facts,
            [
                {
                    "slide": 1,
                    "type": "text",
                    "label": "Проверено",
                    "value": 999,
                    "file": "data/source.md",
                    "quote": claim,
                }
            ],
        )
        subprocess.run(cmd, capture_output=True, text=True, check=True)

    def test_registration_order_and_native_export_across_collections(self):
        self.choices["results"] = "figma-08"
        self.decide()
        self.run_check("--exported", ok=False)
        for suffix in ("pptx", "pdf", "html"):
            dest = self.project / ("client." + suffix)
            self.cli(
                "export",
                self.site,
                "--project",
                self.project,
                "--decision",
                self.receipt,
                "--out",
                dest,
            )
            self.run_check("--exported")
            if suffix == "pptx":
                from pptx import Presentation

                p = Presentation(dest)
                self.assertEqual(len(p.slides), 2)
                self.assertIn(
                    "Результат проверки",
                    " ".join(s.text for s in p.slides[0].shapes if s.has_text_frame),
                )
            if suffix == "pdf":
                self.assertTrue(dest.read_bytes().startswith(b"%PDF-"))
        dest.write_text("changed")
        self.run_check("--exported", ok=False)

    def test_custom_source_editable_page_and_immutable_raster(self):
        from pptx import Presentation
        from pptx.util import Inches

        p = Presentation()
        slide = p.slides.add_slide(p.slide_layouts[6])
        shape = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1))
        shape.text = "Исходник"
        p.save(self.project / "client.pptx")
        offer = json.loads(
            self.cli(
                "references", self.project, "--pptx-page", "Клиент=client.pptx#1"
            ).stdout
        )
        key = offer["referenceIds"][0]
        write(
            self.project / "data/reference-choice.json",
            dict(
                schemaVersion=1,
                choiceSource="user",
                offerHash=offer["offerHash"],
                referenceIds=[key],
            ),
        )
        self.assertIn("Исходник", self.cli("inspect", self.project, key).stdout)
        u = {
            "id": "user",
            "title": "Результат проверки",
            "text": "Результат проверки",
            "variants": [
                {
                    "referenceId": key,
                    "fields": {str(shape.shape_id): "Результат проверки"},
                }
            ],
        }
        self.edit(lambda s: s.update(units=[u]))
        self.run_build()
        (self.project / "client.pptx").write_bytes(b"changed")
        self.run_build(ok=False)
        image = self.project / "client.png"
        shutil.copy(next((self.site / "previews").rglob("*.png")), image)
        offer = json.loads(
            self.cli("references", self.project, "--page", "Страница=client.png").stdout
        )
        key = offer["referenceIds"][0]
        write(
            self.project / "data/reference-choice.json",
            dict(
                schemaVersion=1,
                choiceSource="user",
                offerHash=offer["offerHash"],
                referenceIds=[key],
            ),
        )
        u["variants"] = [{"referenceId": key}]
        self.edit(lambda s: s.update(units=[u]))
        self.run_build(ok=False)
        u.update(originalOnly=True, text="")
        self.edit(lambda s: s.update(units=[u]))
        self.run_build()

    def test_duplicate_sources_and_unsafe_output_paths(self):
        self.edit(
            lambda s: s["units"][0]["variants"].append(s["units"][0]["variants"][0])
        )
        self.run_build(ok=False)
        self.edit(lambda s: s["units"][0]["variants"].pop())
        self.edit(lambda s: s.update(contentFile="../outside"))
        self.run_build(ok=False)
        self.edit(lambda s: s.update(contentFile="data/source.md"))
        self.cli("build", self.spec, "--out", self.project.parent, ok=False)


if __name__ == "__main__":
    unittest.main()
