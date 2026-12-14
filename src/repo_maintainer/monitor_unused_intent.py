"""First manual plan after a terminal intent which never opened its session."""
from dataclasses import asdict
from datetime import datetime
import json
import uuid

from .dashboard import unlinked
from .issue_intake import fingerprint
from .maintenance_rules import require
from .monitor_history import budget_at, identity, journal, object_at
from .store import now
from .task_session import repository_identity


KIND = 'first_plan_after_unused_intent'


def ancestry(db, eid, original):
    """Check every predecessor and the unique event head without changing either."""
    head = db.execute("SELECT body FROM objects WHERE kind='monitor_continuation_head' AND id=?",(eid,)).fetchone()
    head = json.loads(head[0]) if head else None
    rows = {}
    for key,body in db.execute("SELECT id,body FROM objects WHERE kind='monitor_continuation'"):
        row = json.loads(body)
        if row.get('event_id') == eid:
            require(key == row['id'],'原后继编号不符')
            rows[key] = row
    latest = rows.get(head['id']) if head else original
    current = latest
    visited = set()
    while current is not original:
        require(current and current.get('kind') == KIND and current['id'] not in visited
                and current['original_intent_sha256'] == fingerprint(original)
                and current['binding'] == original['binding']
                and current['mode'] == 'approval' and current['max_attempts'] == 1,
                '旧后继不属于本事件原人工意图')
        visited.add(current['id'])
        previous = rows.get(current['predecessor_id']) if current['predecessor_id'] else original
        require(previous and previous['status']=='failed_no_replay'
                and current['previous_intent_sha256'] == fingerprint(previous),'原前驱现场或指纹已变化')
        current = previous
    require(visited == set(rows),'存在游离或分叉后继')
    return head,latest


def native_context(service, mid, opened, view):
    event, source, policy, provider, root, registry, _, _ = opened
    from .task_planning import TaskPlanner
    require(callable(getattr(provider,'task_identity',None)), '原任务缺少 Pi 身份')
    planner = TaskPlanner(registry,source.root,policy,provider,{'memory':None,'structure':None})
    planner.use_controller_read_roots(service.monitor.root_rules.current(mid,required=True)['settings']['read_roots'])
    return planner, root, service.monitor.execution.plan_issue(event,view)


def prove_native(db, original, head, native_id, context, *, historical=False):
    """Bind the unlinked revision-zero allocation to this event's signed failed job."""
    from .local_ui import json_digest
    planner, root, issue = context
    require({unlinked(path).name for path in root.iterdir()} == {'ui-state'},
            '原事件已生成文件或存在未登记结果，须先核验')
    records = [original]
    cursor = head['id'] if head else None
    while cursor:
        row = object_at(db,'monitor_continuation',cursor)
        records.append(row)
        cursor = row['predecessor_id']
    by_job = {row['job_id']:row for row in records}
    require(len(by_job) == len(records),'重复的原操作编号')
    signature = json_digest({'action':'plan','payload':{'issue':issue}})
    with journal(root) as session:
        require(not session.execute("SELECT 1 FROM objects WHERE kind IN ('attempt','run','plan','pi_task_link') LIMIT 1").fetchone()
                and budget_at(session)['requests_used'] == budget_at(session)['requests_reserved_unknown'] == 0,
                '原事件已有消费、显式 Native 关联或修复结果')
        jobs = {key:object_at(session,'job',key) for (key,) in session.execute(
            "SELECT id FROM objects WHERE kind='job' ORDER BY rowid")}
    require(jobs and set(jobs) == {row['job_id'] for row in records if row.get('job_error')},
            '原失败意图与会话操作不能唯一对应')
    for key,job in jobs.items():
        row = by_job[key]
        require(job.get('id') == key and job.get('action') == 'plan' and job.get('signature') == signature
                and job.get('status') == 'failed' and job.get('error') and job.get('error','')[:2000] == row['job_error']
                and 'result' not in job and datetime.fromisoformat(row.get('created_at') or row['started_at'])
                <= datetime.fromisoformat(job['started_at']) <= datetime.fromisoformat(job['finished_at'])
                <= datetime.fromisoformat(row['finished_at']), '原规划操作签名、终态或归属变化')
    first = next(iter(jobs.values()))
    _, pin = planner.pristine(native_id, issue, db, historical=historical)
    return {**pin,'job_id':first['id'],'job_sha256':fingerprint(first),'jobs_sha256':fingerprint(jobs)}


