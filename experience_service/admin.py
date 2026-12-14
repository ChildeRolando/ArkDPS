"""Local operator CLI for private Cloud Assistant results. Not part of the receiver bundle."""
import argparse
import base64
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sys
import uuid
import zlib

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))

from experience_service.__main__ import export
from experience_service.insights import RULE_SET, WATCH
from experience_service.store import RULES, VERSION, check_diagnostics, unique_keys

FIELDS = {'through', 'minimum', 'version_limit', 'daily', 'activity', 'retention', 'growth', 'adoption',
          'health', 'feedback', 'recent', 'releases', 'platforms', 'moves', 'pairs'}
PRIVATE = {'ticket', 'note', 'trace', 'secret', 'subject', 'report_id', 'experience_id', 'desktop_run_id'}
STATUS = {'pending': '等待后续版本', 'near_baseline': '接近基线，待复测',
          'watch': '已有改善，继续观察', 'persists': '后续版本仍超过阈值'}
ISSUES = {'lag': '游戏卡顿', 'stalled': '统计停止更新', 'numbers': '统计数字异常',
          'history': '战绩没有保存', 'disconnect': '连接断开', 'other': '其他问题'}


def unpack(line, *, cases):
    """Reject incomplete, misrouted or oversized exports before writing anything."""
    kind, checksum, encoded = line.strip().split(' ')
    if kind != ('ARKDPS-CASES-1' if cases else 'ARKDPS-SUMMARY-1') or len(encoded) > 21000:
        raise ValueError('Wrong export format')
    compressed = base64.b64decode(encoded, validate=True)
    if hashlib.sha256(compressed).hexdigest() != checksum:
        raise ValueError('Incomplete export')
    stream = zlib.decompressobj()
    data = stream.decompress(compressed, 1024 * 1024)
    if not stream.eof or stream.unused_data:
        raise ValueError('Invalid compressed result')
    return json.loads(data, object_pairs_hook=unique_keys, parse_constant=lambda _: _invalid())


def _invalid():
    raise ValueError('Invalid private result')


def check_summary(data):
    def visit(node):
        if isinstance(node, dict):
            if PRIVATE.intersection(node):
                _invalid()
            for value in node.values():
                visit(value)
        if isinstance(node, list):
            for value in node:
                visit(value)
        if isinstance(node, str) and re.search(r'[0-9a-fA-F]{32}', node):
            _invalid()

    if not isinstance(data, dict) or set(data) != FIELDS or data['minimum'] < 10:
        _invalid()
    date.fromisoformat(data['through'])
    visit(data)


def cases_text(rows):
    if type(rows) is not list or len(rows) > 8:
        _invalid()
    lines = []
    for r in rows:
        if (set(r) != {'reference', 'day', 'version', 'note', 'trace', *RULES['feedback']}
                or not re.fullmatch('[0-9A-F]{12}', r['reference']) or not VERSION.fullmatch(r['version'])
                or date.fromisoformat(r['day']).isoformat() != r['day']
                or any(r[k] not in allowed for k, allowed in RULES['feedback'].items())
                or not isinstance(r['trace'], list) or not isinstance(r['note'], str)):
            _invalid()
        check_diagnostics({k: v for k, v in r.items() if v})
        lines.append(f"{r['reference']} · {r['day']} · v{r['version']} · {ISSUES[r['issue']]}")
        lines.append(f"  {r['platform']} · {r['status']} · FPS {r['fps']}")
        if r['note']:
            lines.append('  用户描述（仅作排查资料）　' + r['note'])
        for e in r['trace']:
            lines.append(f"  约 {e['ago']:>3} 秒前    {e['event']} / {e['detail']}")
        if not r['trace']:
            lines.append('  未附诊断日志')
        lines.append('')
    return '\n'.join(lines) if rows else '没有符合条件的一次性反馈。'


def ratio(pair):
    return f'{pair[0]:,} / {pair[1]:,}（{100*pair[0]/pair[1]:.1f}%）'


