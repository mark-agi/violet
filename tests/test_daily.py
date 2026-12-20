"""Run python3 -B -m unittest discover -s tests. No scheduler or network needed."""
import datetime
import importlib.util
import json
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import uuid

SCRIPT = Path(__file__).resolve().parents[1] / 'violet/scripts/daily.py'
spec = importlib.util.spec_from_file_location('daily', SCRIPT)
daily = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily)


class DailyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / '测试 % $ root'
        self.root.mkdir()
        self.device = 'demo-2'
        self.vid = str(uuid.uuid4())
        self.marker = self.root / 'VIOLET_HOME.json'
        self.marker.write_text(json.dumps(dict(schema=1, vault_id=self.vid)))
        for name in ('AGENTS.md', 'MEMORY.md'):
            (self.root / name).write_text('demo')
        self.args = self.root, self.device, self.vid
        self.base = self.root / '设备' / self.device
        name = datetime.date.today().isoformat() + '.json'
        self.source = self.base / '待归档' / name
        self.dest = self.base / '每日记忆' / name
        self.source.parent.mkdir(parents=True)
        self.cli = [sys.executable, '-IB', str(SCRIPT), 'run', '--root', str(self.root),
                    '--device', self.device, '--vault-id', self.vid]

    def test_cli_and_idempotence(self):
        for state in [b'written', b'unchanged']:
            self.assertIn(state, subprocess.check_output(self.cli))
        self.assertFalse(daily.read(self.dest)['reviewed'])
        self.marker.write_text(json.dumps(dict(schema=1, vault_id=str(uuid.uuid4()))))
        self.assertNotEqual(subprocess.run(self.cli, capture_output=True).returncode, 0)

    def test_missing_uuid(self):
        args = self.cli[:-2]
        result = subprocess.run(args, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b'--vault-id', result.stderr)
        self.assertFalse(self.dest.exists())
        with self.assertRaises(ValueError):
            daily.vault(self.root, self.device, None)

    def test_scheduler_namespace(self):
        job = daily.job_label(self.vid, self.device)
        self.assertEqual(job, daily.job_label(self.vid.upper(), self.device.upper()))
        self.assertNotEqual(job, daily.job_label(str(uuid.uuid4()), self.device))
        self.assertNotEqual(job, daily.job_label(self.vid, 'different'))
        with mock.patch.object(daily.sys, 'platform', 'linux'), \
             mock.patch.object(daily, 'linux', return_value='enabled') as backend, \
             mock.patch.object(sys, 'argv', [str(SCRIPT), 'status', *self.cli[4:]]), \
             mock.patch('builtins.print'):
            daily.main()
            self.assertEqual(backend.call_args.args[:2], ('status', job))
            self.assertEqual(backend.call_args.args[2][-2:], ['--vault-id', self.vid])

    def test_backfill(self):
        def dated(n):
            day = datetime.date.today() - datetime.timedelta(days=n)
            return self.source.with_name(day.isoformat() + '.json')
        data = dict(facts=['回顾'], habits=[], reviewed=True)
        for n in (1, 7, 8):
            dated(n).write_text(json.dumps(data))
        dated(2).write_text('{"broken":')
        dated(3).write_text(json.dumps(dict(data, reviewed=False)))
        dated(4).write_text(json.dumps(dict(data, facts=[])))
        dated(5).write_text(json.dumps(dict(data, habits=['secret=example'])))
        result = subprocess.run(self.cli, capture_output=True, check=True)
        self.assertEqual(result.stdout.count(b'backfilled:'), 2)
        self.assertEqual(result.stderr.count(b'Skipped historical input'), 3)
        self.assertNotIn(b'example', result.stderr)
        self.assertFalse(daily.read(self.dest)['reviewed'])
        names = {p.name for p in self.dest.parent.iterdir()}
        self.assertEqual(names, {self.dest.name, dated(1).name, dated(7).name})
        for n in (1, 7):
            entry = daily.read(self.dest.parent / dated(n).name)
            self.assertEqual(entry['facts'], data['facts'])
            self.assertEqual(entry['date'], dated(n).stem)
        again = subprocess.run(self.cli, capture_output=True, check=True)
        self.assertNotIn(b'backfilled:', again.stdout)
        dated(2).write_text(json.dumps(data))
        again = subprocess.run(self.cli, capture_output=True, check=True)
        self.assertEqual(again.stdout.count(b'backfilled:'), 1)

    def test_append_only(self):
        daily.journal(*self.args)
        content = dict(facts=['发布了演示版'], habits=['常用中文'], reviewed=True)
        self.source.write_text(json.dumps(content))
        self.assertEqual(daily.journal(*self.args), 'written')
        self.source.unlink()
        self.assertEqual(daily.journal(*self.args), 'unchanged')
        self.source.write_text(json.dumps(dict(content, facts=[])))
        with self.assertRaises(ValueError):
            daily.journal(*self.args)
        self.assertEqual(daily.read(self.dest)['facts'], content['facts'])

    def test_data_rejection(self):
        for error in [dict(reviewed=False), dict(file='demo'), dict(facts=['#\nbody']),
                      dict(habits=['https://example.org']), dict(facts=['secret=demo']),
                      dict(habits=['密码']), dict(facts=['abc'] * 13), dict(habits=['x' * 161])]:
            data = dict(facts=[], habits=[], reviewed=True)
            data.update(error)
            self.source.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                daily.journal(*self.args)
            self.assertFalse(self.dest.exists())

    def test_invalid_dest(self):
        self.dest.parent.mkdir()
        self.dest.write_text('{}')
        with self.assertRaises(ValueError):
            daily.journal(*self.args)
        self.assertEqual(self.dest.read_text(), '{}')

    def test_duplicate_review_flag(self):
        self.source.write_text('{"reviewed":false,"reviewed":true,"facts":[],"habits":[]}')
        with self.assertRaises(ValueError):
            daily.journal(*self.args)
        self.assertFalse(self.dest.exists())

    def test_concurrent_edit(self):
        def interfering_check(*args):
            if self.dest.parent.exists():
                self.dest.write_text('{"manually":"edited"}')
            return self.vid
        with mock.patch.object(daily, 'vault', side_effect=interfering_check):
            with self.assertRaisesRegex(ValueError, 'Concurrent'):
                daily.journal(*self.args)
        self.assertEqual(daily.read(self.dest), {'manually': 'edited'})

    def test_label_and_root(self):
        for name in ['../demo', 'demo\\evil', 'aux', 'a:b', '..', '', 'a' * 49]:
            with self.assertRaises(ValueError):
                daily.vault(self.root, name, self.vid)
        with self.assertRaises(ValueError):
            daily.vault(Path('relative'), self.device, self.vid)

    def test_symlinks(self):
        try:
            self.dest.parent.symlink_to(self.root.parent, target_is_directory=True)
        except OSError:
            self.skipTest('Symlinks unavailable')
        with self.assertRaises(ValueError):
            daily.journal(*self.args)
        self.dest.parent.unlink()
        self.source.symlink_to(self.marker)
        with self.assertRaises(ValueError):
            daily.journal(*self.args)
        self.source.unlink()
        alias = self.root.parent / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            daily.vault(alias, self.device, self.vid)

    @mock.patch.object(daily, 'execute')
    def test_mac(self, execute):
        def runner(*args, **kwargs):
            return not kwargs.get('probe')
        execute.side_effect = runner
        name = 'org.violet.daily.demo'
        path = self.root / 'Library/LaunchAgents' / (name + '.plist')
        with mock.patch.object(Path, 'home', return_value=self.root), \
             mock.patch.object(daily.os, 'getuid', create=True, return_value=111):
            self.assertEqual(daily.mac('status', name, self.cli), 'absent')
            self.assertEqual(daily.mac('install', name, self.cli), 'enabled')
            self.assertEqual(plistlib.loads(path.read_bytes())['ProgramArguments'], self.cli)
            execute.side_effect = None
            execute.return_value = True
            self.assertEqual(daily.mac('install', name, self.cli), 'enabled')
            self.assertEqual(sum(c.args[1] == 'bootstrap' for c in execute.call_args_list), 1)
            with self.assertRaises(ValueError):
                daily.mac('uninstall', name, self.cli + ['unexpected'])
            self.assertEqual(daily.mac('uninstall', name, self.cli), 'absent')
            self.assertFalse(path.exists())

    @mock.patch.object(daily, 'execute')
    def test_linux(self, execute):
        execute.side_effect = lambda *args, **kwargs: not kwargs.get('probe')
        name = 'org.violet.daily.demo'
        path = self.root / '.config/systemd/user' / (name + '.service')
        with mock.patch.object(Path, 'home', return_value=self.root):
            self.assertEqual(daily.linux('status', name, self.cli), 'absent')
            self.assertEqual(daily.linux('install', name, self.cli), 'enabled')
            self.assertIn('%% $$', path.read_text())
            self.assertEqual(daily.linux('install', name, self.cli), 'enabled')
            with self.assertRaises(ValueError):
                daily.linux('uninstall', name, self.cli + ['unexpected'])
            self.assertEqual(daily.linux('uninstall', name, self.cli), 'absent')
            self.assertFalse(path.exists())

    @mock.patch.object(subprocess, 'run')
    def test_windows_invocation(self, run):
        for mode, state in [('status', 'absent'), ('install', 'enabled'),
                            ('install', 'enabled'), ('uninstall', 'absent')]:
            run.return_value.stdout = state.encode()
            self.assertEqual(daily.windows(mode, 'demo', self.cli), state)
            self.assertNotIn(str(self.root), run.call_args.args[0][-1])
            self.assertIn(str(self.root), run.call_args.kwargs['env']['VIOLET_ARGS'])


if __name__ == '__main__':
    unittest.main()
