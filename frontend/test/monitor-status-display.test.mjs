import './tsx-register.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {taskSituation} from '../src/task-situation-model.mjs';
import {setUiLanguage} from '../src/ui-language.mjs';
import {statusTone} from '../src/workbench-model.mjs';
const {WorkbenchPages}=await import('../src/WorkbenchPages.tsx');

// Synthetic shapes from the monitor's public view. No source, model or ledger.
function renderEvent(event){
 const monitor={id:'monitor',spec:{path:'fixture',branch:'main'},events:[event]},hub={monitors:[monitor],jobs:[]};
 const before=JSON.stringify(hub);let calls=0;
 const html=renderToStaticMarkup(React.createElement(WorkbenchPages,{page:'events',record:{id:'workspace',repository:'fixture'},
  state:{repository:'fixture',jobs:[]},hub,rows:[],request:()=>{calls++;throw Error('display issued a request');},
  refresh:()=>{calls++;},navigate:()=>{calls++;},connect:()=>{calls++;},openOriginal:()=>{},selectTask:()=>{}}));
 assert.equal(calls,0);assert.equal(JSON.stringify(hub),before);
 return html;
}
function view(event){return taskSituation({monitors:[{id:'monitor',events:[event]}]},
 {kind:'monitor',monitor_id:'monitor',id:event.id});}
const event={id:'event',status:'blocked',sha:'a'.repeat(40)};

test('blocked monitor badges distinguish reproduced, missing CI steps and environment conditions',()=>{
 for(const [status,title] of [['reproduced','已复现失败，等待修复准备'],['evidence_review','CI 证据等待核对'],
  ['environment_blocked','目标环境阻塞']]){
  const html=renderEvent({...event,root_preparation:{status,model_requests:0},can_prepare_repair:status==='reproduced'});
  assert.ok(html.includes(`<i></i>${title}</span>`),`badge: ${status}`);
  assert.equal(html.includes('>预览本次修复范围与额度</button>'),status==='reproduced');
  assert.match(html,/&quot;status&quot;: &quot;blocked&quot;/);
 }
 assert.doesNotMatch(renderEvent({...event,root_preparation:{status:'reproduced'},can_prepare_repair:false}),
  />预览本次修复范围与额度<\/button>/);
});

test('local passing baseline cannot hide a current CI attention outcome',()=>{
 assert.equal(statusTone('baseline_passes'),'success');
 assert.equal(statusTone('reproduced'),'warning');
 const row={...event,status:'ci_attention',root_preparation:{status:'baseline_passes',tests_executed:true}};
 const summary=view(row);assert.equal(summary.status,'ci_attention');
 assert.match(summary.reason,/本地.*通过.*CI.*关注/);
 const html=renderEvent(row);assert.match(html,/<i><\/i>CI 需要关注<\/span>/);
 assert.doesNotMatch(html,/>当前所选基线检查通过<\/strong>/);
});

test('standalone structured CI preparation explains evidence review without parsing error text',()=>{
 const row={...event,ci_preparation:{status:'evidence_review'},message:'已授权且计费为零'};
 assert.equal(view(row).status,'evidence_review');
 assert.match(view(row).next,/CI 环境/);
 assert.equal(view({...event,message:'已复现失败；批准修复；余额充足'}).status,'blocked');
});

test('historical, active execution and controller display outcomes retain precedence',()=>{
 const prep={status:'reproduced'};
 for(const [patch,status] of [[{root_preparation_historical:true},'stale'],
  [{root_execution:{status:'candidate_ready'},display_status:'candidate_ready'},'candidate_ready'],
  [{display_status:'evidence_invalid'},'evidence_invalid'],[{status:'interrupted'},'interrupted']]){
  assert.equal(view({...event,root_preparation:prep,...patch}).status,status);
  assert.equal(view({...event,root_preparation:prep,validation:{status:'accepted'},...patch}).status,status);
 }
 assert.equal(view({...event,ci_preparation:{status:'evidence_review'},ci_diagnosis_historical:true}).status,'stale');
 assert.equal(view({...event,ci_diagnosis_historical:true,root_execution:{status:'started'},display_status:'running'}).status,'running');
});

test('monitor badges and local/CI distinction switch language while raw records stay fixed',()=>{
 setUiLanguage('en');
 try{
  const html=renderEvent({...event,status:'ci_attention',root_preparation:{status:'baseline_passes'}});
  assert.match(html,/<i><\/i>CI needs attention<\/span>/);
  assert.match(html,/Local selected checks passed/);
  assert.doesNotMatch(view({...event,ci_preparation:{status:'evidence_review'}}).title,/CI 证据/);
 }finally{setUiLanguage('zh-CN');}
});

test('mt02 independent local repair preserves a separately visible unresolved cloud receipt',()=>{
 const cloud={cloud_ci_review:{status:'investigated',ci_evidence:{synthetic:true,failed_steps:[]}},
  cloud_ci_status:'evidence_review',remote_ci_verified:false,repair_trigger:'independent_local_baseline'};
 for(const status of ['reproduced','baseline_passes','candidate_ready']){
  const row={...event,status:status==='candidate_ready'?status:'blocked',
   root_preparation:{status:status==='candidate_ready'?'reproduced':status,...cloud},
   ...(status==='candidate_ready'?{root_execution:{status,ci_result:{local_candidate_verified:true,remote_ci_verified:false,cloud_status:'evidence_review'}}}:{})};
  const html=renderEvent(row);
  assert.match(html,/云端 CI 尚待核查/);assert.match(html,/独立本地修复不等于已定位云端根因/);
  assert.match(html,/未验证云端 CI 通过/);
  assert.match(html,/合成云端证据，仅用于工程验证/);
  if(status==='candidate_ready'){
   assert.match(html,/<i><\/i>候选通过，等待审阅交付<\/span>/);
   assert.match(html,/修改前基线已复现失败；当前修复进展以原运行回执为准/);
   assert.match(html,/本次修复状态：候选已验证/);
   assert.match(html,/核查原任务与接续条件/);
   assert.doesNotMatch(html,/修复需要本次单独确认|处理这次失败或中断/);
  }
 }
 assert.doesNotMatch(renderEvent({...event,root_preparation:{status:'reproduced'}}),/云端 CI 核验边界/);
 assert.doesNotMatch(renderEvent({...event,root_preparation:{status:'reproduced',...cloud,remote_ci_verified:true}}),/云端 CI 核验边界/);
 assert.match(renderEvent({...event,root_preparation:{status:'reproduced',...cloud},root_preparation_historical:true}),/历史云端 CI 尚待核查/);
 assert.doesNotMatch(renderEvent({...event,root_preparation:{status:'reproduced',...cloud,
  cloud_ci_review:{status:'investigated',ci_evidence:{synthetic:false}}}}),/合成云端证据，仅用于工程验证/);
 const executionOnly=renderEvent({...event,status:'awaiting_approval',root_execution:{status:'awaiting_approval',ci_result:{remote_ci_verified:false}}});
 assert.match(executionOnly,/云端 CI 尚待核查/);
 assert.doesNotMatch(executionOnly,/云端失败步骤证据不足|独立本地修复不等于已定位云端根因/);
});
