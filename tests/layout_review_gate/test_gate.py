"""Final publication must use the user's exact, current layout choices.

The first test exercises the real starter build: before the gate it creates a
normal PPTX without any user decision. Remaining fixtures contain synthetic
test decisions; they are never approvals for an example or a user project.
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
        self.env = {**os.environ, 'NODE_PATH': str(MODULES)}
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

    def fixture(self):
        self.meta = json.loads((self.project / 'deck.json').read_text())
        self.meta.update(name='Gate', title='Layout gate test', hidden=[])
        self.meta['layoutReview'] = {'required': True, 'manifest': 'out/choice-site/manifest.json',
                                    'decision': 'out/choice-site/choices.json',
                                    'contentFile': 'data/source.md', 'libraryFile': 'data/approved-library.json'}
        write_json(self.project / 'deck.json', self.meta)
        (self.project / 'data/source.md').write_text('First unit has 12 clients\nSecond unit grows to 24 clients\n')
        self.site = self.project / 'out/choice-site'
        self.site.mkdir(parents=True)
        self.library = {'schemaVersion': 1, 'items': [
            {'id': 'template-001', 'collection': 'templates', 'status': 'reference'},
            {'id': 'figma-01', 'collection': 'figma', 'status': 'reference'}]}
        self.manifest = {'schemaVersion': 1, 'boardId': 'test-board-1', 'title': 'Layout gate test',
                         'contentFile': 'data/source.md', 'contentHash': sha(self.project / 'data/source.md'),
                         'units': []}
        for i, text in enumerate(['First unit has 12 clients', 'Second unit grows to 24 clients'], 1):
            unit = {'id': f'u{i}', 'title': text, 'text': text, 'variants': []}
            for kind, sources in [('library', ['template-001']), ('figma', ['figma-01']),
                                  ('mixed', ['template-001', 'figma-01'])]:
                preview = self.site / f'previews/u{i}-{kind}.html'
                preview.parent.mkdir(exist_ok=True)
                preview.write_text(f'<!doctype html><title>{kind}</title><main class="{kind}"><p>{text}</p></main>')
                unit['variants'].append({'id': kind, 'label': kind, 'kind': kind, 'sourceIds': sources,
                                         'layoutKey': kind, 'preview': f'previews/u{i}-{kind}.html',
                                         'previewHash': sha(preview)})
            self.manifest['units'].append(unit)
        self.decision = {'schemaVersion': 1, 'choiceSource': 'user', 'boardId': 'test-board-1',
                         'choices': {'u1': 'library', 'u2': 'mixed'}, 'comments': {},
                         'exportedAt': '2026-11-30T12:00:00Z'}
        self.sync_fixture()
        self.slide_source = """