def prove_unused(monitor, mid, event, source, db, context=None, *, historical=False):
    eid = event['id']
    original = event['root_execution']
    require(original and original['status'] == 'failed_no_replay'
            and type(original.get('max_attempts')) is int and original['max_attempts'] == 1
            and set(original) <= {'binding','status','max_attempts','budget_at_consent','job_id',
                                  'started_at','finished_at','correlation','job_error'}
            and original['binding']['mode'] == 'approval' and not event.get('plan_id')
            and not event.get('failure_successor'), '原意图必须是明确结束且未启动方案的人工事件')
    identity(original['job_id'],32)
    started = datetime.fromisoformat(original['started_at'])
    require(started.tzinfo is not None and datetime.fromisoformat(original['finished_at']) >= started,
            '原意图时间无效')
    budget = budget_at(db)
    require(budget == original['budget_at_consent'] and budget['requests_reserved_unknown'] == 0
            and budget['requests_remaining'] > 0, '原模型额度有变化或消费未知')
    owner = unlinked(monitor.root/mid)
    if context is None:
        require((mid,'root-'+eid) not in monitor.servers and not unlinked(owner/'r'/eid).exists(),
                '原事件已有会话现场；必须核查原结果')
    attempts = db.execute("SELECT body FROM objects WHERE kind='attempt'")
    for (body,) in attempts:
        attempt = json.loads(body)
        require(attempt.get('status') == 'finished' and datetime.fromisoformat(attempt['finished_at']) < started,
                '原意图开始后有模型请求或消费记录，不能另建规划')
    source_id = repository_identity(source.root, source.common_dir)
    native = {key:json.loads(body) for key,body in db.execute("SELECT id,body FROM objects WHERE kind='pi_task'")}
    directory = unlinked(owner/'task-sessions')
    on_disk = {unlinked(path).name for path in directory.iterdir()} if directory.exists() else set()
    relevant = [key for key,task in native.items() if task['scope']['repository_sha256'] == source_id]
    require(on_disk == set(native) and len(relevant) == (1 if context else 0),
            '原Native归属不唯一或有未登记目录')
    head,latest = ancestry(db,eid,original)
    require(latest['status']=='failed_no_replay' and latest.get('finished_at')
            and not any(k in latest for k in ('plan_id','run_id','ci_result'))
            and (context or 'job_error' not in latest)
            and latest['budget_at_consent']==budget, '最近后继尚未明确终结或已有工作结果')
    pin = prove_native(db,original,head,relevant[0],context,historical=historical) if context else None
    return budget,head,latest,pin


def inspect(service, mid, eid, request, opened=None):
    monitor = service.monitor
    if opened:
        event,source,policy,_,_,_,binding,_ = opened
    else:
        event, source, policy, _, binding = monitor.execution.context(mid,eid)
    require(request['run_id'] is None and request['mode'] == binding['mode'] == 'approval'
            and event.get('root_execution') and event['root_execution']['binding'] == binding,
            '需要同一基线、来源和人工模式的原意图')
    if getattr(monitor.hub,'correlation',None):
        monitor.hub.correlation.verify_unused_monitor(mid,event)
    registry = monitor.registries[mid]
    view = {'binding':binding,'policy':json.loads(json.dumps(asdict(policy)))}
    context = native_context(service,mid,opened,view) if opened else None
    with registry.transaction() as db:
        stored = object_at(db,'event',eid)
        require(stored['root_execution'] == event['root_execution'],'原意图已变化')
        budget,head,latest,pin = prove_unused(monitor, mid, stored, source, db, context)
    return service.receipt({'monitor_id':mid,'event_id':eid,'mode':'approval','run_id':None,'head':head,
        'binding':binding,'budget':budget,'intent_sha256':fingerprint(latest),
        'root_intent_sha256':fingerprint(event['root_execution']),
        'status':'first_plan_existing_native_available' if pin else 'first_plan_available',
        **({'pristine_native':pin} if pin else {}),
        'can_continue':True,'can_abort':False,'can_reconcile':False,
        'model_requests':0,'push_or_merge':False,'new_approval_required':True,'max_attempts':1,
        'policy':json.loads(json.dumps(asdict(policy))),'model_limits':monitor.hub.original_model_limits(),
        'message':('原失败作业与唯一未使用的 Native 任务已核对。确认后沿用该任务和原账首次生成方案，随后需单独审批。'
                   if pin else '原意图在创建会话前结束。确认后将沿用原额度首次生成方案，随后需单独审批。')})


def start(service, value):
    monitor = service.monitor
    mid, eid = value['monitor_id'], value['event_id']
    context = None
    if 'pristine_native' in value:
        opened = service.context(mid,eid)
        event,source,_,_,_,_,binding,_ = opened
        context = native_context(service,mid,opened,value)
    else:
        event,source,_,_,binding = monitor.execution.context(mid,eid)
    require(binding == value['binding'],'来源绑定已变化，请重新核查')
    registry = monitor.registries[mid]
    row = {'id':uuid.uuid4().hex,'kind':KIND,'event_id':eid,'binding':binding,
           'status':'started','mode':'approval','max_attempts':1,'job_id':uuid.uuid4().hex,
           'original_intent_sha256':value['root_intent_sha256'],'inspection_sha256':fingerprint(value),
           'previous_intent_sha256':value['intent_sha256'],'predecessor_id':value['head']['id'] if value['head'] else None,
           'budget_at_consent':value['budget'],'created_at':now()}
    with registry.transaction() as db:
        budget,head,latest,pin = prove_unused(monitor,mid,object_at(db,'event',eid),source,db,context)
        require(pin == value.get('pristine_native'),'原 Native、失败操作或读权限已变化')
        if pin:
            row['pristine_native'] = pin
        require(budget == value['budget'] and head == value['head'] and fingerprint(latest)==value['intent_sha256'],
                '原模型请求状态已变化')
        service.save_head(registry,eid,head,value['intent_sha256'],row,db)
    try:
        correlation = getattr(monitor.hub,'correlation',None)
        if correlation:
            receipt = correlation.claim_monitor_continuation(mid,event,row,lambda:monitor.execution.context(mid,eid))
            if receipt is not None:
                row['correlation'] = receipt
                registry.put('monitor_continuation',row['id'],row)
        server = monitor.execution.session(mid,event)
        monitor.execution.submit_repair(mid,event,row,value,server)
        return {'monitor_id':mid,'event_id':eid,'status':row['status'],'plan_id':row['plan_id'],
                'launch_url':server.url,'run_id':row.get('run_id')}
    except BaseException:
        row.update(status='failed_no_replay',finished_at=now())
        raise
    finally:
        registry.put('monitor_continuation',row['id'],row)
