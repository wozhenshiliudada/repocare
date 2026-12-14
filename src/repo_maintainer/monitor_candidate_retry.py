"""Explicit zero-model retry of a consumed monitor plan whose approved run stopped before testing."""
from dataclasses import asdict
import json
import uuid

from .dashboard import read_json, unlinked
from .git import RepositoryGateway
from .issue_intake import fingerprint
from .local_ui import json_digest
from .maintenance_rules import require
from .monitor_history import budget_at, identity, object_at
from .recovery import operation_lock
from .store import now


KIND = 'monitor_approved_candidate_retry'


def current_run(db, root, plan_id, plan):
    """Derive the one authorized leaf, preserving every predecessor's result bytes."""
    origin = plan['view']['run_id']
    cursor, visited = origin,set()
    rows = {key:json.loads(body) for key,body in db.execute('SELECT id,body FROM objects WHERE kind=?',(KIND,))
            if json.loads(body).get('plan_id')==plan_id}
    while cursor in rows:
        row = rows[cursor]
        require(cursor not in visited and row['parent_run_id']==cursor and row['original_run_id']==origin
                and row['plan_sha256']==plan['view']['fingerprint'] and row['file_sha256']==plan['file_sha']
                and row['parent_record_sha256']==read_json(root/identity(cursor,32)/'run.json')[1]
                and row['parent_execution_sha256']==read_json(root/cursor/'repair-execution.json')[1],
                '原方案重试链或前驱报告发生变化')
        visited.add(cursor)
        cursor = identity(row['run_id'],32)
    require(visited==set(rows),'存在游离的原候选重试意图')
    return cursor


def settled_budget(db):
    budget = budget_at(db)
    attempts = {key:json.loads(body) for key,body in db.execute("SELECT id,body FROM objects WHERE kind='attempt'")}
    require(not budget['requests_reserved_unknown'] and all(r['status']=='finished' for r in attempts.values()),
            '模型消费尚未确定，不可重试候选')
    return budget,fingerprint(attempts)


