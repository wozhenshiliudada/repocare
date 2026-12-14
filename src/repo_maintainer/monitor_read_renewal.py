"""Manual time-only renewal on an original monitor's verified task investigation."""
import json
from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime, timezone

from .dashboard import read_json, unlinked
from .investigation_renewal import append, history, requested_window
from .issue_intake import fingerprint
from .maintenance_rules import require
from .monitor_history import budget_at, identity, object_at
from .monitor_unused_intent import native_context, prove_unused
from .task_investigation import TaskInvestigation


def checkpoint_origin(event, registry, recorded, planner, issue, source, policy, root):
    """Verify the persisted job, signed plan, original task link and complete Native prefix."""
    from .local_ui import json_digest
    from .pi_provider import decode_plan
    links, jobs = recorded.load('pi_task_link'), recorded.load('job')
    require(links and all(set(link)=={'task_id'} for link in links.values())
            and all(job.get('status') in {'finished','failed'} for job in jobs.values()),
            '原事件有活跃、未知或未关联操作')
    tasks = {link['task_id'] for link in links.values()}
    require(len(tasks)==1,'同一原事件的 Native 归属不唯一')
    task = tasks.pop()
    rows = [event['root_execution'],*(row for row in registry.load('monitor_continuation').values()
                                       if row.get('event_id')==event['id'])]
    signature = json_digest({'action':'plan','payload':{'issue':issue}})
    verified = []
    plans = recorded.load('plan')
    for row in rows:
        job = jobs.get(row.get('job_id'),{})
        pid = row.get('plan_id')
        if not pid or job.get('action')!='plan' or job.get('status')!='finished':
            continue
        require(job['id']==row['job_id'] and job['signature']==signature and job['result']['plan_id']==pid
                and links.get('plan:'+pid)=={'task_id':task} and pid in plans,'原监控的规划签名或 Native 关联已变化')
        item = plans[pid]
        data,sha = read_json(root/'ui-sessions'/identity(item['session_id'],32)/(identity(pid,32)+'.json'))
        plan = decode_plan(data)
        policy.validate(plan)
        require(sha==item['file_sha'] and plan.fingerprint==data['plan_sha256']==item['view']['fingerprint']
                and plan.issue==issue and plan.base_sha==source.head,'原批准范围、方案或版本发生变化')
        verified.append({'plan_id':pid,'job_sha256':fingerprint(job),'file_sha256':sha})
    require(verified,'未核实本事件的原规划作业与 Native 任务关联')
    planner.restore_controller_read_scope(task)
    scope,context = planner.current_scope(issue)
    record = planner.store._load(task,scope)
    require(record['revision']>0 and record['context']==context,'原 Native 检查点或上下文不符')
    require(unlinked(planner.store.directory(task)/'session.lock').is_file(),'原 Native 租约现场缺失')
    with planner.store.lease(task,scope,record['revision']) as lease:
        descriptor = lease.descriptor(historical=True)
    require(not descriptor['tail_uncommitted'],'原 Native 有未结算尾部，不可变更调查授权')
    return {'task_id':task,'task_sha256':fingerprint(record),'revision':record['revision'],
            'original_plans_sha256':fingerprint(verified),'transcript_sha256':descriptor['file_sha256']}