const L=require('./lib.js');
module.exports={S:[
()=>({layoutChoice:{unitId:'u1',variantId:'library'},els:[L.text(1,1,10,1,'First unit has 12 clients',{size:28,id:'s1-title'})]}),
()=>({layoutChoice:{unitId:'u2',variantId:'mixed'},els:[L.text(1,1,10,1,'Second unit grows to 24 clients',{size:28,id:'s2-title'})]})
]};
"""
        (self.project / 'slides.js').write_text(self.slide_source)

    def sync_fixture(self):
        write_json(self.project / 'data/approved-library.json', self.library)
        shutil.copyfile(self.project / 'data/approved-library.json', self.site / 'library.json')
        self.manifest['libraryHash'] = sha(self.site / 'library.json')
        write_json(self.site / 'manifest.json', self.manifest)
        for key in ('contentHash', 'libraryHash'):
            self.decision[key] = self.manifest[key]
        self.decision['manifestHash'] = sha(self.site / 'manifest.json')
        write_json(self.site / 'choices.json', self.decision)

    def test_01_plain_starter_refuses_final_without_user_choices_and_writes_no_artifacts(self):
        result = self.build()
        self.assert_rejected(result, 'layout review')
        self.assertFalse(list(self.base.glob('*.pptx')))
        self.assertFalse((self.project / 'out/deck.html').exists())

    def test_blocks_execution_of_slide_code_before_reference_choice_for_pilots_and_final(self):
        self.fixture()
        self.meta['layoutReview']['referenceChoice'] = True
        write_json(self.project / 'deck.json', self.meta)
        (self.project / 'slides.js').write_text("require('fs').writeFileSync('executed', 'yes');" + self.slide_source)
        for phase in ('options', 'final'):
            self.assert_rejected(self.build(LAYOUT_REVIEW_PHASE=phase, ONLY='1'), 'reference')
        self.assertFalse((self.project / 'executed').exists())
        self.assertFalse((self.project / 'out/deck.html').exists())

    def test_current_reference_then_layout_decision_then_export(self):
        self.fixture()
        self.meta['layoutReview']['referenceChoice'] = True
        write_json(self.project / 'deck.json', self.meta)
        key = select_reference(self.project, self.project / 'data/approved-library.json')
        self.manifest['referenceHash'] = key
        for unit in self.manifest['units']:
            unit.update(referenceIds=['template-001'], referenceUse='Shared scale')
        self.sync_fixture()
        self.assertEqual(self.build(LAYOUT_REVIEW_PHASE='options').returncode, 0)
        choices = self.site / 'choices.json'
        saved = choices.read_bytes()
        choices.unlink()
        self.assert_rejected(self.build(), 'decision')
        choices.write_bytes(saved)
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.base / 'Gate.pptx').is_file())
        self.assertEqual(self.check().returncode, 0)
        decision = self.project / 'data/reference-choice.json'
        decision.write_bytes(decision.read_bytes() + b' ')
        self.assert_rejected(self.build(), 'referenceHash')

    def test_final_copy_cannot_change_omit_or_append_a_claim_under_an_approved_title(self):
        self.fixture()
        key = select_reference(self.project, self.project / 'data/approved-library.json')
        self.manifest['referenceHash'] = key
        for unit in self.manifest['units']:
            unit.update(referenceIds=['template-001'], referenceUse='Shared scale')
        unit = self.manifest['units'][0]
        body = 'Revenue reached 100 million'
        unit['text'] = unit['title'] + '\n' + body
        for variant in unit['variants']:
            preview = self.site / variant['preview']
            preview.write_text(preview.read_text().replace('</main>', f'<p>{body}</p></main>'))
            variant['previewHash'] = sha(preview)
        self.sync_fixture()
        marker = "{size:28,id:'s1-title'})"
        for actual in [body, 'Revenue reached 999 million', '', body + ' in cash']:
            with self.subTest(actual=actual):
                slide = self.slide_source.replace(marker, marker + f", L.text(1,2,10,1,'{actual}',{{size:18}})")
                (self.project / 'slides.js').write_text(slide)
                result = self.build()
                if actual == body:
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assert_rejected(result, 'body')

    def test_options_phase_has_pending_html_and_obvious_draft_pptx_including_override(self):
        self.fixture()
        result = self.build(LAYOUT_REVIEW_PHASE='options', OUTFILE=str(self.base / 'requested.pptx'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.base / 'requested.pptx').exists())
        draft = self.base / 'requested_DRAFT-layout-options.pptx'
        self.assertTrue(draft.is_file(), result.stdout)
        html = (self.project / 'out/deck.html').read_text()
        self.assertIn('name="layout-review-status" content="pending"', html)
        with zipfile.ZipFile(draft) as z:
            core = z.read('docProps/core.xml').decode()
            self.assertIn('DRAFT', core)
            self.assertIn('pending', core.lower())
        self.assert_rejected(self.check(), 'pending')

    def test_user_choice_builds_final_and_is_recorded_in_slide_manifest(self):
        self.fixture()
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.base / 'Gate.pptx').exists())
        slides = json.loads((self.project / 'out/slides.json').read_text())
        self.assertEqual([s['layoutChoice'] for s in slides],
                         [{'unitId': 'u1', 'variantId': 'library'}, {'unitId': 'u2', 'variantId': 'mixed'}])
        self.assertIn('name="layout-review-status" content="approved"', (self.project / 'out/deck.html').read_text())
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'approved')
        result = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/check_report.py'), str(self.project)],
                                capture_output=True, text=True, env=self.env)
        report = json.loads((self.project / 'out/checks.json').read_text())
        section = next(s for s in report['sections'] if s['id'] == 'layout-review')
        self.assertEqual(section['status'], 'passed', result.stdout + result.stderr)

    def test_missing_and_agent_decisions_are_rejected(self):
        self.fixture()
        (self.site / 'choices.json').unlink()
        self.assert_rejected(self.build(), 'decision')
        self.decision['choiceSource'] = 'agent'
        self.sync_fixture()
        self.assert_rejected(self.build(), 'choiceSource')

    def test_stale_content_is_rejected(self):
        self.fixture()
        (self.project / 'data/source.md').write_text('First unit has 13 clients.\nSecond unit grows to 24 clients\n')
        self.assert_rejected(self.build(), 'contentHash')

    def test_wrong_board_and_manifest_hash_are_rejected(self):
        self.fixture()
        self.decision['boardId'] = 'different-board'
        self.sync_fixture()
        self.assert_rejected(self.build(), 'boardId')
        self.decision['boardId'] = self.manifest['boardId']
        self.sync_fixture()
        decision = json.loads((self.site / 'choices.json').read_text())
        decision['manifestHash'] = '0' * 64
        write_json(self.site / 'choices.json', decision)
        self.assert_rejected(self.build(), 'manifestHash')

    def test_mutated_unselected_preview_is_rejected(self):
        self.fixture()
        (self.site / 'previews/u1-figma.html').write_text('<p>Unapproved replacement</p>')
        self.assert_rejected(self.build(), 'previewHash')

    def test_optional_preview_image_is_frozen_and_checked(self):
        self.fixture()
        # Test image bytes stand in for a local actual render; no user approval.
        image = self.site / 'previews/u1-library.png'
        image.write_bytes(b'\x89PNG\r\n\x1a\nfixture-image')
        variant = self.manifest['units'][0]['variants'][0]
        variant.update(previewImage='previews/u1-library.png', previewImageHash=sha(image))
        self.sync_fixture()
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        image.write_bytes(b'\x89PNG\r\n\x1a\nmutated-image')
        self.assert_rejected(self.build(), 'previewImageHash')

    def test_optional_preview_image_requires_hash_and_safe_local_path(self):
        self.fixture()
        variant = self.manifest['units'][0]['variants'][0]
        variant['previewImage'] = 'previews/u1-library.png'
        self.sync_fixture()
        self.assert_rejected(self.build(), 'previewImageHash')
        image = self.site / 'previews/u1-library.png'
        image.write_bytes(b'\x89PNG\r\n\x1a\nfixture-image')
        variant['previewImageHash'] = sha(image)
        self.sync_fixture()
        foreign = self.base / 'foreign.png'
        shutil.copyfile(image, foreign)
        image.unlink()
        image.symlink_to(foreign)
        self.assert_rejected(self.build(), 'outside')

    def test_duplicate_decision_json_keys_are_rejected(self):
        self.fixture()
        decision = (self.site / 'choices.json').read_text()
        (self.site / 'choices.json').write_text(decision.replace('"choiceSource": "user"', '"choiceSource": "agent", "choiceSource": "user"'))
        self.assert_rejected(self.build(), 'duplicate')

    def test_inactive_source_is_rejected_even_when_all_hashes_match(self):
        self.fixture()
        self.library['items'][1]['status'] = 'exclude'
        self.sync_fixture()
        self.assert_rejected(self.build(), 'active')

    def test_changed_project_library_is_rejected(self):
        self.fixture()
        (self.project / 'data/approved-library.json').write_text('{}\n')
        self.assert_rejected(self.build(), 'libraryHash')

    def test_unknown_and_missing_decision_units_are_rejected(self):
        self.fixture()
        self.decision['choices']['unknown'] = 'library'
        self.sync_fixture()
        self.assert_rejected(self.build(), 'choices')
        del self.decision['choices']['unknown']
        del self.decision['choices']['u2']
        self.sync_fixture()
        self.assert_rejected(self.build(), 'choices')

    def test_slide_choice_and_coverage_mismatch_are_rejected(self):
        self.fixture()
        (self.project / 'slides.js').write_text(self.slide_source.replace("variantId:'mixed'", "variantId:'figma'"))
        self.assert_rejected(self.build(), 'layoutChoice')
        (self.project / 'slides.js').write_text(self.slide_source.replace("unitId:'u2',variantId:'mixed'", "unitId:'u1',variantId:'library'"))
        self.assert_rejected(self.build(), 'exactly once')
        (self.project / 'slides.js').write_text(self.slide_source.replace("layoutChoice:{unitId:'u2',variantId:'mixed'},", ''))
        self.assert_rejected(self.build(), 'layoutChoice')

    def test_meta_hidden_slides_do_not_count_as_visible_coverage(self):
        self.fixture()
        self.meta['hidden'] = [2]
        write_json(self.project / 'deck.json', self.meta)
        self.assert_rejected(self.build(), 'coverage')

    def test_forged_slide_number_cannot_hide_an_unreviewed_visible_slide_in_build(self):
        self.fixture()
        self.meta['hidden'] = [99]
        write_json(self.project / 'deck.json', self.meta)
        (self.project / 'slides.js').write_text(self.slide_source + """
