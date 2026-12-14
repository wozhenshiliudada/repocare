import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';
import {createServer} from 'vite';
const require=createRequire(import.meta.url);
const {chromium}=require(process.env.PI_UI_PLAYWRIGHT_PACKAGE||'playwright');
const output=process.argv[2];if(!output||!path.isAbsolute(output))throw Error('New absolute QA output directory required');
await fs.mkdir(output);
const report={synthetic_fixture:true,connected_to_real_backend:false,model_calls:0,github_writes:0,
 runtime_errors:[],external_requests:[],checks:[],screenshots:[],passed:false};
const check=(name,details={})=>report.checks.push({name,...details});
const server=await createServer({configFile:false,server:{host:'127.0.0.1',port:0},logLevel:'error'});
await server.listen();let browser,page;
try{
 browser=await chromium.launch({headless:true,...(process.env.PI_UI_BROWSER_EXECUTABLE?{executablePath:process.env.PI_UI_BROWSER_EXECUTABLE}:{channel:'chrome'})});
 report.browser_version=browser.version();
 page=await browser.newPage({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
 page.on('pageerror',e=>report.runtime_errors.push(e.message));
 const origin=`http://127.0.0.1:${server.httpServer.address().port}`;
 await page.route('**/*',route=>{const url=route.request().url();if(url.startsWith(origin+'/'))return route.continue();report.external_requests.push(url);return route.abort();});
 await page.goto(origin+'/test/monitor-status-browser.html');
 await page.locator('.event-row').first().waitFor();assert.equal(await page.locator('.event-row').count(),5);
 const rows={
  reproduced:page.getByText('脱敏状态样例：已复现测试失败；本次模型修复尚待单独确认。',{exact:true}).locator('xpath=ancestor::article'),
  cloud:page.getByText('脱敏状态样例：云端失败事件未取得执行步骤，尚未运行本地检查。',{exact:true}).locator('xpath=ancestor::article'),
  green:page.getByText('脱敏状态样例：本地所选检查通过；云端 CI 仍待核查。',{exact:true}).locator('xpath=ancestor::article'),
  independent:page.getByText('新合同样例：独立本地检查已复现；云端证据不足。',{exact:true}).locator('xpath=ancestor::article'),
  candidate:page.getByText('新合同样例：本地候选检查通过，云端 CI 仍待核查。',{exact:true}).locator('xpath=ancestor::article')};
 assert.equal(await page.evaluate(()=>window.monitorStatusFixture.calls.length),0);check('initial render issued no fixture operation');
 const initialEvents=await page.evaluate(()=>JSON.stringify(window.monitorStatusFixture.events));
 for(const [key,title,hasRepair] of [['reproduced','已复现失败，等待修复准备',true],['cloud','CI 证据等待核对',false],
  ['green','CI 需要关注',false],['independent','已复现失败，等待修复准备',true],['candidate','候选通过，等待审阅交付',false]]){
  assert.equal(await rows[key].locator('.badge').first().innerText(),title);
  assert.equal(await rows[key].getByRole('button',{name:'预览本次修复范围与额度',exact:true}).count(),hasRepair?1:0);
  const ax=await rows[key].ariaSnapshot();assert.ok(ax.includes(title));assert.ok(ax.includes('下一步：'));
  await fs.writeFile(path.join(output,`${key}-accessibility.yml`),ax);check('badge, next step and original control exposed to accessibility tree',{scenario:key});
 }
 for(const key of ['green','independent','candidate']){
  await rows[key].getByRole('region',{name:'云端 CI 核验边界'}).waitFor();
  assert.ok((await rows[key].ariaSnapshot()).includes('原记录尚未验证云端 CI 通过'));
  check('local result and unresolved cloud receipt stay separate',{scenario:key});
 }
 assert.equal(await rows.candidate.getByRole('button',{name:'审阅这个监控事件的原方案',exact:true}).isEnabled(),true);
 check('candidate retains original review action without creating a second repair');
 assert.match(await rows.green.innerText(),/本地所选基线检查通过；远端 CI 仍有需要关注的结果/);
 assert.equal(await rows.cloud.getByRole('button',{name:'预览本次修复范围与额度',exact:true}).count(),0);
 await rows.independent.getByText('查看保留的云端调查',{exact:true}).click();
 await rows.independent.getByText('合成上游样例，不是真实 GitHub CI 结果。',{exact:true}).waitFor();
 await rows.independent.getByText('当前 Job 没有已执行的检查步骤，不能作为已复现的代码失败。',{exact:true}).waitFor();
 check('preserved no-step cloud investigation remains inspectable and explicitly synthetic');
 for(const width of [1440,390,320]){
  await page.setViewportSize({width,height:width===1440?1000:844});
  const overflow=await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth}));
  assert.ok(overflow.scroll<=overflow.width+2,JSON.stringify(overflow));check('no horizontal document overflow',{viewport:width,...overflow});
  for(const [key,row] of Object.entries(rows)){
   const name=`${width}-${key}.png`;await row.screenshot({path:path.join(output,name)});report.screenshots.push(name);
  }
  if(width!==320){const name=`${width}-full-page.png`;await page.screenshot({path:path.join(output,name),fullPage:true});report.screenshots.push(name);}
 }
 await page.setViewportSize({width:390,height:844});
 const tableScroll=rows.candidate.locator('.test-table-scroll');
 await tableScroll.focus();assert.equal(await tableScroll.evaluate(el=>el===document.activeElement),true);
 await page.keyboard.press('ArrowRight');
 await page.waitForFunction(()=>[...document.querySelectorAll('.test-table-scroll')].some(el=>el.scrollLeft>0));
 check('narrow baseline table can be focused and scrolled by keyboard');
 const preview=rows.reproduced.getByRole('button',{name:'预览本次修复范围与额度',exact:true});
 await preview.focus();assert.equal(await preview.evaluate(el=>el===document.activeElement),true);
 await page.keyboard.press('Enter');
 const confirm=rows.reproduced.getByRole('button',{name:'确认本次模型修复',exact:true});await confirm.waitFor();
 assert.equal(await confirm.isDisabled(),true);
 const permission=rows.reproduced.getByRole('checkbox',{name:'允许本次调用已配置模型（可能收费），按所示范围、模式和原剩余额度处理',exact:true});
 await permission.check();assert.equal(await confirm.isEnabled(),true);await permission.uncheck();assert.equal(await confirm.isDisabled(),true);
 const calls=await page.evaluate(()=>window.monitorStatusFixture.calls);assert.equal(calls.length,1);
 assert.equal(calls[0].path,'/api/actions/monitor_repair_preview');assert.equal(calls[0].body.event_id,'local-reproduced');
 check('keyboard preview uses original event; explicit confirmation remains unchecked and required');
 await rows.reproduced.screenshot({path:path.join(output,'390-preview-unchecked.png')});report.screenshots.push('390-preview-unchecked.png');
 await page.getByLabel('验收语言',{exact:true}).selectOption('en');
 const english=await rows.candidate.ariaSnapshot();assert.match(english,/Cloud CI verification boundary/);assert.match(english,/Cloud CI awaits review/);
 assert.match(english,/Candidate passed/);await fs.writeFile(path.join(output,'candidate-english-accessibility.yml'),english);
 assert.equal(await page.evaluate(()=>JSON.stringify(window.monitorStatusFixture.events)),initialEvents);check('language switch leaves original synthetic records fixed');
 await page.getByLabel('验收语言',{exact:true}).selectOption('zh-CN');
 await page.evaluate(()=>window.monitorStatusFixture.showNativeContinuation());
 const native=page.getByRole('region',{name:'原任务安全接续'});
 const resume=native.getByRole('button',{name:'确认新一轮接续',exact:true});
 await resume.waitFor();await native.getByRole('checkbox').check();
 assert.equal(await resume.isEnabled(),true);
 await page.evaluate(()=>window.monitorStatusFixture.setRemaining(0));
 await resume.waitFor({state:'detached'});
 await page.evaluate(()=>window.monitorStatusFixture.setRemaining(1));
 await resume.waitFor();assert.equal(await resume.isDisabled(),true);
 assert.equal(await native.getByRole('checkbox').isChecked(),false);
 assert.equal((await page.evaluate(()=>window.monitorStatusFixture.calls)).length,calls.length);
 check('restoring the displayed budget requires fresh continuation consent without sending a request');
 await page.evaluate(()=>window.monitorStatusFixture.showApprovedRetry());
 const history=page.getByRole('button',{name:'查看原候选记录，核查能否复用已批准方案',exact:true});
 await history.click();
 const retry=page.getByRole('region',{name:'复用已批准方案',exact:true});
 const inspect=retry.getByRole('button',{name:'核查复用已批准方案',exact:true});
 const execute=retry.getByRole('button',{name:'确认复用并运行检查',exact:true});
 const approvals=()=>page.evaluate(()=>window.monitorStatusFixture.calls.filter(c=>c.path.endsWith('retry_confirm')));
 await inspect.click();await execute.waitFor();
 assert.equal(await execute.isDisabled(),true);assert.equal(await retry.getByRole('checkbox').isChecked(),false);
 assert.match(await retry.innerText(),/新增模型请求 0 次，原审批与运行记录保留/);
 assert.equal(await retry.getByText('fixture.py',{exact:true}).count(),1);
 assert.equal(await retry.getByText('["python","-m","unittest","test_fixture"]',{exact:true}).count(),1);
 await retry.getByRole('checkbox').check();
 await page.evaluate(()=>window.monitorStatusFixture.setRemaining(1));await execute.waitFor({state:'detached'});
 await page.evaluate(()=>window.monitorStatusFixture.setRemaining(0));
 await inspect.click();await execute.waitFor();assert.equal(await execute.isDisabled(),true);
 await retry.getByRole('checkbox').check();await history.click();await execute.waitFor({state:'detached'});
 await inspect.click();await execute.waitFor();assert.equal(await execute.isDisabled(),true);
 assert.equal((await approvals()).length,0);check('approved plan preview ties the run and checks to an unchecked decision; budget changes and history rereads discard prior review');
 for(const width of [1440,768,390,320]){
  await page.setViewportSize({width,height:width>=768?1000:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2),true);
  const filename=width+'-approved-candidate-review.png';await retry.screenshot({path:path.join(output,filename)});report.screenshots.push(filename);
 }
 await retry.getByRole('checkbox').check();await execute.click();
 await retry.getByText('8'.repeat(32),{exact:true}).last().waitFor();
 const retryCalls=await page.evaluate(()=>window.monitorStatusFixture.calls.filter(c=>c.path.includes('candidate_retry_')));
 const stripRequest=body=>{const {request_id,...payload}=body;assert.ok(request_id);return payload;};
 const expected=await page.evaluate(()=>window.monitorStatusFixture.retryReceipt);
 for(const entry of retryCalls.filter(c=>c.path.endsWith('_preview'))){
  assert.deepEqual(stripRequest(entry.body),{monitor_id:expected.preview.monitor_id,event_id:expected.preview.event_id,run_id:expected.preview.run_id});
 }
 const sent=await approvals();assert.equal(sent.length,1);assert.deepEqual(stripRequest(sent[0].body),{...expected,confirmed:true});
 check('one explicit approval submits the complete original receipt once and exposes the linked new run');
 assert.deepEqual(report.runtime_errors,[]);assert.deepEqual(report.external_requests,[]);
 report.fixture_operations=await page.evaluate(()=>window.monitorStatusFixture.calls.map(({path,body})=>({path,event_id:body?.event_id||body?.preview?.event_id})));report.passed=true;
}catch(e){report.error=e.stack;if(page)await page.screenshot({path:path.join(output,'failure.png'),fullPage:true});}
finally{await fs.writeFile(path.join(output,'result.json'),JSON.stringify(report,null,2));await browser?.close();await server.close();}
console.log(JSON.stringify(report));if(!report.passed)process.exitCode=1;
