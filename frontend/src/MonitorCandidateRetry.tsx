import React,{useState} from 'react';
import {AsyncButton} from './AsyncButton';
import {Props,useOperation} from './WorkbenchPages';
import {ui} from './ui-language.mjs';

type Data=Record<string,any>;
const budgetFields=['request_budget','requests_used','requests_reserved_unknown','requests_remaining'];

export function MonitorCandidateRetry({p,event,history}:{p:Props;event:Data;history:Data}){
 const monitor=p.hub?.monitors?.find((item:Data)=>item.id===event.monitor_id);
 const control=event.continuation||event.root_execution;
 if(!monitor?.enabled||!control?.plan_id||history.base_sha!==event.sha)return null;
 const plan=history.plans?.find((item:Data)=>item.id===control.plan_id&&item.status==='consumed');
 if(!plan)return null;
 const runs=(history.runs||[]).filter((run:Data)=>run.base_sha===event.sha&&run.status==='rolled_back'&&
  run.source_unchanged===true&&run.recovery?.result==='candidate_removed'&&run.baseline_tests?.length===0&&run.candidate_tests?.length===0);
 // A change to the displayed authority or evidence unmounts the entire review, including its pending job and consent.
 const binding=JSON.stringify([history.history_sha256,control,monitor.root_rules?.sha256,event.root_preparation?.result_sha256,
  event.display_status,event.runs?.map((run:Data)=>[run.run_id,run.status]),budgetFields.map(key=>monitor[key])]);
 return <>{runs.map((run:Data)=><RetryReview key={JSON.stringify([binding,run.run_id,run.record_sha256])}
  p={p} event={event} monitor={monitor} plan={plan} run={run}/>)}</>;
}

function RetryReview({p,event,monitor,plan,run}:{p:Props;event:Data;monitor:Data;plan:Data;run:Data}){
 const op=useOperation({api_prefix:'/api/'},p.hub,p.request,p.refresh);
 const [confirmed,setConfirmed]=useState(false);
 const receipt=op.output,view=receipt?.preview;
 const current=Boolean(receipt?.revision&&view&&view.monitor_id===event.monitor_id&&view.event_id===event.id&&
  view.run_id===run.run_id&&view.parent_record_sha256===run.record_sha256&&view.base_sha===event.sha&&
  view.plan_id===plan.id&&view.plan_sha256===plan.fingerprint&&view.model_requests===0&&view.push_or_merge===false&&
  budgetFields.every(key=>view.budget?.[key]===monitor[key]));
 const complete=receipt?.parent_run_id===run.run_id&&receipt?.plan_id===plan.id&&receipt?.run_id&&receipt.model_requests===0;
 return <section aria-label={ui("复用已批准方案","Reuse approved plan")}><h4>{ui("复用已批准方案","Reuse approved plan")}</h4>
  <p>{ui("原候选在执行检查前已回滚。核验通过后可用同一方案重新准备候选并运行所列检查。新增模型请求 0 次，原审批与运行记录保留。","The original candidate rolled back before checks ran. After review, prepare a new candidate from the same plan and run its listed checks. This makes zero new model requests and keeps the original approval and run records.")}</p>
  <p>{ui("原运行 ","Original run ")}<code>{run.run_id}</code></p>{op.status}
  {complete?<p>{ui("后继运行 ","Successor run ")}<code>{receipt.run_id}</code> · {receipt.workflow_status}</p>:
   <AsyncButton feedback={op.feedback} disabled={op.busy} onClick={()=>{setConfirmed(false);op.send('monitor_candidate_retry_preview',{
    monitor_id:event.monitor_id,event_id:event.id,run_id:run.run_id});}}>{ui("核查复用已批准方案","Review approved plan reuse")}</AsyncButton>}
  {view&&!current&&<p role="status">{ui("核查回执与当前记录不一致，请重新读取历史并核查。","The review receipt differs from the current evidence. Reload the history and review it again.")}</p>}
  {current&&<><p>{ui("方案 ","Plan ")}<code>{view.plan_id}</code> · {ui("提交 ","Commit ")}<code>{view.base_sha}</code></p>
   <p>{ui("候选文件","Candidate files")}</p><ul>{view.paths.map((path:string)=><li key={path}><code>{path}</code></li>)}</ul>
   <p>{ui("待运行检查","Checks to run")}</p><ul>{view.tests.map((command:string[],index:number)=><li key={index}><code>{JSON.stringify(command)}</code></li>)}</ul>
   <label className="check-label"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>
    {ui("我已核对原方案、文件和检查，同意重试本地候选","I reviewed the original plan, files and checks and approve retrying the local candidate")}</label>
   <AsyncButton feedback={op.feedback} disabled={!confirmed||op.busy} onClick={()=>{setConfirmed(false);op.send('monitor_candidate_retry_confirm',{...receipt,confirmed:true});}}>
    {ui("确认复用并运行检查","Confirm plan reuse and run checks")}</AsyncButton></>}
 </section>;
}
