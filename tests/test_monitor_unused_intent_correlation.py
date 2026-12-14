"""Two independent local monitors, a real original dispatch claim and loopback Pi."""
import shutil
import unittest
from unittest.mock import patch

import test_maintenance_monitor as maintenance
import test_monitor_execution as execution
from test_repository_workbench import FakeGitHub, FakeServer
from test_task_planning import SyntheticModel
from repo_maintainer.git import RepositoryGateway
from repo_maintainer.maintenance_correlation import CLAIMS
from repo_maintainer.models import SafetyError
from repo_maintainer.pi_provider import PiProvider
from repo_maintainer.repository_workbench import RepositoryWorkbench


class UnusedMonitorClaimTests(unittest.TestCase):
    worker = execution.MonitorExecutionTests.worker
    finish = execution.MonitorExecutionTests.finish
    configure = execution.MonitorExecutionTests.configure
    preview = execution.MonitorExecutionTests.preview
    payload = execution.MonitorExecutionTests.payload
    repair_preview = execution.MonitorExecutionTests.repair_preview
    execute = execution.MonitorExecutionTests.execute

    def setUp(self):
        self.model = SyntheticModel()
        self.addCleanup(self.model.close)
        maintenance.MaintenanceTests.setUp(self)

    def new_hub(self):
        return RepositoryWorkbench(self.root/'hub',self.config,request_budget=6,allow_auto=True,
            github=FakeGitHub(),server_factory=FakeServer,provider_factory=lambda p:
            PiProvider(p.allowed_paths,self.model.url,readonly_paths=p.readonly_paths,max_requests=6))

    def test_two_sources_keep_one_claim_after_first_owner_fails_before_its_session(self):
        RepositoryGateway(self.repo).command('remote','add','origin','https://github.com/example/project.git')
        twin = self.root/'twin'
        shutil.copytree(self.repo,twin)
        monitor = self.hub.monitor
        identities, events = [], []
        for path in (self.repo,twin):
            self.repo = path
            mid = self.configure(allow_local_code=True,mode='approval')
            self.worker(monitor.poll,mid)
            identities.append(mid)
            events.append(next(iter(monitor.registries[mid].load('event').values())))
        left,right = identities
        first,second = events
        correlation = self.hub.correlation
        monitor_context = correlation._monitor
        def context(mid,eid):
            # Local snapshots have no hosted CI packet. Supply only the synthetic
            # numeric repository identity at the original observation boundary.
            return {**monitor_context(mid,eid),'repository_id':321}
        selectors = [{'kind':'monitor','monitor_id':mid,'event_id':event['id']}
                     for mid,event in zip(identities,events)]
        with patch.object(correlation,'_monitor',side_effect=context):
            link = self.worker(correlation.preview,{'left':selectors[0],'right':selectors[1]})
            self.assertTrue(link['preview']['comparison']['comparable'],link)
            self.worker(correlation.confirm,{**link,'confirmed':True})
            with patch.object(monitor.execution,'session',side_effect=SafetyError('failed GET before session')):
                with self.assertRaisesRegex(SafetyError,'failed GET'):
                    self.execute(self.repair_preview(left,first))
            owner = monitor.registries[left].load('event')[first['id']]['root_execution']['correlation']
            claims = {mid:monitor.registries[mid].load(CLAIMS) for mid in identities}
            self.assertEqual(sum(map(len,claims.values())),1)
            self.assertEqual(self.execute(self.repair_preview(right,second))['status'],'related_no_dispatch')
            self.assertEqual(len(self.model.requests),0)
            query = {'monitor_id':left,'event_id':first['id'],'run_id':None,'mode':'approval'}
            fresh = self.worker(monitor.continuation.inspect,query)
            result = self.worker(monitor.continuation.start,{**fresh,'confirmed':True})
            self.assertEqual(result['status'],'awaiting_approval')
            successor = next(iter(monitor.registries[left].load('monitor_continuation').values()))
            self.assertEqual(successor['correlation']['claim_id'],owner['claim_id'])
            self.assertEqual(successor['correlation']['owner_reference'],owner['owner_reference'])
            self.assertEqual(successor['correlation']['purpose'],'first-plan-after-unused-intent-v1')
            self.assertEqual({mid:monitor.registries[mid].load(CLAIMS) for mid in identities},claims)
            self.assertEqual(len(self.model.requests),2)
            self.assertEqual(monitor.registries[right].budget()['requests_used'],0)