def inspect(session, scope, parent):
    mid,eid,pid,control_sha = scope
    require(session.monitor_owned and session.target_environment is not None,'需要原监控的环境与授权')
    saved = session.registry.load('plan').get(pid)
    require(saved and saved['view']['status']=='consumed','原方案尚未审批消费')
    first = identity(saved['view']['run_id'],32)
    item,plan = session._checked_plan(pid,consumed_run=first)
    require({k:v for k,v in item.items() if k!='path'}==saved,'原方案登记在打开后发生变化')
    with session.registry.transaction() as db:
        require(current_run(db,session.runs_dir,pid,saved)==parent,'只允许最新的已结束候选，不能重复审批')
        registration = object_at(db,'run',parent)
        require(registration=={'run_id':parent},'原运行登记或处置状态已变化')
    directory = unlinked(session.runs_dir/identity(parent,32))
    source = RepositoryGateway(session.repo)
    with operation_lock(directory):
        record,raw = read_json(directory/'run.json')
        execution,exe_sha = read_json(directory/'repair-execution.json')
        from .integration import fingerprint as owner_fingerprint
        require(record.get('status')=='rolled_back' and record.get('finished_at') and record.get('source_unchanged') is True
                and record.get('recovery')=={'result':'candidate_removed','source_reset':False}
                and record.get('mode')=='approval' and record.get('max_attempts')==1
                and record.get('run_id')==parent and record.get('source_repo')==str(source.root)
                and record.get('branch')=='maintenance/'+parent and record.get('workspace')==str(directory/'workspace')
                and record.get('source_before')==record.get('source_after')==saved['snapshot']
                and record.get('base_sha')==plan.base_sha and record.get('issue')==plan.issue
                and record.get('policy')==json.loads(json.dumps(asdict(session.policy)))
                and record.get('plan_sha256')==plan.fingerprint and record.get('plan')==json.loads(json.dumps(asdict(plan)))
                and len(record.get('rounds',[]))==1 and not record.get('diff') and 'environment' not in record
                and record.get('baseline_tests')==[] and record.get('candidate_tests')==[] and not record.get('operator_stop'),
                '只允许原已批准方案在准备环境与执行测试之前完整回滚的候选')
        authorization = record.get('authorization',{})
        require(authorization.get('decision')=='approve' and authorization.get('plan_sha256')==plan.fingerprint
                and record['rounds'][0].get('authorization')==authorization
                and execution.get('owner_sha256')==owner_fingerprint(execution.get('owner'))
                and execution['owner']=={'run_id':parent,'source_repo':str(source.root),'common_dir':str(source.common_dir),
                    'workspace':str(directory/'workspace'),'branch':'maintenance/'+parent,'base_sha':plan.base_sha,
                    'source_before':saved['snapshot'],'policy':record['policy']}
                and execution.get('phase')=='finished' and execution.get('inflight') is None
                and execution.get('process_facts')==[] and not unlinked(directory/'workspace').exists()
                and not source.command('show-ref','--verify','--hash','refs/heads/maintenance/'+parent,check=False),
                '原批准、运行归属、进程或清理证据不完整')
    link = session.registry.load('pi_task_link')
    native = link.get('plan:'+pid)
    require(native and set(native)=={'task_id'} and link.get('run:'+parent)==native and link.get('run:'+first)==native
            and record.get('planning_origin',{}).get('plan_id')==pid
            and record['planning_origin'].get('task_id')==native['task_id']
            and record['planning_origin'].get('file_sha256')==saved['file_sha']
            and record['planning_origin'].get('plan_sha256')==plan.fingerprint,'原方案和 Native 来源不符')
    jobs = session.registry.load('job')
    def finished_job(run_id,action):
        found = [job for job in jobs.values() if job.get('action')==action and job.get('status')=='finished'
                 and job.get('result',{}).get('run_id')==run_id and job['result'].get('workflow_status')=='rolled_back']
        require(len(found)==1,'原候选缺少唯一已结算的操作')
        return found[0]
    decision = finished_job(first,'decision')
    first_record = record if parent==first else read_json(session.runs_dir/first/'run.json')[0]
    actor = first_record['authorization']['actor']
    request = {'plan_id':pid,'fingerprint':plan.fingerprint,'decision':'approve'}
    signatures = {json_digest({'action':'decision','payload':{**request,'actor':actor}})}
    if actor=='local-browser-operator':
        signatures.add(json_digest({'action':'decision','payload':request}))
    require(decision['signature'] in signatures,'原批准作业签名不符')
    if parent!=first:
        latest = finished_job(parent,'retry_approved_plan')
        previous, = [row for row in session.registry.load(KIND).values() if row['run_id']==parent]
        require(latest['id']==previous['job_id'] and latest['signature']==previous['signature'],
                '最近重试作业归属不符')
    with session.budget_registry.transaction() as db:
        budget,attempts = settled_budget(db)
    with session.registry.transaction() as db:
        local,_ = settled_budget(db)
    require(local['requests_used']==0,'原事件本地日志出现非共享模型请求')
    return {'monitor_id':mid,'event_id':eid,'plan_id':pid,'run_id':parent,'original_run_id':first,
            'control_sha256':control_sha,'plan_sha256':plan.fingerprint,'file_sha256':saved['file_sha'],
            'plan_row_sha256':fingerprint(saved),'run_row_sha256':fingerprint(registration),
            'parent_record_sha256':raw,'parent_execution_sha256':exe_sha,'decision_job_id':decision['id'],
            'decision_job_sha256':fingerprint(decision),'base_sha':plan.base_sha,'task_id':native['task_id'],
            'budget':budget,'attempts_sha256':attempts,'model_requests':0,'tests':[list(t) for t in plan.tests],
            'retry_jobs_sha256':fingerprint({k:j for k,j in jobs.items()
                if j['action']=='retry_approved_plan' and k!=session.active}),
            'paths':[edit.path for edit in plan.edits],'push_or_merge':False}