def review(service, request, confirmed=None):
    require(set(request)=={'monitor_id','event_id','expires_at'},'需选择原事件与明确的 UTC 到期时间')
    mid,eid = identity(request['monitor_id'],16),identity(request['event_id'],16)
    opened = service.context(mid,eid)
    event,source,policy,_,root,registry,binding,recorded = opened
    require(binding['mode']=='approval','只允许原人工监控授权的调查续期')
    current = service.monitor.execution.current_execution(mid,event)
    require(current and current['status']!='started', '原执行意图仍在进行中')
    context = native_context(service,mid,opened,{'binding':binding,'policy':asdict(policy)})
    planner,_,issue = context
    correlated = getattr(service.monitor.hub,'correlation',None)
    links = recorded.load('pi_task_link')
    if correlated:
        if links:
            correlated.verify_monitor(mid,event)
        else:
            correlated.verify_unused_monitor(mid,event)
    origin = checkpoint_origin(event,registry,recorded,planner,issue,source,policy,root) if links else None
    server = service.monitor.servers.get((mid,'root-'+eid))
    with (server.session.lock if server else nullcontext()), registry.transaction() as db:
        require(not server or not server.session.active,'原事件已有活跃操作')
        stored = object_at(db,'event',eid)
        require(stored['root_execution']==event['root_execution'],'原执行意图变化')
        raw_head = db.execute("SELECT body FROM objects WHERE kind='monitor_continuation_head' AND id=?",(eid,)).fetchone()
        durable = object_at(db,'monitor_continuation',json.loads(raw_head[0])['id']) if raw_head else stored['root_execution']
        require(durable == current,'原接续意图已经变化')
        budget = budget_at(db)
        require(budget['requests_reserved_unknown']==0 and not any(
            json.loads(body)['status']!='finished' for (body,) in db.execute("SELECT body FROM objects WHERE kind='attempt'")),
            '原账存在活跃或未知消费，不能续期')
        if origin is None:
            _,_,_,origin = prove_unused(service.monitor,mid,stored,source,db,context,historical=True)
            origin = {**origin,'revision':0}
        task = object_at(db,'pi_task',origin['task_id'])
        require(fingerprint(task)==origin['task_sha256'] and task['revision']==origin['revision']
                and task['context'].get('purpose')=='repair-investigation-v1',
                '原 Native 或调查能力已经变化')
        if task['revision']:
            attempt = object_at(db,'attempt',task['checkpoint']['attempt_id'])
            require(attempt['status']=='finished' and attempt.get('outcome')=='completed','原 Native 最后一次请求没有完成证据')
        broker = TaskInvestigation(registry,source,task['task_id'])
        record = broker._record(db,historical=True)
        scope = record['scope']
        authorized = task['context']['investigation']
        require(scope['base_sha']==source.head==task['scope']['base_sha'] and scope['policy_sha256']==task['scope']['policy_sha256']
                and scope['repository_id']==planner.store.repository and all(scope[k]==authorized[k] for k in
                    ('read_roots','max_calls','max_output_bytes')) and record['calls']==len(record['receipts']),
                '调查范围、次数或证据不完整')
        previous, expiry = history(db,record,owner=(mid,eid))
        requested_window(expiry,request['expires_at'],datetime.now(timezone.utc))
        view = {**request,'task_id':task['task_id'],'revision':task['revision'],'origin_sha256':fingerprint(origin),
                'binding_sha256':fingerprint(binding),'intent_sha256':fingerprint(current),
                'base_sha':scope['base_sha'],'read_roots':scope['read_roots'],
                'scope_sha256':record['scope_sha256'],'investigation_sha256':fingerprint(record),
                'previous_sha256':previous,'previous_expires_at':expiry,'budget':budget,
                'calls_used':record['calls'],'calls_limit':scope['max_calls'],'output_bytes_used':record['output_bytes'],
                'output_bytes_limit':scope['max_output_bytes'],'scan_bytes_used':record['scan_bytes'],
                'scan_bytes_limit':scope['scan_byte_limit'],'read_path_count':len(record['read_paths']),
                'unique_read_limit':scope['unique_read_limit'],'model_requests':0,'runtime_authorized':False}
        preview = service.receipt(view)
        if confirmed is None:
            return preview
        require(preview==confirmed,'原任务、授权、调查记录、额度或到期时间已变化，请重新审阅')
        digest = append(registry,db,record,view)
        return {'status':'read_authority_renewed','task_id':task['task_id'],'expires_at':request['expires_at'],
                'renewal_sha256':digest,'model_requests':0}


def confirm(service,payload):
    require(set(payload)=={'preview','revision','confirmed'} and payload['confirmed'] is True
            and isinstance(payload['preview'],dict) and payload['revision']==service.monitor.root_rules.challenge(payload['preview']),
            '须明确确认这一次原范围读取续期')
    return review(service,{k:payload['preview'][k] for k in ('monitor_id','event_id','expires_at')},
                  {k:payload[k] for k in ('preview','revision')})
