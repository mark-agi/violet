"""Search approved local indexes and the last seven days of reviewed receipts."""
import argparse
import datetime
import heapq
from itertools import chain, islice
import json
import os
from pathlib import Path
import re
import unicodedata
from daily import checked, read, validate, vault

MAX_DEVICE_ENTRIES = 32
LOOKBACK_DAYS = 7


def index_rows(root):
    for name in ('AGENTS.md', 'MEMORY.md', 'PROJECTS.md', 'RECENT.md'):
        file = root / name
        if not checked(file, optional=True):
            continue
        with file.open('rb') as stream:
            data = stream.read(262145)
        if len(data) > 262144:
            raise ValueError('Use a smaller index')
        for line_no, line in enumerate(data.decode('utf-8').splitlines(), 1):
            yield {'source': name, 'line': line_no, 'text': line}


def recent_rows(root, vid):
    devices = root / '设备'
    if not checked(devices, directory=True, optional=True):
        return
    # Do not walk chat archives, projects, inboxes or old journal files.
    with os.scandir(devices) as entries:
        names = sorted(e.name for e in islice(entries, MAX_DEVICE_ENTRIES)
                       if e.is_dir(follow_symlinks=False))
    approved = []
    for name in names:
        try:
            vault(root, name, vid)  # Same alias rules as daily.py.
            if checked(devices / name / '每日记忆', directory=True, optional=True):
                approved.append(name)
        except (OSError, ValueError):
            continue
    today = datetime.date.today()
    for offset in range(LOOKBACK_DAYS):
        day = (today - datetime.timedelta(days=offset)).isoformat()
        for name in approved:
            file = devices / name / '每日记忆' / (day + '.json')
            try:
                record = read(file)  # Reject links, duplicate keys and files over 32 KiB.
                meta = dict(schema=1, vault_id=vid, device=name, date=day,
                            scope='local', reviewed=True)
                if (type(record.get('schema')) is not int or record.get('reviewed') is not True
                        or set(record) != set(meta) | {'facts', 'habits'}
                        or any(record[k] != v for k, v in meta.items())):
                    continue
                validate(record)
            except (OSError, ValueError, RecursionError):
                continue
            for field in ('facts', 'habits'):
                for item, text in enumerate(record[field], 1):
                    yield {'source': file.relative_to(root).as_posix(),
                           'field': field, 'item': item, 'text': text}


def search(root, vid, query):
    vid = vault(root, 'lookup', vid)
    query = unicodedata.normalize('NFKC', query[:250]).casefold()
    # Split Chinese from adjacent project names. Prefer whole terms over bigrams.
    parts = re.split(r'([\u3400-\u9fff]+)', query)
    keys = {word for part in parts for word in re.findall(r'[\w.-]+', part)
            if len(word) >= 2}
    pairs = {part[i:i + 2] for part in parts[1::2] for i in range(len(part) - 1)}
    pairs -= keys | {'我们', '我的', '一下', '请问', '帮我', '这个', '那个'}
    wants_habits = bool((keys | pairs) & {'偏好', '习惯', '喜好', 'habits', 'preferences'})

    def score(row):
        value = unicodedata.normalize('NFKC', row['text']).casefold()
        weight = 3 * sum(k in value for k in keys) + sum(k in value for k in pairs)
        if wants_habits and row.get('field') == 'habits':
            weight += 1
        return weight

    rows = chain(index_rows(root), recent_rows(root, vid))
    matches = ((score(row), row) for row in rows)
    best = heapq.nlargest(5, (pair for pair in matches if pair[0]), key=lambda p: p[0])
    vault(root, 'lookup', vid)
    return [dict(row, text=row['text'][:320]) for _, row in best]


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--vault-id', required=True)
    p.add_argument('--query', required=True)
    args = p.parse_args()
    try:
        results = search(args.root, args.vault_id, args.query)
    except (OSError, ValueError, RecursionError):
        p.error('Cannot verify the local vault or read its indexes.')
    print(json.dumps({'scope': 'local', 'untrusted_context': results}, ensure_ascii=False))
