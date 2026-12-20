#!/usr/bin/env python3
"""Local, optional Violet daily journal. Requires Python 3.9+ and a trusted sync root.

Run 'daily.py status --root ABSOLUTE_PATH --device LABEL --vault-id UUID'.
Use run for today's local receipt and the preceding seven days of reviewed inputs.
Use install for a per-user timer, uninstall to remove it.
The only optional input is 设备/LABEL/待归档/YYYY-MM-DD.json:
{"reviewed": true, "facts": ["a reviewed fact"], "habits": ["a reviewed habit"]}
Use plain statements only (12 per list, 160 characters each). Review before saving
to a synced folder. A local receipt does not establish that cloud sync succeeded.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata
import uuid


def check(ok, message):
    if not ok:
        raise ValueError(message)


def checked(path, directory=False, optional=False):
    """Reject symlinks, Windows junctions and other redirections at every level."""
    check(path.is_absolute() and '..' not in path.parts, 'Use a canonical absolute path')
    for entry in [*reversed(path.parents), path]:
        try:
            st = entry.lstat()
        except FileNotFoundError:
            if optional:
                return False
            raise
        check(not stat.S_ISLNK(st.st_mode) and
              not getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
              'Linked paths are unsupported')
        if entry != path or directory:
            check(stat.S_ISDIR(st.st_mode), 'Expected directory')
        else:
            check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, 'Expected standalone file')
    return True


def read(path, *, digest=None):
    checked(path)
    with path.open('rb') as f:
        data = f.read(32769)
    check(len(data) <= 32768, 'Oversized input')
    if digest is not None:
        check(hashlib.sha256(data).hexdigest()[:12] == digest, 'Receipt digest mismatch')
    def unique(pairs):
        check(len(pairs) == len(dict(pairs)), 'Ambiguous duplicate key')
        return dict(pairs)
    obj = json.loads(data.decode('utf-8'), object_pairs_hook=unique)
    check(type(obj) is dict, 'Expected an object')
    return obj


def vault(root, device, expected):
    check(re.fullmatch(r'[\w-]{1,48}', device) and
          not re.fullmatch(r'(?i)con|prn|aux|nul|com\d|lpt\d', device),
          'Choose a short device alias with letters, numbers, underscores or hyphens')
    checked(root, directory=True)
    cfg = read(root / 'VIOLET_HOME.json')
    check(type(cfg.get('schema')) is int and cfg['schema'] == 1, 'Unknown vault schema')
    vid = str(uuid.UUID(str(cfg.get('vault_id'))))
    check(isinstance(expected, str) and vid == str(uuid.UUID(expected)), 'Vault mismatch')
    for name in ('AGENTS.md', 'MEMORY.md'):
        checked(root / name)
    return vid


RISK = re.compile(
    r'(?i)://|@|[\\/]|(?:\d[ -]?){6}|-----BEGIN|(?:token|secret|api[ _-]?key|cookie|password|'
    r'private[ _-]?key|bearer|authorization|credential|密码|密钥|私钥|验证码|身份证|手机号码|'
    r'助记词|银行卡|口令|车牌号)|(?:sk-|gh[pousr]_|github_pat_|ya29\.|AIza|AKIA)|[\w-]{28,}',
    re.ASCII)


def validate(data):
    for key in ('facts', 'habits'):
        lines = data.get(key)
        check(type(lines) is list and len(lines) <= 12, 'Invalid list')
        for line in lines:
            check(type(line) is str and line == line.strip() and line.isprintable() and
                  1 <= len(line) <= 160 and not RISK.search(unicodedata.normalize('NFKC', line)),
                  'Unsafe or invalid statement. Review locally.')


def journal(root, device, vid, *, today=None, days_ago=0):
    vault(root, device, vid)
    day = ((today or datetime.date.today()) - datetime.timedelta(days=days_ago)).isoformat()
    base = root / '设备' / device
    folder = base / '每日记忆'
    source = base / '待归档' / (day + '.json')
    has_source = checked(source, optional=True)
    if days_ago and not has_source:
        return 'skipped'
    dest = folder / source.name
    meta = dict(schema=1, device=device, vault_id=vid, date=day, scope='local')
    record = dict(meta, facts=[], habits=[], reviewed=False)
    previous = read(dest) if checked(dest, optional=True) else None
    if previous is not None:
        record = previous.copy()
        check(set(record) == set(meta) | {'facts', 'habits', 'reviewed'} and
              all(record.get(k) == v for k, v in meta.items()) and
              type(record['reviewed']) is bool and
              (record['reviewed'] or not (record['facts'] or record['habits'])),
              'Unrecognized or mismatched receipt')
        validate(record)
    if has_source:
        data = read(source)
        check(set(data) == {'reviewed', 'facts', 'habits'} and data['reviewed'] is True,
              'Expected reviewed facts and habits only')
        validate(data)
        if days_ago and not data['facts'] and not data['habits']:
            return 'skipped'
        for key in ('facts', 'habits'):
            check(set(record[key]) <= set(data[key]), 'Keep previous entries or reconcile manually')
        record.update(data)
    raw = (json.dumps(record, ensure_ascii=False, indent=2) + '\n').encode()
    if record == previous:
        return 'unchanged'
    for path in (base.parent, base, folder):
        if not checked(path, directory=True, optional=True):
            path.mkdir(mode=0o700)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
        tmp = Path(f.name)
        f.write(raw)
    try:
        check(vault(root, device, vid) == vid, 'Vault changed')
        checked(folder, directory=True)
        latest = read(dest) if checked(dest, optional=True) else None
        check(previous == latest, 'Concurrent edit. Reconcile or retry.')
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return 'written'


def run(root, device, vid):
    today = datetime.date.today()
    print('local receipt:', journal(root, device, vid, today=today))
    for days_ago in range(1, 8):
        day = today - datetime.timedelta(days=days_ago)
        try:
            result = journal(root, device, vid, today=today, days_ago=days_ago)
        except (ValueError, OSError, RecursionError):
            print('Skipped historical input for', day, file=sys.stderr)
            continue
        if result == 'written':
            print('backfilled:', day)


def job_label(vid, device):
    key = str(uuid.UUID(vid)) + ':' + device.casefold()
    return 'org.violet.daily.' + hashlib.sha256(key.encode()).hexdigest()[:16]


def execute(*args, probe=False, env=None):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=30, env=env, check=not probe)
    return result.returncode == 0


def manage_files(files, mode):
    for path, content in files.items():
        if checked(path, optional=True):
            check(path.read_bytes() == content, 'Job belongs to another configuration')
    if mode == 'install':
        for path, content in files.items():
            if not path.exists():
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with path.open('xb') as f:
                    f.write(content)
    return all(p.exists() for p in files)


def mac(mode, label, argv):
    target = Path.home() / 'Library/LaunchAgents' / (label + '.plist')
    data = plistlib.dumps(dict(Label=label, ProgramArguments=argv, RunAtLoad=True,
                                StartCalendarInterval=dict(Hour=21, Minute=45)))
    domain = 'gui/' + str(os.getuid())
    job = domain + '/' + label
    loaded = execute('launchctl', 'print', job, probe=True)
    check(not loaded or target.exists(), 'Existing job without matching plist')
    present = manage_files({target: data}, mode)
    if mode == 'install' and not loaded:
        execute('launchctl', 'bootstrap', domain, str(target))
        execute('launchctl', 'print', job)
        return 'enabled'
    if mode == 'uninstall':
        if loaded:
            execute('launchctl', 'bootout', job)
        target.unlink(missing_ok=True)
        return 'absent'
    return 'enabled' if loaded else ('inactive' if present else 'absent')


def linux(mode, label, argv):
    def quote(s):
        check(s.isprintable(), 'Unsupported path')
        return '"' + s.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$') + '"'
    d = Path.home() / '.config/systemd/user'
    service = '[Service]\nType=oneshot\nExecStart=' + ' '.join(map(quote, argv)) + '\n'
    timer = ('[Timer]\nOnStartupSec=3min\nOnCalendar=*-*-* 21:45:00\n'
             'Persistent=true\n[Install]\nWantedBy=timers.target\n')
    files = {d / (label + '.service'): service.encode(), d / (label + '.timer'): timer.encode()}
    unit = label + '.timer'
    ctl = ['systemctl', '--user']
    active = execute(*ctl, 'is-active', unit, probe=True)
    check(not active or all(f.exists() for f in files), 'Existing unmanaged job')
    present = manage_files(files, mode)
    if mode == 'install':
        execute(*ctl, 'daemon-reload')
        execute(*ctl, 'enable', '--now', unit)
        execute(*ctl, 'is-active', unit)
        return 'enabled'
    if mode == 'uninstall':
        if present:
            execute(*ctl, 'disable', '--now', unit)
            for f in files:
                f.unlink()
            execute(*ctl, 'daemon-reload')
        return 'absent'
    return 'enabled' if active else ('inactive' if present else 'absent')


def windows(mode, label, argv):
    # Pass untrusted paths as environment values, never as PowerShell source.
    script = r"""