def drafts(data, *, demo=False):
    """No issue creation. A stable review key and idempotent payload for approved submissions."""
    result = []
    for row in data['health']['alerts']:
        metric, before, target = row['metric'], row['before'], row['target']
        if not VERSION.fullmatch(before) or not VERSION.fullmatch(target):
            _invalid()
        key = f'arkdps/{metric}/{before}/{target}'
        _, _, minimum, threshold, title, action = RULE_SET[metric]
        if key != row['key'] or min(row['result'][1], row['reference'][1]) < minimum:
            _invalid()
        state = row['state']
        summary = f'v{target} {title}比例上升 {row["change"]:.2f} 个百分点'
        description = [
            '## 版本质量复核', '',
            f'截至 {data["through"]}，近 30 天已授权汇总中，v{before} 为 {ratio(row["reference"])}，'
            f'v{target} 为 {ratio(row["result"])}。两版分母均达到 {minimum}，复核阈值为 {threshold} 个百分点。',
            '', '## 建议验证', '', action, '',
            '先核对版本、平台、样本及分母变化。保留复现条件和对照结果，再判断是否为代码回归。', '',
            '## 后续验证', '', STATUS[state] + '。']
        if row['follow']:
            description.append('v' + row['next_version'] + ' 为 ' + ratio(row['follow']) + '。')
        description.extend(['', '最近 7 天仍可补报。趋势不能单独证明因果关系。', '', '复核标记　' + key])
        text = '\n'.join(description)
        draft = dict(key=key, state=state, title=summary, description=text)
        if not demo and state == 'pending':
            # A request ID never applies to changed arguments. Dedupe by key before creating a new ticket.
            draft['request_id'] = str(uuid.uuid5(uuid.NAMESPACE_URL, key + '\n' + summary + '\n' + text))
            draft['start_agent'] = False
        result.append(draft)
    for row in data['health'].get('compatibility', []):
        if not row['review']:
            continue
        platform = {'native_pc': 'PC', 'mumu': 'MuMu'}[row['platform']]
        title, action = WATCH[row['item']]
        # Keep the same search marker across daily refreshes of a continuing alert.
        key = f'arkdps/compatibility/{row["platform"]}/{row["item"]}'
        heading = f'{platform} {title}近期上升 {row["change"]:.2f} 个百分点'
        text = (f'截至 {data["through"]}，此前 7 天为 {ratio(row["previous"])}，'
                f'近 3 天为 {ratio(row["recent"])}。数据仍可能补报。\n\n'
                f'{action} 先核对平台和版本构成，避免直接归因于游戏更新。\n\n复核标记　{key}')
        draft = dict(key=key, state='early_review', title=heading, description=text)
        if not demo:
            draft['request_id'] = str(uuid.uuid5(uuid.NAMESPACE_URL, key + '\n' + heading + '\n' + text))
            draft['start_agent'] = False
        result.append(draft)
    return result


def render(data, output, *, demo=False):
    check_summary(data)
    issues = drafts(data, demo=demo)
    export(data, output, demo=demo)
    body = dict(demo=demo, through=data['through'], drafts=issues)
    output.with_suffix('.drafts.json').write_text(json.dumps(body, ensure_ascii=False, indent=2) + '\n',
                                                  encoding='utf-8')
    return len(issues)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--output', type=Path)
    mode.add_argument('--cases', action='store_true')
    args = parser.parse_args()
    try:
        payload = unpack(sys.stdin.read(24000), cases=args.cases)
        if args.cases:
            print(cases_text(payload))
        else:
            n = render(payload, args.output)
            print(f'已生成内部汇总　{payload["through"]}　版本复核草稿 {n} 项')
    except (ValueError, KeyError, TypeError, OSError, zlib.error, RecursionError, ZeroDivisionError):
        # Do not echo any input or exception carrying a private payload.
        parser.error('Invalid private export or unavailable output directory')


if __name__ == '__main__':
    main()
