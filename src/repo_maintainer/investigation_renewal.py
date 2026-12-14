"""Reviewed, append-only time grants. The original scope and cumulative counters stay authoritative."""
from datetime import datetime, timedelta, timezone
import json
import re

from .task_session import fingerprint, require


KIND = 'task_investigation_renewal'
MAX_EXTENSION = timedelta(hours=1)


def timestamp(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        result = None
    require(result and result.tzinfo and result.utcoffset() == timedelta(0),'须选择 UTC 到期时间')
    return result


def usage(row):
    return {key:row[key] for key in ('calls','output_bytes','scan_bytes','read_paths')} | {
        'receipt_count':len(row['receipts']),'receipts_sha256':fingerprint(row['receipts'])}


def history(db, journal, *, owner=None):
    task = journal['scope']['task_id']
    previous, expiry = None, journal['scope']['expires_at']
    for key, body in db.execute("SELECT id,body FROM objects WHERE kind=? AND id LIKE ? ORDER BY rowid",
                                (KIND,task+':%')):
        grant = json.loads(body)
        identifier = fingerprint(grant)
        current_owner = (grant.get('monitor_id'),grant.get('event_id'))
        if owner is None:
            owner = current_owner
        require(key == task+':'+identifier and set(grant) == {
            'task_id','scope_sha256','monitor_id','event_id','previous_sha256','previous_expires_at','expires_at',
            'approved_at','usage','inspection_sha256','actor'} and grant['actor']=='local-monitor-operator'
            and grant['task_id']==task and grant['scope_sha256']==journal['scope_sha256']
            and current_owner==owner and grant['previous_sha256']==previous and grant['previous_expires_at']==expiry
            and all(re.fullmatch('[0-9a-f]{16}',grant[k]) for k in ('monitor_id','event_id'))
            and re.fullmatch('[0-9a-f]{64}',grant['inspection_sha256']), '原调查续期记录与来源不符')
        approved, until = timestamp(grant['approved_at']), timestamp(grant['expires_at'])
        require(timestamp(expiry) <= approved < until <= approved+MAX_EXTENSION,'原调查续期边界无效')
        old = grant['usage']
        require(set(old)=={'calls','output_bytes','scan_bytes','read_paths','receipt_count','receipts_sha256'}
                and all(type(old[k]) is int and 0 <= old[k] <= journal[k] for k in ('calls','output_bytes','scan_bytes'))
                and type(old['receipt_count']) is int and 0 <= old['receipt_count'] <= len(journal['receipts'])
                and set(old['read_paths']).issubset(journal['read_paths'])
                and fingerprint(journal['receipts'][:old['receipt_count']]) == old['receipts_sha256'],
                '原调查已用次数、字节或收据发生回退')
        previous, expiry = identifier, grant['expires_at']
    return previous, expiry


def requested_window(previous, until, now):
    require(timestamp(previous) <= now < timestamp(until) <= now+MAX_EXTENSION,
            '只有已到期的原调查可以人工续期，请选择未来一小时内的明确时间')


def append(registry, db, record, preview):
    previous, expiry = history(db,record,owner=(preview['monitor_id'],preview['event_id']))
    now = datetime.now(timezone.utc)
    requested_window(expiry,preview['expires_at'],now)
    require(previous==preview['previous_sha256'] and expiry==preview['previous_expires_at']
            and fingerprint(record)==preview['investigation_sha256'], '原调查证据或授权已经变化')
    grant = {k:preview[k] for k in ('task_id','scope_sha256','monitor_id','event_id','previous_sha256',
                                    'previous_expires_at','expires_at')}
    grant.update(approved_at=now.isoformat(),usage=usage(record),inspection_sha256=fingerprint(preview),
                 actor='local-monitor-operator')
    key = fingerprint(grant)
    registry.put(KIND,grant['task_id']+':'+key,grant,db)
    return key
