import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[2]


class LibraryGate(unittest.TestCase):
    def check_manifest(self, slides):
        with tempfile.TemporaryDirectory(prefix='pds-library-') as tmp:
            root = Path(tmp)
            (root / 'out').mkdir()
            (root / 'out/slides.json').write_text(json.dumps(slides))
            report = root / 'result.json'
            proc = subprocess.run(
                [sys.executable, '-I', str(SKILL / 'scripts/library_check.py'),
                 tmp, '--json', str(report)], capture_output=True, text=True,
            )
            return proc, json.loads(report.read_text())

    def test_unknown_component_cannot_pass_or_inflate_library_share(self):
        for lib in [['doesNotExistInLibrary'], ['comparison', 'doesNotExistInLibrary']]:
            with self.subTest(lib=lib):
                proc, report = self.check_manifest([
                    {'n': 1, 'archetype': 'audit', 'title': 'Audit', 'lib': lib},
                ])
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertTrue(any('doesNotExistInLibrary' in e for e in report['errors']))
                self.assertEqual(report['library'], 0)
                self.assertEqual(report['share'], 0)

    def test_all_catalog_components_still_pass(self):
        fields = json.loads((SKILL / 'components/fields.json').read_text())
        components = [name for name in fields if not name.startswith('_')]
        slides = [{'n': n, 'archetype': 'audit', 'title': name, 'lib': [name]}
                  for n, name in enumerate(components, 1)]
        proc, report = self.check_manifest(slides)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report['library'], len(components))
        self.assertEqual(report['share'], 1)

    def test_custom_reason_and_cover_and_hidden_slides_remain_supported(self):
        proc, report = self.check_manifest([
            {'n': 1, 'archetype': 'cover', 'title': 'Cover', 'lib': []},
            {'n': 2, 'archetype': 'custom-flow', 'title': 'Custom', 'lib': [],
             'custom': 'A bespoke flow absent from the catalog'},
            {'n': 3, 'archetype': 'audit', 'title': 'Hidden', 'lib': [], 'hidden': True},
        ])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report['slides'], 1)
        self.assertEqual(report['library'], 0)

    def test_native_export_uses_selected_library_and_customer_pages(self):
        sys.path.insert(0, str(SKILL / 'tests/layout_review'))
        from make_fixture import make, write
        from layout_review import build, reference_options
        from PIL import Image

        with tempfile.TemporaryDirectory(prefix='pds-native-library-') as tmp:
            root = Path(tmp)
            project = root / 'src'
            shutil.copytree(SKILL / 'templates/deck-starter', project,
                            ignore=shutil.ignore_patterns('node_modules', 'out', 'out-light'))
            env = {**os.environ, 'PITCH_SKILL': str(SKILL)}
            def run(*cmd):
                return subprocess.run(cmd, cwd=project, env=env, capture_output=True, text=True)
            def passed(proc):
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            spec = make(project, render=False)
            image = project / 'data/customer.png'
            Image.new('RGB', (1600, 900), '#154b70').save(image)
            offer = reference_options(project, ['template-097', 'figma-08'], ['Customer page=data/customer.png'])
            customer = offer['referenceIds'][-1]
            write(project / 'data/reference-choice.json', dict(schemaVersion=1, choiceSource='user',
                  referenceIds=offer['referenceIds'], offerHash=offer['offerHash']))
            spec['units'].append(dict(id='client', title='Customer page', text='', originalOnly=True,
                                      variants=[{'referenceId': customer}]))
            write(project / 'layout-spec.json', spec)
            site = project / 'out/choice-site'
            build(project / 'layout-spec.json', site)
            manifest = site / 'manifest.json'
            board = json.loads(manifest.read_text())
            decision = {key: board[key] for key in ['boardId', 'contentHash', 'libraryHash']}
            decision.update(schemaVersion=1, choiceSource='user', exportedAt='2026-11-30T12:00:00Z', comments={},
                            manifestHash=hashlib.sha256(manifest.read_bytes()).hexdigest(),
                            choices={'results': 'figma-08', 'next': 'template-097', 'client': customer})
            write(site / 'choices.json', decision)
            passed(run('node', 'build.js'))

            report = root / 'library.json'
            command = [sys.executable, '-I', str(SKILL / 'scripts/library_check.py'), '.', '--json', str(report)]
            passed(run(*command))
            stats = json.loads(report.read_text())
            self.assertEqual((stats['slides'], stats['library'], stats['provided'], stats['share']), (3, 2, 1, 2/3))
            self.assertEqual(stats['errors'], [])

            result = run(sys.executable, '-I', str(SKILL / 'scripts/check_report.py'), '.')
            sections = json.loads((project / 'out/checks.json').read_text())['sections']
            geometry = next(s for s in sections if s['id'] == 'geometry')
            self.assertTrue(any('из библиотеки 2 (67%), страниц пользователя 1' in x for x in geometry['items']),
                            result.stdout + result.stderr)
            passed(run(sys.executable, '-I', str(SKILL / 'scripts/version_compare.py'), 'run', '.',
                       '--themes', 'dark', '--runs', str(root / 'runs')))
            checks = json.loads(next((root / 'runs').glob('*/manifest.json')).read_text())['checks']
            library = next(c for c in checks if c['id'] == 'library')
            self.assertEqual(library['status'], 'passed', library)
            self.assertIn('из библиотеки 2 (67%), страниц пользователя 1', library['notes'])

            # A different valid source from the first shortlist still conflicts with the final decision.
            slides_file = project / 'out/slides.json'
            slides = json.loads(slides_file.read_text())
            for wrong in ['template-097', 'page-made-up', 'comparison']:
                with self.subTest(wrong=wrong):
                    slides[0].update(lib=[wrong], layoutChoice={'unitId': 'results', 'variantId': wrong})
                    write(slides_file, slides)
                    failed = run(*command)
                    self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
                    self.assertEqual(json.loads(report.read_text())['library'], 1)


if __name__ == '__main__':
    unittest.main()