module.exports.S.push(()=>({n:99,els:[L.text(1,1,10,1,'UNREVIEWED VISIBLE SLIDE',{size:28})]}));
""")
        self.assert_rejected(self.build(), 'slide 3 layoutChoice')
        self.assertFalse((self.base / 'Gate.pptx').exists())

    def test_forged_serialized_slide_number_cannot_bypass_cli_visible_coverage(self):
        self.fixture()
        self.meta['hidden'] = [99]
        write_json(self.project / 'deck.json', self.meta)
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        slides = json.loads((self.project / 'out/slides.json').read_text())
        slides.append({'n': 99, 'hidden': False, 'title': 'UNREVIEWED VISIBLE SLIDE'})
        write_json(self.project / 'out/slides.json', slides)
        self.assert_rejected(self.check(), 'slide 3 layoutChoice')

    def test_preview_symlink_cannot_escape_project(self):
        self.fixture()
        preview = self.site / 'previews/u1-library.html'
        foreign = self.base / 'foreign.html'
        shutil.copyfile(preview, foreign)
        preview.unlink()
        preview.symlink_to(foreign)
        self.assert_rejected(self.build(), 'outside')

    def test_legacy_decks_without_metadata_still_build_normally(self):
        meta = json.loads((self.project / 'deck.json').read_text())
        meta.pop('layoutReview', None)
        meta['name'] = 'Legacy'
        write_json(self.project / 'deck.json', meta)
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.base / 'Legacy.pptx').is_file())
        self.assertNotIn('layout-review-status', (self.project / 'out/deck.html').read_text())

    def test_report_contains_separate_failing_layout_review_section_for_options(self):
        self.fixture()
        result = self.build(LAYOUT_REVIEW_PHASE='options')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = subprocess.run([os.environ.get('PITCH_PYTHON', 'python3'), '-I', str(ROOT / 'scripts/check_report.py'), str(self.project)],
                                capture_output=True, text=True, env=self.env)
        report = json.loads((self.project / 'out/checks.json').read_text())
        section = next(s for s in report['sections'] if s['id'] == 'layout-review')
        self.assertEqual(section['status'], 'failed', result.stdout + result.stderr)
        self.assertIn('pending', section['result'].lower())

    def test_real_board_cli_output_is_accepted_by_final_gate(self):
        self.fixture()
        select_reference(self.project, self.project / 'data/approved-library.json')
        for unit in self.manifest['units']:
            unit.update(referenceIds=['template-001'], referenceUse='Shared scale')
        spec = {'schemaVersion': 1, 'title': 'Prepared options', 'contentFile': 'data/source.md',
                'units': self.manifest['units']}
        for unit in spec['units']:
            for variant in unit['variants']:
                variant['preview'] = 'out/choice-site/' + variant['preview']
                variant.pop('previewHash')
        write_json(self.project / 'spec.json', spec)
        board = self.project / 'out/prepared-board'
        result = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/layout_review.py'), 'build',
                                 str(self.project / 'spec.json'), '--out', str(board),
                                 '--library', str(self.project / 'data/approved-library.json')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        manifest = json.loads((board / 'manifest.json').read_text())
        self.decision.update({k: manifest[k] for k in ('boardId', 'contentHash', 'libraryHash')})
        self.decision['manifestHash'] = sha(board / 'manifest.json')
        write_json(board / 'choices.json', self.decision)
        self.meta['layoutReview'].update(manifest='out/prepared-board/manifest.json', decision='out/prepared-board/choices.json')
        write_json(self.project / 'deck.json', self.meta)
        result = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/layout_review.py'), 'check', str(board),
                                 '--decision', str(board / 'choices.json'), '--project', str(self.project)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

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
