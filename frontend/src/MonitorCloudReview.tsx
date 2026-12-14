import React from 'react';
import {ui} from './ui-language.mjs';
import {CiMonitorDiagnosis} from './CiMonitorDiagnosis';
type Data=Record<string,any>;

// A separate display of the original remote-verification receipt. Local
// candidate status never promotes this receipt or grants another operation.
export function MonitorCloudReview({event}:{event:Data}){
 const preparation=event.root_preparation,execution=event.root_execution?.ci_result;
 const review=preparation?.cloud_ci_review;
 if(execution?.remote_ci_verified!==false&&!(review&&preparation.remote_ci_verified===false))return null;
 return <section className="inline-notice" aria-label={ui("云端 CI 核验边界","Cloud CI verification boundary")}>
  <h3>{event.root_preparation_historical?ui("历史云端 CI 尚待核查","Historical cloud CI awaits review"):ui("云端 CI 尚待核查","Cloud CI awaits review")}</h3>
  {review?.ci_evidence?.synthetic===true&&<p>{ui("合成云端证据，仅用于工程验证。","Synthetic cloud evidence for engineering verification only.")}</p>}
  <p>{ui("原记录尚未验证云端 CI 通过。本地基线、修复候选和云端结果分别保留，不能以本地通过代替云端核验。","The original record has not verified cloud CI as passing. Local baselines, repair candidates and cloud results stay separate; local passing checks do not replace cloud verification.")}</p>
  {(preparation?.cloud_ci_status==='evidence_review'||execution?.cloud_status==='evidence_review')&&<p>{ui("云端失败步骤证据不足；独立本地修复不等于已定位云端根因。","Cloud failure-step evidence is insufficient. Independent local repair does not establish the cloud root cause.")}</p>}
  <p>{ui("下一步：核对准确版本的云端工作流、执行步骤与原调查记录；修复操作继续使用本事件的原授权入口。","Next: review the exact revision's cloud workflow, executed steps and original investigation. Repair operations retain this event's original authorization controls.")}</p>
  {review&&<details><summary>{ui("查看保留的云端调查","View the preserved cloud investigation")}</summary><CiMonitorDiagnosis event={{ci_diagnosis:review,ci_diagnosis_historical:event.root_preparation_historical}}/></details>}
 </section>;
}
