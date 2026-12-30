"""Verify the local authorization and data boundary with outgoing HTTP disabled."""
import os
import unittest
from unittest.mock import patch
from api import Rejection,dispatch

S='1'*48
T='2'*48
DOC={'text':'【个人A】已经支付定金。','role':'甲方','confirmed':True}
CONFIG={'DEEPSEEK_API_KEY':'fake-token-only','QCC_API_KEY':'local-fake-qcc'}
class LocalGateway(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{},clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.conn=patch('http.client.HTTPSConnection')
        self.block=self.conn.start()
        self.addCleanup(self.conn.stop)
        self.addCleanup(self.block.assert_not_called)
        self.addCleanup(dispatch,'/api/clear',{},S)
        self.addCleanup(dispatch,'/api/clear',{},T)

    def test_handles_isolated_no_plaintext(self):
        a=dispatch('/api/settings',CONFIG,S)
        self.assertNotIn('fake-token-only',str(a))
        self.assertTrue(a['configured']['QCC_API_KEY'])
        self.assertFalse(dispatch('/api/status',{},T)['configured']['QCC_API_KEY'])
        self.assertFalse(dispatch('/api/clear',{},S)['configured']['DEEPSEEK_API_KEY'])

    def test_reject_before_confirmation_and_reject_files(self):
        dispatch('/api/settings',CONFIG,S)
        for data in (dict(DOC,confirmed=False),dict(DOC,confirmed=1),dict(DOC,raw='原件'),
                     dict(DOC,file='附件'),dict(DOC,mapping={}),dict(DOC,company='单位')):
            with self.assertRaises(Rejection):
                dispatch('/api/review',data,S)

    def test_no_auth_no_company(self):
        dispatch('/api/settings',CONFIG,S)
        test={'name':'甲乙测试有限公司','confirmed':True}
        for data in (test,dict(test,authorized=False),dict(test,authorized=1),dict(test,authorized=True,text='原文')):
            with self.assertRaises(Rejection):
                dispatch('/api/company',data,S)

    def test_typical_residual_blocked(self):
        dispatch('/api/settings',CONFIG,S)
        for field in ('text','note'):
            for residual in ('a.b@example.com','１５０００００００００','138 0000 0000','6222 1212 5555 8866'):
                with self.assertRaisesRegex(Rejection,'号码'):
                    dispatch('/api/review',{**DOC,field:residual},S)

    def test_timeout(self):
        with patch('api.time.monotonic',return_value=1000):
            dispatch('/api/settings',CONFIG,S)
        with patch('api.time.monotonic',return_value=30000):
            self.assertFalse(dispatch('/api/status',{},S)['configured']['QCC_API_KEY'])

    def test_unconfigured_does_not_attempt_calls(self):
        with self.assertRaisesRegex(Rejection,'DeepSeek'):
            dispatch('/api/review',DOC,T)
        for key in ('deepseek','qcc','pkulaw'):
            self.assertFalse(dispatch('/api/probe',{'provider':key,'confirmed':True},T)['ok'])



    def test_legacy_header_and_specific_feedback(self):
        from api import _settings
        for key in ('DEEPSEEK_API_KEY','QCC_API_KEY','PKULAW_TOKEN'):
            result=dispatch('/api/settings',{key:'Authorization: Bearer example-token'},S)
            self.assertTrue(result['configured'][key])
            self.assertEqual(_settings(S,'status',{})[key],'example-token')
        for key,name in [('DEEPSEEK_MODEL','DeepSeek 模型名称'),('QCC_API_KEY','企查查 API Key'),('PKULAW_TOKEN','北大法宝 Token')]:
            with self.assertRaisesRegex(Rejection,name) as failure:
                dispatch('/api/settings',{key:'https://example.invalid/never-echo'},S)
            self.assertNotIn('never-echo',str(failure.exception))
        self.assertEqual(_settings(S,'status',{})['QCC_API_KEY'],'example-token')
