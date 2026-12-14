// Statuses reconstructed from the operator's redacted public-view summaries.
// Identities, paths, command output and receipts below are synthetic. No API.
import React,{useState} from 'react';
import {createRoot} from 'react-dom/client';
import {WorkbenchPages} from '../src/WorkbenchPages';
import {setUiLanguage} from '../src/ui-language.mjs';
import '../src/style.css';
import '../src/workspace.css';

const sha='a'.repeat(40),fingerprint='b'.repeat(64),repository='C:/synthetic-monitor-fixture';
const redReceipt={name:'脱敏检查回执（样例展示，不执行）',category:'test_failed',returncode:1};
const greenReceipt={name:'脱敏检查回执（样例展示，不执行）',category:'passed',returncode:0};
const blank={id:'local-reproduced',sha,status:'blocked',can_open:false,can_prepare_repair:true,
 message:'脱敏状态样例：已复现测试失败；本次模型修复尚待单独确认。',
 root_preparation:{status:'reproduced',base_sha:sha,result_sha256:fingerprint,model_requests:0,tests_executed:true,
  baseline:{run_id:'synthetic-local-baseline',status:'baseline_ready',source_unchanged:true,checks:[redReceipt]}}};
const diagnosis={status:'investigated',base_sha:sha,selection:{run_id:1001,attempt:1},authority:{next_step:'inspect_environment'},
 ci_evidence:{synthetic:true,evidence_status:'ready',log_status:'unavailable',failed_steps:[],selected_job_id:2001},
 comparable_baseline:{status:'not_comparable',rejections:[{reason:'current_job_has_no_executed_steps'}]}};
const cloud={cloud_ci_review:diagnosis,cloud_ci_status:'evidence_review',remote_ci_verified:false,repair_trigger:'independent_local_baseline'};
const events=[blank,
 {...blank,id:'cloud-no-steps',message:'脱敏状态样例：云端失败事件未取得执行步骤，尚未运行本地检查。',can_prepare_repair:false,
  root_preparation:{status:'evidence_review',base_sha:sha,model_requests:0,tests_executed:false,ci_diagnosis:diagnosis}},
 {...blank,id:'local-green-cloud-review',status:'ci_attention',can_prepare_repair:false,
  message:'脱敏状态样例：本地所选检查通过；云端 CI 仍待核查。',
  root_preparation:{...blank.root_preparation,...cloud,status:'baseline_passes',message:'所选检查通过；不能证明整个仓库没有缺陷',baseline:{run_id:'synthetic-green-baseline',status:'baseline_passes',source_unchanged:true,checks:[greenReceipt]}}},
 {...blank,id:'independent-local-red',message:'新合同样例：独立本地检查已复现；云端证据不足。',
  root_preparation:{...blank.root_preparation,...cloud}},
 {...blank,id:'local-candidate-cloud-review',status:'candidate_ready',can_prepare_repair:false,can_open:true,
  message:'新合同样例：本地候选检查通过，云端 CI 仍待核查。',root_preparation:{...blank.root_preparation,...cloud},
  root_execution:{status:'candidate_ready',ci_result:{local_candidate_verified:true,remote_ci_verified:false,
   cloud_status:'evidence_review',repair_trigger:'independent_local_baseline'}}}];
const fixture:any={calls:[],events,connected_to_backend:false};
const retryRun='1'.repeat(32),retryPlan='2'.repeat(32),retryEvent='3'.repeat(16),retryMonitor='4'.repeat(16);
const retryBudget={request_budget:1,requests_used:1,requests_reserved_unknown:0,requests_remaining:0};
const retryHistory={monitor_id:retryMonitor,event_id:retryEvent,history_sha256:'synthetic-history',base_sha:sha,budget:retryBudget,
 plans:[{id:retryPlan,status:'consumed',fingerprint}],runs:[{run_id:retryRun,status:'rolled_back',base_sha:sha,source_unchanged:true,
  record_sha256:'5'.repeat(64),recovery:{result:'candidate_removed'},baseline_tests:[],candidate_tests:[]}]};
const retryReceipt={revision:'synthetic-approved-review',preview:{monitor_id:retryMonitor,event_id:retryEvent,
 run_id:retryRun,original_run_id:retryRun,plan_id:retryPlan,plan_sha256:fingerprint,parent_record_sha256:retryHistory.runs[0].record_sha256,
 base_sha:sha,budget:retryBudget,model_requests:0,push_or_merge:false,control_sha256:'6'.repeat(64),decision_job_sha256:'7'.repeat(64),
 paths:['fixture.py'],tests:[['python','-m','unittest','test_fixture']]}};
