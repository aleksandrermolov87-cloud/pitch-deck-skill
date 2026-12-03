"""Final publication must use the user's exact, current layout choices.

The fixtures and decisions in this file are synthetic and live only in temporary projects.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests/helpers'))
from reference_fixture import select_reference

NODE = os.environ.get('PITCH_NODE') or shutil.which('node') or 'node'
MODULES = Path(os.environ.get('PITCH_NODE_MODULES', ROOT / 'node_modules'))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='pitch-layout-gate-')
        self.base = Path(self.tmp.name)
        self.project = self.base / 'src'
        shutil.copytree(ROOT / 'templates/deck-starter', self.project,
                        ignore=shutil.ignore_patterns('node_modules', 'out', 'out-light', '__pycache__'))
        self.env = {**os.environ, 'NODE_PATH': str(MODULES), 'PITCH_SKILL': str(ROOT)}
        self.env.pop('LAYOUT_REVIEW_PHASE', None)
        self.env.pop('OUTFILE', None)
        self.env.pop('ONLY', None)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, **env):
        return subprocess.run([NODE, 'build.js'], cwd=self.project,
                              env={**self.env, **env}, capture_output=True, text=True)

    def check(self):
        return subprocess.run([NODE, str(self.project / 'layout-review.js'), 'check', str(self.project)],
                              env=self.env, capture_output=True, text=True)

    def assert_rejected(self, result, text):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(text.lower(), (result.stdout + result.stderr).lower())

    def run_cli(self, command, *args):
        return subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/layout_review.py'), command, *map(str, args)],
                              cwd=self.project, env=self.env, capture_output=True, text=True)

    def guard_slide_code(self):
        for filename in ['slides.js', 'lib.js', 'components.js']:
            (self.project / filename).write_text(
                "require('fs').writeFileSync(require('path').join(__dirname,'executed'), 'yes');"
                "throw Error('project JavaScript executed');")

    def require_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def reference(self):
        library = self.project / 'data/approved-library.json'
        shutil.copyfile(ROOT / 'reference/curated-library/catalog.json', library)
        return select_reference(self.project, library, 'template-097')

    def test_missing_reference_receipt_precedes_all_build_modes_and_js_evaluation(self):
        self.guard_slide_code()
        self.reference()
        (self.project / 'data/reference-choice.json').unlink()
        for overrides in ({}, {'LAYOUT_REVIEW_PHASE': 'options'}, {'ONLY': '1'}, {'THEME': 'light'}):
            with self.subTest(overrides=overrides):
                self.assert_rejected(self.build(**overrides), 'reference choice')
        self.assertFalse((self.project / 'executed').exists())
        self.assertFalse(list(self.base.glob('*.pptx')))
        self.assertFalse((self.project / 'out/deck.html').exists())

    def test_old_html_board_and_checked_hashes_cannot_approve_authored_geometry(self):
        self.guard_slide_code()
        self.reference()
        site = self.project / 'out/choice-site'
        write_json(site / 'manifest.json', {'schemaVersion': 1, 'units': [{'variants': [
            {'id': 'handmade', 'sourceIds': ['template-097'], 'preview': 'authored.html'}]}]})
        write_json(site / 'choices.json', {'schemaVersion': 1, 'choiceSource': 'user',
                                           'manifestHash': sha(site / 'manifest.json')})
        meta_file = self.project / 'deck.json'
        meta = json.loads(meta_file.read_text())
        for previous in [meta['layoutReview'], {**meta['layoutReview'], 'referenceChoice': False}, None]:
            if previous is None:
                meta.pop('layoutReview')
            else:
                meta['layoutReview'] = previous
            write_json(meta_file, meta)
            for result in [self.build(), self.check()]:
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn('Traceback', result.stdout + result.stderr)
                self.assertNotIn('project JavaScript executed', result.stdout + result.stderr)
            self.assert_rejected(self.build(LAYOUT_REVIEW_PHASE='options'), 'layout_review.py build')
            self.assert_rejected(self.build(ONLY='1'), 'ONLY')
        self.assertFalse((self.project / 'executed').exists())
        self.assertFalse(list(self.base.glob('*.pptx')))
        write_json(self.project / 'out/slides.json', [])
        write_json(self.project / 'out/facts.json', [])
        report = self.report_review()
        self.assertEqual(report['status'], 'failed')

    def test_orphan_board_does_not_turn_into_an_archived_project(self):
        self.guard_slide_code()
        meta = json.loads((self.project / 'deck.json').read_text())
        del meta['layoutReview']
        write_json(self.project / 'deck.json', meta)
        write_json(self.project / 'out/choice-site/manifest.json', {'schemaVersion': 1})
        self.assert_rejected(self.build(), 'reference offer')
        self.assertFalse((self.project / 'executed').exists())

    def test_component_demo_and_pick_redirect_before_loading_project_code(self):
        self.guard_slide_code()
        meta = json.loads((self.project / 'deck.json').read_text())
        del meta['layoutReview']
        write_json(self.project / 'deck.json', meta)
        self.reference()
        for args in [['suggest'], ['demo'], ['pick', '.', '--slide', '1', '--variant', 'A']]:
            if len(args) == 1:
                args.append('.')
            result = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/variants.py'), *args],
                                    cwd=self.project, env=self.env, text=True, capture_output=True)
            self.assert_rejected(result, 'layout_review.py build')
        historic = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/version_compare.py'), 'run',
                                   str(self.project), '--engine', 'v1.17.0', '--runs', str(self.base / 'runs')],
                                  capture_output=True, text=True, env=self.env)
        self.assert_rejected(historic, 'installed native exporter')
        self.assertFalse((self.base / 'runs').exists())
        self.assertFalse((self.project / 'executed').exists())

    def report_review(self):
        run = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/check_report.py'), str(self.project)],
                             env=self.env, capture_output=True, text=True)
        checks = self.project / 'out/checks.json'
        self.assertTrue(checks.is_file(), run.stdout + run.stderr)
        return next(s for s in json.loads(checks.read_text())['sections'] if s['id'] == 'layout-review')

    def test_reviewed_export_uses_selected_native_file_and_detects_replacements(self):
        self.guard_slide_code()
        meta = json.loads((self.project / 'deck.json').read_text())
        meta['name'] = 'Native'
        write_json(self.project / 'deck.json', meta)
        # Both decisions below are synthetic fixtures limited to this temporary directory.
        choice = self.run_cli('references', self.project, 'template-097')
        self.require_success(choice)
        offer = self.project / 'data/reference-offer.json'
        write_json(self.project / 'data/reference-choice.json', {'schemaVersion': 1, 'choiceSource': 'user',
                   'referenceIds': ['template-097'], 'offerHash': sha(offer)})
        (self.project / 'data/source.md').write_text('Pilot review\nBudget agreed\n')
        unit = {'id': 'pilot', 'title': 'Pilot review', 'text': 'Pilot review\nBudget agreed', 'variants': [
            {'referenceId': 'template-097', 'fields': {'2': 'Pilot review', '5': 'Budget agreed'}, 'omitUnmappedText': True}]}
        write_json(self.project / 'layout-spec.json', {'schemaVersion': 2, 'title': 'Gate QA',
                                                      'contentFile': 'data/source.md', 'units': [unit]})
        site = self.project / 'out/choice-site'
        self.require_success(self.run_cli('build', 'layout-spec.json', '--out', site))
        # The installed CLI bound this originally detached starter without a project-supplied executable.
        self.env.pop('PITCH_SKILL')
        self.assert_rejected(self.build(), 'decision')
        manifest_file = site / 'manifest.json'
        manifest = json.loads(manifest_file.read_text())
        selected = manifest['units'][0]['variants'][0]
        decision = {key: manifest[key] for key in ['boardId', 'contentHash', 'libraryHash']}
        decision.update(schemaVersion=1, choiceSource='user', choices={'pilot': selected['id']}, comments={},
                        manifestHash=sha(manifest_file), exportedAt='2026-11-30T12:00:00Z')
        write_json(site / 'choices.json', decision)
        self.assertNotEqual(self.check().returncode, 0, 'a decision without an exported PPTX cannot pass')
        self.require_success(self.build())
        deck = self.base / 'Native.pptx'
        with zipfile.ZipFile(deck) as pptx:
            page = pptx.read('ppt/slides/slide1.xml').decode()
        self.assertIn('Budget agreed', page)
        self.assertIn('Pilot review', page)
        self.assertFalse((self.project / 'executed').exists())
        check = self.check()
        self.require_success(check)
        self.assertEqual(json.loads(check.stdout)['boardId'], manifest['boardId'])
        self.assertEqual(self.report_review()['status'], 'passed')

        custom = self.base / 'custom.pptx'
        self.require_success(self.build(OUTFILE=str(custom), THEME='light'))
        self.assertTrue(custom.is_file())
        self.assertEqual((self.project / 'out-light/deck.html').read_bytes(), (self.project / 'out/deck.html').read_bytes())
        self.assert_rejected(self.build(OUTFILE=str(self.base / 'bad.pdf')), 'OUTFILE')
        for file in [custom, self.project / 'out/deck.html', self.project / 'out/slides.json',
                     site / 'choices.json', self.project / 'data/source.md']:
            with self.subTest(file=file.name):
                original = file.read_bytes()
                if file.name == 'choices.json':
                    changed = dict(decision, choiceSource='agent')
                    write_json(file, changed)
                else:
                    file.write_bytes(original + b' changed')
                self.assertNotEqual(self.check().returncode, 0, file)
                file.write_bytes(original)
        # A self-consistent outer hash does not approve different slide geometry.
        receipt = self.project / 'out/native-export.json'
        original_deck, original_receipt = custom.read_bytes(), receipt.read_bytes()
        from io import BytesIO
        rewritten = BytesIO()
        with zipfile.ZipFile(custom) as src, zipfile.ZipFile(rewritten, 'w') as dst:
            for info in src.infolist():
                data = src.read(info)
                if info.filename == 'ppt/slides/slide1.xml':
                    self.assertIn(b'Pilot review', data)
                    data = data.replace(b'Pilot review', b'Other layout')
                dst.writestr(info, data)
        custom.write_bytes(rewritten.getvalue())
        forged = json.loads(original_receipt)
        forged['sha256'] = sha(custom)
        write_json(receipt, forged)
        self.assertNotEqual(self.check().returncode, 0)
        custom.write_bytes(original_deck)
        receipt.write_bytes(original_receipt)
        self.require_success(self.check())
        self.assertFalse((self.project / 'executed').exists())

        runs = self.base / 'version-runs'
        comparison = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/version_compare.py'), 'run',
                                     str(self.project), '--runs', str(runs), '--themes', 'dark'],
                                    capture_output=True, text=True, env=self.env)
        self.require_success(comparison)
        run = next(runs.iterdir())
        comparison_meta = json.loads((run / 'manifest.json').read_text())
        self.assertEqual(comparison_meta['engine']['source'], 'installed-native')
        self.assertIn('pptx-dark', comparison_meta['outputs'], comparison.stdout + comparison.stderr)
        self.assertFalse((run / 'src/executed').exists())
        self.assertEqual(json.loads((run / 'src/out/native-export.json').read_text())['boardId'], manifest['boardId'])

        pdf = self.base / 'final.pdf'
        pdf_command = ['bash', str(ROOT / 'scripts/pdf_export.sh'), str(self.project / 'out/deck.html'), str(pdf)]
        self.require_success(subprocess.run(pdf_command, capture_output=True, text=True, env=self.env))
        self.assertTrue(pdf.read_bytes().startswith(b'%PDF-'))
        self.assert_rejected(subprocess.run(pdf_command, capture_output=True, text=True, env=self.env), 'overwrite')
        previous = sha(pdf)
        (self.project / 'data/source.md').write_text('User edited the source')
        self.assert_rejected(subprocess.run([*pdf_command, '--overwrite', '--candidate'], capture_output=True,
                                            text=True, env=self.env), 'contentHash')
        self.assertEqual(sha(pdf), previous)

    def test_safe_migration_preserves_custom_starters_and_projects_without_javascript(self):
        cmd = [NODE, str(ROOT / 'templates/deck-starter/layout-review.js'), 'migrate', str(self.project)]
        def status():
            return json.loads(subprocess.check_output(cmd))['status']
        self.assertEqual(status(), 'current')
        (self.project / 'build.js').write_text('// own engine')
        self.assertEqual(status(), 'custom')
        self.assertEqual((self.project / 'build.js').read_text(), '// own engine')
        for name in ['build.js', 'layout-review.js']:
            (self.project / name).unlink()
        self.assertEqual(status(), 'absent')
        self.assertFalse((self.project / 'build.js').exists())

    def test_references_upgrades_the_117_stock_engine_and_preserves_user_code(self):
        for name in ['build.js', 'layout-review.js']:
            historical = subprocess.run(['git', 'show', 'v1.17.0:templates/deck-starter/' + name],
                                        cwd=ROOT, capture_output=True)
            if historical.returncode:
                self.skipTest('release tag v1.17.0 unavailable')
            (self.project / name).write_bytes(historical.stdout)
        self.guard_slide_code()
        before = (self.project / 'slides.js').read_bytes()
        self.require_success(self.run_cli('references', self.project, 'template-097'))
        self.assertEqual((self.project / 'build.js').read_bytes(), (ROOT / 'templates/deck-starter/build.js').read_bytes())
        self.assertEqual((self.project / 'slides.js').read_bytes(), before)
        self.assert_rejected(self.build(), 'reference choice')
        self.assertFalse((self.project / 'executed').exists())

    def test_legacy_decks_without_review_or_receipts_still_build_normally(self):
        meta = json.loads((self.project / 'deck.json').read_text())
        meta.pop('layoutReview', None)
        meta['name'] = 'Legacy'
        write_json(self.project / 'deck.json', meta)
        self.require_success(self.build())
        self.assertTrue((self.base / 'Legacy.pptx').is_file())
        self.assertEqual(json.loads(self.check().stdout)['status'], 'legacy')
        self.assertNotIn('layout-review-status', (self.project / 'out/deck.html').read_text())

    def test_stock_demo_can_build_draft_for_installer_and_gallery(self):
        result = subprocess.run(['zsh', str(ROOT / 'scripts/stock_demo.sh'), 'stock', 'Gallery', 'Stock'],
                                cwd=self.base, env=self.env, capture_output=True, text=True)
        self.require_success(result)
        self.assertTrue((self.base / 'Stock_DRAFT-layout-options.pptx').is_file())
        self.assertFalse((self.base / 'Stock.pptx').is_file())
        self.assertIn('content="pending"', (self.base / 'stock/out/deck.html').read_text())
        check = subprocess.run([NODE, str(ROOT / 'templates/deck-starter/layout-review.js'), 'check', str(self.base / 'stock')],
                               text=True, capture_output=True)
        self.assert_rejected(check, 'pending')

    def test_new_deck_copies_registry_and_initializes_required_options(self):
        result = subprocess.run(['zsh', str(ROOT / 'scripts/new_deck.sh'), 'new-project', 'New project', 'New_project'],
                                cwd=self.base, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        new = self.base / 'new-project'
        meta = json.loads((new / 'deck.json').read_text())
        self.assertIs(meta['layoutReview']['required'], True)
        self.assertEqual((new / 'data/approved-library.json').read_bytes(), (ROOT / 'reference/curated-library/catalog.json').read_bytes())
        self.assertTrue((new / 'data/source.md').is_file())
        self.assertFalse((new / 'out/choice-site/choices.json').exists())
        self.assertFalse((self.base / 'New_project.pptx').exists())
        self.assertFalse((self.base / 'New_project_DRAFT-layout-options.pptx').exists())
        self.assertFalse((new / 'out/deck.html').exists())
        self.assertIs(meta['layoutReview']['referenceChoice'], True)


class PdfGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='pitch-layout-pdf-')
        self.root = Path(self.tmp.name)
        self.html = self.root / 'pending.html'
        self.html.write_text('''<!doctype html><meta charset="utf-8">
<META content='pending' NAME='layout-review-status'>
<style>@page{size:640px 360px;margin:0}body{margin:0}</style><p>Layout options QA</p>''')

    def tearDown(self):
        self.tmp.cleanup()

    def export(self, *flags):
        return subprocess.run(['bash', str(ROOT / 'scripts/pdf_export.sh'), str(self.html), str(self.root / 'out.pdf'), *flags],
                              capture_output=True, text=True)

    def test_pending_pdf_refuses_without_explicit_candidate(self):
        result = self.export()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('--candidate', result.stderr)
        self.assertFalse((self.root / 'out.pdf').exists())

    def test_detached_native_preview_needs_its_source_project(self):
        self.html.write_text('<meta name="layout-review-format" content="native">')
        result = self.export('--candidate')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('layout_review.py export', result.stderr)

    @unittest.skipUnless(Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome').exists() or shutil.which('chromium'), 'Chrome not installed')
    def test_candidate_and_legacy_generic_export_work_with_overwrite(self):
        result = self.export('--candidate')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.root / 'out.pdf').read_bytes().startswith(b'%PDF-'))
        result = self.export('--overwrite', '--candidate')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.html.write_text('<!doctype html><p>Generic HTML keeps its original export route.</p>')
        result = self.export('--overwrite')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
