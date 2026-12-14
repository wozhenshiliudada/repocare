"""Drive manual renewal through the public monitor actions with real task and usage journals."""
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
import unittest
import uuid
from unittest.mock import patch

import test_monitor_pristine_native as existing
from repo_maintainer.models import SafetyError
from repo_maintainer.repository_workbench import validate_request


@contextmanager
def after_expiry(expiry):
    fixed = datetime.fromisoformat(expiry) + timedelta(seconds=2)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)
    with ExitStack() as patches:
        patches.enter_context(patch('repo_maintainer.task_investigation.datetime',Clock))
        patches.enter_context(patch('repo_maintainer.investigation_renewal.datetime',Clock))
        patches.enter_context(patch('repo_maintainer.monitor_read_renewal.datetime',Clock))
        yield fixed


class ReadRenewalTests(unittest.TestCase):
    setUp = existing.PristineNativeTests.setUp
    new_hub = existing.PristineNativeTests.new_hub
    worker = existing.PristineNativeTests.worker
    finish = existing.PristineNativeTests.finish
    configure = existing.PristineNativeTests.configure
    preview = existing.PristineNativeTests.preview
    payload = existing.PristineNativeTests.payload
    prepare = existing.PristineNativeTests.prepare
    view = existing.PristineNativeTests.view
    repair_preview = existing.PristineNativeTests.repair_preview
    execute = existing.PristineNativeTests.execute
    allocated = existing.PristineNativeTests.allocated

    def operate(self, action, payload):
        validate_request(action,{**payload,'request_id':uuid.uuid4().hex})
        return self.worker(self.hub.monitor.operate,action,payload)

    def plan(self, start, receipt, session):
        try:
            return start(receipt)
        except SafetyError as exc:
            self.fail(f'{exc}: {[(job["status"],job.get("error")) for job in session.jobs.values()]}')

    def test_empty_native_expiry_needs_new_time_only_consent(self):
        mid,event,session,reg,task,inspect,start = self.allocated()
        key = task['task_id']
        old = reg.load('task_investigation')[key]
        original = reg.load('monitor_continuation')
        prior_budget = reg.budget()
        expiry = old['scope']['expires_at']
        with after_expiry(expiry) as now:
            with self.assertRaisesRegex(SafetyError,'expired'):
                inspect()
            request = {'monitor_id':mid,'event_id':event['id'],'expires_at':(now+timedelta(minutes=15)).isoformat()}
            with self.assertRaises(SafetyError):
                self.operate('monitor_read_renewal_preview',{**request,'expires_at':(now+timedelta(hours=2)).isoformat()})
            review = self.operate('monitor_read_renewal_preview',request)
            self.assertEqual(review['preview']['previous_expires_at'],expiry)
            self.assertEqual(reg.load('task_investigation_renewal'),{})
            with self.assertRaises(SafetyError):
                self.operate('monitor_read_renewal_confirm',{**review,'confirmed':False})
            changed = {**review,'preview':{**review['preview'],'calls_limit':500}}
            with self.assertRaises(SafetyError):
                self.operate('monitor_read_renewal_confirm',{**changed,'confirmed':True})
            self.assertEqual(reg.load('task_investigation_renewal'),{})
            receipt=self.operate('monitor_read_renewal_confirm',{**review,'confirmed':True})
            self.assertEqual(receipt['status'],'read_authority_renewed')
            with self.assertRaises(SafetyError):
                self.operate('monitor_read_renewal_confirm',{**review,'confirmed':True})
            self.assertEqual(reg.load('task_investigation')[key],old)
            self.assertEqual(reg.load('monitor_continuation'),original)
            self.assertEqual(reg.budget(),prior_budget)
            self.assertEqual(len(self.model.requests),0)
            fresh = inspect()
            self.assertEqual(fresh['preview']['pristine_native']['renewal_sha256'],receipt['renewal_sha256'])
            result = self.plan(start,fresh,session)
            self.assertEqual(result['status'],'awaiting_approval')
            self.assertEqual(reg.load('pi_task')[key]['revision'],1)

    def test_checkpoint_retains_tool_receipts_and_byte_counts_across_renewals(self):
        mid,event,session,reg,task,inspect,start = self.allocated()
        tid = task['task_id']
        self.model.schema_calls=[('read_approved_source',{'path':'calculator.py'})]
        plan = self.plan(start,inspect(),session)
        self.assertEqual(plan['status'],'awaiting_approval')
        old = reg.load('task_investigation')[tid]
        self.assertEqual(old['calls'],1)
        self.assertGreater(old['output_bytes'],0)
        budget, native = reg.budget(), reg.load('pi_task')[tid]
        requests = len(self.model.requests)
        expiry = old['scope']['expires_at']
        previous = None
        for _ in range(2):
            with after_expiry(expiry) as now:
                expires = (now+timedelta(minutes=10)).isoformat()
                args = {'monitor_id':mid,'event_id':event['id'],'expires_at':expires}
                preview = self.operate('monitor_read_renewal_preview',args)
                self.assertEqual(preview['preview']['previous_sha256'],previous)
                self.assertEqual(preview['preview']['calls_used'],1)
                self.assertEqual(preview['preview']['output_bytes_used'],old['output_bytes'])
                result = self.operate('monitor_read_renewal_confirm',{**preview,'confirmed':True})
                previous = result['renewal_sha256']
                expiry = expires
        self.assertEqual(len(reg.load('task_investigation_renewal')),2)
        self.assertEqual(reg.load('task_investigation')[tid],old)
        self.assertEqual(reg.load('pi_task')[tid],native)
        self.assertEqual(reg.budget(),budget)
        self.assertEqual(len(self.model.requests),requests)


class RetainedReadBudgetTests(unittest.TestCase):
    def test_effective_deadline_does_not_refill_the_original_tool_budget(self):
        from test_task_investigation import TaskInvestigationTests
        from repo_maintainer.investigation_renewal import append
        from repo_maintainer.task_session import fingerprint
        case=TaskInvestigationTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        original={**case.scope,'max_calls':2}
        case.broker.register(**original)
        case.broker.read_source('src/helper.py')
        with after_expiry(original['expires_at']) as moment:
            with self.assertRaisesRegex(SafetyError,'expired'):
                case.broker.register(**original)
            with case.registry.transaction() as db:
                row=case.broker._record(db,historical=True)
                preview={'task_id':case.task_id,'scope_sha256':row['scope_sha256'],'monitor_id':'b'*16,'event_id':'c'*16,
                         'previous_sha256':None,'previous_expires_at':original['expires_at'],
                         'expires_at':(moment+timedelta(minutes=10)).isoformat(),'investigation_sha256':fingerprint(row)}
                append(case.registry,db,row,preview)
            case.broker.register(**original)
            with self.assertRaises(SafetyError):
                case.broker.register(**{**original,'read_roots':['.']})
            case.broker.read_source('src/entry.py')
            with self.assertRaisesRegex(SafetyError,'budget exhausted'):
                case.broker.read_source('src/helper.py')
            self.assertEqual(case.broker.journal()['calls'],2)
            self.assertEqual(case.broker.journal()['scope']['expires_at'],original['expires_at'])
