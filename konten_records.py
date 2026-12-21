"""只读本地公开四麻档案。按牌谱日期、公开实况日期和座位名取交集。"""
from collections import Counter
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import re
import tarfile

ROOT = Path(__file__).resolve().parent
ARCHIVE = 'https://huggingface.co/datasets/nikketryhard/tenhou-houou-mjai'
REVISION = '6450bb584cef43ede3b514df48e301a832c6818b'
DIGEST = {
    2020: 'cceda4c57171c062dbf2ddf9183f55e4cd82a22f7e4687cc27576d6795ce4455',
    2021: 'cc07362085ca44c2fd702e9bbfdcd9d66771be3704e201f55b1dbd21837b7073',
    2022: '557eb783a153215e4bdb699ea5842ca4d90188669321dadbdfd845cc48de5aae',
    2023: '3c0e45ffefc97db2817dce35d529151911fc8eceb976e220277b2748a3830c9a',
    2024: 'ed930739cba81f2e68197b851f166c20842cd89ed906210597600f83b1af4650',
    2026: '86319ea7d42ff9ec6d877567ad83d1788c5840a49abaf672e6330d6132501f02',
}
FORMAT = re.compile(r'(\d{6})_([a-f0-9]{8}(?:_[a-f0-9]{4}){3}_[a-f0-9]{12})\.mjai\.json\.zst')
LIMIT = 2_000_000


def sources(path=ROOT / 'konten_sources.json'):
    evidence = {}
    for name, records in json.loads(path.read_text('utf8')).items():
        for date, video, rank in records:
            day = datetime.strptime(date, '%y%m%d')
            if (day.year not in DIGEST or (name, date) in evidence or
                    not re.fullmatch(r'[\w-]{11}', video, re.ASCII) or not rank):
                raise ValueError(f'公开实况索引无效 {date}')
            evidence[name, date] = dict(name=name, date=date, source=video, level=rank)
    return evidence


def games(path, year, evidence, audit):
    """不解包，不将无关座位的名字或手牌写入磁盘。"""
    import zstandard
    if year not in DIGEST:
        raise ValueError('未核对过的档案年份')
    with path.open('rb') as file:
        if hashlib.file_digest(file, 'sha256').hexdigest() != DIGEST[year]:
            raise ValueError(f'{year} 年档案校验失败')
    days = {day for who, day in evidence}
    z = zstandard.ZstdDecompressor(max_window_size=8 * 1024 * 1024)
    found = set()
    with tarfile.open(path, mode='r:') as archive:
        for f in archive:
            if not f.isfile():
                continue
            audit['files'] += 1
            m = FORMAT.fullmatch(Path(f.name).name)
            if not m or not m[1].startswith(str(year)[-2:]):
                raise ValueError('档案包含其他年份或其他平台牌谱')
            if m[1] not in days:
                continue
            if f.size > LIMIT:
                raise ValueError('异常牌谱长度')
            with z.stream_reader(io.BytesIO(archive.extractfile(f).read())) as stream:
                first = stream.read(2048)
                head = json.loads(first.split(b'\n', 1)[0])
                if head['type'] != 'start_game' or len(head['names']) != 4:
                    audit['format'] += 1
                    continue
                matched = [i for i, name in enumerate(head['names']) if (name, m[1]) in evidence]
                if not matched:
                    continue
                raw = first + stream.read(LIMIT + 1 - len(first))
            if len(raw) > LIMIT:
                raise ValueError('解压后牌谱过大')
            events = [json.loads(line) for line in raw.splitlines()[1:]]
            if events[-1]['type'] != 'end_game' or events[0]['type'] != 'start_kyoku':
                audit['truncated'] += len(matched)
                continue
            uid = (m[1] + '_' + m[2]).replace('_', '-')
            for seat in matched:
                name = head['names'][seat]
                if (uid, seat) in found or head['names'].count(name) != 1:
                    audit['ambiguous'] += 1
                    continue
                found.add((uid, seat))
                audit['seats'] += 1
                yield dict(evidence[name, m[1]], game=uid, seat=seat), events


def rounds(events):
    start = None
    for i, e in enumerate(events):
        if e['type'] == 'start_kyoku':
            if start is not None:
                raise ValueError('缺少局末')
            start = i
        if e['type'] == 'end_kyoku':
            if start is None or events[i - 1]['type'] not in ('hora', 'ryukyoku'):
                raise ValueError('牌局缺少结算')
            yield events[start:i]
            start = None
    if start is not None:
        raise ValueError('牌局被截断')


def inventory(events):
    """四个座位分别守恒。旁观者可能到很晚才看见第五张，先从事件本身核对每次出入。"""
    for row in rounds(events):
        start=row[0]
        hands=[Counter(h) for h in start['tehais']]
        if len(hands)!=4 or any(c.total()!=13 for c in hands):
            return 'startHand'
        pool=Counter(t for h in start['tehais'] for t in h)
        pool[start['dora_marker']]+=1
        last=None
        drawn=[None]*4
        pons=[set() for _ in hands]
        for e in row[1:]:
            kind,actor,t=e['type'],e.get('actor'),e.get('pai')
            if kind=='tsumo':
                pool[t]+=1
                hands[actor][t]+=1
                drawn[actor]=t
                last=None
                continue
            if kind=='dora':
                pool[e['dora_marker']]+=1
                continue
            if kind=='dahai':
                if not hands[actor][t]:
                    return 'absentDiscard'
                if ((e['tsumogiri'] and drawn[actor]!=t) or
                        (not e['tsumogiri'] and drawn[actor]==t and hands[actor][t]==1)):
                    return 'drawFlag'
                last=actor,t
                removed=[t]
            elif kind in ('pon','chi','daiminkan','ankan'):
                if kind!='ankan' and (last!=(e['target'],t) or actor==e['target']):
                    return 'claimedTile'
                if kind=='pon':
                    pons[actor].add(tuple(sorted([t,*e['consumed']])))
                removed=e['consumed']
                last=None
            elif kind=='kakan':
                if tuple(sorted(e['consumed'])) not in pons[actor]:
                    return 'addedKan'
                removed=[t]
                last=None
            else:
                continue
            for tile in removed:
                if not hands[actor][tile]:
                    return 'absentMeld'
                hands[actor][tile]-=1
            drawn[actor]=None
        for suit in 'mps':
            red='5'+suit+'r'
            if pool[red]>1 or pool['5'+suit]>3:
                return 'redCount'
            pool['5'+suit]+=pool[red]
        if max(pool.values())>4:
            return 'fifthTile'
    return None


def outcome(events, seat):
    """统计和牌与放铳。多家荣和按一个放铳局计，每家的荣和单独计。"""
    result = Counter()
    for row in rounds(events):
        result['hands'] += 1
        result['win'] += any(e['type'] == 'hora' and e['actor'] == seat for e in row)
        result['deal'] += any(e['type'] == 'hora' and e['actor'] != seat
                              and e['target'] == seat for e in row)
        result['open'] += any(e['type'] in ('chi', 'pon', 'daiminkan') and
                              e['actor'] == seat for e in row)
        result['reach'] += any(e['type'] == 'reach' and e['actor'] == seat for e in row)
    return result