def execute(session, scope, approved, guard):
    view = inspect(session,scope,approved['run_id'])
    require(view==approved,'原候选、审批或消费变化，须重新审阅')
    mid,eid,pid,_ = scope
    run_id = uuid.uuid4().hex
    parent = view['run_id']
    row = {k:view[k] for k in ('monitor_id','event_id','plan_id','plan_sha256','file_sha256','original_run_id',
        'decision_job_id','decision_job_sha256','parent_record_sha256','parent_execution_sha256','task_id','control_sha256')}
    row.update(parent_run_id=parent,run_id=run_id,job_id=session.active,created_at=now(),
               signature=json_digest({'action':'retry_approved_plan','payload':approved}),inspection_sha256=fingerprint(view))
    item,plan = session._checked_plan(pid,consumed_run=view['original_run_id'])
    task = {'task_id':view['task_id']}
    guard()
    with session.budget_registry.transaction() as shared,session.registry.transaction() as db:
        require(settled_budget(shared)==(view['budget'],view['attempts_sha256']),'原共享消费已变化')
        saved=object_at(db,'plan',pid)
        require(fingerprint(saved)==view['plan_row_sha256'] and current_run(db,session.runs_dir,pid,saved)==parent,
                '该失败候选已有后继或原方案发生变化')
        session.registry.put(KIND,parent,row,db)
        session.registry.put('run',run_id,{'run_id':run_id},db)
        session.task_planner.link('run',run_id,task_id=task['task_id'],db=db)
    with session.lock:
        session.runs[run_id]={'run_id':run_id,'status':'starting'}
    return session._execute_saved_candidate(pid,item,plan,task,run_id,{
        'fingerprint':plan.fingerprint,'decision':'approve','actor':'local-monitor-reviewed-candidate-retry'},freshness_guard=guard)


def operate(monitor,action,payload):
    confirm = action=='monitor_candidate_retry_confirm'
    request = payload.get('preview',{}) if confirm else payload
    if confirm:
        require(set(payload)=={'preview','revision','confirmed'} and payload['confirmed'] is True
                and payload['revision']==monitor.root_rules.challenge(request),'需要重新确认原方案的本次候选执行')
    else:
        require(set(payload)=={'monitor_id','event_id','run_id'},'需要准确的原事件和失败运行')
    mid,eid,parent = (identity(request[k],size) for k,size in [('monitor_id',16),('event_id',16),('run_id',32)])
    event = monitor.registries[mid].load('event')[eid]
    server = monitor.execution.session(mid,event)
    current = monitor.execution.current_execution(mid,event)
    require(current['binding']['mode']=='approval' and current['status']=='awaiting_approval'
            and current.get('plan_id') and not current.get('run_id'),'原事件没有已消费的人工方案')
    scope = mid,eid,current['plan_id'],fingerprint(current)
    def guard():
        current_event,*_ = monitor.execution.guard(mid,eid,return_context=True)
        require(fingerprint(monitor.execution.current_execution(mid,current_event))==scope[3],
                '原候选的监控授权与核查时不同')
    session = server.session
    with session.lock:
        require(not session.active and session.monitor_retry_permit is None,'另一原任务操作正在执行')
    view = session.executor.submit(inspect,session,scope,parent).result()
    if not confirm:
        return monitor.continuation.receipt(view)
    require(view==request,'此次原方案核查回执已失效')
    with session.lock:
        require(not session.active and session.monitor_retry_permit is None,'已有运行中的审批')
        key = uuid.uuid4().hex
        session.monitor_retry_permit = (key,view,scope,guard)
        try:
            session.submit(key,'retry_approved_plan',view)
        except BaseException:
            session.monitor_retry_permit = None
            raise
    try:
        session.executor.submit(lambda:None).result()
        job=session.jobs[key]
        require(job.get('status')=='finished','原候选重试未完成，请核查原记录')
        return {**job['result'],'plan_id':scope[2],'parent_run_id':parent,'job_id':key,'model_requests':0}
    finally:
        session.monitor_retry_permit=None