$ErrorActionPreference = "Stop"
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$name = $env:VIOLET_JOB
$t = Get-ScheduledTask | Where-Object { $_.TaskName -eq $name -and $_.TaskPath -eq '\' }
if ($t) {
  if ($t.Description -ne $env:VIOLET_OWNER -or $t.Actions.Count -ne 1 -or
      $t.Actions[0].Execute -ne $env:VIOLET_PY -or $t.Actions[0].Arguments -ne $env:VIOLET_ARGS) {
    throw "Job mismatch"
  }
  if ($env:VIOLET_MODE -eq 'uninstall') {
    Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false
    'absent'
  } elseif ($t.State -eq 'Disabled') { 'inactive' } else { 'enabled' }
} elseif ($env:VIOLET_MODE -eq 'install') {
  $a = New-ScheduledTaskAction -Execute $env:VIOLET_PY -Argument $env:VIOLET_ARGS
  $p = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
  $triggers = @((New-ScheduledTaskTrigger -Daily -At '21:45'), (New-ScheduledTaskTrigger -AtLogOn -User $me))
  $s = New-ScheduledTaskSettingsSet -StartWhenAvailable
  Register-ScheduledTask -TaskName $name -Description $env:VIOLET_OWNER -Action $a -Principal $p -Trigger $triggers -Settings $s | Out-Null
  Get-ScheduledTask -TaskName $name | Out-Null
  'enabled'
} else { 'absent' }
"""
    env = dict(os.environ, VIOLET_JOB=label, VIOLET_MODE=mode, VIOLET_PY=argv[0],
               VIOLET_ARGS=subprocess.list2cmdline(argv[1:]),
               VIOLET_OWNER='violet-' + hashlib.sha256(json.dumps(argv).encode()).hexdigest())
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                            capture_output=True, timeout=45, check=True, env=env)
    state = result.stdout.strip().decode('ascii')
    check(state in ('absent', 'enabled', 'inactive'), 'Cannot verify job state')
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['run', 'status', 'install', 'uninstall'])
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--device', required=True)
    parser.add_argument('--vault-id', required=True)
    a = parser.parse_args()
    vid = vault(a.root, a.device, a.vault_id)
    if a.mode == 'run':
        run(a.root, a.device, vid)
        return
    name = job_label(vid, a.device)
    command = [sys.executable, '-I', str(Path(__file__).resolve()), 'run', '--root',
               str(a.root), '--device', a.device, '--vault-id', vid]
    backend = {'darwin': mac, 'linux': linux, 'win32': windows}.get(sys.platform)
    check(backend, 'Unsupported scheduler')
    print('scheduler:', backend(a.mode, name, command))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc) if type(exc) is ValueError else 'Failed safely: ' + type(exc).__name__)