(window as any).monitorStatusFixture=fixture;
const original={id:'synthetic-workspace',repository,api_prefix:'/synthetic-only/'};
function Fixture(){
 const [hub,setHub]=useState<any>({jobs:[],monitors:[{id:'synthetic-monitor',enabled:true,spec:{path:repository,branch:'main'},
  request_budget:1,requests_used:0,requests_reserved_unknown:0,requests_remaining:1,events}]}),[language,setLanguage]=useState('zh-CN');
 fixture.showNativeContinuation=()=>{
  const event={...blank,id:'unused-native',root_execution:{status:'failed_no_replay'},can_prepare_repair:false};
  const preview={monitor_id:'synthetic-monitor',event_id:event.id,mode:'approval',head:null,
   status:'first_plan_existing_native_available',message:'已核对原 Native 首次规划样例。',
   binding:{base_sha:sha,preparation_sha256:fingerprint},can_continue:true,
   policy:{allowed_paths:['synthetic_implementation.py']},max_attempts:1,
   budget:{request_budget:1,requests_used:0,requests_reserved_unknown:0,requests_remaining:1}};
  setHub((s:any)=>({...s,monitors:[{...s.monitors[0],events:[event]}],jobs:[
   {id:'synthetic-inspect',action:'monitor_continuation_inspect',status:'finished',result:{preview,revision:'synthetic-native'}}]}));
 };
 fixture.setRemaining=(remaining:number)=>setHub((s:any)=>({...s,monitors:[
  {...s.monitors[0],requests_remaining:remaining}]}));
 fixture.showApprovedRetry=()=>{
  fixture.retryReceipt=retryReceipt;
  const event={...blank,id:retryEvent,display_status:'rolled_back',failure_parent_run_id:retryRun,root_execution:{status:'awaiting_approval',plan_id:retryPlan}};
  setHub((s:any)=>({...s,jobs:[],monitors:[{...s.monitors[0],...retryBudget,id:retryMonitor,events:[event]}]}));
 };
 async function request(path:string,_token?:string,body?:any){
  fixture.calls.push({path,body});
  if(path==='/api/monitors/'+retryMonitor+'/events/'+retryEvent+'/history')return retryHistory;
  if(path==='/api/actions/monitor_candidate_retry_preview'||path==='/api/actions/monitor_candidate_retry_confirm'){
   const result=path.endsWith('_preview')?retryReceipt:{parent_run_id:retryRun,plan_id:retryPlan,
    run_id:'8'.repeat(32),workflow_status:'candidate_ready',job_id:'synthetic-successor',model_requests:0};
   setHub((s:any)=>({...s,jobs:[...s.jobs,{id:body.request_id,action:path.split('/').pop(),status:'finished',result}]}));
   return {id:body.request_id};
  }
  if(path==='/api/actions/monitor_repair_preview'){
   const preview={binding:{monitor_id:body.monitor_id,event_id:body.event_id,base_sha:sha,preparation_sha256:fingerprint},
    policy:{allowed_paths:['synthetic_implementation.py']},budget:{request_budget:1,requests_used:0,requests_reserved_unknown:0,requests_remaining:1},max_attempts:1};
   setHub((s:any)=>({...s,jobs:[{id:body.request_id,status:'finished',action:'monitor_repair_preview',result:{preview,revision:'synthetic-preview'}}]}));
   return {id:body.request_id,status:'finished',action:'monitor_repair_preview',result:{preview,revision:'synthetic-preview'}};
  }
  throw Error('合成验收：此操作不会连接真实后端或执行；仅修复预览有本地样例回执。');
 }
 return <main className="workspace-pages" style={{maxWidth:1280,margin:'auto'}}>
  <aside className="inline-notice" aria-label="独立验收边界"><h1>监控状态 · 独立合成验收</h1>
   <p>真实组件；未连接真实后端。前 3 种状态取自操作者脱敏摘要，后 2 种按 mt02 新合同构造；标识、回执和路径均为样例。</p>
   <p>不执行测试、调用模型或写入 GitHub。按钮仅在本页记录样例调用；不证明云端故障已修复。</p>
   <label>验收语言<select aria-label="验收语言" value={language} onChange={e=>{setUiLanguage(e.target.value);setLanguage(e.target.value);}}><option value="zh-CN">中文</option><option value="en">English</option></select></label>
  </aside>
  <WorkbenchPages page="events" record={original} state={null} rows={[]} hub={hub} request={request} refresh={async()=>{}}
   navigate={()=>{}} connect={()=>{}} openOriginal={()=>{}} selectTask={()=>{}}/>
 </main>;
}
createRoot(document.getElementById('root')!).render(<Fixture/>);
