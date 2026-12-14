"""A real native allocation and a loopback provider, interrupted before reservation."""
import unittest
from unittest.mock import patch

import test_maintenance_monitor as maintenance
import test_monitor_execution as execution
import test_monitor_unused_intent_correlation as existing
from repo_maintainer.issue_intake import fingerprint
from repo_maintainer.local_ui import UISession
from repo_maintainer.models import SafetyError


class PristineNativeTests(unittest.TestCase):
    setUp = existing.UnusedMonitorClaimTests.setUp
    new_hub = existing.UnusedMonitorClaimTests.new_hub
    worker = execution.MonitorExecutionTests.worker
    finish = execution.MonitorExecutionTests.finish
    configure = execution.MonitorExecutionTests.configure
    preview = execution.MonitorExecutionTests.preview
    payload = execution.MonitorExecutionTests.payload
    prepare = execution.MonitorExecutionTests.prepare
    view = maintenance.MaintenanceTests.view
    repair_preview = execution.MonitorExecutionTests.repair_preview
    execute = execution.MonitorExecutionTests.execute

    def allocated(self):
        mid,event = self.prepare()
        monitor = self.hub.monitor
        reg = monitor.registries[mid]
        with patch.object(monitor.execution,'session',side_effect=SafetyError('before original session')):
            with self.assertRaises(SafetyError):
                self.execute(self.repair_preview(mid,event))
        query = {'monitor_id':mid,'event_id':event['id'],'mode':'approval','run_id':None}
        inspect = lambda: self.worker(monitor.continuation.inspect,query)
        start = lambda receipt: self.worker(monitor.continuation.start,{**receipt,'confirmed':True})
        first = inspect()
        with patch.object(UISession,'_plan',side_effect=SafetyError('GET after allocation before reservation')):
            with self.assertRaises(SafetyError):
                start(first)
        session = monitor.servers[mid,'root-'+event['id']].session
        jobs = session.registry.load('job')
        self.assertEqual(len(jobs),1)
        self.assertIn('after allocation',next(iter(jobs.values()))['error'])
        task, = reg.load('pi_task').values()
        self.assertEqual((task['revision'],task['checkpoint']),(0,None))
        self.assertEqual((len(self.model.requests),reg.budget()['requests_used']),(0,0))
        return mid,event,session,reg,task,inspect,start

    def test_restart_uses_only_original_native_and_preserves_all_prior_rows(self):
        mid,event,session,reg,task,inspect,start = self.allocated()
        job, = session.registry.load('job').values()
        original = reg.load('event')[event['id']]['root_execution']
        old_rows = reg.load('monitor_continuation')
        original_scope = reg.load('task_investigation')[task['task_id']]['scope']
        monitor = self.hub.monitor
        self.worker(monitor.servers.pop((mid,'root-'+event['id'])).close)
        review = inspect()
        pin = review['preview']['pristine_native']
        self.assertEqual(review['preview']['status'],'first_plan_existing_native_available')
        self.assertEqual((pin['job_sha256'],pin['task_sha256']),(fingerprint(job),fingerprint(task)))
        # Another connection failure before submit requires explicit new consent.
        with patch.object(monitor.execution,'session',side_effect=SafetyError('later pre-session GET')):
            with self.assertRaises(SafetyError):
                start(review)
        with self.assertRaises(SafetyError):
            start(review)
        fresh = inspect()
        self.assertEqual(fresh['preview']['pristine_native'],pin)
        self.assertEqual(len(self.model.requests),0)
        result = start(fresh)
        self.assertEqual(result['status'],'awaiting_approval')
        self.assertEqual(reg.load('event')[event['id']]['root_execution'],original)
        rows = reg.load('monitor_continuation')
        self.assertEqual({k:rows[k] for k in old_rows},old_rows)
        native, = reg.load('pi_task').values()
        self.assertEqual((native['task_id'],native['revision']),(task['task_id'],1))
        self.assertEqual(len(self.model.requests),2)
        self.assertEqual(reg.load('task_investigation')[task['task_id']]['scope'],original_scope)
        session = monitor.servers[mid,'root-'+event['id']].session
        self.assertEqual(session.registry.load('pi_task_link')['plan:'+result['plan_id']],{'task_id':task['task_id']})
        self.assertEqual(session.registry.load('job')[job['id']],job)
        with self.assertRaises(SafetyError):
            start(fresh)

    def test_orphan_signature_and_even_zero_settlement_block_dispatch(self):
        mid,event,session,reg,task,inspect,start = self.allocated()
        fresh = inspect()
        token = self.hub.monitor.root/mid/'task-sessions'/task['task_id']/'uncommitted'
        token.touch()
        with self.assertRaises(SafetyError): start(fresh)
        token.unlink()
        job, = session.registry.load('job').values()
        session.registry.put('job',job['id'],{**job,'signature':'0'*64})
        with self.assertRaises(SafetyError): inspect()
        session.registry.put('job',job['id'],job)
        attempt,_ = self.worker(reg.reserve,1)
        with self.assertRaises(SafetyError): start(fresh)
        self.worker(lambda:reg.settle(attempt,{'requests':0},success=True))
        with self.assertRaises(SafetyError): inspect()
        self.assertEqual(len(self.model.requests),0)
