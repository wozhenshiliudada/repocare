"""Run a real saved-plan candidate after a pre-test rollback without calling the model again."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import unittest
import uuid
from unittest.mock import patch

import test_monitor_pristine_native as native
from repo_maintainer.dashboard import read_json
from repo_maintainer.git import RepositoryGateway
from repo_maintainer.models import SafetyError
from repo_maintainer.workflow import cleanup_run


class ApprovedCandidateRetryTests(unittest.TestCase):
    setUp = native.PristineNativeTests.setUp
    new_hub = native.PristineNativeTests.new_hub
    worker = native.PristineNativeTests.worker
    finish = native.PristineNativeTests.finish
    configure = native.PristineNativeTests.configure
    preview = native.PristineNativeTests.preview
    payload = native.PristineNativeTests.payload
    prepare = native.PristineNativeTests.prepare
    view = native.PristineNativeTests.view
    repair_preview = native.PristineNativeTests.repair_preview
    execute = native.PristineNativeTests.execute

    def rollback(self):
        RepositoryGateway(self.repo).command('remote','add','origin','https://github.com/example/project.git')
        mid,event = self.prepare()
        monitor = self.hub.monitor
        self.execute(self.repair_preview(mid,event))
        session = monitor.servers[mid,'root-'+event['id']].session
        registry = monitor.registries[mid]
        plan_id, = session.plans
        item = session.plans[plan_id]
        guard = session.source_guard
        def fail_after_workspace():
            guard()
            if any((session.runs_dir/key/'workspace').exists() for key in session.runs):
                raise SafetyError('synthetic live CI observation unavailable')
        decision = uuid.uuid4().hex
        with patch.object(session,'source_guard',side_effect=fail_after_workspace):
            session.submit(decision,'decision',{'plan_id':plan_id,'fingerprint':item['view']['fingerprint'],
                'decision':'approve','actor':'trusted-local-trial-reviewer'})
            session.executor.submit(lambda:None).result()
        job = session.jobs[decision]
        self.assertEqual(job.get('status'),'finished',job)
        original = job['result']['run_id']
        record,_ = read_json(session.runs_dir/original/'run.json')
        self.assertEqual(record['status'],'rolled_back',record.get('error'))
        self.assertIn('synthetic live CI',record['error'])
        query = {'monitor_id':mid,'event_id':event['id'],'run_id':original}
        return monitor,session,registry,query,plan_id

    def test_reviewed_retry_preserves_old_plan_approval_run_and_budget(self):
        monitor,session,registry,query,plan_id = self.rollback()
        old_plan = session.registry.load('plan')[plan_id]
        old_jobs = session.registry.load('job')
        old_budget = registry.budget()
        original = query['run_id']
        files = {name:read_json(session.runs_dir/original/name)[1] for name in ('run.json','repair-execution.json')}
        self.worker(monitor.servers.pop((query['monitor_id'],'root-'+query['event_id'])).close)
        class AfterReadExpiry(datetime):
            @classmethod
            def now(cls,tz=None):
                return datetime.now(timezone.utc)+timedelta(days=1)
        self.enterContext(patch('repo_maintainer.task_investigation.datetime',AfterReadExpiry))
        def preview():
            return self.worker(monitor.operate,'monitor_candidate_retry_preview',query)
        reviewed = preview()
        self.assertEqual(reviewed['preview']['plan_sha256'],old_plan['view']['fingerprint'])
        self.assertEqual(reviewed['preview']['model_requests'],0)
        count = len(self.model.requests)
        def confirm():
            return monitor.operate('monitor_candidate_retry_confirm',{**reviewed,'confirmed':True})
        with ThreadPoolExecutor(max_workers=2) as threads:
            futures = [threads.submit(confirm) for _ in range(2)]
            outcomes = []
            for future in futures:
                try: outcomes.append(future.result(timeout=240))
                except SafetyError: outcomes.append(None)
        self.assertEqual(sum(bool(value) for value in outcomes),1,outcomes)
        result = next(o for o in outcomes if o)
        session = monitor.servers[query['monitor_id'],'root-'+query['event_id']].session
        new = result['run_id']
        result_record,_=read_json(session.runs_dir/new/'run.json')
        self.assertEqual(result['workflow_status'],'candidate_ready',result_record.get('error'))
        self.addCleanup(cleanup_run,session.runs_dir/new)
        self.assertEqual(result_record['planning_origin']['plan_id'],plan_id)
        self.assertEqual(session.registry.load('pi_task_link')['run:'+new],session.registry.load('pi_task_link')['run:'+original])
        self.assertEqual(session.registry.load('plan')[plan_id],old_plan)
        self.assertEqual({key:session.registry.load('job')[key] for key in old_jobs},old_jobs)
        self.assertEqual(registry.budget(),old_budget)
        self.assertEqual(len(self.model.requests),count)
        self.assertEqual({name:read_json(session.runs_dir/original/name)[1] for name in files},files)
        from repo_maintainer.monitor_delivery import MonitorDelivery
        class LocalRepoFacts:
            def api(self,path):
                assert path=='/repos/example/project'
                return {'id':321,'full_name':'example/project'}
        delivery=MonitorDelivery(monitor,query['monitor_id'],query['event_id'],LocalRepoFacts())
        _record,origin=self.worker(delivery._origin,new)
        self.assertEqual(origin['native']['task_id'],reviewed['preview']['task_id'])
        with self.assertRaises(SafetyError): self.worker(delivery._origin,original)
        with self.assertRaises(SafetyError): confirm()

    def test_unknown_budget_and_changed_saved_plan_refuse_before_registering_new_candidate(self):
        monitor,session,registry,query,pid = self.rollback()
        inspect = lambda:self.worker(monitor.operate,'monitor_candidate_retry_preview',query)
        fresh=inspect()
        path = session.plans[pid]['path']
        original = path.read_bytes()
        path.write_bytes(original+b' ')
        with self.assertRaises(SafetyError):
            self.worker(monitor.operate,'monitor_candidate_retry_confirm',{**fresh,'confirmed':True})
        path.write_bytes(original)
        self.worker(registry.reserve,1)
        with self.assertRaises(SafetyError): inspect()
        self.assertEqual(len(session.registry.load('run')),1)
        self.assertFalse(session.registry.load('monitor_approved_candidate_retry'))
